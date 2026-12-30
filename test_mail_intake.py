"""Synthetic checks for exact email authorisation through channel intake."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import approval_record as ar
import channel_approval as ca
from test_channel_approval import ALLOW, NOW, ev, pend


DIGEST = "ab" * 32
PREVIEW = pend(
    target=f"mail-{DIGEST}",
    step="send-email",
    question="Send this exact email?",
    hard_line="wa-health-send",
    action_digest=DIGEST,
)
REPLY = ev(text="Send that", reply_to=PREVIEW.request_id)
WA_PREVIEW = replace(
    PREVIEW,
    question="Send this exact routine email to WA Health? Policy and access requests are excluded.",
    action_digest=f"routine-wa-{DIGEST}",
)


class MailIntakeTests(unittest.TestCase):
    def test_mail_audit_does_not_expose_long_digit_runs(self):
        action = ca._logged_action("mail-" + "12345678" * 8, "send-email")
        self.assertEqual(ar._clean_decision_action(action), action)
        self.assertEqual(ca._logged_action("service", "restart"), "service:restart")

    def check(self, event=REPLY, pending=PREVIEW, **options):
        return ca.check_event(
            event, pending, allowlist=ALLOW, now=NOW,
            **{"expected_digest": DIGEST, **options},
        )

    def test_typed_permission_binds_the_signed_record_to_one_preview(self):
        self.assertEqual(ca.ask_scope(PREVIEW)["say"], "Send that")
        self.assertEqual(ca.ask_scope(WA_PREVIEW)["say"], "Send that")
        for words, pending in (("Send that", PREVIEW), ("Approved, send it", WA_PREVIEW)):
            with self.subTest(words=words), TemporaryDirectory() as tmp:
                key = Ed25519PrivateKey.generate()
                store = ca.RecordStore(str(Path(tmp) / "records.jsonl"))
                log = ar.DecisionLog(str(Path(tmp) / "decisions.jsonl"))
                event = replace(REPLY, text=words)
                receipt = ca.take_approval(
                    event, pending, taken_by="hermes-local", allowlist=ALLOW,
                    signer=key, store=store, sinks=[], now=NOW,
                    expected_digest=pending.action_digest, decision_log=log,
                )
                self.assertEqual(receipt["words"], words)
                self.assertEqual(receipt["kind"], "typed")
                self.assertEqual(receipt["question"], pending.question)
                self.assertEqual(receipt["scope"], {"targets": [pending.target], "steps": ["send-email"]})
                self.assertTrue(ar.verify(
                    receipt, {"target": pending.target, "step": "send-email", "hard_line": "wa-health-send"},
                    public_keys={"k1": key.public_key()}, agent="hermes-local", now=NOW,
                )["ok"])
                with self.assertRaises(ca.Declined) as exc:
                    ca.take_approval(
                        replace(event, message_id="new-message"), pending,
                        taken_by="hermes-local", allowlist=ALLOW, signer=key, store=store,
                        sinks=[], now=NOW, expected_digest=pending.action_digest, decision_log=log,
                    )
                self.assertEqual(exc.exception.code, "request-already-used")

    def test_requires_exact_preview_link_and_authenticated_typed_permission(self):
        for event, pending, options, code in (
            (REPLY, PREVIEW, {"expected_digest": ""}, "request-changed"),
            (REPLY, PREVIEW, {"expected_digest": "c" * 64}, "request-changed"),
            (REPLY, WA_PREVIEW, {"expected_digest": DIGEST}, "request-changed"),
            (REPLY, PREVIEW, {"expected_digest": WA_PREVIEW.action_digest}, "request-changed"),
            (REPLY, replace(WA_PREVIEW, action_digest=DIGEST), {}, "invalid-mail-preview"),
            (REPLY, replace(PREVIEW, action_digest=WA_PREVIEW.action_digest),
             {"expected_digest": WA_PREVIEW.action_digest}, "invalid-mail-preview"),
            (REPLY, replace(WA_PREVIEW, target="mail-" + "c" * 64),
             {"expected_digest": WA_PREVIEW.action_digest}, "invalid-mail-preview"),
            (REPLY, replace(PREVIEW, target=f"mail-{DIGEST.upper()}"), {}, "invalid-mail-preview"),
            (REPLY, replace(PREVIEW, target="mail-" + "c" * 64), {}, "invalid-mail-preview"),
            (REPLY, replace(PREVIEW, hard_line=None), {}, "invalid-mail-preview"),
            (REPLY, replace(PREVIEW, question="Send this exact email? Synthetic body."), {}, "invalid-mail-preview"),
            (REPLY, PREVIEW, {"pending_count": 2}, "ambiguous-pending"),
            (replace(REPLY, reply_to=""), PREVIEW, {}, "not-linked-to-request"),
            (replace(REPLY, reply_to="other"), PREVIEW, {}, "reply-to-mismatch"),
            (replace(REPLY, is_tap=True), PREVIEW, {}, "hard-line-needs-typed-words"),
            (replace(REPLY, forwarded=True), PREVIEW, {}, "forwarded"),
            (replace(REPLY, edited=True), PREVIEW, {}, "edited"),
            (replace(REPLY, sender_id="9000001"), PREVIEW, {}, "sender-not-allowlisted"),
            (replace(REPLY, sent_at="2026-12-19T10:00:00+00:00"), PREVIEW, {}, "before-request"),
            (replace(REPLY, text="Yes"), PREVIEW, {}, "not-affirmative"),
            (replace(REPLY, text="Approved"), PREVIEW, {}, "not-affirmative"),
            (replace(REPLY, text="Approved, don't send it"), PREVIEW, {}, "not-affirmative"),
            (replace(REPLY, text="Send it if you agree"), PREVIEW, {}, "not-affirmative"),
            (replace(REPLY, text='"Send that"'), PREVIEW, {}, "not-affirmative"),
            (REPLY, pend(), {"expected_digest": ""}, "not-affirmative"),
        ):
            with self.subTest(code=code, event=event, pending=pending), self.assertRaises(ca.Declined) as exc:
                self.check(event, pending, **options)
            self.assertEqual(exc.exception.code, code)

        event = replace(REPLY, channel="codex", host_verified_owner=True, reply_to="")
        pending = replace(PREVIEW, channel="codex")
        self.assertEqual(self.check(event, pending), "hard_line")


if __name__ == "__main__":
    unittest.main()
