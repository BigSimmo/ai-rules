#!/usr/bin/env python3
"""Isolated scratch stress tests for Python lock/queue mechanisms:
1. browser_launcher_holders.py (20 parallel racers, dead/hung lock holder, dead/reused PID, corrupt JSON)
2. pc_task_queue.py (20 parallel enqueue + flush racers -> double-execution, lost updates, .tmp collisions)
3. agent-browser-live.py state_lock + write_state (20 parallel racers, fixed .tmp collision, corrupt state)
"""
import concurrent.futures
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import types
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

WORK, COPIES_OVERRIDE, OWNS_WORK = _resolve_work_dir("suite1-py-")

def _find_host_copy(name: str, rels: list[Path]) -> Path | None:
    if COPIES_OVERRIDE and (COPIES_OVERRIDE / name).is_file():
        return COPIES_OVERRIDE / name
    for cand in rels:
        if cand.is_file():
            return cand
    return None

_LA = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
_H = Path.home()
_SRCS = {
    "browser_launcher_holders.py": _find_host_copy("browser_launcher_holders.py", [_LA / "hermes/hermes-agent/tools/browser_launcher_holders.py"]),
    "files.py": _find_host_copy("files.py", [_LA / "hermes/hermes-agent/utils/files.py"]),
    "pc_task_queue.py": _find_host_copy("pc_task_queue.py", [_H / "Tools/OpenClaw/Integrations/workflows/pc_task_queue.py"]),
    "agent-browser-live.py": _find_host_copy("agent-browser-live.py", [_LA / "hermes/pc-control/agent-browser-live.py"]),
}
if any(v is None for v in _SRCS.values()):
    missing = [k for k, v in _SRCS.items() if v is None]
    print(json.dumps({"skipped": True, "reason": "host_scripts_not_present", "missing": missing}))
    if OWNS_WORK:
        shutil.rmtree(WORK, ignore_errors=True)
    raise SystemExit(0)

COPIES = WORK / "_copies"
COPIES.mkdir(parents=True, exist_ok=True)
for _k, _src in _SRCS.items():
    shutil.copy2(_src, COPIES / _k)

results = {}

# ---------------------------------------------------------------------------
# 1. browser_launcher_holders.py isolated stress test
# ---------------------------------------------------------------------------
bh_dir = WORK / "browser_holders"
bh_dir.mkdir(parents=True, exist_ok=True)

# Create isolated scratch package `tools` and `utils` pointing only to bh_dir
pkg_dir = WORK / "bh_pkg"
(pkg_dir / "tools").mkdir(parents=True, exist_ok=True)
(pkg_dir / "utils").mkdir(parents=True, exist_ok=True)
shutil.copy2(COPIES / "browser_launcher_holders.py", pkg_dir / "tools" / "browser_launcher_holders.py")
shutil.copy2(COPIES / "files.py", pkg_dir / "utils" / "files.py")
(pkg_dir / "tools" / "__init__.py").write_text("", encoding="utf-8")
(pkg_dir / "utils" / "__init__.py").write_text("from utils.files import atomic_json_write\n", encoding="utf-8")
# Provide minimal hermes_constants stub for utils.files._atomic_write
(pkg_dir / "hermes_constants.py").write_text(
    "from pathlib import Path\n"
    "def mkdir_under_hermes_home(p):\n"
    "    Path(p).mkdir(parents=True, exist_ok=True)\n",
    encoding="utf-8",
)
(pkg_dir / "hermes_yaml.py").write_text("def safe_load(*a, **k): return {}\n", encoding="utf-8")
# Provide isolated tools/browser_launcher.py stub with controllable pid/start_time map
(pkg_dir / "tools" / "browser_launcher.py").write_text(
    "import os\n"
    "_LIVE_PIDS = {}\n"
    "def _pid_alive(pid):\n"
    "    return pid in _LIVE_PIDS\n"
    "def _start_time(pid):\n"
    "    return _LIVE_PIDS.get(pid)\n",
    encoding="utf-8",
)

