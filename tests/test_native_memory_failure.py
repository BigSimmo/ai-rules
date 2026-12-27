"""Inert native hook failure cases. Never import the installed memory runtime."""
from pathlib import Path
import io
import json
import runpy
import sys
import unittest
from unittest.mock import patch

HOOK = Path(__file__).resolve().parents[1] / "native-memory-hook.py"


class ImportFailureTests(unittest.TestCase):
    def test_missing_runtime_denies_without_echoing_input(self):
        output = io.StringIO()
        with patch.dict(sys.modules, {"memory_ops": None}), patch.object(sys, "path", list(sys.path)), \
                patch.object(sys, "stdout", output), patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(b'{"text":"synthetic marker"}'))):
            runpy.run_path(str(HOOK))
        decision = json.loads(output.getvalue())["hookSpecificOutput"]
        self.assertEqual(decision["permissionDecision"], "deny")
        self.assertNotIn("synthetic marker", output.getvalue())


if __name__ == "__main__":
    unittest.main()
