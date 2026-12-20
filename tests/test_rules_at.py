import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import rules_at  # noqa: E402


def git(repo, *a, env=None):
    return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, check=True,
                          env={**os.environ, **(env or {})}).stdout


def commit(repo, msg, when):
    env = {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", msg, env=env)


class RulesAtTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.repo = Path(self.tmp.name)
        git(r, "init", "-q", "-b", "main")
        (r / "global-rules.md").write_text("v1\n")
        (r / "skills").mkdir()
        (r / "skills/a.md").write_text("a1\n")
        (r / "other.txt").write_text("o1\n")
        commit(r, "one", "2026-12-14T10:00:00+08:00")
        (r / "global-rules.md").write_text("v2\n")
        (r / "skills/b.md").write_text("b\n")
        (r / "other.txt").write_text("o2\n")
        commit(r, "two", "2026-12-16T10:00:00+08:00")
        (r / "skills/a.md").unlink()
        commit(r, "three", "2026-12-18T10:00:00+08:00")

    def tearDown(self):
        self.tmp.cleanup()

    def test_dry_run_lists_only_rule_files_and_changes_nothing(self):
        head = git(self.repo, "rev-parse", "HEAD")
        rc = rules_at.main(["2026-12-15", "--repo", str(self.repo)])
        self.assertEqual(rc, 0)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.repo, "branch", "--show-current").strip(), "main")
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_perth_time_boundary(self):
        # 2026-12-16 09:00 Perth is before commit two (10:00 Perth)
        rev, _ = rules_at.resolve_rev(self.repo, "2026-12-16 09:00")
        self.assertEqual(git(self.repo, "log", "-1", "--format=%s", rev).strip(), "one")
        rev, _ = rules_at.resolve_rev(self.repo, "2026-12-16 11:00")
        self.assertEqual(git(self.repo, "log", "-1", "--format=%s", rev).strip(), "two")

    def test_branch_restores_and_stages_without_commit_or_main_change(self):
        rc = rules_at.main(["2026-12-15", "--branch", "revert-x", "--repo", str(self.repo)])
        self.assertEqual(rc, 0)
        r = self.repo
        self.assertEqual(git(r, "branch", "--show-current").strip(), "revert-x")
        self.assertEqual((r / "global-rules.md").read_text(), "v1\n")
        self.assertTrue((r / "skills/a.md").exists())      # restored
        self.assertFalse((r / "skills/b.md").exists())     # added later, removed
        self.assertEqual((r / "other.txt").read_text(), "o2\n")  # not a rule file
        self.assertEqual(git(r, "rev-parse", "main"), git(r, "rev-parse", "HEAD"))  # no commit made
        self.assertIn("global-rules.md", git(r, "diff", "--cached", "--name-only"))

    def test_refuses_main_dirty_and_existing(self):
        r = str(self.repo)
        self.assertEqual(rules_at.main(["2026-12-15", "--branch", "main", "--repo", r]), 2)
        (self.repo / "global-rules.md").write_text("dirty\n")
        self.assertEqual(rules_at.main(["2026-12-15", "--branch", "n1", "--repo", r]), 2)
        git(self.repo, "checkout", "--", "global-rules.md")
        git(self.repo, "branch", "taken")
        self.assertEqual(rules_at.main(["2026-12-15", "--branch", "taken", "--repo", r]), 2)

    def test_refuses_untracked_or_ignored_files_at_restore_paths(self):
        r = self.repo
        (r / "skills/a.md").write_text("new work\n")  # recreated locally, untracked
        self.assertEqual(rules_at.main(["2026-12-15", "--branch", "u1", "--repo", str(r)]), 2)
        self.assertEqual((r / "skills/a.md").read_text(), "new work\n")
        self.assertEqual(git(r, "branch", "--show-current").strip(), "main")
        self.assertEqual(git(r, "branch", "--list", "u1").strip(), "")
        (r / ".gitignore").write_text("skills/a.md\n")  # ignored variant
        self.assertEqual(rules_at.main(["2026-12-15", "--branch", "u2", "--repo", str(r)]), 2)
        self.assertEqual((r / "skills/a.md").read_text(), "new work\n")

    def test_commit_rev_and_bad_input(self):
        first = git(self.repo, "rev-list", "--max-parents=0", "HEAD").strip()
        self.assertEqual(rules_at.main([first[:10], "--repo", str(self.repo)]), 0)
        self.assertEqual(rules_at.main(["nonsense", "--repo", str(self.repo)]), 2)
        self.assertEqual(rules_at.main(["2026-12-01", "--repo", str(self.repo)]), 2)


if __name__ == "__main__":
    unittest.main()