sys.path.insert(0, str(pkg_dir))
from tools import browser_launcher_holders as holders
from tools import browser_launcher as stub_launcher

# 1A: 20 parallel subprocesses racing records_lock + atomic counter + lease write/drop
records_dir = bh_dir / "records"
records_dir.mkdir(parents=True, exist_ok=True)
counter_file = records_dir / "counter.json"
counter_file.write_text(json.dumps({"count": 0, "max_active": 0, "active": 0}), encoding="utf-8")

worker_code = """
import json, os, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from tools import browser_launcher_holders as holders
from tools import browser_launcher as stub_launcher
from utils import atomic_json_write

records_dir = Path(sys.argv[2])
counter_file = Path(sys.argv[3])
idx = int(sys.argv[4])
stub_launcher._LIVE_PIDS[os.getpid()] = 1000 + idx
record = records_dir / "abcdef0123456789-9999.json"
browser = type("B", (), {"pid": 9999, "start_time": 5555, "user_data_dir": str(records_dir / "udd")})()

with holders.records_lock(records_dir, blocking=True) as locked:
    assert locked is True
    data = json.loads(counter_file.read_text(encoding="utf-8"))
    data["active"] += 1
    data["max_active"] = max(data["max_active"], data["active"])
    time.sleep(0.015)
    holders.write_lease(record, browser)
    data["count"] += 1
    data["active"] -= 1
    atomic_json_write(counter_file, data, indent=None)
"""

