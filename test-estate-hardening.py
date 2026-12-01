"""Regression tests for supermemory_hook.py Antigravity state pruning and Grok grok_bot fallback."""
import importlib.util
import os
import pathlib
import tempfile
import time
import unittest
from unittest.mock import patch

HOOK_PATH = pathlib.Path(__file__).with_name("hooks-src") / "supermemory_hook.py"
SPEC = importlib.util.spec_from_file_location("supermemory_hook_mod", HOOK_PATH)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class SupermemoryHookHardeningTests(unittest.TestCase):
    def test_grok_resolve_scope_falls_back_to_grok_bot_outside_mapped_repos(self):
        with tempfile.TemporaryDirectory() as tmp:
            ns, _, _ = MOD.resolve_scope(None, client="grok")
            self.assertEqual(ns, "grok_bot")

            ns_home, _, _ = MOD.resolve_scope(str(pathlib.Path.home()), client="grok")
            self.assertEqual(ns_home, "grok_bot")

            ns_unmapped, _, _ = MOD.resolve_scope(tmp, client="grok")
            self.assertEqual(ns_unmapped, "grok_bot")

            # Antigravity still keeps codex_continuity as its resolve_scope primary fallback
            ns_agy, _, _ = MOD.resolve_scope(tmp, client="antigravity")
            self.assertEqual(ns_agy, "codex_continuity")

    def test_grok_resolve_scope_keeps_mapped_project_space(self):
        with patch.object(MOD, "_git_output", side_effect=lambda cwd, args: "/repo" if args[0] == "rev-parse" else "https://github.com/BigSimmo/Ward-Flow.git"):
            ns, display, _ = MOD.resolve_scope("/some/path", client="grok")
            self.assertEqual(ns, "wardflow_design")
            self.assertEqual(display, "Ward-Flow")

    def test_antigravity_session_start_prunes_old_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = pathlib.Path(tmp)
            stale = state_dir / "old_session.json"
            fresh = state_dir / "new_session.json"
            stale.write_text("{}", encoding="utf-8")
            fresh.write_text("{}", encoding="utf-8")
            old_ts = time.time() - (10 * 86400)
            os.utime(stale, (old_ts, old_ts))

            with patch.object(MOD, "_state_dir_for", return_value=state_dir), \
                 patch.object(MOD, "load_api_key", return_value=None):
                MOD.handle_session_start({"conversationId": "c1"}, client="antigravity")

            self.assertFalse(stale.exists())
            self.assertTrue(fresh.exists())


if __name__ == "__main__":
    unittest.main()
