#!/usr/bin/env python3
"""Send ONE held admin request to Josh's phone and, on a signed yes from Josh, pass it to the admin broker (JOSA-993).

  python phone_admin.py <request id> [--wait SECONDS]

Hermes Local runs this for any OTHER agent that filed a request with `admin.mjs request`. It joins two routes that already
exist and changes neither: owner_approval.py (sends the question through the approval notary) and
`admin.mjs approve-by-record` (checks the notary's signature, the exact request hash, expiry and single use, then the
broker runs the command). The approval is a 15 second lease, repeated only
while the hub still holds the yes, so one Josh takes back, or a helper that stops, lapses by itself. This script decides nothing: it never makes, edits or widens an approval, and with no signed
record from Josh nothing is approved. The question shows the whole command (one too long to show is refused) and, for a
risky command, the exact phrase to type. Disk and boot commands are never sent.

Prints one JSON line. Exit 0 = the broker ran it, 1 = not approved or not run, 2 = wrong use or an error.
"""
import argparse, contextlib, importlib.util, io, json, os, re, subprocess, sys, tempfile, time, urllib.parse
from pathlib import Path

ID = re.compile(r"[0-9a-f]{8}")
REF = re.compile(r"Approval ref: target=(\S+) step=(\S+)")
APPROVER = "hermes-local"
MAX_WAIT = 900
LEASE = 15  # seconds an approval lasts unless repeated (RECORD_LEASE_MS in admin-core.mjs)
REPO = Path(os.environ.get("AI_RULES_DIR") or Path.home() / "ai-rules")
BROKER = REPO / "scripts" / "admin-broker" / "admin.mjs"
ASKER = Path(os.environ.get("LOCALAPPDATA", "")) / "hermes" / "scripts" / "owner_approval.py"


class Stop(Exception):
    def __init__(self, code, reason):
        super().__init__(reason)
        self.code, self.reason = code, reason


class NotStarted(Stop):
    """The broker never took the command. While Josh's yes stands it may be tried again."""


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
        raise Stop(1, "this request cannot be approved from a phone, or is not waiting: " + str(req.get("state") or "")[:200])
    target, step = ref.groups()
    if len(step) > 120:
        raise Stop(2, "the command changes too many protected things at once; split it")
    if target != f"admin-request:{req['id']}:{req['request_sha256']}":
        raise Stop(2, "the approval ref does not match the request")
    by = req.get("by") or "agent"
    if not re.fullmatch(r"[A-Za-z0-9 _.-]{1,60}", by):
        raise Stop(2, "the requester's name is not plain text")
    # Names are declared, not proven: this only saves Josh a question the broker would refuse. What protects him is that
    # the yes is signed, is his, and names a question showing this exact command.
    if re.sub(r"[^a-z]", "", by.lower()) in ("hermes", "hermeslocal"):
        raise Stop(1, "Hermes Local filed this one and cannot also carry its approval; another agent must review it")
    if req["command"] != req["command"].strip():
        raise Stop(2, "the command starts or ends with blank space a phone does not show; file it again without that")
    head, _, rest = str(req.get("approval_question") or "").partition("\n")
    if not rest.startswith(req["command"] + "\n") or not rest.endswith("\n" + req["approval_ref"]):
        raise Stop(2, "the broker's question does not show this command")
    question = f"{head}\nAsked by {by}\n{rest}"
    # A reader must see every character that will run: plain ASCII only, so nothing is hidden or looks like another letter.
    if not re.fullmatch(r"[\x20-\x7e\n]+", question):
        raise Stop(2, "the command has characters that can be hidden or look different on a phone")
    if len(question) > 2000 or question.count("\n") > 28:
        raise Stop(2, "the command is too long to show in full on a phone; split it")
    return {"target": target, "step": step, "text": question}


def asker():
    spec = importlib.util.spec_from_file_location("hermes_owner_approval", ASKER)
    oa = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(oa)
    return oa