t0 = time.monotonic()
procs = [
    subprocess.Popen(
        [sys.executable, "-c", worker_code, str(pkg_dir), str(records_dir), str(counter_file), str(i)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    for i in range(20)
]
rc_list = []
errs = []
for p in procs:
    out, err = p.communicate(timeout=45)
    rc_list.append(p.returncode)
    if p.returncode != 0:
        errs.append((p.returncode, err.strip()))
elapsed_1a = round(time.monotonic() - t0, 3)
final_counter = json.loads(counter_file.read_text(encoding="utf-8"))
lease_files = list(records_dir.glob("*.lease"))

# 1B: Hung lock holder timeout + crash auto-release
hung_dir = bh_dir / "hung"
hung_dir.mkdir(parents=True, exist_ok=True)
hung_proc = subprocess.Popen(
    [sys.executable, "-c",
     "import msvcrt, os, sys, time\n"
     "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)\n"
     "msvcrt.locking(fd, msvcrt.LK_LOCK, 1)\n"
     "print('LOCKED', flush=True)\n"
     "time.sleep(30)\n",
     str(hung_dir / holders._LOCK_NAME)],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
)
assert hung_proc.stdout.readline().strip() == "LOCKED"
orig_to = holders._NT_LOCK_TIMEOUT_S
holders._NT_LOCK_TIMEOUT_S = 0.25
timeout_hit = False
timeout_msg = ""
try:
    with holders.records_lock(hung_dir, blocking=True):
        pass
except TimeoutError as exc:
    timeout_hit = True
    timeout_msg = str(exc)

# Non-blocking check while held
nonblock_acquired = None
with holders.records_lock(hung_dir, blocking=False) as got:
    nonblock_acquired = got

# Kill hung holder abruptly -> OS should release msvcrt lock immediately
hung_proc.kill()
hung_proc.wait(timeout=5)
holders._NT_LOCK_TIMEOUT_S = orig_to
acquired_after_kill = False
with holders.records_lock(hung_dir, blocking=False) as got2:
    acquired_after_kill = got2

# 1C: Dead PID, Recycled PID (start_time mismatch), and Corrupted JSON leases
stale_dir = bh_dir / "stale"
stale_dir.mkdir(parents=True, exist_ok=True)
rec_path = stale_dir / "feedface00000001-7777.json"
rec_path.write_text(json.dumps({"pid": 7777, "start_time": 1111, "user_data_dir": str(stale_dir / "udd")}), encoding="utf-8")

# Dead PID lease
dead_lease = stale_dir / "feedface00000001-7777@999991.lease"
dead_lease.write_text(json.dumps({"holder_pid": 999991, "holder_start_time": 10, "pid": 7777, "start_time": 1111, "ns": None}), encoding="utf-8")
# Recycled PID lease (PID alive in stub_launcher, but start_time changed)
stub_launcher._LIVE_PIDS[888881] = 2222
reused_lease = stale_dir / "feedface00000001-7777@888881.lease"
reused_lease.write_text(json.dumps({"holder_pid": 888881, "holder_start_time": 1000, "pid": 7777, "start_time": 1111, "ns": None}), encoding="utf-8")
# Live valid holder lease
stub_launcher._LIVE_PIDS[888882] = 3333
live_lease = stale_dir / "feedface00000001-7777@888882.lease"
live_lease.write_text(json.dumps({"holder_pid": 888882, "holder_start_time": 3333, "pid": 7777, "start_time": 1111, "ns": None}), encoding="utf-8")
# Corrupted/truncated JSON lease & 0-byte lease
corrupt_lease = stale_dir / "feedface00000001-7777@444441.lease"
corrupt_lease.write_text('{"holder_pid": 444', encoding="utf-8")
zero_lease = stale_dir / "feedface00000001-7777@444442.lease"
zero_lease.write_text("", encoding="utf-8")

with holders.records_lock(stale_dir):
    live_found = holders.other_live_holders(rec_path, 1111)

results["browser_launcher_holders"] = {
    "20_racers": {
        "all_exited_0": all(rc == 0 for rc in rc_list),
        "errors": errs[:5],
        "elapsed_s": elapsed_1a,
        "final_count": final_counter["count"],
        "max_concurrent_in_lock": final_counter["max_active"],
        "leases_written": len(lease_files),
    },
    "hung_and_crash_release": {
        "timeout_raised": timeout_hit,
        "timeout_msg": timeout_msg,
        "nonblock_while_held": nonblock_acquired,
        "acquired_immediately_after_kill": acquired_after_kill,
    },
    "stale_pid_and_corrupt_json": {
        "live_holders_returned": [h["holder_pid"] for h in live_found],
        "dead_lease_unlinked": not dead_lease.exists(),
        "reused_pid_lease_unlinked": not reused_lease.exists(),
        "corrupt_lease_unlinked": not corrupt_lease.exists(),
        "zero_lease_unlinked": not zero_lease.exists(),
        "live_lease_preserved": live_lease.exists(),
    },
}

# ---------------------------------------------------------------------------
# 2. pc_task_queue.py concurrent enqueue + flush storm (isolated --queue-dir)
# ---------------------------------------------------------------------------
q_dir = WORK / "queue"
q_dir.mkdir(parents=True, exist_ok=True)
spec_q = importlib.util.spec_from_file_location("scratch_pc_task_queue", COPIES / "pc_task_queue.py")
mod_q = importlib.util.module_from_spec(spec_q)
spec_q.loader.exec_module(mod_q)

# Pre-seed 5 pending tasks
for i in range(5):
    mod_q.enqueue_task("health", note=f"seed-{i}", queue_dir=q_dir)

# Race 10 concurrent flush_queue(apply=True) + 10 concurrent enqueue_task() in threads (mock runner takes 80ms)
exec_log = []
import threading
exec_lock = threading.Lock()
def fake_runner(cmd, **kwargs):
    time.sleep(0.08)
    with exec_lock:
        exec_log.append(cmd)
    return types.SimpleNamespace(returncode=0, stdout="ok", stderr="")

flush_results = []
enq_results = []
enq_errors = []
flush_errors = []

def do_flush(i):
    try:
        r = mod_q.flush_queue(apply=True, max_tasks=5, queue_dir=q_dir, runner=fake_runner)
        return r
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}

def do_enq(i):
    try:
        return mod_q.enqueue_task("status-card", note=f"concurrent-{i}", queue_dir=q_dir)
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}

