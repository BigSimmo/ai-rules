#!/usr/bin/env python3
"""Isolated synthetic SQLite WAL contention & ?mode=ro&immutable=1 stress test."""
import json
import shutil
import sqlite3
import sys
import threading
import time
from pathlib import Path


def _resolve_work_dir(default_prefix: str):
    import argparse, tempfile
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--work-dir", default=None)
    ap.add_argument("--copies-dir", default=None)
    args, _ = ap.parse_known_args()
    owns = args.work_dir is None
    work = Path(args.work_dir).resolve() if args.work_dir else Path(tempfile.mkdtemp(prefix=default_prefix)).resolve()
    low = str(work).lower()
    repo_root = Path(__file__).resolve().parents[2]
    if (
        "\\appdata\\local\\hermes" in low
        or "/appdata/local/hermes" in low
        or "\\backups" in low
        or "/backups" in low
        or "\\.codex" in low
        or "/.codex" in low
        or work == repo_root
        or repo_root in work.parents
    ):
        raise SystemExit(f"Refusing unsafe work_dir: {work}")
    work.mkdir(parents=True, exist_ok=True)
    return work, (Path(args.copies_dir).resolve() if args.copies_dir else None), owns

WORK, _COPIES_UNUSED, OWNS_WORK = _resolve_work_dir("suite3-sqlite-")

db_path = WORK / "synth_state.db"
for stale in WORK.glob("synth_state.db*"):
    stale.unlink(missing_ok=True)
for stale in WORK.glob("vac_test.db*"):
    stale.unlink(missing_ok=True)

# Seed synthetic WAL DB (zero live data)
init = sqlite3.connect(str(db_path))
init.execute("PRAGMA journal_mode=WAL")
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
            con = sqlite3.connect(uri, uri=True, timeout=(0.0 if zero_timeout else 5.0))
            if not zero_timeout:
                con.execute("PRAGMA busy_timeout=5000")
            mx = con.execute("SELECT MAX(id) FROM messages").fetchone()[0] or 0
            con.close()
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
    bad_con = sqlite3.connect(str(bad_db))
    bad_con.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
    bad_con.close()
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
stats["failures"] = failures

if not OWNS_WORK:
    (WORK / "suite3-sqlite-results.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
else:
    shutil.rmtree(WORK, ignore_errors=True)
print(json.dumps(stats, indent=2))
if failures:
    for f in failures:
        print(f"FAIL: {f}", file=sys.stderr)
    sys.exit(1)
