"""F210 pass/fail test (JOSA-965): four checks on each of the nine agents. Run: python -m unittest test_approval_record"""
import datetime as dt, json, tempfile, os, unittest
from pathlib import Path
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
            table = json.load(fh)
        for marked, key in ((False, "cases"), (True, "marked")):
            for text, step, reading, condition in table[key]:
                self.assertEqual(ar.read_yes(text, step, marked), (reading, condition), (key, text))

        for text, step, refused in table["typed"]:
            self.assertEqual(ar.typed_refused(text, step), refused, ("typed", text))
        for title, description, ok in table["tasks"]:
            self.assertEqual(ar.tap_task_problem({"title": title, "description": description}) == "", ok, ("task", title, description))

    def test_asking_to_hear_back_is_not_a_condition(self):
        for text, want in (("Yes, go ahead - tell me once it is done", ("yes", "")), ("Yes, run it. Let me know when it's finished", ("yes", "")),
                           ("Yes, go ahead once it is reviewed and tell me when it is done", ("conditional", "once it is reviewed"))):
            self.assertEqual(ar.read_yes(text, "admin-run", False, True), want, text)

    def test_hesitation_is_no_yes_tapped_or_typed(self):
        for text in ("Okay, let me think about it", "Yes but I need more info", "Sure, I'll look at it", "Okay, send me the details", "yes I saw this", "Approved by nobody yet"):
            for rec in (self.option(text), self.marked(text)):
                self.assertEqual(self.code(rec), "card-not-affirmative", text)
            self.assertEqual(self.code(self.rec(kind="typed", card=None, words=text)), "words-not-affirmative", text)
            self.assertEqual(self.code(self.rec(kind="typed", card=None, words=text, risk="hard_line"), {"hard_line": "patient-data"}), "words-not-affirmative", text)

    def test_a_tap_reads_the_task_it_would_cover(self):
        relay = {"message_id": "cmsg_abc123", "place": "Claude chat", "account": "owner-1", "words": "yes, restart it", "kind": "tap"}
        ok = {"title": "Tidy the docs", "description": None}
        self.assertTrue(self.code(self.option("Yes"), {"issue": ok})["ok"])
        for issue in (dict(ok, title="Delete the old backups"), dict(ok, description="Then buy 100 GB more."), dict(ok, description="Email WA Health the list."),
                      dict(ok, description="Clear the emergency stop."), {"title": "Tidy the docs"}, dict(ok, title=" "), dict(ok, description=7), None):
            for rec in (self.option("Yes"), self.marked("Yes"), self.rec(kind="typed", card=None, words="yes, restart it", extra={"relay": relay})):
                self.assertEqual(self.code(rec, {"issue": issue}, owner_accounts={"owner-1"}), "hard-line-needs-typed-words", issue)
            self.assertTrue(self.code(self.rec(kind="typed", card=None, words="yes, restart it"), {"issue": issue})["ok"])
        run = self.option("Yes", steps=["openclaw-run"])
        self.assertEqual(self.code(run, {"step": "openclaw-run"}), "hard-line-needs-typed-words", "a run without its task text")
        self.assertTrue(self.code(run, {"step": "openclaw-run", "issue": ok})["ok"])

    def marked(self, text, approves=True, **kw):
        return self.rec(card=dict(CARD, option=text, approves=approves), **kw)

    def test_a_tap_counts_by_the_cards_own_mark_and_never_when_it_declines(self):
        long = "Restart the test service and then " + "tidy up the logs and " * 12 + "say so"
        for rec in (self.marked(long), self.marked("Approve once"), self.option("Approve once"), self.option("Yes, " + long)):
            self.assertTrue(self.code(rec)["ok"], rec["card"])
        self.assertEqual(self.code(self.option(long)), "card-not-affirmative", "no mark, and its words are no plain yes")
        for mark in (False, None, "yes", 1):
            self.assertEqual(self.code(self.marked("Yes", mark)), "card-not-affirmative", mark)
        self.assertEqual(self.code(self.option("Approve once"), acted={("r1", "test-service-x", "restart")}), "already-used")
        for text in ("No", "Not yet", "Don't", "Keep it off", "Yes, keep it off", "Go without it", "Proceed without the change", "Yes, keep notifications off",
                     "Yes, leave production as it is", "Go back", "Yes, postpone", "Go with the other option"):
            for rec in (self.option(text), self.marked(text)):
                self.assertEqual(self.code(rec), "card-not-affirmative", text)
        for text in ("Yes, once more tests pass", "Yes, merge on green", "Yes, following review", "Yes, next week"):
            for rec in (self.option(text), self.marked(text)):
                self.assertEqual(self.code(rec), "condition-not-met-yet", text)

    def test_a_conditional_yes_waits_for_evidence(self):
        met = {"condition": "when green", "met": True, "how": "checks-passed", "at": iso(NOW), "ref": "12 of 12 on abc123"}
        typed = dict(kind="typed", card=None)
        for rec in (self.option("Yes, restart when green"), self.rec(words="yes, restart it when green", **typed), self.rec(words="Restart it when green", **typed)):
            self.assertEqual(self.code(rec), "condition-not-met-yet")
            for bad in (True, "met", {}, dict(met, condition="when red"), dict(met, met="true"), dict(met, met=1), dict(met, met=False), dict(met, how=""),
                        dict(met, how="CI failed"), dict(met, how="red"), dict(met, how="all green"), dict(met, how=True), dict(met, at=""),
                        dict(met, at=rec["said_at"]), dict(met, at=iso(NOW - dt.timedelta(hours=2))), dict(met, at=iso(NOW + dt.timedelta(hours=1)))):
                self.assertEqual(self.code(rec, {"condition_met": bad}), "condition-not-met-yet", bad)
            self.assertEqual(self.code(rec, {"condition_met": met})["condition_met"], met)
        two = self.rec(words="yes, when green and after review", **typed)
        self.assertEqual(self.code(two, {"condition_met": met}), "condition-not-met-yet", "only one of his two conditions")
        self.assertTrue(self.code(two, {"condition_met": dict(met, condition="when green and after review")})["ok"])

    def test_a_relayed_yes_counts_only_when_traced(self):
        relay = {"message_id": "cmsg_abc123", "place": "Claude chat", "account": "owner-1", "words": "yes, restart it", "kind": "typed"}
        mk = lambda r, words="yes, restart it", **kw: self.rec(kind="typed", card=None, words=words, extra={"relay": r}, **kw)
        own = {"owner_accounts": {"owner-1"}}
        self.assertTrue(self.code(mk(relay), **own)["ok"])
        for bad in (None, {}, "yes", dict(relay, message_id=""), dict(relay, place=""), dict(relay, words=""), dict(relay, account="someone-else"),
                    dict(relay, kind="heard"), dict(relay, kind="tap"), dict(relay, words="yes, restart everything")):
            self.assertEqual(self.code(mk(bad), **own), "relay-not-traced", bad)
        self.assertEqual(self.code(mk(dict(relay, words="Josh said yes"), "Josh said yes"), **own), "relay-not-traced", "an agent's words, not his")
        self.assertEqual(self.code(self.rec(kind="typed", card=None, words="Josh said yes"), **own), "relay-not-traced")
        self.assertEqual(self.code(mk(relay)), "relay-not-traced", "the caller knows no verified account")
        self.assertEqual(self.code(self.option("Approves (relayed by Claude)"), **own), "relay-not-traced")
        # Every ordinary check reads his own words.
        for words, want in (("no, leave it", "relay-not-affirmative"), ("yes, when green", "condition-not-met-yet"), ("yes, release the ESTOP", "estop-josh-only")):
            self.assertEqual(self.code(mk(dict(relay, words=words), words), **own), want, words)
        self.assertEqual(self.code(mk(dict(relay, words="yes, restart it (tapped)"), "yes, restart it (tapped)", risk="hard_line"),
                                   {"hard_line": "new-spend"}, **own), "hard-line-needs-typed-words")

    def test_hard_lines_refuse_a_tap_and_a_relayed_tap(self):
        relay = {"message_id": "cmsg_abc123", "place": "Claude chat", "account": "owner-1", "words": "yes, restart it", "kind": "tap"}
        own = {"owner_accounts": {"owner-1"}}
        for line in sorted(ar.HARD_LINES):
            for rec in (self.option("Yes"), self.option("Yes", risk="hard_line"), self.marked("Yes", risk="hard_line"),
                        self.rec(kind="typed", card=None, words="yes, restart it", risk="hard_line", extra={"relay": relay}),
                        self.rec(kind="typed", card=None, words="yes, restart it (tapped)", risk="hard_line")):
                self.assertEqual(self.code(rec, {"hard_line": line}, **own), "hard-line-needs-typed-words", line)
            typed = self.rec(kind="typed", card=None, words="yes, restart it", risk="hard_line", extra={"relay": dict(relay, kind="typed")})
            self.assertTrue(self.code(typed, {"hard_line": line}, **own)["ok"], line)
        # A tap is refused by the button, question, target and step too, when the agent named no hard line.
        for target, step in (("guard-proxy", "install"), ("patient-filter", "loosen"), ("backup-bucket", "delete"), ("api-key", "rotate"), ("claude", "top-up-billing"),
                             ("credits", "buy"), ("disk-2", "erase"), ("database-x", "remove")):
            for text in ("Yes", "Approve once"):
                self.assertEqual(self.code(self.marked(text, targets=[target], steps=[step]), {"target": target, "step": step}), "hard-line-needs-typed-words", target)
        for text in ("Approve and also wipe the patient database", "Approve and turn off the patient filter", "Approve and buy more credits", "Approve and sign off the dose", "Approve and format it", "Approve and reset it"):
            for rec in (self.option(text), self.marked(text)):
                self.assertEqual(self.code(rec), "hard-line-needs-typed-words", text)
        self.assertEqual(self.code(self.rec(card=dict(CARD, question="Restart it and erase disk-2?")), {"question": "Restart it and erase disk-2?"}),
                         "hard-line-needs-typed-words")
        rec = self.option("Yes", targets=["estop"], steps=["restart"])
        self.assertEqual(self.code(rec, {"target": "estop"}), "estop-josh-only")

    def test_ordinary_resume_wording(self):
        cases = json.loads((Path(__file__).resolve().parent / "fixtures" / "owner_only_resume.json").read_text("utf-8"))
        for c in cases["ordinary"]:
            self.assertFalse(ar.owner_only(*c["texts"], idents=tuple(c["idents"])), c)
        for c in cases["owner_only"]:
            self.assertTrue(ar.owner_only(*c["texts"], idents=tuple(c["idents"])), c)


if __name__ == "__main__":
    unittest.main()
