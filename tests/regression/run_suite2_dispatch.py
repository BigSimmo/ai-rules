#!/usr/bin/env python3
"""Isolated scratch stress test for _dispatch-cloud-api.py idempotency & write_receipt races."""
import concurrent.futures
import importlib.util
import json
import os
import shutil
import subprocess
import sys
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

WORK, COPIES_OVERRIDE, OWNS_WORK = _resolve_work_dir("suite2-dispatch-")
_LA = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
_SRCS = {
    "_dispatch-cloud-api.py": (COPIES_OVERRIDE / "_dispatch-cloud-api.py") if COPIES_OVERRIDE else (_LA / "hermes/pc-control/_dispatch-cloud-api.py"),
    "_route_guard.py": (COPIES_OVERRIDE / "_route_guard.py") if COPIES_OVERRIDE else (_LA / "hermes/bin/_route_guard.py"),
    "caller_identity.py": (COPIES_OVERRIDE / "caller_identity.py") if COPIES_OVERRIDE else (_LA / "hermes/bin/caller_identity.py"),
    "win_atomic.py": (COPIES_OVERRIDE / "win_atomic.py") if COPIES_OVERRIDE else (_LA / "hermes/pc-control/lib/win_atomic.py"),
}
if any(not p.is_file() for p in _SRCS.values()):
    missing = [k for k, p in _SRCS.items() if not p.is_file()]
    print(json.dumps({"skipped": True, "reason": "host_scripts_not_present", "missing": missing}))
    if OWNS_WORK:
        shutil.rmtree(WORK, ignore_errors=True)
    raise SystemExit(0)
COPIES = WORK / "_copies"
COPIES.mkdir(parents=True, exist_ok=True)
for _k, _src in _SRCS.items():
    shutil.copy2(_src, COPIES / _k)

pc_ctl = WORK / "pc-control"
lib_dir = pc_ctl / "lib"
bin_dir = WORK / "bin"
sec_dir = WORK / "secrets"
pc_ctl.mkdir(parents=True, exist_ok=True)
lib_dir.mkdir(parents=True, exist_ok=True)
bin_dir.mkdir(parents=True, exist_ok=True)
sec_dir.mkdir(parents=True, exist_ok=True)

shutil.copy2(COPIES / "_route_guard.py", bin_dir / "_route_guard.py")
shutil.copy2(COPIES / "caller_identity.py", bin_dir / "caller_identity.py")
shutil.copy2(COPIES / "win_atomic.py", lib_dir / "win_atomic.py")

# Synthetic key file strictly in scratch
key_file = sec_dir / "caller-identity.json"
key_file.write_text(
    json.dumps({
        "keys": {
            "scratch-key-1": {
                "secret": "hex:" + ("ab" * 32),
                "allowed_senders": ["antigravity", "codex", "paperclip"],
                "active": True,
            }
        },
        "default_key_id": "scratch-key-1",
    }),
    encoding="utf-8",
)

# Mock remote endpoint script replacing ssh.exe invocation
mock_remote = WORK / "mock_remote.py"
mock_remote.write_text(
    """import json, sys, time
from pathlib import Path
req = json.loads(sys.stdin.read())
log_file = Path(sys.argv[1])
mode = req.get("mode")
if mode == "run":
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(json.dumps({"sender": req.get("sender"), "idempotency_key": req.get("idempotency_key"), "nonce": req.get("caller_identity", {}).get("nonce")}) + "\\n")
    if req.get("message") == "DROP_AFTER_ACCEPT":
        print(json.dumps({"run_id": "run-drop-1", "session_id": "sess-1"}) if False else 'RUN_ACCEPTED:{"run_id":"run-drop-1","session_id":"sess-1"}', flush=True)
        time.sleep(0.05)
        sys.exit(255)
    print('RUN_ACCEPTED:{"run_id":"run-ok-1","session_id":"sess-1"}', flush=True)
    time.sleep(0.03)
    print(json.dumps({"ok": True, "run_id": "run-ok-1", "status": "completed", "reply": "synthetic ok"}), flush=True)
elif mode == "health":
    print(json.dumps({"ok": True, "status": "ok"}), flush=True)
""",
    encoding="utf-8",
)
dispatch_log = WORK / "mock_remote_received.jsonl"

