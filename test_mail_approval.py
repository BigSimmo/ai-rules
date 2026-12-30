import datetime as dt
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import mail_approval as mail
from approval_record import issue


class TestMailApproval(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        paths = patch.multiple(mail, KEYS=root / "keys.json", LEDGER=root / "attempts.sqlite")
        paths.start()
        self.addCleanup(paths.stop)
        self.key = Ed25519PrivateKey.generate()
        pub = self.key.public_key().public_bytes(serialization.Encoding.PEM,
                                                 serialization.PublicFormat.SubjectPublicKeyInfo)
        mail.KEYS.write_text(json.dumps({"k1": pub.decode()}))
        self.digest = "a" * 64
        self.target = mail.mail_target("draft", self.digest)

    def record(self, **changes):
        now = dt.datetime.now(dt.timezone.utc)
        args = dict(rec_id="receipt", kind="typed", claude_msg_id="synthetic",
                    said_at=now.isoformat(), expires_at=(now + dt.timedelta(minutes=5)).isoformat(),
                    targets=[self.target], steps=["send-email"], risk="hard_line", words="Send that",
                    extra={"question": "Send this exact email?"})
        return json.dumps(issue(self.key, **(args | changes)))

    def test_scope(self):
        valid = self.record()
        check = mail.verify_mail_approval
        self.assertTrue(check(valid, "draft", self.digest))
        self.assertFalse(check(valid, "other", self.digest))
        self.assertFalse(check(valid, "draft", "b" * 64))
        for bad in ["{}", valid.replace("receipt", "forged"), self.record(words="Don't send"),
                    self.record(words="Send that?"), self.record(risk="low"),
                    self.record(expires_at="2000-01-01T00:00:00Z"),
                    self.record(targets=[self.target, "other"])]:
            self.assertFalse(check(bad, "draft", self.digest), bad[:10])
        self.assertFalse(mail.LEDGER.exists())
        mail.KEYS.write_text("{}")
        self.assertFalse(check(valid, "draft", self.digest))

    def test_only_one_send_even_after_uncertain_result(self):
        valid = self.record()
        def attempt(_):
            return mail.verify_mail_approval(valid, "draft", self.digest, consume=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(attempt, range(8))), 1)
        self.assertFalse(mail.verify_mail_approval(valid, "draft", self.digest))
        self.assertFalse(mail.verify_mail_approval(self.record(rec_id="again"), "draft", self.digest, consume=True))

    def test_wa_requires_independent_routine_purpose_binding(self):
        routine = self.record(extra={"question": "Send this exact routine email to WA Health? Policy and access requests are excluded."})
        check = mail.verify_mail_approval
        self.assertFalse(check(self.record(), "draft", self.digest, wa_recipient=True, consume=True))
        self.assertFalse(check(routine, "draft", self.digest))
        self.assertTrue(check(routine, "draft", self.digest, wa_recipient=True))
        self.assertTrue(check(routine, "draft", self.digest, wa_recipient=True, consume=True))
