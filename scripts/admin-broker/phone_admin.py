#!/usr/bin/env python3
"""Send ONE held admin request to Josh's phone and, on a signed yes from Josh, pass it to the admin broker (JOSA-993).

  python phone_admin.py <request id> [--wait SECONDS]

Hermes Local runs this for any agent that filed a request with `admin.mjs request`. It joins two routes that already
exist and changes neither: owner_approval.py (sends the question through the approval notary) and
`admin.mjs approve-by-record` (checks the notary's signature, the exact request hash, expiry and single use, then the
broker runs the command). This script decides nothing: it never makes, edits or widens an approval, and with no signed
record from Josh nothing is approved. The question shows the whole command; one too long to show is refused.

Prints one JSON line. Exit 0 = the broker ran it, 1 = not approved or not run, 2 = wrong use or an error.
"""
import argparse, importlib.util, json, os, re, subprocess, sys, tempfile, time, urllib.parse
from pathlib import Path

ID = re.compile(r"[0-9a-f]{8}")
REF = re.compile(r"Approval ref: target=(\S+) step=(\S+)(?: hard=(\S+))?")
APPROVER = "hermes-local"
MAX_WAIT = 900
REPO = Path(os.environ.get("AI_RULES_DIR") or Path.home() / "ai-rules")
BROKER = REPO / "scripts" / "admin-broker" / "admin.mjs"
ASKER = Path(os.environ.get("LOCALAPPDATA", "")) / "hermes" / "scripts" / "owner_approval.py"


class Stop(Exception):
    def __init__(self, code, reason):
        super().__init__(reason)
        self.code, self.reason = code, reason


def run(argv):
    r = subprocess.run([str(a) for a in argv], capture_output=True, text=True, encoding="utf-8", timeout=60)
    return r.returncode, (r.stdout or "").strip()


def broker(*argv):
    return run(["node", BROKER, *argv])


def show(rid):
    code, text = broker("show", rid)
    try:
        req = json.loads(text)
    except ValueError:
        raise Stop(2, f"no readable request {rid}") from None
    if code or req.get("id") != rid:
        raise Stop(2, f"no request {rid}")
    return req


def plan(req):
    """The question and the exact scope, taken from the broker's own answer, never from a caller."""
    ref = REF.fullmatch(req.get("approval_ref") or "")
    if not ref:
        raise Stop(1, "this request is not waiting for an approval")
    target, step, hard = ref.groups()
    if target != f"admin-request:{req['id']}:{req['request_sha256']}":
        raise Stop(2, "the approval ref does not match the request")
    head = "Wipe or change a disk, or boot, encryption or recovery settings, on the PC?" if hard \
        else "Run this admin command on the PC?"
    question = f"{head}\nAsked by {req.get('by') or 'agent'}\n{req['command']}"
    # A reader must see every character that will run. Hidden or direction-changing characters are refused.
    if any(not (ch.isprintable() or ch == "\n") for ch in question):
        raise Stop(2, "the command has characters that do not show on a phone")
    if len(question) > 1500 or question.count("\n") > 24:
        raise Stop(2, "the command is too long to show in full on a phone; split it")
    return {"target": target, "step": step, "hard": hard, "question": question}


def ask(p):
    argv = [sys.executable, ASKER, "ask", "--target", p["target"], "--step", p["step"], "--question", p["question"],
            "--say", "wipe the disk or change the boot settings" if p["hard"] else "run the admin command"]
    code, text = run(argv + (["--hard", p["hard"]] if p["hard"] else []))
    if code:
        raise Stop(2, "the question was not sent: " + text[-200:])


def records(p):
    spec = importlib.util.spec_from_file_location("hermes_owner_approval", ASKER)
    oa = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(oa)
    url = f"{oa.HUB}/api/approvals?" + urllib.parse.urlencode({"target": p["target"], "step": p["step"]})
    return oa.call(url, {"Authorization": "Bearer " + oa.secret("CLOUDFLARE_EDGE_HUB_TOKEN")}).get("records", [])


def approve(req, record):
    """The broker verifies the record itself. A refusal there is final."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "record.json"
        path.write_text(json.dumps(record, ensure_ascii=False), "utf-8")
        return broker("approve-by-record", req["id"], "--sha256", req["request_sha256"], "--by", APPROVER, "--record", path)


def outcome(rid, until, sleep=time.sleep, now=time.time):
    while True:
        result = show(rid).get("result")
        if result:
            return result
        if now() >= until:
            return None
        sleep(5)


def main(argv=None, sleep=time.sleep, now=time.time):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("id")
    ap.add_argument("--wait", type=int, default=600)
    a = ap.parse_args(argv)
    if not ID.fullmatch(a.id):
        raise Stop(2, "request id: 8 hex characters")
    req = show(a.id)
    p = plan(req)
    asked = False  # a yes already on record is used first, so a late reply never needs a second one
    end, why = now() + min(max(a.wait, 0), MAX_WAIT), "no signed reply from Josh in time"
    refused = set()
    while True:
        for rec in records(p):
            if rec.get("id") in refused:
                continue
            code, text = approve(req, rec)
            if code == 0:
                res = outcome(a.id, now() + 180, sleep, now)
                if not res:
                    raise Stop(1, "approved, but no result yet; check admin.mjs status, do not ask again")
                return {"ok": bool(res.get("ran")), "id": a.id, "approved": True, "result": res}
            refused.add(rec.get("id"))
            why = "the broker refused the record: " + text[-200:]
        if not asked:
            ask(p)
            asked = True
        if now() >= end:
            raise Stop(1, why)
        sleep(5)


if __name__ == "__main__":
    try:
        done = main()
        print(json.dumps(done, ensure_ascii=False))
        sys.exit(0 if done["ok"] else 1)
    except Stop as e:
        print(json.dumps({"ok": False, "reason": e.reason}, ensure_ascii=False))
        sys.exit(e.code)
    except Exception as e:  # a URL in the message could hold a key: name the type only
        print(json.dumps({"ok": False, "reason": type(e).__name__}))
        sys.exit(2)
