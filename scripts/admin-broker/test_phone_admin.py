import json, sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import phone_admin as pa

H = "a" * 64
T = f"admin-request:0123abcd:{H}"


REF = f"Approval ref: target={T} step=admin-run"
SAY = "To approve: swipe left on this message to reply, then type: yes, change the firewall on my PC"


def req(**k):
    r = {"id": "0123abcd", "by": "codex", "command": "Set-Thing -A 1", "request_sha256": H, "approval_ref": REF, **k}
    return {"approval_question": f"Run this admin command on the PC?\n{r['command']}\n{SAY}\n{REF}", **r}


class Clock:
    t = 0
    def now(self): return self.t
    def sleep(self, s): self.t += s


class PhoneAdmin(unittest.TestCase):
    def go(self, shows, recs, approvals):
        c = Clock()
        with mock.patch.object(pa, "show", side_effect=shows), mock.patch.object(pa, "ask") as ask, \
             mock.patch.object(pa, "records", side_effect=recs), mock.patch.object(pa, "approve", side_effect=approvals) as ap:
            try:
                return pa.main(["0123abcd", "--wait", "10"], c.sleep, c.now), ask, ap
            except pa.Stop as e:
                return e, ask, ap

    def test_runs_on_a_signed_yes(self):
        r, ask, ap = self.go([req(), req(result={"ran": True})], [[], [{"id": "r1"}], [{"id": "r1"}]], [(0, "ok")])
        self.assertTrue(r["ok"]); ask.assert_called_once(); ap.assert_called_once()

    def test_a_yes_already_on_record_is_not_asked_for_again(self):
        r, ask, ap = self.go([req(), req(result={"ran": True})], [[{"id": "r1"}]], [(0, "ok")])
        self.assertTrue(r["ok"]); ask.assert_not_called(); ap.assert_called_once()

    def test_no_reply_approves_nothing(self):
        r, _, ap = self.go([req()], lambda p: [], [])
        self.assertEqual(r.code, 1); ap.assert_not_called()

    def test_a_yes_without_the_phrase_runs_nothing_and_is_asked_again(self):
        bare, full = {"id": "r1"}, {"id": "r2"}
        r, ask, ap = self.go([req(), req(result={"ran": True})], [[bare], [bare], [bare, full]],
                             [(1, 'Not done: this risky command needs Josh\'s exact words "yes, ..."'), (0, "ok")])
        self.assertTrue(r["ok"]); ask.assert_called_once(); self.assertEqual([c.args[1] for c in ap.call_args_list], [bare, full])

    def test_broker_refusal_is_final_and_tried_once(self):
        r, _, ap = self.go([req()], lambda p: [{"id": "r1"}], [(1, "Not done: expired")])
        self.assertEqual(r.code, 1); self.assertIn("refused", r.reason); ap.assert_called_once()

    def test_a_yes_taken_back_is_not_renewed_and_lapses(self):
        r, _, ap = self.go([req()] * 20, [[{"id": "r1"}], [{"id": "r1"}], []], [(0, "ok")] * 9)
        self.assertEqual(r.code, 1); self.assertIn("took the yes back", r.reason); self.assertIn("did not start", r.reason)
        self.assertEqual(ap.call_count, 2)

    def test_taken_back_too_late_says_it_was_taken_or_ran(self):
        r, _, _ = self.go([req(), req(), req(state="claimed: no result yet")], [[{"id": "r1"}], []], [(0, "ok")])
        self.assertIn("already taken", r.reason)
        r, _, _ = self.go([req(), req(), req(result={"ran": True})], [[{"id": "r1"}], []], [(0, "ok")])
        self.assertTrue(r["ok"])

    def test_a_hub_fault_renews_nothing_and_is_not_a_withdrawal(self):
        r, _, ap = self.go([req(), req(), req(result={"ran": True})], [[{"id": "r1"}], SystemExit(2)], [(0, "ok")])
        self.assertTrue(r["ok"]); ap.assert_called_once()

    def test_the_lease_is_renewed_past_three_minutes_and_ends(self):
        r, _, ap = self.go(lambda i: req(), lambda p: [{"id": "r1"}], lambda *a: (0, "ok"))
        self.assertEqual(r.code, 1); self.assertIn("in time", r.reason); self.assertGreater(ap.call_count, 100)

    def test_each_lease_counts_from_before_the_hub_look(self):
        _, _, ap = self.go([req(), req(), req(), req(result={"ran": True})], lambda p: [{"id": "r1"}], [(1, "Not done: look it up again"), (0, ""), (0, "")])
        self.assertEqual([c.args[2] for c in ap.call_args_list], [0, 0, 5])

    def test_unknown_outcome_is_not_a_success(self):
        r, _, _ = self.go([req(), req(result={"ran": True, "outcome": "unknown", "code": -1})], [[{"id": "r1"}]], [(0, "ok")])
        self.assertEqual(r.code, 1); self.assertIn("do not run it again", r.reason)

    def test_hermes_cannot_carry_its_own_request(self):
        for by in ("hermes-local", "Hermes Local", "hermes"):
            r, ask, _ = self.go([req(by=by)], [], [])
            self.assertEqual(r.code, 1); ask.assert_not_called()

    def test_nothing_to_ask_when_not_held(self):
        r, ask, _ = self.go([req(approval_ref=None)], [], [])
        self.assertEqual(r.code, 1); ask.assert_not_called()

    def test_scope_must_match_the_request(self):
        with self.assertRaises(pa.Stop):
            pa.plan(req(request_sha256="b" * 64))

    def test_whole_command_is_shown_or_refused(self):
        self.assertIn("Set-Thing -A 1", pa.plan(req())["text"])
        for bad in ("x" * 2000, "a\u202eb", "a\rb", "a\u200bb", "\u0430b", "a\u00a0b", " a", "a\n", "a\u00a0"):
            with self.assertRaises(pa.Stop):
                pa.plan(req(command=bad))

    def test_a_disk_command_is_never_sent(self):
        r, ask, _ = self.go([req(approval_ref=None, state="held: a disk command cannot be approved from a phone")], [], [])
        self.assertEqual(r.code, 1); self.assertIn("disk", r.reason); ask.assert_not_called()

    def test_the_broker_wording_is_sent_with_its_phrase_and_nothing_else(self):
        sent = []
        class OA:
            NOTARY, OWNER_DIR = "https://n.example", Path(__file__).parent
            secret = staticmethod(lambda n: "t")
            call = staticmethod(lambda url, body: sent.append(body))
        with mock.patch.object(pa, "asker", return_value=OA), mock.patch.object(Path, "read_text", return_value='{"telegram": ["7"]}'):
            pa.ask(pa.plan(req()))
        self.assertEqual(sent[0]["text"], f"Run this admin command on the PC?\nAsked by codex\nSet-Thing -A 1\n{SAY}\n{REF}")
        for q in ("", f"Run this admin command on the PC?\nOther\n{SAY}\n{REF}"):
            with self.assertRaises(pa.Stop):
                pa.plan(req(approval_question=q))

    def test_record_is_passed_on_unchanged(self):
        seen = {}
        def fake(*a):
            seen["rec"] = json.loads(Path(a[-1]).read_text("utf-8")); seen["argv"] = a
            return 0, ""
        with mock.patch.object(pa, "broker", side_effect=fake):
            pa.approve(req(), {"id": "r1", "words": "yes"}, 12.5)
        self.assertEqual(seen["argv"][seen["argv"].index("--seen-at") + 1], 12500)
        self.assertEqual(seen["rec"], {"id": "r1", "words": "yes"}); self.assertIn(H, seen["argv"])


if __name__ == "__main__":
    unittest.main()
