"""Single Windows Outlook executor for signed, exact-draft owner decisions."""
import hashlib
import importlib.util
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

# Outlook loads this module by absolute path in an isolated interpreter.
_spec = importlib.util.spec_from_file_location("approval_record", Path(__file__).with_name("approval_record.py"))
_records = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_records)


# Provisioned by the owner approval service, never supplied by the caller.
KEYS = Path(r"C:\ProgramData\JoshAgents\mail-approval-public.json")
LEDGER = Path.home() / "AppData/Local/hermes/mail-approvals.sqlite3"


def mail_target(draft_id, digest):
    if not isinstance(draft_id, str) or not draft_id.strip() or not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
        raise ValueError("invalid draft identity")
    return "mail-" + hashlib.sha256((draft_id + ":" + digest.lower()).encode()).hexdigest()


def is_send_permission(words):
    return isinstance(words, str) and bool(re.fullmatch(
        r"(?:please |approved,? |yes,? )?send(?: (?:that|it|this|the email))?(?: please)?[.!]?",
        words.strip(), re.I))


def verify_mail_approval(record, draft_id, digest, *, consume=False, wa_recipient=False):
    """Preflight is read-only. Commit the unique reservation before Outlook is invoked."""
    try:
        rec = json.loads(record)
        target = mail_target(draft_id, digest)
        if rec["scope"] != {"targets": [target], "steps": ["send-email"]}:
            return False
        question = ("Send this exact routine email to WA Health? Policy and access requests are excluded."
                    if wa_recipient else "Send this exact email?")
        if not is_send_permission(rec["words"]) or rec.get("question") != question:
            return False
        _records.verify(rec, {"target": target, "step": "send-email", "hard_line": "wa-health-send"},
                        public_keys=_records.load_public_keys(json.loads(KEYS.read_text(encoding="utf-8"))),
                        agent="hermes-local")
        receipt = hashlib.sha256(rec["id"].encode()).hexdigest()
        if not consume and not LEDGER.exists():
            return True
        with closing(sqlite3.connect(LEDGER.as_uri() + ("?mode=rwc" if consume else "?mode=ro"),
                                     uri=True)) as db, db:
            if consume:
                db.execute("CREATE TABLE IF NOT EXISTS attempts (receipt TEXT PRIMARY KEY, "
                           "target TEXT UNIQUE NOT NULL, reserved_at TEXT DEFAULT CURRENT_TIMESTAMP)")
                db.execute("INSERT INTO attempts(receipt,target) VALUES (?,?)", (receipt, target))
                return True
            return db.execute("SELECT 1 FROM attempts WHERE receipt=? OR target=?",
                              (receipt, target)).fetchone() is None
    except Exception:
        # Never include the approval or draft in a failure report.
        return False
