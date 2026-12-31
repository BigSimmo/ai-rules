"""F210 pass/fail test (JOSA-965): four checks on each of the nine agents. Run: python -m unittest test_approval_record"""
import datetime as dt, json, tempfile, os, unittest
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

    def code(self, rec, req=None, **kw):
        try:
            return ar.verify(rec, dict(self.REQ, **(req or {})), public_keys=self.pub, agent="codex", now=NOW, **kw)
        except ar.Refused as e:
            return e.code

    def option(self, text, **kw):
        return self.rec(card=dict(CARD, option=text), **kw)

    def test_yes_reading_table(self):
        """The same table is read by scripts/admin-broker/test-owner-record.mjs and by agent-estate."""
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "owner_yes_cases.json"), encoding="utf-8") as fh:
            for text, step, reading, condition in json.load(fh)["cases"]:
                self.assertEqual(ar.read_yes(text, step), (reading, condition), text)

    def test_a_tap_counts_whatever_its_length_and_a_declining_tap_never_does(self):
        long = "Yes, restart the test service and then " + "tidy up the logs and " * 12 + "say so"
        for text in ("Approve once", long, "Yes, keep the backup"):
            self.assertTrue(self.code(self.option(text))["ok"], text)
        self.assertEqual(self.code(self.option("Approve once"), acted={("r1", "test-service-x", "restart")}), "already-used")
        for text in ("No", "Not yet", "Don't", "Keep it off", "Yes, keep it off"):
            self.assertEqual(self.code(self.option(text), {"condition_met": {"condition": text, "how": "checks are green", "at": iso(NOW)}}),
                             "card-not-affirmative", text)

    def test_a_conditional_yes_waits_for_evidence(self):
        met = {"condition": "when green", "how": "all 12 checks on abc123 passed", "at": iso(NOW)}
        typed = dict(kind="typed", card=None)
        for rec in (self.option("Yes, restart when green"), self.rec(words="yes, restart it when green", **typed), self.rec(words="Restart it when green", **typed)):
            self.assertEqual(self.code(rec), "condition-not-met-yet")
            for bad in (True, "met", {}, dict(met, condition="when red"), dict(met, how=""), dict(met, how="green"), dict(met, how="checks have not finished"),
                        dict(met, how=True), dict(met, at=""), dict(met, at=iso(NOW - dt.timedelta(hours=2))), dict(met, at=iso(NOW + dt.timedelta(hours=1)))):
                self.assertEqual(self.code(rec, {"condition_met": bad}), "condition-not-met-yet", bad)
            self.assertEqual(self.code(rec, {"condition_met": met})["condition_met"], met)
        later = self.rec(words="yes, but only after review", **typed)
        self.assertEqual(self.code(later, {"condition_met": met}), "condition-not-met-yet")
        self.assertTrue(self.code(later, {"condition_met": dict(met, condition="but only after review")})["ok"])

    def test_a_relayed_yes_counts_only_when_traced(self):
        relay = {"message_id": "cmsg_abc123", "place": "Claude chat", "account": "owner-1", "words": "yes, restart it", "kind": "typed"}
        mk = lambda r, **kw: self.rec(kind="typed", card=None, words="Josh said yes", extra={"relay": r} if r is not None else None, **kw)
        own = {"owner_accounts": {"owner-1"}}
        self.assertTrue(self.code(mk(relay), **own)["ok"])
        for bad in (None, {}, "yes", dict(relay, message_id=""), dict(relay, place=""), dict(relay, words=""), dict(relay, account="someone-else"),
                    dict(relay, kind="heard"), dict(relay, words="Josh said yes")):
            self.assertEqual(self.code(mk(bad), **own), "relay-not-traced", bad)
        self.assertEqual(self.code(mk(relay)), "relay-not-traced")  # the caller knows no verified account
        self.assertEqual(self.code(self.option("Approves (relayed by Claude)"), **own), "relay-not-traced")
        self.assertEqual(self.code(mk(dict(relay, words="no, leave it")), **own), "relay-not-affirmative")
        self.assertEqual(self.code(mk(dict(relay, words="yes, when green")), **own), "condition-not-met-yet")

    def test_hard_lines_refuse_a_tap_and_a_relayed_tap(self):
        relay = {"message_id": "cmsg_abc123", "place": "Claude chat", "account": "owner-1", "words": "yes, restart it", "kind": "tap"}
        own = {"owner_accounts": {"owner-1"}}
        for line in sorted(ar.HARD_LINES):
            for rec in (self.option("Yes"), self.option("Yes", risk="hard_line"),
                        self.rec(kind="typed", card=None, words="yes, restart it", risk="hard_line", extra={"relay": relay}),
                        self.rec(kind="typed", card=None, words="yes, restart it (tapped)", risk="hard_line")):
                self.assertEqual(self.code(rec, {"hard_line": line}, **own), "hard-line-needs-typed-words", line)
            typed = self.rec(kind="typed", card=None, words="Josh said yes", risk="hard_line", extra={"relay": dict(relay, kind="typed")})
            self.assertTrue(self.code(typed, {"hard_line": line}, **own)["ok"], line)
        # A tap is refused by the signed step and target too, when the agent named no hard line.
        for target, step in (("guard-proxy", "install"), ("patient-filter", "loosen"), ("backup-bucket", "delete"), ("api-key", "rotate"), ("claude", "top-up-billing")):
            rec = self.option("Yes", targets=[target], steps=[step])
            self.assertEqual(self.code(rec, {"target": target, "step": step}), "hard-line-needs-typed-words", target)
        rec = self.option("Yes", targets=["estop"], steps=["restart"])
        self.assertEqual(self.code(rec, {"target": "estop"}), "estop-josh-only")


if __name__ == "__main__":
    unittest.main()
