import json, sys, tempfile, time, unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import phone_admin as pa
import phone_queue as q

NOON = time.mktime((2027, 1, 4, 12, 0, 0, 0, 0, -1))


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


class Queue(unittest.TestCase):
    def go(self, state, ids, yes=None, carry=None, t=NOON, held=None):
        rows = [{"id": i, "created": iso(NOON - 600 + n)} for n, i in enumerate(ids)]
        self.asked, self.carried = [], []
        def plan(r):
            if held is not None and r["id"] not in held:
                raise pa.Stop(1, "not waiting")
            return r["id"]
        def do_carry(req, p, rec, *a):
            self.carried.append((p, rec["id"]))
            if isinstance(carry, Exception):
                raise carry
            return carry
        with mock.patch.object(pa, "broker", return_value=(0, json.dumps(rows))), mock.patch.object(pa, "show", side_effect=lambda i: {"id": i}), \
             mock.patch.object(pa, "plan", side_effect=plan), mock.patch.object(pa, "ask", side_effect=self.asked.append), \
             mock.patch.object(pa, "standing", side_effect=lambda p: (yes or {}).get(p, [])), mock.patch.object(pa, "carry", side_effect=do_carry):
            return q.one_pass(state, now=lambda: t)

    def test_one_question_at_a_time_oldest_first_and_never_twice(self):
        s = {}
        self.go(s, ["b", "a"]); self.assertEqual(self.asked, ["b"])
        self.go(s, ["b", "a"]); self.assertEqual(self.asked, [])
        self.go(s, ["b", "a"], t=NOON + q.TURN); self.assertEqual(self.asked, ["a"])
        self.go(s, ["b", "a"], t=NOON + 3 * q.TURN); self.assertEqual(self.asked, [])

    def test_a_question_settled_another_way_frees_the_next_at_once(self):
        self.go({"a": {"at": NOON, "bare": []}}, ["a", "b"], held=["b"]); self.assertEqual(self.asked, ["b"])

    def test_a_late_yes_is_carried_once_and_frees_the_next(self):
        s = {"a": {"at": NOON - 5 * 3600, "bare": []}}
        self.assertEqual(self.go(s, ["a", "b"], {"a": [{"id": "r1"}]}, {"ran": True})["carried"], 1)
        self.assertEqual((self.carried, self.asked), ([("a", "r1")], []))
        self.go(s, ["a", "b"], {"a": [{"id": "r1"}]}, {"ran": True})
        self.assertEqual((self.carried, self.asked), ([], ["b"]))

    def test_a_yes_nobody_asked_for_is_not_carried(self):
        self.go({}, ["a"], {"a": [{"id": "r1"}]}, {"ran": True}); self.assertEqual(self.carried, [])

    def test_a_bare_yes_is_asked_again_once_only(self):
        s = {"a": {"at": NOON, "bare": []}}
        self.go(s, ["a", "b"], {"a": [{"id": "r1"}]}, None); self.assertEqual(self.asked, [])
        self.go(s, ["a", "b"], {"a": [{"id": "r1"}]}, None); self.assertEqual(self.asked, ["a"])
        self.go(s, ["a", "b"], {"a": [{"id": "r1"}, {"id": "r2"}]}, None); self.assertEqual(self.carried, [("a", "r2")])
        self.go(s, ["a"], {"a": [{"id": "r1"}, {"id": "r2"}]}, None); self.assertEqual((self.carried, self.asked), ([], []))
        self.go(s, ["a"], {"a": [{"id": "r3"}]}, {"ran": True}); self.assertEqual(self.carried, [("a", "r3")])

    def test_a_final_refusal_or_unknown_result_is_never_retried(self):
        s = {"a": {"at": NOON, "bare": []}}
        self.go(s, ["a"], {"a": [{"id": "r1"}]}, pa.Stop(1, "refused"))
        self.go(s, ["a"], {"a": [{"id": "r1"}]}, {"ran": True}); self.assertEqual((self.carried, self.asked), ([], []))

    def test_a_yes_the_pc_was_not_ready_for_is_tried_again_while_it_stands(self):
        s, yes = {"a": {"at": NOON - 23 * 3600, "bare": []}}, {"a": [{"id": "r1"}]}
        for n in (0, 1800, 20 * 3600, 24 * 3600):  # up to 47 hours after the question, 48 after filing
            self.go(s, ["a"], yes, pa.NotStarted(1, "x"), t=NOON + n); self.assertEqual((self.carried, self.asked), ([("a", "r1")], []))
        self.go(s, ["a"], {}, t=NOON + 24 * 3600 + 60); self.assertEqual((self.carried, self.asked), ([], []))
        self.go(s, ["a"], yes, {"ran": True}, t=NOON + 24 * 3600 + 1800); self.assertTrue(s["a"]["closed"])
        self.go(s, ["a"], yes, t=NOON + 26 * 3600); self.assertEqual((s, self.carried, self.asked), ({}, [], []))  # forgotten, and too old to ask again

    def test_a_yes_waiting_for_the_pc_does_not_hold_up_the_others(self):
        s, yes = {"a": {"at": NOON - 3600, "bare": []}, "b": {"at": NOON - 3600, "bare": []}}, {"a": [{"id": "r1"}], "b": [{"id": "r2"}]}
        tried, asked = [], []
        for n in range(4):
            self.go(s, ["a", "b", "c", "d"], yes, pa.NotStarted(1, "x"), t=NOON + n * 900)
            tried += [p for p, _ in self.carried]; asked += self.asked
        self.assertEqual((tried, asked), (["a", "b", "a", "b"], ["c", "d"]))

    def test_quiet_hours_hold_questions_not_a_yes(self):
        night = NOON + 10 * 3600
        self.go({}, ["a"], t=night); self.assertEqual(self.asked, [])
        self.go({"a": {"at": NOON, "bare": []}}, ["a"], {"a": [{"id": "r1"}]}, {"ran": True}, t=night)
        self.assertEqual(self.carried, [("a", "r1")])

    def test_only_held_requests_from_the_last_day(self):
        self.go({}, ["a", "b"], held=["b"]); self.assertEqual(self.asked, ["b"])
        self.go({}, ["a"], t=NOON + 24 * 3600); self.assertEqual(self.asked, [])

    def test_it_is_recorded_before_it_is_sent(self):
        s, saved = {}, []
        with mock.patch.object(q, "waiting", return_value=["a"]), mock.patch.object(pa, "show", return_value={}), mock.patch.object(pa, "plan", return_value="a"), \
             mock.patch.object(pa, "ask", side_effect=pa.Stop(2, "x")), self.assertRaises(pa.Stop):
            q.one_pass(s, now=lambda: NOON, save=lambda: saved.append(json.dumps(s)))
        self.assertIn('"a"', saved[0])

    def test_a_failed_send_is_tried_three_times_half_an_hour_apart(self):
        s, tries = {}, []
        def fail(p):
            tries.append(p); raise pa.Stop(2, "x")
        for n in range(400):
            t = NOON + n * 60
            with mock.patch.object(q, "waiting", return_value=["a"]), mock.patch.object(pa, "show", return_value={}), mock.patch.object(pa, "plan", return_value="a"), \
                 mock.patch.object(pa, "standing", return_value=[]), mock.patch.object(pa, "ask", side_effect=fail):
                try:
                    q.one_pass(s, now=lambda: t)
                except pa.Stop:
                    pass
        self.assertEqual(len(tries), 3)

    def test_one_broken_request_does_not_stop_the_rest(self):
        rows = [{"id": "x", "created": "0001-01-01T00:00:00+23:00"}, {"id": "y"}, {"id": "bad", "created": iso(NOON - 9)}, {"id": "a", "created": iso(NOON - 5)}]
        asked = []
        def plan(r):
            if r["id"] == "bad":
                raise TypeError
            return r["id"]
        with mock.patch.object(pa, "broker", return_value=(0, json.dumps(rows))), mock.patch.object(pa, "show", side_effect=lambda i: {"id": i}), \
             mock.patch.object(pa, "plan", side_effect=plan), mock.patch.object(pa, "ask", side_effect=asked.append):
            q.one_pass({}, now=lambda: NOON)
        self.assertEqual(asked, ["a"])

    def test_a_damaged_state_file_and_a_held_lock(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(q, "STATE", Path(d) / "s.json"), mock.patch.object(q, "one_pass", return_value={"asked": 0}):
            for bad in ("{", "[]", '{"a": 1}'):
                q.STATE.write_text(bad)
                self.assertEqual(q.main(), {"asked": 0}); self.assertEqual(q.STATE.read_text(), "{}")
            q.STATE.with_suffix(".lock").write_text("")
            self.assertEqual(q.main(), {"busy": True})


if __name__ == "__main__":
    unittest.main()
