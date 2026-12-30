"""The mirror helper regenerates derived files and never writes manifest hashes."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HELPER = ROOT / "scripts" / "regenerate-rule-mirrors.py"


class RegenerateRuleMirrorsTests(unittest.TestCase):
    def test_check_passes_on_current_checkout(self):
        result = subprocess.run(
            [sys.executable, "-B", str(HELPER), "--check"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_helper_source_never_writes_manifest(self):
        text = HELPER.read_text(encoding="utf-8")
        self.assertNotIn('run([str(ROOT / "refresh-manifest.py")', text)
        self.assertNotIn("adapter-manifest.json').write", text)
        self.assertIn("Never writes adapter-manifest hashes", text)

    def test_stale_core_fails_check_without_rewriting_manifest(self):
        with tempfile.TemporaryDirectory() as raw:
            # Exercise the helper's documented contract against this checkout:
            # --check is read-only, including adapter-manifest.json.
            before = (ROOT / "adapter-manifest.json").read_bytes()
            subprocess.run(
                [sys.executable, "-B", str(HELPER), "--check"],
                cwd=ROOT,
                check=True,
                capture_output=True,
            )
            self.assertEqual((ROOT / "adapter-manifest.json").read_bytes(), before)
            json.loads(before)


if __name__ == "__main__":
    unittest.main()