# Mock ask-cloud.ps1 in scratch so fallback never touches live inbox
mock_ask = WORK / "mock-ask-cloud.ps1"
mock_ask.write_text(
    f"Add-Content -Path '{(WORK / 'fallback_triggered.txt').as_posix()}' -Value 'FALLBACK'\nWrite-Output 'mock-queued-1'\n",
    encoding="utf-8",
)

# Patch scratch copy of _dispatch-cloud-api.py
raw_disp = (COPIES / "_dispatch-cloud-api.py").read_text(encoding="utf-8")
old_ssh_exe = r'SSH_EXE = r"C:\Windows\System32\OpenSSH\ssh.exe"'
old_ask_ps1 = r'ASK_CLOUD_PS1 = r"C:\Users\joshs\AppData\Local\hermes\pc-control\ask-cloud.ps1"'
assert old_ssh_exe in raw_disp, "Failed to locate SSH_EXE assignment"
assert old_ask_ps1 in raw_disp, "Failed to locate ASK_CLOUD_PS1 assignment"
patched = raw_disp.replace(
    old_ssh_exe,
    f'SSH_EXE = {repr(sys.executable)}',
).replace(
    old_ask_ps1,
    f'ASK_CLOUD_PS1 = {repr(str(mock_ask))}',
)
# Replace ssh_cmd list to invoke mock_remote.py instead of real SSH
old_ssh_block = '''    ssh_cmd = [
        SSH_EXE,
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        "-o", "Compression=no",
        "-o", "GSSAPIAuthentication=no",
        "-o", "LogLevel=ERROR",
        "-o", "ServerAliveInterval=20",
        "-o", "ServerAliveCountMax=3",
        CLOUD_SSH_HOST,
        "/opt/data/bin/api-run",
    ]'''
new_ssh_block = f'    ssh_cmd = [SSH_EXE, {repr(str(mock_remote))}, {repr(str(dispatch_log))}]'
assert old_ssh_block in patched, "Failed to locate ssh_cmd block"
patched = patched.replace(old_ssh_block, new_ssh_block)
# Also disable poke ssh call in fallback_inbox just in case
old_poke_guard = "if ok and os.path.exists(SSH_EXE):"
assert old_poke_guard in patched, "Failed to locate poke ssh guard"
patched = patched.replace(old_poke_guard, "if False:")

disp_copy = pc_ctl / "_dispatch-cloud-api.py"
disp_copy.write_text(patched, encoding="utf-8")

results = {}

# 1. Race write_receipt directly with 20 concurrent threads targeting the same file (fixed .tmp suffix collision!)
spec = importlib.util.spec_from_file_location("scratch_disp", disp_copy)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

receipt_path = WORK / "shared_receipt.json"
def race_receipt(i):
    for j in range(10):
        mod.write_receipt(str(receipt_path), {"worker": i, "iter": j, "status": "running"})

with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
    list(ex.map(race_receipt, range(20)))

# Also test raw tmp collision count explicitly by mimicking write_receipt without try/except
collisions = 0
def probe_tmp_collision(i):
    global collisions
    for j in range(10):
        try:
            tmp = receipt_path.with_suffix(receipt_path.suffix + ".tmp")
            tmp.write_text(json.dumps({"w": i, "j": j}), encoding="utf-8")
            tmp.replace(receipt_path)
        except OSError:
            collisions += 1

with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
    list(ex.map(probe_tmp_collision, range(20)))

final_receipt_valid = False
try:
    json.loads(receipt_path.read_text(encoding="utf-8"))
    final_receipt_valid = True
except Exception:
    final_receipt_valid = False

# 2. 20 simultaneous dispatch runs WITHOUT --idempotency-key / --plan-id (retry storm check)
env = os.environ.copy()
env["HERMES_CALLER_KEY_FILE"] = str(key_file)
env["HERMES_FREEZE_DIR"] = str(WORK / "no_freeze")
for k in ("HERMES_CORRELATION_ID", "HERMES_ROUTE_HOPS", "HERMES_ROUTE_VISITED", "HERMES_ROUTE_MODE"):
    env.pop(k, None)

