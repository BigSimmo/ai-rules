import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import importlib.util  # noqa: E402

spec = importlib.util.spec_from_file_location("generate_handbook", ROOT / "scripts" / "generate-handbook.py")
gh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gh)


class GenerateHandbookTest(unittest.TestCase):
    def test_check_passes_on_committed_handbook(self):
        self.assertEqual(gh.main(["--check"]), 0)

    def test_stale_block_detected(self):
        cur = gh.HANDBOOK.read_text(encoding="utf-8")
        self.assertEqual(gh.apply(cur, gh.build()), cur)
        stale = cur.replace("### Core facts", "### Core facts (edited)")
        self.assertNotEqual(gh.apply(stale, gh.build()), stale)

    def test_block_contains_every_source(self):
        b = gh.build()
        for needle in ("Global rules core", "Core facts", "Shared skills", "Agent roster", "rules_at.py", "`route-a-task`"):
            self.assertIn(needle, b)

    def test_appends_when_markers_missing(self):
        out = gh.apply("# x\n", gh.build())
        self.assertTrue(out.startswith("# x\n") and gh.BEGIN in out and gh.END in out)


if __name__ == "__main__":
    unittest.main()
