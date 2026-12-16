#!/usr/bin/env python3
"""Isolated synthetic SQLite WAL contention & ?mode=ro&immutable=1 stress test."""
import argparse
import json
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path


def checked_directory(directory):
    directory = directory.resolve()
    repo_root = Path(__file__).resolve().parents[2]
    reserved = ("/appdata/local/hermes", "/backups", "/.codex")
    if (
        any(folder in directory.as_posix().lower() for folder in reserved)
        or directory == repo_root
        or repo_root in directory.parents
    ):
        raise SystemExit(f"Refusing unsafe work_dir: {directory}")
    return directory


def report_directory():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-dir", type=Path, help="Directory for the JSON report")
    # Accepted for compatibility with the other suite entry points.
    parser.add_argument("--copies-dir", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.work_dir is None:
        return None
    directory = checked_directory(args.work_dir)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


REPORT_DIR = report_directory()
temp_root = checked_directory(Path(tempfile.gettempdir()))
scratch = tempfile.TemporaryDirectory(prefix="suite3-sqlite-", dir=temp_root)
WORK = checked_directory(Path(scratch.name))
db_path = WORK / "synth_state.db"

# Seed synthetic WAL DB (zero live data)
init = sqlite3.connect(str(db_path))
if init.execute("PRAGMA journal_mode=WAL").fetchone() != ("wal",):
    init.close()
    raise SystemExit("SQLite fixture could not enable WAL")
init.execute("PRAGMA synchronous=NORMAL")
init.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, started_at REAL, ended_at REAL)")
init.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT)")
pad = "synthetic-payload-" * 80
init.executemany(
    "INSERT INTO sessions VALUES (?, ?, ?, ?)",
    [(f"sess-{i}", "cli" if i % 2 == 0 else "cron", 1700000000.0 + i, None) for i in range(400)],
)
init.executemany(
    "INSERT INTO messages (session_id, role, content) VALUES (?, ?, ?)",
    [(f"sess-{i % 400}", "assistant", f"{i}:{pad}") for i in range(1500)],
)
init.commit()
# Checkpoint initial seed so base file has 400 sessions & 1500 messages
init.execute("PRAGMA wal_checkpoint(TRUNCATE)")
init.close()

stop_evt = threading.Event()
stats_lock = threading.Lock()
stats = {
    "writes_committed": 0,
    "writer_errors": [],
    "checkpoints_run": 0,
    "checkpoint_busy_or_err": 0,
    "ro_reads_ok": 0,
    "ro_errors": [],
    "ro_max_seen_msg_id": 1500,
    "ro_zero_timeout_errors": [],
    "ro_zero_timeout_ok": 0,
    "immutable_reads_ok": 0,
    "immutable_errors": [],
    "immutable_max_seen_msg_id": 1500,
    "immutable_stale_reads": 0,
}

latest_committed_id = 1500

def writer_worker(wid):
    global latest_committed_id
    con = sqlite3.connect(str(db_path), timeout=5.0)
    con.execute("PRAGMA busy_timeout=2000")
    i = 0
    while not stop_evt.is_set():
        i += 1
        try:
            cur = con.execute("INSERT INTO messages (session_id, role, content) VALUES (?, ?, ?)", (f"sess-{wid}", "user", f"live-{wid}-{i}"))
            con.commit()
            row_id = cur.lastrowid
            with stats_lock:
                stats["writes_committed"] += 1
                if row_id > latest_committed_id:
                    latest_committed_id = row_id
        except sqlite3.Error as exc:
            with stats_lock:
                if len(stats["writer_errors"]) < 10:
                    stats["writer_errors"].append(f"{type(exc).__name__}: {exc}")
        time.sleep(0.005)
    con.close()

def checkpoint_worker():
    con = sqlite3.connect(str(db_path), timeout=2.0)
    con.execute("PRAGMA busy_timeout=500")
    while not stop_evt.is_set():
        time.sleep(0.15)
        try:
            row = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            with stats_lock:
                stats["checkpoints_run"] += 1
                if row and row[0] != 0:
                    stats["checkpoint_busy_or_err"] += 1
        except sqlite3.Error:
            with stats_lock:
                stats["checkpoint_busy_or_err"] += 1
    con.close()

