"""JOSA-1279 offline fixture: a synthetic signed owner record relayed from another chat is accepted by both
cloud consumers; the same record signed by an agent key is refused. Synthetic data only. Run: python -m unittest test_cross_chat_relay"""
import datetime as dt, unittest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import approval_record as ar

NOW = dt.datetime(2026, 12, 19, 9, 30, tzinfo=dt.timezone.utc)
CARD = {"id": "card-restart-x", "question": "Restart test service X?", "option": "Yes, restart"}
REQ = {"target": "test-service-x", "step": "restart", "question": CARD["question"]}
CLOUD = ("openclaw-cloud", "hermes-cloud")


def signed(key, **kw):
    base = dict(rec_id="relay-1", kind="card", claude_msg_id="cmsg_other_chat", said_at=(NOW - dt.timedelta(minutes=1)).isoformat(),
                expires_at=(NOW + dt.timedelta(hours=1)).isoformat(), targets=["test-service-x"], steps=["restart"],
                card=CARD, issued_at=NOW.isoformat())
    base.update(kw)
    return ar.issue(key, **base)


class CrossChatRelay(unittest.TestCase):
    def setUp(self):
        self.owner, self.agent = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
        # Only the owner signing key is trusted; the agent's key is never in the trusted set.
        self.pub = {"k1": self.owner.public_key()}

    def test_owner_signed_record_relayed_from_another_chat_is_accepted(self):
        rec = signed(self.owner)
        for a in CLOUD:
            res = ar.verify(rec, REQ, public_keys=self.pub, agent=a, now=NOW)
            self.assertTrue(res["ok"], a)
            self.assertEqual(res["claude_msg_id"], "cmsg_other_chat")

    def test_agent_written_record_is_refused(self):
        rec = signed(self.agent)  # signed with a key the verifier does not trust, claiming key_id k1
        for a in CLOUD:
            with self.assertRaises(ar.Refused) as cm:
                ar.verify(rec, REQ, public_keys=self.pub, agent=a, now=NOW)
            self.assertEqual(cm.exception.args[0], "bad-signature", a)
        unknown = signed(self.agent, key_id="agent-key")
        for a in CLOUD:
            with self.assertRaises(ar.Refused) as cm:
                ar.verify(unknown, REQ, public_keys=self.pub, agent=a, now=NOW)
            self.assertEqual(cm.exception.args[0], "unknown-key", a)


if __name__ == "__main__":
    unittest.main()
