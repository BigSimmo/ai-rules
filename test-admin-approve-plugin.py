"""Josh, 12 Dec 2026: tests for the Hermes /admin plugin (plugins/hermes/admin-approve). Run: python -B test-admin-approve-plugin.py"""
import importlib.util, json, os, subprocess, sys, tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent
tmp = Path(tempfile.mkdtemp(prefix="admin-plugin-"))
os.environ.update({"HERMES_ADMIN_BROKER_DIR": str(tmp / "broker"), "HERMES_ADMIN_KEY_FILE": str(tmp / "admin-approval.key"),
                   "AI_RULES_DIR": str(ROOT), "SHARED_GUARD_TEST": "1", "JOSH_TELEGRAM_ID": "111", "HERMES_ESTOP_PATH": str(tmp / "no-estop")})
for k in ("CLAUDECODE", "CODEX_CI", "CODEX_SANDBOX", "ANTIGRAVITY_AGENT", "HERMES_AGENT", "OPENCLAW_AGENT", "PAPERCLIP_RUN_ID", "PAPERCLIP_WORKER_LEASE_ID"):
    os.environ.pop(k, None)
spec = importlib.util.spec_from_file_location("admin_approve", ROOT / "plugins/hermes/admin-approve/__init__.py")
p = importlib.util.module_from_spec(spec); spec.loader.exec_module(p)
n = 0
def ok(c, m):
    global n
    if not c:
        raise AssertionError(m)
    n += 1
josh = SimpleNamespace(platform="telegram", chat_type="dm", user_id="111", is_bot=False)
other = SimpleNamespace(platform="telegram", chat_type="dm", user_id="222", is_bot=False)
group = SimpleNamespace(platform="telegram", chat_type="group", user_id="111", is_bot=False)
ok("Only Josh" in p.handle("list", source=other), "other user refused")
ok("Only Josh" in p.handle("list", source=group), "group chat refused")
ok("Only Josh" in p.handle("list", source=None), "no source refused")
ok("Only Josh" in p.handle("list", source=SimpleNamespace(platform="discord", chat_type="dm", user_id="111", is_bot=False)), "other platform refused")
ok("Only Josh" in p.handle("list", source=SimpleNamespace(platform="telegram", chat_type="dm", user_id="111", is_bot=True)), "bot refused")
ok(p.handle("yes ../../x", source=josh).startswith("Usage"), "bad id refused")
ok("No admin requests" in p.handle("list", source=josh), "empty list")
r = subprocess.run(["node", str(ROOT / "scripts/admin-broker/admin.mjs"), "request", "Restart-Service Spooler", "--reason", "printer", "--by", "codex"],
                   capture_output=True, text=True, env={**os.environ, "CLAUDECODE": "1"})
ok(r.returncode == 0, r.stdout + r.stderr)
rid = r.stdout.split()[2]
ok(rid in p.handle("list", source=josh), "list shows the id")
ok("Restart-Service Spooler" in p.handle(f"show {rid}", source=josh), "show gives the exact command")
ok("not set up" in p.handle(f"yes {rid}", source=josh), "missing key file reported")
(tmp / "admin-approval.key").write_text("s3cretkeyvalue" * 4)
out = p.handle(f"yes {rid}", source=josh)
ok(out.startswith("Approved") and "Restart-Service Spooler" in out, out)
ok("s3cretkeyvalue" not in out, "key never echoed")
appr = json.loads((tmp / "broker/approvals" / f"{rid}.json").read_text())
ok(appr["id"] == rid and len(appr["sig"]) == 64, "signed approval written")
a = subprocess.run(["node", str(ROOT / "scripts/admin-broker/admin.mjs"), "approve", rid], capture_output=True, text=True,
                   env={**os.environ, "CODEX_CI": "1", "ADMIN_APPROVAL_KEY": "x"})
ok(a.returncode == 2 and "REFUSED" in a.stdout, "agent cannot approve via CLI")
b = subprocess.run(["node", str(ROOT / "scripts/admin-broker/admin.mjs"), "run-approved"], capture_output=True, text=True,
                   env={**os.environ, "CLAUDECODE": "1"})
ok(b.returncode == 2, "agent cannot run the broker")
print(f"admin-approve plugin: {n} passed")