def ro_reader(use_immutable: bool, zero_timeout: bool = False):
    suffix = "?mode=ro&immutable=1" if use_immutable else "?mode=ro"
    uri = db_path.resolve().as_uri() + suffix
    while not stop_evt.is_set():
        try:
            with stats_lock:
                snapshot_committed_id = latest_committed_id
            with closing(sqlite3.connect(uri, uri=True, timeout=0.0 if zero_timeout else 5.0)) as con:
                mx = con.execute("SELECT MAX(id) FROM messages").fetchone()[0] or 0
            with stats_lock:
                if use_immutable:
                    stats["immutable_reads_ok"] += 1
                    stats["immutable_max_seen_msg_id"] = max(stats["immutable_max_seen_msg_id"], mx)
                    if mx < snapshot_committed_id:
                        stats["immutable_stale_reads"] += 1
                elif zero_timeout:
                    stats["ro_zero_timeout_ok"] += 1
                else:
                    stats["ro_reads_ok"] += 1
                    stats["ro_max_seen_msg_id"] = max(stats["ro_max_seen_msg_id"], mx)
        except sqlite3.Error as exc:
            with stats_lock:
                msg = f"{type(exc).__name__}: {exc}"
                if use_immutable:
                    if len(stats["immutable_errors"]) < 10:
                        stats["immutable_errors"].append(msg)
                elif zero_timeout:
                    if len(stats["ro_zero_timeout_errors"]) < 10:
                        stats["ro_zero_timeout_errors"].append(msg)
                else:
                    if len(stats["ro_errors"]) < 10:
                        stats["ro_errors"].append(msg)
        time.sleep(0.01)

threads = [
    *[threading.Thread(target=writer_worker, args=(w,)) for w in range(2)],
    threading.Thread(target=checkpoint_worker),
    *[threading.Thread(target=ro_reader, args=(False, False)) for _ in range(7)],
    *[threading.Thread(target=ro_reader, args=(False, True)) for _ in range(3)],
    *[threading.Thread(target=ro_reader, args=(True, False)) for _ in range(10)],
]
for t in threads:
    t.start()
time.sleep(3.0)
stop_evt.set()
for t in threads:
    t.join(timeout=10)

stats["final_latest_committed_id"] = latest_committed_id
stats["wal_bytes_at_end"] = (WORK / "synth_state.db-wal").stat().st_size if (WORK / "synth_state.db-wal").exists() else 0

# Test 2: What happens if a persistent ?mode=ro&immutable=1 reader runs WHILE DB is VACUUMed/rebuilt?
vac_db = WORK / "vac_test.db"
shutil.copy2(db_path, vac_db)
imm_uri = vac_db.resolve().as_uri() + "?mode=ro&immutable=1"
imm_con = sqlite3.connect(imm_uri, uri=True)
before_cnt = imm_con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
# Now delete half the rows and VACUUM in a separate writer connection
w_con = sqlite3.connect(str(vac_db))
w_con.execute("DELETE FROM messages WHERE id > 500")
w_con.commit()
w_con.execute("VACUUM")
w_con.close()
after_err = None
after_cnt = None
try:
    after_cnt = imm_con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
except sqlite3.Error as exc:
    after_err = f"{type(exc).__name__}: {exc}"
imm_con.close()

stats["immutable_across_vacuum"] = {
    "before_count": before_cnt,
    "after_vacuum_count_on_same_immutable_conn": after_cnt,
    "after_vacuum_error": after_err,
}

# Test 3: a malformed DB must surface a sqlite3 error (never silently succeed)
bad_db = WORK / "malformed.db"
bad_db.write_bytes(b"this is not a sqlite database" * 64)
malformed_err = None
try:
    with closing(sqlite3.connect(str(bad_db))) as bad_con:
        bad_con.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
except sqlite3.DatabaseError as exc:
    malformed_err = f"{type(exc).__name__}: {exc}"
stats["malformed_db_error"] = malformed_err

failures = []
if stats["writer_errors"]:
    failures.append(f"writer_errors: {stats['writer_errors']}")
if stats["writes_committed"] <= 0:
    failures.append("no writes committed")
if stats["ro_errors"]:
    failures.append(f"ro_errors: {stats['ro_errors']}")
if stats["ro_reads_ok"] <= 0:
    failures.append("no ro reads succeeded")
# immutable_errors are expected/characterised (immutable=1 on a live WAL DB is unsafe); not a failure.
if stats["immutable_reads_ok"] <= 0:
    failures.append("no immutable reads succeeded")
if stats["checkpoints_run"] <= 0:
    failures.append("no checkpoints ran")
if any(t.is_alive() for t in threads):
    failures.append("worker threads did not stop")
iv = stats["immutable_across_vacuum"]
if iv["before_count"] < 1500:
    failures.append(f"immutable_across_vacuum before_count={iv['before_count']}, expected >= 1500")
if iv["after_vacuum_error"] is None and iv["after_vacuum_count_on_same_immutable_conn"] is None:
    failures.append("immutable_across_vacuum produced neither a count nor an error")
if malformed_err is None:
    failures.append("malformed DB did not raise sqlite3.DatabaseError")
# A fresh read must observe every commit after the workers stop.
with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as reader:
    final_count, final_id = reader.execute("SELECT COUNT(*), MAX(id) FROM messages").fetchone()
if final_count != 1500 + stats["writes_committed"] or final_id != latest_committed_id:
    failures.append("fresh read did not account for all committed messages")
stats["failures"] = failures

scratch.cleanup()
if REPORT_DIR is not None:
    (REPORT_DIR / "suite3-sqlite-results.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
print(json.dumps(stats, indent=2))
if failures:
    for f in failures:
        print(f"FAIL: {f}", file=sys.stderr)
    sys.exit(1)
