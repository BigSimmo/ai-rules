import json, sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import phone_admin as pa

H = "a" * 64
T = f"admin-request:0123abcd:{H}"


def req(**k):
    return {"id": "0123abcd", "by": "codex", "command": "Set-Thing -A 1", "request_sha256": H,
            "approval_ref": f"Approval ref: target={T} step=admin-run", **k}


class Clock:
    t = 0
    def now(self): return self.t
    def sleep(self, s): self.t += s


class PhoneAdmin(unittest.TestCase):
    def go(self, shows, recs, approvals, cancel=(0, "")):
        c = Clock()
        with mock.patch.object(pa, "show", side_effect=shows), mock.patch.object(pa, "ask") as ask, \
             mock.patch.object(pa, "records", side_effect=recs), mock.patch.object(pa, "approve", side_effect=approvals) as ap, \
             mock.patch.object(pa, "broker", return_value=cancel) as self.broker:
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

    def test_broker_refusal_is_final_and_tried_once(self):
        r, _, ap = self.go([req()], lambda p: [{"id": "r1"}], [(1, "Not done: expired")])
        self.assertEqual(r.code, 1); self.assertIn("refused", r.reason); ap.assert_called_once()

    def test_a_yes_taken_back_before_it_runs_cancels_the_request(self):
        r, _, _ = self.go([req(), req(), req()], [[{"id": "r1"}], []], [(0, "ok")])
        self.assertEqual(r.code, 1); self.assertIn("took the yes back", r.reason)
        self.broker.assert_called_once_with("cancel", "0123abcd")

    def test_a_hub_fault_is_not_a_withdrawal(self):
        r, _, _ = self.go([req(), req(), req(result={"ran": True})], [[{"id": "r1"}], SystemExit(2)], [(0, "ok")])
        self.assertTrue(r["ok"]); self.broker.assert_not_called()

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
        self.assertIn("Set-Thing -A 1", pa.plan(req())["question"])
        for bad in ("x" * 1600, "a\u202eb", "a\rb", "a\u200bb", "\u0430b", "a\u00a0b"):
            with self.assertRaises(pa.Stop):
                pa.plan(req(command=bad))

    def test_disk_command_keeps_its_hard_line(self):
        p = pa.plan(req(approval_ref=f"Approval ref: target={T} step=admin-run hard=unrecoverable-delete"))
        self.assertEqual(p["hard"], "unrecoverable-delete")
        with mock.patch.object(pa, "run", return_value=(0, "")) as run:
            pa.ask(p)
        self.assertEqual(run.call_args[0][0][-2:], ["--hard", "unrecoverable-delete"])

    def test_record_is_passed_on_unchanged(self):
        seen = {}
        def fake(*a):
            seen["rec"] = json.loads(Path(a[-1]).read_text("utf-8")); seen["argv"] = a
            return 0, ""
        with mock.patch.object(pa, "broker", side_effect=fake):
            pa.approve(req(), {"id": "r1", "words": "yes"})
        self.assertEqual(seen["rec"], {"id": "r1", "words": "yes"}); self.assertIn(H, seen["argv"])


if __name__ == "__main__":
    unittest.main()
