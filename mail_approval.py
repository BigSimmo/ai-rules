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


# Only the dedicated Outlook verifier may load this credential. The service
# registers it separately from general-purpose Ed25519 record issuers.
_PHONE_ID = "passkey-mail-v1"


class _MailPasskey:
    def __init__(self, rec):
        from datetime import timedelta, datetime, timezone

        self.record_id = rec["id"]
        now = datetime.now(timezone.utc)
        said = _records._t(rec["said_at"], "said_at")
        expires = _records._t(rec["expires_at"], "expires_at")
        if (rec["kind"] != "typed" or rec["words"] != "send" or rec["risk"] != "hard_line"
                or not re.fullmatch(r"[A-Za-z0-9_-]{43}", rec["id"])
                or rec["msg_ref"] != "phone:" + rec["id"]
                or not re.fullmatch(r"[a-f0-9]{64}", rec["preview_sha256"])
                or not said <= now < expires <= said + timedelta(seconds=120)):
            raise ValueError("Invalid phone decision")

    def verify(self, signature, data):
        """Verify a WebAuthn ES256 assertion over this exact canonical record."""
        import base64
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        def b64(raw):
            return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

        def decode(value):
            raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
            if not raw or b64(raw) != value:
                raise ValueError("Invalid encoding")
            return raw

        if len(signature) > 8192:
            raise ValueError("Invalid assertion")
        # A passkey gesture alone cannot authorize delivery. The protected
        # intake must have reserved this exact decision after its final checks.
        claim = KEYS.parent / "passkey-mail-releases" / self.record_id
        if claim.read_bytes() != hashlib.sha256(data + b"\0" + signature).digest():
            raise ValueError("Unreleased decision")
        pin = json.loads(KEYS.with_name("passkey-mail-v1.json").read_text(encoding="utf-8"))
        if pin["purpose"] != "mail" or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", pin["rp"]):
            raise ValueError("Invalid registration")
        proof = json.loads(signature.decode("utf-8"))
        raw = decode(proof["client"])
        client = json.loads(raw.decode("utf-8"))
        auth = decode(proof["auth"])
        challenge = b64(hashlib.sha256(b"pc-passkey-v1\0" + data).digest())
        if (not decode(pin["id"]) or proof["id"] != pin["id"]
                or client["type"] != "webauthn.get" or client["challenge"] != challenge
                or client["origin"] != "https://" + pin["rp"]
                or client.get("crossOrigin", False) is not False or "topOrigin" in client
                or len(auth) != 37 or auth[:32] != hashlib.sha256(pin["rp"].encode()).digest()
                or auth[32] not in (5, 13, 29)):
            raise ValueError("Invalid assertion")
        key = serialization.load_der_public_key(decode(pin["spki"]))
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
            raise ValueError("Unexpected key type")
        key.verify(decode(proof["signature"]), auth + hashlib.sha256(raw).digest(), ec.ECDSA(hashes.SHA256()))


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
        keys = _records.load_public_keys(json.loads(KEYS.read_text(encoding="utf-8")))
        if rec.get("key_id") == _PHONE_ID:
            keys[_PHONE_ID] = _MailPasskey(rec)
        _records.verify(rec, {"target": target, "step": "send-email", "hard_line": "wa-health-send"},
                        public_keys=keys, agent="hermes-local")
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
