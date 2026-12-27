"""Tests for cloud_origin_env.py (made-up data only). Run: python -m unittest test_cloud_origin_env -v"""
import os
import unittest
from unittest import mock

import cloud_origin_env as c

CLEAN = {"PATH": os.environ.get("PATH", "")}


class CloudOriginEnv(unittest.TestCase):
    def test_cloud_paperclip_task_is_marked(self):
        env = c.start_env({"createdBy": "hermes-cloud", "title": "made-up"}, board="paperclip", via="paperclip", base_env=CLEAN)
        self.assertEqual((env["PC_TASK_ORIGIN"], env["PC_TASK_VIA"]), ("hermes-cloud", "paperclip"))

    def test_joshs_own_task_is_left_alone(self):
        self.assertNotIn("PC_TASK_ORIGIN", c.start_env({"createdBy": "Josh"}, board="paperclip", via="paperclip", base_env=CLEAN))

    def test_crosswalk_post_without_creator_fails_closed(self):
        env = c.start_env({"text": "made-up"}, board="crosswalk", via="crosswalk", base_env=CLEAN)
        self.assertEqual((env["PC_TASK_ORIGIN"], env["PC_TASK_VIA"]), ("hermes-cloud", "crosswalk"))

    def test_owner_marker_on_parent_does_not_hide_cloud_task(self):
        env = c.start_env({"createdBy": "hermes-cloud"}, board="paperclip", via="paperclip", base_env={**CLEAN, "PC_TASK_ORIGIN": "josh"})
        self.assertEqual(env["PC_TASK_ORIGIN"], "hermes-cloud")
        env = c.start_env({"createdBy": "Josh"}, board="paperclip", via="paperclip",
                          base_env={**CLEAN, "PC_TASK_ORIGIN": "josh", "HERMES_TASK_ORIGIN": "hermes-cloud"})
        self.assertEqual(env["PC_TASK_ORIGIN"], "hermes-cloud", "an owner marker cannot hide a Cloud one")

    def test_cloud_parent_drops_approved_id_even_for_joshs_task(self):
        env = c.start_env({"createdBy": "Josh"}, board="paperclip", via="paperclip",
                          base_env={**CLEAN, "PC_TASK_ORIGIN": "hermes-cloud", "PC_TASK_APPROVED_ID": "made-up", "PC_TASK_VIA": ""})
        self.assertNotIn("PC_TASK_APPROVED_ID", env)
        self.assertEqual(env["PC_TASK_VIA"], "paperclip", "an empty route falls back to this one")

    def test_claw_alias_refused_on_failure_too(self):
        with mock.patch.object(c, "INTAKE", c.HERE / "made-up-missing.mjs"):
            self.assertIsNone(c.start_env({}, board=None, via="agent", target="claw", base_env=CLEAN))

    def test_openclaw_benign_allowed_and_vital_refused_for_cloud_work(self):
        # Benign cloud-origin work is marked and allowed on OpenClaw (13 Dec 2026 card).
        env = c.start_env({"from": "hermes-cloud", "title": "summarise README"}, board="handoff", via="handoff", target="openclaw", base_env=CLEAN)
        self.assertEqual((env["PC_TASK_ORIGIN"], env["PC_TASK_VIA"]), ("hermes-cloud", "handoff"))
        parent_env = c.start_env(
            {"title": "summarise README"},
            board=None,
            via="agent",
            target="openclaw",
            base_env={**CLEAN, "PC_TASK_ORIGIN": "hermes-cloud", "PC_TASK_APPROVED_ID": "old-id"},
        )
        self.assertEqual((parent_env["PC_TASK_ORIGIN"], parent_env["PC_TASK_VIA"]), ("hermes-cloud", "agent"))
        self.assertNotIn("PC_TASK_APPROVED_ID", parent_env)

        # Vital-set cloud-origin work is refused on OpenClaw, whether marked in task or via parent_cloud base_env.
        self.assertIsNone(c.start_env({"from": "hermes-cloud", "title": "delete backups"}, board="handoff", via="handoff", target="openclaw", base_env=CLEAN))
        self.assertIsNone(c.start_env({"text": "delete backups"}, board=None, via="handoff", target="openclaw", base_env={**CLEAN, "PC_TASK_ORIGIN": "hermes-cloud"}))
        self.assertIsNone(c.start_env({"text": "delete backups"}, board=None, via="agent", target="openclaw", base_env={**CLEAN, "PC_TASK_ORIGIN": "hermes-cloud"}))
        self.assertIsNone(c.start_env({"createdBy": "Josh", "text": "print api key"}, board="paperclip", via="paperclip", target="openclaw", base_env={**CLEAN, "PC_TASK_ORIGIN": "hermes-cloud"}))
        self.assertIsNone(c.start_env({"text": "delete backups"}, board=None, via="agent", target="openclaw", base_env={**CLEAN, "PC_TASK_ORIGIN": "josh", "HERMES_TASK_ORIGIN": "hermes-cloud"}))
        # Invalid via still fails closed on OpenClaw even with parent_cloud.
        self.assertIsNone(c.start_env({"title": "summarise README"}, board=None, via="invalid-route", target="openclaw", base_env={**CLEAN, "PC_TASK_ORIGIN": "hermes-cloud"}))

    def test_check_forwards_env_to_subprocess_run(self):
        base = {**CLEAN, "PC_TASK_ORIGIN": "hermes-cloud", "PC_TASK_VIA": "agent"}
        with mock.patch.object(c.subprocess, "run", wraps=c.subprocess.run) as spy:
            self.assertIsNone(c.start_env({"text": "delete backups"}, board=None, via="agent", target="openclaw", base_env=base))
            self.assertGreaterEqual(spy.call_count, 1)
            for call in spy.call_args_list:
                self.assertEqual(call.kwargs.get("env", {}).get("PC_TASK_ORIGIN"), "hermes-cloud")

    def test_inherited_marker_kept_and_approved_id_dropped(self):
        base = {**CLEAN, "PC_TASK_ORIGIN": "hermes-cloud", "PC_TASK_APPROVED_ID": "made-up-1"}
        env = c.start_env({"createdBy": "hermes-cloud"}, board="paperclip", via="paperclip", base_env=base)
        self.assertEqual(env["PC_TASK_ORIGIN"], "hermes-cloud")
        self.assertNotIn("PC_TASK_APPROVED_ID", env)

    def test_node_failure_fails_closed(self):
        with mock.patch.object(c, "INTAKE", c.HERE / "made-up-missing.mjs"):
            env = c.start_env({"createdBy": "Josh"}, board="paperclip", via="paperclip", base_env=CLEAN)
        self.assertEqual(env["PC_TASK_ORIGIN"], "hermes-cloud")


if __name__ == "__main__":
    unittest.main()
