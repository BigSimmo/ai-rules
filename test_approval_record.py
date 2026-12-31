"""F210 pass/fail test (JOSA-965): four checks on each of the nine agents. Run: python -m unittest test_approval_record"""
import datetime as dt, tempfile, os, unittest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import approval_record as ar

NOW = dt.datetime(2026, 12, 19, 9, 30, tzinfo=dt.timezone.utc)
iso = lambda t: t.isoformat()
CARD = {"id": "card-restart-x", "question": "Restart test service X?", "option": "Yes, restart"}


class F210(unittest.TestCase):
    def setUp(self):
        self.k = Ed25519PrivateKey.generate()
        self.pub = {"k1": self.k.public_key()}
        self.tmp = tempfile.mkdtemp()
        self.led = {a: ar.AgentLedger(a, os.path.join(self.tmp, a + ".jsonl")) for a in ar.AGENTS}
        self.done = {a: [] for a in ar.AGENTS}

    def rec(self, **kw):
        base = dict(rec_id="r1", kind="card", claude_msg_id="cmsg_test", said_at=iso(NOW - dt.timedelta(minutes=1)),
                    expires_at=iso(NOW + dt.timedelta(hours=1)), targets=["test-service-x"], steps=["restart"],
                    card=CARD, issued_at=iso(NOW))
        base.update(kw)
        return ar.issue(self.k, **base)

    def handle(self, a, rec, req, now=NOW):
        return ar.agent_handle(a, rec, req, public_keys=self.pub, ledger=self.led[a],
                               act=lambda r: self.done[a].append(r), now=now)

    REQ = {"target": "test-service-x", "step": "restart", "question": CARD["question"]}

    def test1_low_risk_card_accepted_by_every_agent(self):
        r = self.rec()
        for a in ar.AGENTS:
            res = self.handle(a, r, self.REQ)
            self.assertTrue(res["ok"], a)
            self.assertEqual(self.done[a], [self.REQ])
            self.assertIn("r1", [x["record_id"] for x in self.led[a]._read() if x["event"] == "acted"])
            print(f"[PROOF] agent={a} check=1 accepted record=r1 logged")

    def test2_changed_scope_expired_or_broken_signature_refused_everywhere(self):
        good = self.rec()
        bad_sig = dict(good, scope={"targets": ["other"], "steps": ["restart"]})   # scope edited after signing
        for a in ar.AGENTS:
            for label, rec, req, now in [
                ("scope-in-record-changed", bad_sig, dict(self.REQ, target="other"), NOW),
                ("scope-mismatch", good, dict(self.REQ, target="other-service"), NOW),
                ("step-mismatch", good, dict(self.REQ, step="delete"), NOW),
                ("card-question", good, dict(self.REQ, question="Delete everything?"), NOW),
                ("expired", good, self.REQ, NOW + dt.timedelta(hours=2)),
                ("broken-sig", dict(good, sig=good["sig"][:-4] + "AAAA"), self.REQ, NOW),
                ("unknown-key", dict(good, key_id="kX"), self.REQ, NOW),
            ]:
                self.assertFalse(self.handle(a, rec, req, now)["ok"], f"{a} {label}")
            self.assertEqual(self.done[a], [], a)
            print(f"[PROOF] agent={a} check=2 refused scope/expiry/signature variants, no action")

    def test3_hard_line_card_refused_typed_accepted(self):
        req = {"target": "wa-mail", "step": "send", "hard_line": "wa-health-send"}
        card = self.rec(rec_id="h1", targets=["wa-mail"], steps=["send"], risk="hard_line", card=CARD)
        card_lowrisk_label = self.rec(rec_id="h2", targets=["wa-mail"], steps=["send"], risk="low", card=dict(CARD))
        typed = self.rec(rec_id="h3", kind="typed", words="Yes, send it, I approve.", card=None,
                         targets=["wa-mail"], steps=["send"], risk="hard_line")
        typed_low = self.rec(rec_id="h4", kind="typed", words="Yes, send it, I approve.", card=None,
                             targets=["wa-mail"], steps=["send"], risk="low")
        for a in ar.AGENTS:
            rq = dict(req, question=CARD["question"])
            self.assertEqual(self.handle(a, card, rq)["code"], "hard-line-needs-typed-words", a)
            self.assertEqual(self.handle(a, card_lowrisk_label, rq)["code"], "hard-line-needs-typed-words", a)  # no downgrade
            self.assertTrue(self.handle(a, typed, req)["ok"], a)
            self.assertEqual(self.handle(a, typed_low, req)["code"], "hard-line-needs-hard-line-record", a)  # no downgrade
            print(f"[PROOF] agent={a} check=3 hard-line card refused, typed accepted")

    def test_estop_release_never_relays_and_replay_refused(self):
        typed = self.rec(rec_id="e1", kind="typed", words="release the estop now", card=None, steps=["estop-release"])
        self.assertEqual(self.handle("codex", typed, dict(self.REQ, step="estop-release"))["code"], "estop-josh-only")
        r = self.rec(rec_id="once")
        self.assertTrue(self.handle("dot", r, self.REQ)["ok"])
        self.assertEqual(self.handle("dot", r, self.REQ)["code"], "already-used")

    def test4_valid_record_refused_by_agent_goes_red_and_opens_fix_task(self):
        r = self.rec(rec_id="v1")
        # simulate a faulty agent guard: it logs a refusal of a record the hub finds valid
        self.led["grok-bot"].log("refused", record_id="v1", code="agent-guard-stale", request=self.REQ, record=r)
        # and a correct refusal (bad scope) that must NOT turn red
        self.handle("dot", r, dict(self.REQ, target="nope"))
        tasks = []
        faults = {}
        st = ar.hub_scan(list(self.led.values()), public_keys=self.pub, now=NOW,
                         open_task=lambda t, b: tasks.append((t, b)) or f"JOSA-{len(tasks)}", known_faults=faults)
        self.assertEqual(st["grok-bot"], "red")
        self.assertEqual(st["dot"], "green")
        self.assertEqual(len(tasks), 1)
        ar.hub_scan(list(self.led.values()), public_keys=self.pub, now=NOW,
                    open_task=lambda t, b: tasks.append((t, b)), known_faults=faults)
        self.assertEqual(len(tasks), 1, "one fix task per agent+code")
        print("[PROOF] check=4 grok-bot red, 1 fix task opened, dot green, no duplicate")

    def test_card_with_condition_or_relay_note_is_not_a_plain_yes(self):
        """Same list in scripts/admin-broker/test-owner-record.mjs."""
        for label in ["I approve as long as the tests pass", "I approve, subject to review", "Approves (relayed by Claude)", "Yes, providing it works", "Yes, but not today", "Yes, if checks pass", "Yes, unless red", "Yes, until 5pm", "Approved on behalf of Josh"]:
            self.assertFalse(ar.card_says_yes(label), label)
        for label in ["Yes, close all 11", "Approve", "Yes, turn it on", "Approve all", "Yes, install it", "Yes, do the first one", "Yes, read-only access", "Yes, but check it", "Yes, only the docs", "Yes, back it up first"]:
            self.assertTrue(ar.card_says_yes(label), label)
        for label in ("Yes, keep the backup", "Yes, skip it"):  # refused before too
            self.assertFalse(ar.card_says_yes(label), label)


if __name__ == "__main__":
    unittest.main()