with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
    f_futs = [ex.submit(do_flush, i) for i in range(10)]
    e_futs = [ex.submit(do_enq, i) for i in range(10)]
    for f in f_futs:
        r = f.result()
        if "error" in r:
            flush_errors.append(r["error"])
        else:
            flush_results.append(r)
    for f in e_futs:
        r = f.result()
        if "error" in r:
            enq_errors.append(r["error"])
        else:
            enq_results.append(r["task"]["task_id"])

# Inspect receipts and remaining queue
q_file, r_file = mod_q.get_queue_paths(q_dir)
final_queue_tasks = mod_q.read_queue(q_file)
receipts = [json.loads(line) for line in r_file.read_text(encoding="utf-8").splitlines() if line.strip()]
receipt_task_ids = [r["task_id"] for r in receipts]
from collections import Counter
dup_executions = {k: v for k, v in Counter(receipt_task_ids).items() if v > 1}
final_q_ids = {t["task_id"] for t in final_queue_tasks}
receipted_ids = set(receipt_task_ids)
lost_concurrent_enqueues = [tid for tid in enq_results if tid not in final_q_ids and tid not in receipted_ids]

results["pc_task_queue_race"] = {
    "seeded_tasks": 5,
    "concurrent_flushers": 10,
    "concurrent_enqueuers": 10,
    "total_handler_executions": len(exec_log),
    "total_receipts": len(receipts),
    "duplicate_task_executions": len(dup_executions),
    "max_executions_of_single_task": max(Counter(receipt_task_ids).values()) if receipt_task_ids else 0,
    "flush_errors": flush_errors[:5],
    "enq_errors": enq_errors[:5],
    "concurrent_enqueues_succeeded": len(enq_results),
    "lost_concurrent_enqueues_count": len(lost_concurrent_enqueues),
    "final_queue_count": len(final_queue_tasks),
}

# ---------------------------------------------------------------------------
# 3. agent-browser-live.py state_lock + write_state race (scratch isolated)
# ---------------------------------------------------------------------------
ab_dir = WORK / "agent_browser"
ab_dir.mkdir(parents=True, exist_ok=True)
spec_ab = importlib.util.spec_from_file_location("scratch_agent_browser_live", COPIES / "agent-browser-live.py")
mod_ab = importlib.util.module_from_spec(spec_ab)
spec_ab.loader.exec_module(mod_ab)
mod_ab.HOME = ab_dir
mod_ab.STATE = ab_dir / "agent-browser-live.state.json"
mod_ab.LOG = ab_dir / "agent-browser-live.log"

# Test corrupt JSON in read_state()
mod_ab.STATE.write_text('{"mode": "headed-local", "launched_pid": ', encoding="utf-8")
corrupt_read = mod_ab.read_state()
mod_ab.STATE.unlink(missing_ok=True)

