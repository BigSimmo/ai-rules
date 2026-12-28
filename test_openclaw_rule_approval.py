from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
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

    def test_reviewed_core_keeps_the_explicit_revision_and_returns_bytes(self):
        self.assertEqual(approval.reviewed_core("196", COMMIT), CORE)
        for invalid_commit in ("e" * 40, None):
            with self.subTest(commit=invalid_commit):
                with self.assertRaisesRegex(approval.Blocked, "approved commit"):
                    approval.reviewed_core("196", invalid_commit)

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

    def test_preview_emits_exact_reply_and_native_short_reply_checks_both_modes(self):
        stdout = StringIO()
        args = ["approval", "--preview-pr", "196", "--before", str(self.before),
                "--candidate", str(self.candidate)]
        with patch("sys.argv", args), redirect_stdout(stdout):
            self.assertEqual(approval.main(), 0)
        text = stdout.getvalue().removesuffix("\n")
        self.assertRegex(text, r"^Approve OpenClaw rules PR #196 [a-f0-9]{64}$")
        self.verify.assert_not_called()
        self.source(text)
        checked = self.check()
        self.assertEqual(checked["result"], "evidence-verified")
        self.assertEqual(self.check(for_apply=True), {**checked, "result": "write-scope-verified"})
        self.assertEqual(self.verify.call_count, 2)

    def test_short_reply_rejects_wrong_hash_or_changed_staged_bytes(self):
        text = approval.preview("196", self.before, self.candidate)
        self.source(text.rsplit(" ", 1)[0] + " " + "0" * 64)
        with self.assertRaisesRegex(approval.Blocked, "digest does not match"):
            self.check(for_apply=True)
        self.source(text)
        for path, revision in ((self.before, PREFIX + b"Other old rule\r\n" + SUFFIX),
                               (self.candidate, PREFIX + CORE + SUFFIX)):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(revision)
                with self.assertRaisesRegex(approval.Blocked, "digest does not match"):
                    self.check(for_apply=True)
                path.write_bytes(original)

    def test_short_reply_scope_includes_release_target_and_file_hashes(self):
        scope = ("196", COMMIT, "a" * 64, "b" * 64)
        original = approval.approval_digest(*scope)
        for index, change in enumerate(("197", "e" * 40, "c" * 64, "d" * 64)):
            changed = list(scope)
            changed[index] = change
            self.assertNotEqual(approval.approval_digest(*changed), original)
        for field in ("APPROVAL_DOMAIN", "REPO", "TARGET"):
            with patch.object(approval, field, "different"):
                self.assertNotEqual(approval.approval_digest(*scope), original)

    def test_preview_requires_changed_candidate_and_pr_merged_into_main(self):
        self.github["state"] = "OPEN"
        with self.assertRaisesRegex(approval.Blocked, "merged into main"):
            approval.preview("196", self.before, self.candidate)
        self.github["state"] = "MERGED"
        self.github["baseRefName"] = "other"
        with self.assertRaisesRegex(approval.Blocked, "merged into main"):
            approval.preview("196", self.before, self.candidate)
        with self.assertRaisesRegex(approval.Blocked, "identical"):
            approval.preview("196", self.before, self.before)
        with self.assertRaisesRegex(approval.Blocked, "PR number"):
            approval.preview("--help", self.before, self.candidate)

    def test_short_reply_still_requires_native_source_and_originating_chat(self):
        text = approval.preview("196", self.before, self.candidate)
        for invalid in ("Approved", f"Quoted: {text}", f"{text}\nAdditional scope", text[:-1]):
            with self.subTest(invalid=invalid):
                self.source(invalid)
                with self.assertRaisesRegex(approval.Blocked, "exact PR, commit and OpenClaw managed block"):
                    self.check(for_apply=True)
        self.source(text)
        self.verify.side_effect = ValueError("native user turn unavailable")
        with self.assertRaisesRegex(ValueError, "native user turn unavailable"):
            self.check(for_apply=True)

        stderr = StringIO()
        args = ["approval", "--for-apply", "--session-id", "a", "--turn-id", "b", "--text-sha256", "c",
                "--before", str(self.before), "--candidate", str(self.candidate)]
        self.verify.reset_mock()
        with patch("sys.argv", args), patch.dict(approval.os.environ, CODEX_THREAD_ID="wrong"), redirect_stderr(stderr):
            self.assertEqual(approval.main(), 1)
        self.assertIn("run from the Codex chat", stderr.getvalue())
        self.verify.assert_not_called()


if __name__ == "__main__":
    unittest.main()
