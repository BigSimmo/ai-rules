import json
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch

from approval_provenance import Evidence
import openclaw_rule_approval as approval


COMMIT = "f" * 40
TEXT = f"I approve applying PR #196, commit {COMMIT}, to the managed rules block only in {approval.TARGET}."
REFERENCE = {"sessionId": "a", "turnId": "b", "textSha256": "c"}
PREFIX = b"Local notes\r\n<!-- BEGIN:josh-hermes-shared-core -->\r\n"
SUFFIX = b"<!-- END:josh-hermes-shared-core -->\r\nLocal notes continued\r\n"
CORE = b"Reviewed rule\n"


class RuleApprovalTests(unittest.TestCase):
    def setUp(self):
        staging = self.enterContext(tempfile.TemporaryDirectory())
        self.before = Path(staging, "before.md")
        self.candidate = Path(staging, "candidate.md")
        self.before.write_bytes(PREFIX + b"Old rule\r\n" + SUFFIX)
        self.candidate.write_bytes(PREFIX + b"Reviewed rule\r\n" + SUFFIX)
        self.verify = self.enterContext(patch.object(approval, "verify"))
        self.source(TEXT)
        self.run = self.enterContext(patch.object(approval.subprocess, "run"))
        self.github = {"state": "MERGED", "baseRefName": "main", "mergeCommit": {"oid": COMMIT}}
        self.run.side_effect = self.read_only_command

    def source(self, text):
        self.verify.return_value = Evidence("a", "b", None, "2026-12-04T22:46:31Z", "c", 1, text)

    def read_only_command(self, argv, **kwargs):
        if argv == ["gh", "pr", "view", "196", "-R", approval.REPO,
                    "--json", "state,baseRefName,mergeCommit"]:
            return CompletedProcess(argv, 0, json.dumps(self.github).encode())
        self.assertEqual(argv, ["git", "--no-replace-objects", "show", f"{COMMIT}:core.md"])
        return CompletedProcess(argv, 0, CORE)

    def check(self, *, for_apply=False):
        return approval.check(REFERENCE, self.before, self.candidate, for_apply=for_apply)

    def test_valid_turn_and_staged_crlf_candidate(self):
        before = self.before.read_bytes()
        candidate = self.candidate.read_bytes()
        receipt = self.check()
        self.verify.assert_called_once_with(REFERENCE, allow_steered_turn=True, allow_openclaw_environment=True)
        self.assertEqual(receipt["result"], "evidence-verified")
        self.assertEqual(receipt["mergeCommit"], COMMIT)
        self.assertEqual(receipt["beforeSha256"], approval.sha256(before).hexdigest())
        self.assertEqual(receipt["candidateSha256"], approval.sha256(candidate).hexdigest())
        self.assertEqual(receipt["managedCoreSha256"], approval.sha256(CORE).hexdigest())
        self.assertNotIn(TEXT, json.dumps(receipt))
        self.assertEqual(self.before.read_bytes(), before)
        self.assertEqual(self.candidate.read_bytes(), candidate)

    def test_rejects_missing_native_evidence_and_extra_or_different_scope(self):
        for text in (f"Quoted approval: {TEXT}", TEXT + "\nAnother request", TEXT + "\n\n",
                     TEXT + "\r", TEXT + " \n", TEXT + "\r\n\n", TEXT.replace("SOUL.md", "AGENTS.md")):
            with self.subTest(text=text):
                self.source(text)
                with self.assertRaisesRegex(approval.Blocked, "exact PR, commit and OpenClaw managed block"):
                    self.check()
        self.verify.side_effect = ValueError("unsupported or delegated provenance")
        with self.assertRaisesRegex(ValueError, "delegated provenance"):
            self.check()
        self.run.assert_not_called()

    def test_rejects_changes_outside_block_and_ambiguous_markers(self):
        candidate = self.candidate.read_bytes()
        for change, expected in ((candidate + b"extra\n", "outside the managed block"),
                                 (candidate + candidate, "one exact managed rules block")):
            with self.subTest(expected=expected):
                self.candidate.write_bytes(change)
                with self.assertRaisesRegex(approval.Blocked, expected):
                    self.check()
        self.run.assert_not_called()

    def test_rejects_unreviewed_commit_and_unreviewed_core(self):
        self.github["mergeCommit"] = {"oid": "e" * 40}
        with self.assertRaisesRegex(approval.Blocked, "approved commit"):
            self.check()
        self.github["mergeCommit"] = {"oid": COMMIT}
        self.candidate.write_bytes(PREFIX + b"Unreviewed rule\r\n" + SUFFIX)
        with self.assertRaisesRegex(approval.Blocked, "differs from the merged core"):
            self.check()

    def test_live_scope_requires_and_matches_both_hashes(self):
        with self.assertRaisesRegex(approval.Blocked, "both file hashes"):
            self.check(for_apply=True)
        before_hash = approval.sha256(self.before.read_bytes()).hexdigest()
        after_hash = approval.sha256(self.candidate.read_bytes()).hexdigest()
        message = TEXT[:-1] + f", from SHA-256 {before_hash} to {after_hash}."
        for ending in ("", "\n", "\r\n"):
            with self.subTest(ending=ending):
                self.source(message + ending)
                self.assertEqual(self.check(for_apply=True)["result"], "write-scope-verified")
        self.candidate.write_bytes(PREFIX + CORE + SUFFIX)
        with self.assertRaisesRegex(approval.Blocked, "differ from the approved hashes"):
            self.check(for_apply=True)

    def test_merged_pr_mode_verifies_merged_main_and_rejects_bad_scope(self):
        self.verify.side_effect = AssertionError("merged-PR mode must not require Codex turn provenance")
        receipt = approval.check_merged_pr(196, COMMIT, self.before, self.candidate, for_apply=True)
        self.assertEqual(receipt["result"], "write-scope-verified")
        self.assertEqual(receipt["mode"], "merged-pr")
        self.assertEqual(receipt["pullRequest"], 196)
        self.assertEqual(receipt["mergeCommit"], COMMIT)
        with self.assertRaisesRegex(approval.Blocked, "pull request"):
            approval.check_merged_pr(0, COMMIT, self.before, self.candidate)
        with self.assertRaisesRegex(approval.Blocked, "commit SHA"):
            approval.check_merged_pr(196, "bad", self.before, self.candidate)
        self.github["baseRefName"] = "other"
        with self.assertRaisesRegex(approval.Blocked, "merged into main"):
            approval.check_merged_pr(196, COMMIT, self.before, self.candidate)
        self.github["baseRefName"] = "main"
        with self.assertRaisesRegex(approval.Blocked, "identical to the preimage"):
            approval.check_merged_pr(196, COMMIT, self.before, self.before, for_apply=True)

    def test_main_rejects_mixed_or_incomplete_mode_flags(self):
        import io
        from contextlib import redirect_stderr
        common = ["--before", str(self.before), "--candidate", str(self.candidate)]
        for argv in (
            ["--pr", "196", *common],
            ["--pr", "196", "--commit", COMMIT, "--session-id", "a", "--turn-id", "b", "--text-sha256", "c", *common],
            common,
        ):
            with self.subTest(argv=argv), \
                 patch("sys.argv", ["openclaw_rule_approval.py", *argv]), \
                 redirect_stderr(io.StringIO()):
                self.assertEqual(approval.main(), 1)


if __name__ == "__main__":
    unittest.main()
