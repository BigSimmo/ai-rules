#!/usr/bin/env python3
"""Offline tests for check-stale-docs.py."""
import subprocess, sys, tempfile, unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("check-stale-docs.py")


class StaleDocsTest(unittest.TestCase):
    def test_skips_worktree_and_claude_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            for folder in ("docs", ".worktrees/x", ".claude/worktrees/y"):
                target = Path(tmp, folder)
                target.mkdir(parents=True)
                (target / "a.md").write_text("Checked 1 Jan 2000\n", encoding="utf-8")
            out = subprocess.run([sys.executable, str(SCRIPT), tmp], capture_output=True, text=True, check=True).stdout
            self.assertIn("1 possible stale item(s)", out)
            self.assertNotIn(".worktrees", out)
            self.assertNotIn(".claude", out)


if __name__ == "__main__":
    unittest.main()
