#!/usr/bin/env python3
"""Unit tests for scripts/audit-armed-prs.py (L6-02 / L6-11)."""

from __future__ import annotations

import importlib.util
import io
import json
import pathlib
import subprocess
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent
SCRIPT_PATH = ROOT / "scripts" / "audit-armed-prs.py"

spec = importlib.util.spec_from_file_location("audit_armed_prs", SCRIPT_PATH)
assert spec and spec.loader
audit_armed_prs = importlib.util.module_from_spec(spec)
import sys
sys.modules[spec.name] = audit_armed_prs
spec.loader.exec_module(audit_armed_prs)


class AuditArmedPRsTests(unittest.TestCase):
    def test_detects_armed_and_failing_prs_read_only(self) -> None:
        calls: list[list[str]] = []

        def fake_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
            calls.append(cmd)
            repo = cmd[cmd.index("-R") + 1]
            if repo == "BigSimmo/PsychSift":
                payload = [
                    {
                        "number": 3966,
                        "title": "Bump foo",
                        "url": "https://github.com/BigSimmo/PsychSift/pull/3966",
                        "headRefName": "dependabot/npm/foo",
                        "isDraft": False,
                        "author": {"login": "app/dependabot"},
                        "autoMergeRequest": {
                            "enabledAt": "2026-12-07T01:00:00Z",
                            "enabledBy": {"login": "github-actions"},
                            "mergeMethod": "SQUASH",
                        },
                        "statusCheckRollup": [{"conclusion": "FAILURE"}],
                    },
                    {
                        "number": 3957,
                        "title": "Draft PR",
                        "url": "https://github.com/BigSimmo/PsychSift/pull/3957",
                        "headRefName": "feat/x",
                        "isDraft": True,
                        "author": {"login": "BigSimmo"},
                        "autoMergeRequest": None,
                        "statusCheckRollup": [{"conclusion": "SUCCESS"}],
                    },
                ]
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")
            if repo == "BigSimmo/Ward-Flow":
                payload = [
                    {
                        "number": 1817,
                        "title": "Page-size budgets",
                        "url": "https://github.com/BigSimmo/Ward-Flow/pull/1817",
                        "headRefName": "claude/project-thread-y8voe9",
                        "isDraft": False,
                        "author": {"login": "BigSimmo"},
                        "autoMergeRequest": {
                            "enabledAt": "2026-12-07T21:23:37Z",
                            "enabledBy": {"login": "BigSimmo"},
                            "mergeMethod": "MERGE",
                        },
                        "statusCheckRollup": [{"state": "SUCCESS"}],
                    }
                ]
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")

        repos = [
            ("BigSimmo/PsychSift", "deploying"),
            ("BigSimmo/Ward-Flow", "deploying"),
            ("BigSimmo/ai-rules", "mixed-gated"),
        ]
        report = audit_armed_prs.audit_repos(repos, runner=fake_runner)

        self.assertEqual(report["armed_count"], 2)
        self.assertEqual([p["number"] for p in report["armed_prs"]], [3966, 1817])
        self.assertEqual(report["errors"], [])

        # Strictly read-only: every command must be `gh pr list`
        for cmd in calls:
            self.assertEqual(cmd[:3], ["gh", "pr", "list"])
            self.assertNotIn("merge", cmd)

        digest = audit_armed_prs.format_digest(report)
        self.assertIn("armed PRs: 2 (PsychSift#3966, Ward-Flow#1817)", digest)
        self.assertIn("PsychSift [deploying]: open=2 failing=1 armed=1", digest)
        self.assertIn("Ward-Flow [deploying]: open=1 failing=0 armed=1", digest)

    def test_handles_gh_error_gracefully(self) -> None:
        def fake_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="GraphQL: Could not resolve to a Repository")

        report = audit_armed_prs.audit_repos([("BigSimmo/missing-repo", "non-deploying")], runner=fake_runner)
        self.assertEqual(report["armed_count"], 0)
        self.assertEqual(report["errors"], ["BigSimmo/missing-repo"])
        self.assertIn("ERROR", audit_armed_prs.format_digest(report))

    def test_fail_on_armed_exit_code(self) -> None:
        sample_report = {
            "armed_count": 1,
            "armed_prs": [
                {
                    "repo": "BigSimmo/PsychSift",
                    "policy": "deploying",
                    "number": 3966,
                    "title": "Bump",
                    "url": "https://example/3966",
                    "head_ref": "dep",
                    "author": "dependabot",
                    "enabled_at": "2026-12-07T00:00:00Z",
                    "enabled_by": "bot",
                    "merge_method": "SQUASH",
                    "is_draft": False,
                }
            ],
            "repos": [
                {
                    "repo": "BigSimmo/PsychSift",
                    "policy": "deploying",
                    "open_count": 1,
                    "failing_count": 0,
                    "armed_count": 1,
                    "error": None,
                }
            ],
            "errors": [],
        }
        buf = io.StringIO()
        with mock.patch.object(audit_armed_prs, "audit_repos", return_value=sample_report):
            with redirect_stdout(buf):
                rc = audit_armed_prs.main(["--json", "--fail-on-armed"])
        self.assertEqual(rc, 2)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["armed_count"], 1)

    def test_scan_error_and_whitespace_stderr_return_nonzero(self) -> None:
        def fake_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="   \n  ")

        report = audit_armed_prs.audit_repos([("BigSimmo/PsychSift", "deploying")], runner=fake_runner)
        self.assertEqual(report["errors"], ["BigSimmo/PsychSift"])
        self.assertIn("gh exited 1", report["repos"][0]["error"])

        buf = io.StringIO()
        with mock.patch.object(audit_armed_prs, "audit_repos", return_value=report):
            with redirect_stdout(buf):
                rc_default = audit_armed_prs.main([])
                rc_strict = audit_armed_prs.main(["--fail-on-armed"])
        self.assertEqual(rc_default, 1)
        self.assertEqual(rc_strict, 1)

    def test_reports_truncation_error_when_limit_reached(self) -> None:
        limit = audit_armed_prs.PR_LIST_LIMIT
        fake_prs = [{"number": i, "title": f"PR {i}", "url": "", "headRefName": "b", "isDraft": False, "author": None, "autoMergeRequest": None, "statusCheckRollup": []} for i in range(limit)]

        def fake_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(fake_prs), stderr="")

        report = audit_armed_prs.audit_repos([("BigSimmo/PsychSift", "deploying")], runner=fake_runner)
        self.assertEqual(report["errors"], ["BigSimmo/PsychSift"])
        self.assertIn("incomplete audit", report["repos"][0]["error"])


if __name__ == "__main__":
    unittest.main()
