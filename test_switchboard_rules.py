import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import switchboard_rules as rules

CORE = b"Reviewed\n"
OLD = rules.sha256(b"Old\n").hexdigest()
NEW = rules.sha256(CORE).hexdigest()
TARGET = "openclaw-cloud"


class RulesTests(unittest.TestCase):
    def setUp(self):
        self.stage = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(rules, "RECEIPTS", self.stage))
        self.run = self.enterContext(patch.object(rules, "run"))
        self.old = rules.claw.BEGIN + b" -->\nOld\n" + rules.claw.END + b" -->\n"
        (self.stage / "before.md").write_bytes(self.old)
        (self.stage / "candidate.md").write_bytes(self.old.replace(b"Old\n", CORE))

    def test_skip_current_or_unknown(self):
        for value in (NEW, None):
            with patch.object(rules, "probe", return_value=value):
                result = rules.inspect(TARGET, "969", CORE, True, self.stage)
                self.assertEqual(result["notice"], "not_sent")
        self.run.assert_not_called()

    def test_only_direct_readback_counts(self):
        def rpc(args, **kwargs):
            if "data" not in kwargs:
                return b"GO"
            payload = json.loads(kwargs["data"])["params"]
            self.assertEqual(payload["name"], "ask")
            args = payload["arguments"]
            self.assertEqual(args["request_id"], f"rules-969-{TARGET}-{NEW}")
            self.assertNotIn("Reviewed", args["question"])
            return json.dumps({"id": 1, "result": {"structuredContent": {
                "by": TARGET, "request_id": args["request_id"], "status": "answered",
                "answer": "live and approved"}}})
        self.run.side_effect = rpc
        with patch.object(rules, "probe", return_value=OLD):
            for _ in range(2):
                row = rules.inspect(TARGET, "969", CORE, True)
                self.assertEqual((row["notice"], row["file"]), ("answered", "outdated"))
        self.assertEqual(sum("data" in c.kwargs for c in self.run.call_args_list), 1)
        self.assertNotIn("approved", next(self.stage.glob("*.json")).read_text())

    def test_stop_or_uncertain_send(self):
        timeout = subprocess.TimeoutExpired("test", 1)
        self.run.side_effect = [timeout, b"GO", timeout, b"GO"]
        with patch.object(rules, "probe", return_value=OLD):
            self.assertTrue(rules.inspect(TARGET, "969", CORE, True)["notice_failed"])
            self.assertFalse(list(self.stage.glob("*.json")))
            self.assertTrue(rules.inspect(TARGET, "969", CORE, True)["notice_failed"])
            self.assertEqual(rules.inspect(TARGET, "969", CORE, True)["notice"], "unknown")
        self.assertEqual(sum("data" in c.kwargs for c in self.run.call_args_list), 1)

    def test_stage_bound_to_live_bytes_and_core(self):
        self.run.return_value = json.dumps({"result": "reachable", "liveSha256": rules.sha256(self.old).hexdigest()})
        self.assertIn("candidate", rules.verify_stage(self.stage, CORE, OLD))
        with self.assertRaises(ValueError):
            rules.verify_stage(self.stage, b"Different\n", OLD)
        self.run.return_value = '{"result":"reachable","liveSha256":"changed"}'
        with self.assertRaises(ValueError):
            rules.verify_stage(self.stage, CORE, OLD)
        (self.stage / "candidate.md").write_bytes(b"Other\n" + self.old.replace(b"Old\n", CORE))
        with self.assertRaises(ValueError):
            rules.verify_stage(self.stage, CORE, OLD)

    def test_standin_or_wrong_receipt_is_not_a_delivery(self):
        for pr, by, rid in [("1", "another", f"rules-1-{TARGET}-{NEW}"), ("2", TARGET, "different")]:
            self.run.return_value = json.dumps({"id": 1, "result": {"structuredContent": {
                "by": by, "status": "answered", "request_id": rid}}})
            self.assertEqual(rules.notice(TARGET, pr, NEW), ("unknown", False))

    def test_host_full_before_start_retries_have_distinct_receipts(self):
        rid = f"rules-969-{TARGET}-{NEW}-again"
        self.run.return_value = json.dumps({"id": 1, "result": {"structuredContent": {
            "by": TARGET, "status": "answered", "request_id": rid}}})
        with patch.object(rules, "probe", return_value=OLD):
            for _ in range(2):
                row = rules.inspect(TARGET, "969", CORE, True)
                self.assertEqual((row["notice"], row["receipt_id"]), ("answered", rid))
        self.assertEqual(sum("data" in c.kwargs for c in self.run.call_args_list), 1)

    def test_ambiguous_or_missing_soul(self):
        for soul in (None, {"status": "ok", "multiple_blocks": True, "sha256": NEW}):
            with patch.object(rules.cloud, "probe_ssh_hashes", return_value={"ok": True, "soul": soul}):
                self.assertIsNone(rules.probe("hermes-cloud", NEW))

    def test_reject_superseded_core(self):
        self.run.side_effect = [b"a"*40, b"b"*40, b"Newer\n"]
        with patch.object(rules.claw, "reviewed_core", return_value=CORE):
            with self.assertRaisesRegex(ValueError, "stale"):
                rules.release("969")

    def test_unrelated_pr_cannot_create_another_notice(self):
        core = (rules.ROOT / "core.md").read_bytes().replace(b"\r\n", b"\n")
        self.run.side_effect = [b"a"*40, b"b"*40, core, core]
        with patch.object(rules.claw, "reviewed_core", return_value=core):
            with self.assertRaisesRegex(ValueError, "not a core release"):
                rules.release("970")

    def test_unknown_final_read_drops_stage(self):
        with patch.object(rules, "probe", side_effect=[OLD, None]), \
                patch.object(rules, "verify_stage", return_value={"before": OLD}), \
                patch.object(rules, "notice", return_value=("answered", False)):
            row = rules.inspect(TARGET, "969", CORE, True, self.stage)
        self.assertNotIn("stage", row)
        self.assertEqual(row["file"], "unknown")

    def test_outside_block_change_during_notice(self):
        with patch.object(rules, "probe", return_value=OLD), \
                patch.object(rules, "verify_stage", side_effect=[{"before": OLD}, ValueError()]), \
                patch.object(rules, "notice", return_value=("answered", False)):
            row = rules.inspect(TARGET, "969", CORE, True, self.stage)
        self.assertNotIn("stage", row)
        self.assertTrue(row["check_failed"])

    def test_readback_even_on_timeout(self):
        with patch.object(rules, "probe", side_effect=[OLD, NEW]), \
                patch.object(rules, "notice", side_effect=subprocess.TimeoutExpired("test", 1)):
            row = rules.inspect(TARGET, "969", CORE, True)
        self.assertEqual(row["file"], "current")
        self.assertTrue(row["notice_failed"])
        self.assertEqual(row["notice"], "unknown")


if __name__ == "__main__":
    unittest.main()
