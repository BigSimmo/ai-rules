"""Tests for check_public_hosts.py (B2 F52, JOSA-1012). Made-up host names only."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_public_hosts as c  # noqa: E402

DOMAIN = "example-private.test"


class CountTests(unittest.TestCase):
    def test_counts_subdomains_and_ignores_plain_words(self):
        text = f"see https://api.{DOMAIN}/x and mail.{DOMAIN} but not {DOMAIN}-like words"
        self.assertEqual(c.count_hosts(text, DOMAIN), 2)

    def test_uppercase_counts(self):
        self.assertEqual(c.count_hosts(f"API.{DOMAIN.upper()}", DOMAIN), 1)


class CheckTests(unittest.TestCase):
    def run_check(self, files, allow):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for name, body in files.items():
                p = root / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(body, encoding="utf-8")
            return c.check(root, list(files), {"domain": DOMAIN, "files": allow})

    def test_clean_repo_passes(self):
        self.assertEqual(self.run_check({"a.md": "nothing here"}, {}), [])

    def test_new_file_with_host_fails(self):
        bad = self.run_check({"new.md": f"go to x.{DOMAIN}"}, {})
        self.assertEqual(len(bad), 1)
        self.assertIn("new.md", bad[0])

    def test_allowlisted_file_within_count_passes(self):
        self.assertEqual(self.run_check({"old.md": f"a.{DOMAIN} b.{DOMAIN}"}, {"old.md": 2}), [])

    def test_allowlisted_file_growing_fails(self):
        bad = self.run_check({"old.md": f"a.{DOMAIN} b.{DOMAIN} c.{DOMAIN}"}, {"old.md": 2})
        self.assertEqual(len(bad), 1)
        self.assertIn("3 > 2", bad[0])

    def test_binary_or_missing_file_is_skipped(self):
        self.assertEqual(self.run_check({"x.bin": "\x00\x01"}, {}), [])


class RepoTests(unittest.TestCase):
    def test_real_allowlist_matches_current_tree(self):
        root = Path(__file__).resolve().parent.parent
        cfg = json.loads((root / "scripts" / "public-hosts-allowlist.json").read_text(encoding="utf-8"))
        files = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True).stdout.splitlines()
        self.assertEqual(c.check(root, files, cfg), [])


if __name__ == "__main__":
    unittest.main()