# 20 parallel subprocesses racing state_lock() + write_state()
ab_worker = """
import sys, time
from pathlib import Path
import importlib.util
copy_path = Path(sys.argv[1])
ab_dir = Path(sys.argv[2])
spec = importlib.util.spec_from_file_location("ab", copy_path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod.HOME = ab_dir
mod.STATE = ab_dir / "agent-browser-live.state.json"
with mod.state_lock():
    st = mod.read_state() or {"count": 0}
    st["count"] = st.get("count", 0) + 1
    time.sleep(0.01)
    mod.write_state(st)
"""
ab_procs = [
    subprocess.Popen(
        [sys.executable, "-c", ab_worker, str(COPIES / "agent-browser-live.py"), str(ab_dir)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    for _ in range(20)
]
ab_rcs, ab_errs = [], []
for p in ab_procs:
    _, err = p.communicate(timeout=45)
    ab_rcs.append(p.returncode)
    if p.returncode != 0:
        ab_errs.append(err.strip())
ab_final = mod_ab.read_state()

# Also test write_state WITHOUT state_lock (simulating cmd_serve / unguarded concurrent writer) -> .tmp collision!
ab_nolock_errs = []
def write_nolock(i):
    try:
        mod_ab.write_state({"i": i})
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}"
    return None

with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
    for res in ex.map(write_nolock, range(40)):
        if res:
            ab_nolock_errs.append(res)

results["agent_browser_live_state_lock"] = {
    "corrupt_json_read_returns_none": corrupt_read is None,
    "20_locked_racers_all_ok": all(r == 0 for r in ab_rcs),
    "20_locked_racers_final_count": ab_final.get("count") if ab_final else None,
    "20_locked_racers_errors": ab_errs[:5],
    "40_unlocked_concurrent_write_state_tmp_collisions": len(ab_nolock_errs),
    "sample_tmp_collision_error": ab_nolock_errs[0] if ab_nolock_errs else None,
}

failures = []
bh_20 = results["browser_launcher_holders"]["20_racers"]
bh_hung = results["browser_launcher_holders"]["hung_and_crash_release"]
bh_stale = results["browser_launcher_holders"]["stale_pid_and_corrupt_json"]
if not bh_20["all_exited_0"]:
    failures.append(f"browser_launcher_holders 20_racers all_exited_0=False: {bh_20['errors']}")
if bh_20["final_count"] != 20:
    failures.append(f"browser_launcher_holders final_count={bh_20['final_count']}, expected 20")
if bh_20["max_concurrent_in_lock"] != 1:
    failures.append(f"browser_launcher_holders max_concurrent_in_lock={bh_20['max_concurrent_in_lock']}, expected 1")
if bh_20["leases_written"] != 20:
    failures.append(f"browser_launcher_holders leases_written={bh_20['leases_written']}, expected 20")
if not bh_hung["timeout_raised"] or bh_hung["nonblock_while_held"] is not False or not bh_hung["acquired_immediately_after_kill"]:
    failures.append(f"browser_launcher_holders hung_and_crash_release unexpected: {bh_hung}")
if bh_stale["live_holders_returned"] != [888882] or not all(
    bh_stale[k] for k in ("dead_lease_unlinked", "reused_pid_lease_unlinked", "corrupt_lease_unlinked", "zero_lease_unlinked", "live_lease_preserved")
):
    failures.append(f"browser_launcher_holders stale_pid_and_corrupt_json unexpected: {bh_stale}")

pq = results["pc_task_queue_race"]
if pq["duplicate_task_executions"] != 0:
    failures.append(f"pc_task_queue_race duplicate_task_executions={pq['duplicate_task_executions']}, expected 0")
if pq["max_executions_of_single_task"] > 1:
    failures.append(f"pc_task_queue_race max_executions_of_single_task={pq['max_executions_of_single_task']}, expected <= 1")
if pq["lost_concurrent_enqueues_count"] != 0:
    failures.append(f"pc_task_queue_race lost_concurrent_enqueues_count={pq['lost_concurrent_enqueues_count']}, expected 0")
if pq["flush_errors"] or pq["enq_errors"]:
    failures.append(f"pc_task_queue_race errors flush={pq['flush_errors']} enq={pq['enq_errors']}")

ab = results["agent_browser_live_state_lock"]
if not ab["corrupt_json_read_returns_none"]:
    failures.append("agent_browser_live_state_lock corrupt_json_read_returns_none=False")
if not ab["20_locked_racers_all_ok"] or ab["20_locked_racers_final_count"] != 20:
    failures.append(f"agent_browser_live_state_lock locked racers failed: {ab}")

results["failures"] = failures

if not OWNS_WORK:
    (WORK / "suite1-py-results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
else:
    shutil.rmtree(WORK, ignore_errors=True)
print(json.dumps(results, indent=2))
if failures:
    raise SystemExit(1)