def ask(p):
    """Sent as the broker worded it, so the phrase Josh is told to type is the one the broker will accept."""
    oa = asker()
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            owner = json.loads((oa.OWNER_DIR / "allowlist.json").read_text("utf-8"))["telegram"][0]
            oa.call(f"{oa.NOTARY}/bot{oa.secret('TELEGRAM_BOT_TOKEN')}/sendMessage", body={
                "chat_id": int(owner), "text": p["text"], "link_preview_options": {"is_disabled": True},
                "reply_markup": {"force_reply": True}})
    except SystemExit:  # its own error exit; the URL can hold the bot token, so nothing of it is repeated
        raise Stop(2, "the question was not sent") from None


def records(p):
    oa = asker()
    url = f"{oa.HUB}/api/approvals?" + urllib.parse.urlencode({"target": p["target"], "step": p["step"]})
    return oa.call(url, {"Authorization": "Bearer " + oa.secret("CLOUDFLARE_EDGE_HUB_TOKEN")}).get("records", [])


def approve(req, record, seen):
    """The broker verifies the record itself. A refusal there is final."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "record.json"
        path.write_text(json.dumps(record, ensure_ascii=False), "utf-8")
        return broker("approve-by-record", req["id"], "--sha256", req["request_sha256"], "--by", APPROVER,
                      "--seen-at", int(seen * 1000), "--record", path)


def standing(p):
    """The signed yeses the hub holds now, or None when it did not answer (then nothing is renewed)."""
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            return records(p)
    except (Exception, SystemExit):
        return None


def carry(req, p, rec, seen_at, sleep, now):
    """Hand the yes to the broker and keep renewing the lease while it stands. Says only what the broker shows."""
    code, text = approve(req, rec, seen_at)
    if code and "exact words" in text:
        return None  # a yes without the phrase: it approves nothing, so ask again
    if code and "look it up again" not in text:  # final: the same question would be refused again
        raise Stop(1, "the broker refused the record; file the request again: " + text[-200:])
    until, lapse, why = now() + MAX_WAIT, None, ""
    while True:
        seen = show(req["id"])
        if seen.get("result"):
            return seen["result"]
        taken = str(seen.get("state") or "").startswith("claimed")
        if taken and (lapse or now() >= until):
            raise Stop(1, "the PC helper had already taken the command, so it may be running; no result yet: check admin.mjs status, do not ask again")
        if lapse:
            if now() >= lapse:
                raise NotStarted(1, why + "; the command did not start and this approval has lapsed")
        elif not taken:
            seen_at = now()  # taken before the look, so a slow answer only shortens the lease
            held = standing(p)
            if held is not None and not any(r.get("id") == rec.get("id") for r in held):
                lapse, why = now() + LEASE + 5, "Josh took the yes back or it ran out"
            elif now() >= until:
                lapse, why = now() + LEASE + 5, "the broker did not start it in time"
            elif held is not None:
                approve(req, rec, seen_at)  # refused if the look is stale, or the request was taken or denied: look again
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
    unusable = set()
    end = now() + min(max(a.wait, 0), MAX_WAIT)

    while True:
        seen_at = now()
        found = [r for r in records(p) if r.get("id") not in unusable]
        if found:
            rec = found[-1]
            res = carry(req, p, rec, seen_at, sleep, now)
            if res is None:
                unusable.add(rec.get("id"))
                asked = False
                continue
            if res.get("outcome") == "unknown":
                raise Stop(1, "outcome unknown: the command started but was not seen to finish; check what it did, do not run it again yet")
            return {"ok": bool(res.get("ran")), "id": a.id, "approved": True, "result": res}
        if not asked:
            ask(p)
            asked = True
        if now() >= end:
            raise Stop(1, "no signed reply from Josh yet; the question stays open for a day, so when he replies, run this again with the same id at once (it uses that yes and does not ask twice)")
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
