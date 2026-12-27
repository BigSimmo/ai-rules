"""Inert native hook failure cases. Never import the installed memory runtime."""
from pathlib import Path
import io
import json
import runpy
import sys
import types
import unittest
from unittest.mock import patch

HOOK = Path(__file__).resolve().parents[2] / "native-memory-hook.py"


def run_hook(runtime, stdin=b'{"text":"synthetic marker"}'):
    output = io.StringIO()
    with patch.dict(sys.modules, {"memory_ops": runtime}), patch.object(sys, "path", list(sys.path)), \
            patch.object(sys, "stdout", output), patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(stdin))):
        runpy.run_path(str(HOOK))
    return output.getvalue()


def fake_runtime(rewrite):
    module = types.ModuleType("memory_ops")
    module.native_hook_arguments = rewrite
    return module


class ImportFailureTests(unittest.TestCase):
    def assert_denied(self, text):
        decision = json.loads(text)["hookSpecificOutput"]
        self.assertEqual(decision["permissionDecision"], "deny")
        self.assertNotIn("updatedInput", decision)
        self.assertNotIn("synthetic marker", text)

    def test_missing_runtime_denies_without_echoing_input(self):
        # None in sys.modules makes `import memory_ops` raise ImportError.
        self.assert_denied(run_hook(None))

    def test_runtime_exit_during_call_denies(self):
        def leave(_payload):
            raise SystemExit(0)
        self.assert_denied(run_hook(fake_runtime(leave)))

    def test_unencodable_rewrite_denies(self):
        self.assert_denied(run_hook(fake_runtime(lambda _payload: {"text": object()})))

    def test_oversize_input_denies_before_runtime(self):
        calls = []
        self.assert_denied(run_hook(fake_runtime(calls.append), stdin=b" " * 65537))
        self.assertEqual(calls, [])

    def test_verified_rewrite_is_allowed(self):
        # Control case: the harness can observe an allow, so the denials above are meaningful.
        decision = json.loads(run_hook(fake_runtime(lambda payload: {"text": "rewritten"})))["hookSpecificOutput"]
        self.assertEqual(decision["permissionDecision"], "allow")
        self.assertEqual(decision["updatedInput"], {"text": "rewritten"})


if __name__ == "__main__":
    unittest.main()
