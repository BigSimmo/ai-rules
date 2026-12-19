"""JOSA-979: Python mirror of the per-agent pause, and privacy-fails-closed for the two Python approval filters.

Run: python -B -m unittest test_agent_pause
"""
import importlib.util
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import hardstops  # noqa: E402

WRITE = {"toolName": "Bash", "command": "touch out.txt"}
READ = {"toolName": "Bash", "command": "ls"}


def load(path: pathlib.Path, name: str):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class AgentPause(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name) / "agent-pauses"
        self.estop = pathlib.Path(self.tmp.name) / "ESTOP"  # never created

    def ask(self, agent, request=WRITE):
        return hardstops.evaluate_hardstops(request, {"estop_path": str(self.estop), "agent_pause_dir": str(self.dir), "agent_id": agent})

    def put(self, agent, body):
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / f"{agent}.json").write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")

    # (a) pausing X stops X only; unpausing restores X
    def test_pause_stops_only_that_agent_and_resume_restores(self):
        self.assertTrue(self.ask("alpha")["allowed"])
        self.put("alpha", {"active": True, "reason": "testing"})
        r = self.ask("alpha")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["code"], "AGENT_PAUSED")
        self.assertIn("alpha is paused (testing)", r["reason"])
        self.assertTrue(self.ask("beta")["allowed"])
        self.assertTrue(self.ask("alpha", READ)["allowed"], "read-only still allowed while paused")
        (self.dir / "alpha.json").unlink()
        self.assertTrue(self.ask("alpha")["allowed"])

    def test_identity_comes_from_the_environment(self):
        self.put("alpha", {"active": True})
        out = hardstops.evaluate_hardstops(
            WRITE, {"estop_path": str(self.estop), "env": {"HERMES_AGENT_PAUSE_DIR": str(self.dir), "HERMES_AGENT_ID": "Alpha"}}
        )
        self.assertEqual(out["code"], "AGENT_PAUSED")
        out = hardstops.evaluate_hardstops(
            WRITE, {"estop_path": str(self.estop), "env": {"HERMES_AGENT_PAUSE_DIR": str(self.dir)}}
        )
        self.assertTrue(out["allowed"], "no identity -> not paused individually")

    def test_corrupt_file_fails_closed_for_that_agent_only(self):
        self.put("alpha", "{not json")
        self.put("beta", {"active": "yes"})
        self.assertFalse(self.ask("alpha")["allowed"])
        self.assertFalse(self.ask("beta")["allowed"])
        self.assertTrue(self.ask("gamma")["allowed"])

    def test_expiry_and_inactive(self):
        self.put("alpha", {"active": True, "expires_at": "2026-01-01T00:00:00Z"})
        self.put("beta", {"active": False})
        self.put("gamma", {"active": True, "expires_at": "soon"})
        self.assertTrue(self.ask("alpha")["allowed"])
        self.assertTrue(self.ask("beta")["allowed"])
        self.assertFalse(self.ask("gamma")["allowed"])

    def test_runtime_marker_identity_and_underscore(self):
        self.put("claude-code", {"active": True})
        out = hardstops.evaluate_hardstops(WRITE, {"estop_path": str(self.estop), "env": {"HERMES_AGENT_PAUSE_DIR": str(self.dir), "CLAUDECODE": "1"}})
        self.assertEqual(out["code"], "AGENT_PAUSED")
        self.assertEqual(hardstops.normalize_agent_id("Claude_Code"), "claude-code")
        self.put("uuid1", {"active": True})
        env = {"HERMES_AGENT_PAUSE_DIR": str(self.dir), "HERMES_AGENT_ID": "main", "PAPERCLIP_AGENT_ID": "uuid1"}
        self.assertFalse(hardstops.evaluate_hardstops(WRITE, {"estop_path": str(self.estop), "env": env})["allowed"])

    def test_non_iso_expiry_stays_paused(self):
        self.put("alpha", {"active": True, "expires_at": "1"})
        self.put("beta", {"active": True, "expires_at": 4102444800000})
        self.assertFalse(self.ask("alpha")["allowed"])
        self.assertFalse(self.ask("beta")["allowed"])

    def test_path_shaped_names_collapse(self):
        self.assertEqual(hardstops.normalize_agent_id("../Victim"), "victim")
        self.assertFalse(hardstops.check_agent_pause("../../etc/passwd", self.dir)["blocked"])


class PrivacyFailsClosed(unittest.TestCase):
    """(b) a privacy-check error blocks: the Python approval filters treat an unavailable filter as a hit."""

    def check_module(self, relpath, name):
        mod = load(HERE / relpath, name)
        with mock.patch.dict(sys.modules, {"patient_filter": None}):  # `import patient_filter` now raises ImportError
            self.assertEqual(mod._patient_identifier_hit("ordinary harmless text"), "patient_filter_unavailable")
        with mock.patch.dict(sys.modules, {"patient_filter": mock.Mock(check_patient_data=mock.Mock(side_effect=RuntimeError("boom")))}):
            self.assertEqual(mod._patient_identifier_hit("ordinary harmless text"), "patient_filter_unavailable")
        with mock.patch.dict(sys.modules, {"patient_filter": mock.Mock(check_patient_data=mock.Mock(return_value={"blocked": False}))}):
            self.assertIsNone(mod._patient_identifier_hit("ordinary harmless text"), "a working filter that finds nothing allows")

    def test_sync_cloud_fast(self):
        self.check_module("sync_cloud_fast.py", "sync_cloud_fast_under_test")

    def test_approve_cloud(self):
        self.check_module("hermes-pc-control/_approve-cloud.py", "approve_cloud_under_test")


if __name__ == "__main__":
    unittest.main()