def run_disp(extra_args):
    p = subprocess.run(
        [sys.executable, str(disp_copy), "--from", "antigravity", *extra_args],
        capture_output=True, text=True, env=env, timeout=20,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return p.returncode, p.stdout.strip()

with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
    no_key_runs = list(ex.map(lambda i: run_disp(["--prompt", "Synthetic retry storm check", "--no-wait"]), range(20)))

received_rows = [json.loads(l) for l in dispatch_log.read_text(encoding="utf-8").splitlines() if l.strip()]
distinct_idem_no_key = len({r["idempotency_key"] for r in received_rows})
distinct_nonces = len({r["nonce"] for r in received_rows})

# Clear log and run 10 retries WITH --plan-id 42
dispatch_log.write_text("", encoding="utf-8")
with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
    plan_runs = list(ex.map(lambda i: run_disp(["--prompt", "Synthetic plan dispatch", "--plan-id", "42", "--no-wait"]), range(10)))
plan_rows = [json.loads(l) for l in dispatch_log.read_text(encoding="utf-8").splitlines() if l.strip()]
distinct_idem_with_plan = {r["idempotency_key"] for r in plan_rows}

# 3. Post-admission drop even with --allow-inbox-fallback -> fallback suppressed
rc_drop, out_drop = run_disp(["--prompt", "DROP_AFTER_ACCEPT", "--allow-inbox-fallback"])
drop_json = json.loads(out_drop) if out_drop else {}
fallback_file_created = (WORK / "fallback_triggered.txt").exists()

results = {
    "write_receipt_20_threads_x10": {
        "final_receipt_valid_json": final_receipt_valid,
        "swallowed_tmp_os_collisions_in_unprotected_probe": collisions,
        "note": "write_receipt swallows all exceptions silently (except Exception: pass) and uses fixed .tmp suffix",
    },
    "20_concurrent_dispatches_no_plan_id": {
        "ok_count": sum(1 for rc, _ in no_key_runs if rc == 0),
        "dispatches_received": len(received_rows),
        "distinct_idempotency_keys": distinct_idem_no_key,
        "distinct_hmac_nonces": distinct_nonces,
    },
    "10_concurrent_dispatches_with_plan_id_42": {
        "ok_count": sum(1 for rc, _ in plan_runs if rc == 0),
        "dispatches_received": len(plan_rows),
        "distinct_idempotency_keys": sorted(distinct_idem_with_plan),
    },
    "post_admission_transport_drop": {
        "exit_code": rc_drop,
        "transport": drop_json.get("transport"),
        "status": drop_json.get("status"),
        "run_id": drop_json.get("run_id"),
        "fallback_suppressed": not fallback_file_created,
    },
}

failures = []
if not final_receipt_valid:
    failures.append("final_receipt_valid_json is False")
no_plan = results["20_concurrent_dispatches_no_plan_id"]
if no_plan["ok_count"] != 20 or no_plan["dispatches_received"] != 20 or no_plan["distinct_idempotency_keys"] != 20 or no_plan["distinct_hmac_nonces"] != 20:
    failures.append(f"20_concurrent_dispatches_no_plan_id unexpected: {no_plan}")
plan42 = results["10_concurrent_dispatches_with_plan_id_42"]
if plan42["ok_count"] != 10 or plan42["dispatches_received"] != 10 or len(plan42["distinct_idempotency_keys"]) != 1:
    failures.append(f"10_concurrent_dispatches_with_plan_id_42 unexpected: {plan42}")
drop_res = results["post_admission_transport_drop"]
if not drop_res["fallback_suppressed"] or drop_res["run_id"] != "run-drop-1":
    failures.append(f"post_admission_transport_drop unexpected: {drop_res}")
results["failures"] = failures

if not OWNS_WORK:
    (WORK / "suite2-dispatch-results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
else:
    shutil.rmtree(WORK, ignore_errors=True)
print(json.dumps(results, indent=2))
if failures:
    raise SystemExit(1)
