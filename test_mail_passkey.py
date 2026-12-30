"""Offline ES256 credential, synthetic message and disposable reservation ledger."""
import base64
import hashlib
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

import approval_record as records
import mail_approval as mail


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class MailPasskeyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.pins = root / "passkey-mail-v1.json"
        self.releases = root / "passkey-mail-releases"
        self.releases.mkdir()
        self.enterContext(patch.multiple(mail, KEYS=root / "keys.json", LEDGER=root / "attempts.sqlite"))
        mail.KEYS.write_text("{}")
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred = encode(os.urandom(32))
        self.pins.write_text(json.dumps(dict(
            rp="approve.invalid", purpose="mail", id=self.cred,
            spki=encode(self.key.public_key().public_bytes(
                serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)))))
        self.digest = "a" * 64

    def receipt(self, *, flags=5, origin="https://approve.invalid", crossed=False,
                       ttl=120, release=True, signature_key=None, words="send"):
        now = datetime.now(timezone.utc)
        handle = encode(os.urandom(32))
        rec = dict(v=1, id=handle, kind="typed", msg_ref="phone:" + handle,
                   words=words, key_id="passkey-mail-v1", risk="hard_line",
                   preview_sha256="a" * 64, question="Send this exact email?",
                   said_at=now.isoformat(), expires_at=(now + timedelta(seconds=ttl)).isoformat(),
                   scope=dict(targets=[mail.mail_target("item", self.digest)], steps=["send-email"]))
        canonical = records.canonical(rec)
        client = json.dumps(dict(type="webauthn.get", origin=origin, crossOrigin=crossed,
                                 challenge=encode(hashlib.sha256(b"pc-passkey-v1\0" + canonical).digest()))).encode()
        auth = hashlib.sha256(b"approve.invalid").digest() + bytes([flags, 0, 0, 0, 0])
        sig = (signature_key or self.key).sign(auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        envelope = json.dumps(dict(id=self.cred, auth=encode(auth), client=encode(client),
                                   signature=encode(sig))).encode()
        rec["sig"] = base64.b64encode(envelope).decode()
        if release:
            (self.releases / handle).write_bytes(hashlib.sha256(canonical + b"\0" + envelope).digest())
        return json.dumps(rec)

    def test_enabled_for_one_exact_item(self):
        r = self.receipt(flags=29)
        check = mail.verify_mail_approval
        self.assertTrue(check(r, "item", self.digest))
        self.assertFalse(check(r, "item", self.digest, wa_recipient=True))
        self.assertFalse(check(r, "item", "b" * 64))
        self.assertTrue(check(r, "item", self.digest, consume=True))
        self.assertFalse(check(r, "item", self.digest, consume=True))
        self.assertFalse(check(self.receipt(), "item", self.digest))

    def test_requires_correct_device_release_origin_gesture_and_time(self):
        for options in [dict(flags=1), dict(flags=4), dict(flags=21), dict(crossed=True), dict(ttl=121),
                        dict(words="run"), dict(origin="https://untrusted.invalid"), dict(release=False),
                        dict(signature_key=ec.generate_private_key(ec.SECP256R1()))]:
            with self.subTest(options=options):
                self.assertFalse(mail.verify_mail_approval(self.receipt(**options), "item", self.digest))
        r = self.receipt()
        mail.KEYS.write_text("malformed")
        self.assertFalse(mail.verify_mail_approval(r, "item", self.digest))
        mail.KEYS.write_text("{}")
        self.pins.write_text("{}")
        self.assertFalse(mail.verify_mail_approval(r, "item", self.digest))
        self.assertFalse(mail.LEDGER.exists())
