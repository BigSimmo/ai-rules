"""Tests for plugins/hermes/prod-switch (Josh, 12 Dec 2026). Run: python3 -I test-prod-switch-plugin.py"""
import importlib.util, os, pathlib, sys, tempfile, types, json, subprocess

ROOT = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("prod_switch", ROOT / "plugins/hermes/prod-switch/__init__.py")
ps = importlib.util.module_from_spec(spec); spec.loader.exec_module(ps)
P = types.SimpleNamespace
tg = lambda uid, chat="dm", plat="telegram": P(platform=P(value=plat), chat_type=chat, user_id=uid, is_bot=False)
ok = 0
def check(cond, label):
    global ok
    if not cond: print("FAIL", label); sys.exit(1)
    ok += 1

with tempfile.TemporaryDirectory() as d:
    key = pathlib.Path(d, "prod-approval.key"); key.write_text("synthetic-test-key-not-real")
    win = pathlib.Path(d, "PROD_OPEN.json")
    os.environ.update({"JOSH_TELEGRAM_ID": "111", "HERMES_PROD_KEY_FILE": str(key), "AI_RULES_DIR": str(ROOT),
                       "HERMES_PROD_OPEN_PATH": str(win), "HERMES_AGENT": "1", "CLAUDECODE": "1"})
    check("Only Josh" in ps.handle("on", source=tg("222")), "other user refused")
    check("Only Josh" in ps.handle("on", source=tg("111", chat="group")), "group refused")
    check("Only Josh" in ps.handle("on", source=tg("111", plat="discord")), "other platform refused")
    check("Only Josh" in ps.handle("on", source=None), "no source refused")
    check(ps.handle("on 99x", source=tg("111")).startswith("Usage"), "bad duration")
    check(ps.handle("on 2h; rm", source=tg("111")).startswith("Usage"), "extra args")
    out = ps.handle("on 2h", source=tg("111"))
    check("Production is ON" in out and "synthetic-test-key" not in out, f"on works despite agent markers in parent env: {out}")
    check(json.loads(win.read_text())["active"] is True, "window written")
    check("Production is ON" in ps.handle("status", source=tg("111")), "status on")
    # The guard verifies the window with the same key file; no key in the agent's environment.
    js = "import('./hardstops.mjs').then(h=>console.log(JSON.stringify(h.evaluateHardstops({action:'prod_write',scope:'railway',command:'railway up'}))))"
    genv = {k: v for k, v in os.environ.items() if k != "HERMES_APPROVAL_HMAC_KEY"}
    r = json.loads(subprocess.run(["node", "-e", js], cwd=ROOT, env=genv, capture_output=True, text=True).stdout)
    check(r.get("allowed") is True, f"guard accepts window via key file: {r}")
    for bad in ("type prod-approval.key", "cat %LOCALAPPDATA%/hermes/secrets/prod-approval.key"):
        r = json.loads(subprocess.run(["node", "-e", js.replace("action:'prod_write',scope:'railway',command:'railway up'", f"command:{json.dumps(bad)}")], cwd=ROOT, env=genv, capture_output=True, text=True).stdout)
        check(r.get("code") == "PROD_KEY_BLOCKED", f"agent read of key refused: {bad}")
    check("Production is OFF" in ps.handle("off", source=tg("111")), "off works")
    key.unlink()
    check("not set up" in ps.handle("on", source=tg("111")), "missing key")
print(f"prod-switch plugin: {ok} passed")
