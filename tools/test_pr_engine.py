#!/usr/bin/env python3
"""Unit tests for tools/pr_engine.py (zero network/live GitHub dependency)."""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import urllib.request

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import pr_engine  # noqa: E402


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return proc.stdout.strip()


def _create_bare_origin_with_pr(tmp: Path, *, repo_name: str = "PsychSift", conflict: bool = False) -> tuple[Path, Path, str, str]:
    """Create a bare origin repo and a local clone with main + feature branch."""
    bare = tmp / "BigSimmo" / f"{repo_name}.git"
    bare.parent.mkdir(parents=True, exist_ok=True)
    work = tmp / f"seed_{repo_name}"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
    subprocess.run(["git", "clone", str(bare), str(work)], check=True, capture_output=True)
    _git(work, "config", "user.name", "Seed")
    _git(work, "config", "user.email", "seed@example.com")
    _git(work, "checkout", "-b", "main")
    (work / "app.txt").write_text("line1\nline2\n", encoding="utf-8")
    _git(work, "add", "app.txt")
    _git(work, "commit", "-m", "init main")
    _git(work, "push", "-u", "origin", "main")

    # Feature branch from initial main
    _git(work, "checkout", "-b", "feat/pr-10")
    if conflict:
        (work / "app.txt").write_text("feature line1\nline2\n", encoding="utf-8")
    else:
        (work / "feat.txt").write_text("feature only\n", encoding="utf-8")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "feature commit")
    head_sha = _git(work, "rev-parse", "HEAD")
    _git(work, "push", "-u", "origin", "feat/pr-10")
    # Also create refs/pull/10/head in bare repo to mimic GitHub
    _git(bare, "update-ref", "refs/pull/10/head", head_sha)

    # Advance main
    _git(work, "checkout", "main")
    if conflict:
        (work / "app.txt").write_text("main modified line1\nline2\n", encoding="utf-8")
    else:
        (work / "main_only.txt").write_text("main update\n", encoding="utf-8")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "advance main")
    base_sha = _git(work, "rev-parse", "HEAD")
    _git(work, "push", "origin", "main")

    return bare, work, base_sha, head_sha


class FakeGitHubClient(pr_engine.GitHubClient):
    """In-memory programmable GitHubClient fake for unit tests."""

    def __init__(self, *, mode: str = "gh") -> None:
        super().__init__(gh_bin="gh" if mode == "gh" else None, token="gho_" + "test_secret_token_1234567890", env={})
        self._mode = mode
        self.graphql_calls: list[tuple[str, dict]] = []
        self.rest_calls: list[tuple[str, str, dict | None]] = []
        self.rerun_calls: list[tuple[str, str, int]] = []
        self.merge_calls: list[dict] = []
        self.graphql_handler = None
        self.rest_handler = None
        self.merge_handler = None

    def graphql(self, query: str, variables=None, *, timeout: int = 45):
        vars_dict = dict(variables or {})
        self.graphql_calls.append((query, vars_dict))
        if self.graphql_handler:
            return self.graphql_handler(query, vars_dict)
        raise AssertionError(f"Unhandled GraphQL query: {query[:80]}")

    def rest(self, method: str, path: str, *, payload=None, accept="application/vnd.github+json", raw_text=False, timeout=45):
        self.rest_calls.append((method, path, payload))
        if self.rest_handler:
            return self.rest_handler(method, path, payload, raw_text)
        if method == "GET" and path == "/user":
            return {"login": "BigSimmo", "id": 123456, "name": "Josh", "email": None}
        raise AssertionError(f"Unhandled REST call: {method} {path}")

    def failed_job_log(self, owner, repo, run_id, job_id):
        return self.rest("GET", f"/repos/{owner}/{repo}/actions/jobs/{job_id}/logs", raw_text=True)

    def rerun_failed_jobs(self, owner: str, repo: str, run_id: int):
        self.rerun_calls.append((owner, repo, run_id))
        return {"run_id": run_id, "method": self._mode, "status": "requested"}

    def merge_pr(self, owner: str, repo: str, pr_number: int, *, method: str, pr_node_id=None, head_sha=None, auto=False):
        rec = {
            "owner": owner,
            "repo": repo,
            "pr": pr_number,
            "method": method,
            "pr_node_id": pr_node_id,
            "head_sha": head_sha,
            "auto": auto,
        }
        self.merge_calls.append(rec)
        if self.merge_handler:
            return self.merge_handler(rec)
        return {"merged": not auto, "auto_merge_armed": auto, "merge_method": method, "backend": self._mode}


class AuthAndRedactionTests(unittest.TestCase):
    def test_diagnose_probes_exact_pr_with_configured_cli(self):
        runner = mock.Mock(return_value=pr_engine.ExecResult(0, "42\n", ""))
        client = pr_engine.GitHubClient(gh_bin="guarded-gh", env={}, runner=runner)

        self.assertEqual(client.resolve_mode(for_pr=("BigSimmo/ai-rules", 42)), "gh")
        self.assertEqual(client.mode, "gh")
        runner.assert_called_once_with(
            ["guarded-gh", "api", "-X", "GET", "/repos/BigSimmo/ai-rules/pulls/42", "--jq", ".number"],
            env={}, timeout=45, input_text=None,
        )

    def test_diagnose_fails_closed_when_pr_access_is_unverified(self):
        outcomes = (
            pr_engine.ExecResult(1, "42", "denied"),
            pr_engine.ExecResult(0, "43", ""),
            pr_engine.ExecResult(4, "", "gh-agent: denied; To get started with GitHub CLI, please run: gh auth login"),
            subprocess.TimeoutExpired("guarded-gh", 45),
            PermissionError(errno.EACCES, "denied"),
        )
        for outcome in outcomes:
            with self.subTest(outcome=outcome):
                runner = mock.Mock(side_effect=[outcome])
                http_requester = mock.Mock()
                client = pr_engine.GitHubClient(gh_bin="guarded-gh", env={}, runner=runner, http_requester=http_requester)
                with mock.patch.object(client, "_ensure_token_from_env_file") as load_token:
                    with self.assertRaisesRegex(pr_engine.PrEngineError, "could not verify read access"):
                        client.resolve_mode(for_pr=("BigSimmo/ai-rules", 42))
                    load_token.assert_not_called()
                self.assertIsNone(client._mode)
                self.assertEqual(runner.call_count, 1)
                http_requester.assert_not_called()

    def test_diagnose_preserves_explicit_https_when_cli_cannot_launch(self):
        for error in (FileNotFoundError(errno.ENOENT, "missing"), OSError(errno.ENOEXEC, "bad executable")):
            with self.subTest(error=error):
                runner = mock.Mock(side_effect=error)
                client = pr_engine.GitHubClient(gh_bin="missing-gh", env={"GH_TOKEN": "test"}, runner=runner)

                self.assertEqual(client.resolve_mode(for_pr=("BigSimmo/ai-rules", 42)), "https")
                runner.assert_called_once()

    def test_diagnose_preserves_env_file_https_when_native_gh_has_no_session(self):
        missing_session = pr_engine.ExecResult(4, "", "To get started with GitHub CLI, please run:  gh auth login\n")
        with tempfile.TemporaryDirectory() as td:
            env_file = Path(td) / ".env"
            env_file.write_text("GITHUB_TOKEN=test\n", encoding="utf-8")
            runner = mock.Mock(return_value=missing_session)
            client = pr_engine.GitHubClient(gh_bin="gh", env_file=env_file, env={}, runner=runner)

            self.assertEqual(client.resolve_mode(for_pr=("BigSimmo/ai-rules", 42)), "https")
            runner.assert_called_once()

    def test_diagnose_probes_even_with_a_token_or_cached_backend(self):
        for environment in ({"GH_TOKEN": "test"}, {"GITHUB_TOKEN": "test"}, {}):
            with self.subTest(environment=environment):
                runner = mock.Mock(side_effect=[pr_engine.ExecResult(1, "", "denied"), pr_engine.ExecResult(1, "", "denied")])
                client = pr_engine.GitHubClient(gh_bin="guarded-gh", env=environment, runner=runner)
                with self.assertRaisesRegex(pr_engine.PrEngineError, "could not verify read access"):
                    client.resolve_mode(for_pr=("BigSimmo/ai-rules", 42))
                if environment:
                    self.assertEqual(client.mode, "gh")
                else:
                    client._mode = "gh"
                with self.assertRaisesRegex(pr_engine.PrEngineError, "could not verify read access"):
                    client.resolve_mode(for_pr=("BigSimmo/ai-rules", 43))
                self.assertEqual(
                    [call.args[0][4] for call in runner.call_args_list],
                    ["/repos/BigSimmo/ai-rules/pulls/42", "/repos/BigSimmo/ai-rules/pulls/43"],
                )

    def test_diagnose_queries_pass_typed_variables_inline_to_the_guard(self):
        runner = mock.Mock(return_value=pr_engine.ExecResult(0, '{"data": {}}', ""))
        client = pr_engine.GitHubClient(gh_bin="guarded-gh", env={"GH_TOKEN": "test"}, runner=runner)
        variables = {"owner": "BigSimmo", "name": "ai-rules", "number": 42, "cursor": "abc+/="}

        self.assertEqual(client.graphql(pr_engine.PR_FILES_PAGE_QUERY, variables), {"data": {}})
        runner.assert_called_once_with(
            ["guarded-gh", "api", "graphql", "-f", "query=" + " ".join(pr_engine.PR_FILES_PAGE_QUERY.split()),
             "-f", "owner=BigSimmo", "-f", "name=ai-rules", "-F", "number=42", "-f", "cursor=abc+/="],
            env={"GH_TOKEN": "test"}, timeout=45, input_text=None,
        )
        with self.assertRaisesRegex(pr_engine.PrEngineError, "Unexpected variable"):
            client.graphql(pr_engine.PR_FILES_PAGE_QUERY, {**variables, "cursor": "unsafe&value"})
        self.assertEqual(runner.call_count, 1)

    def test_prefers_gh_when_authenticated(self):
        calls = []

        def fake_runner(cmd, **kwargs):
            calls.append(list(cmd))
            if cmd[1:] == ["auth", "status"]:
                return pr_engine.ExecResult(0, "Logged in", "")
            return pr_engine.ExecResult(0, '{"login":"BigSimmo","id":42,"name":"Josh","email":null}', "")

        client = pr_engine.GitHubClient(gh_bin="/usr/bin/gh", env={}, runner=fake_runner)
        self.assertEqual(client.mode, "gh")
        ident = client.get_user_identity()
        self.assertEqual(ident["email"], "42+BigSimmo@users.noreply.github.com")
        self.assertTrue(any(c[1:3] == ["auth", "status"] for c in calls))

    def test_gh_failed_job_logs_use_the_exact_job_and_strip_terminal_controls(self):
        secret = "redaction-test-token"
        raw_log = "job\tstep\t2026-12-27T01:00:00Z \x1b[31mError\x1b[0m\x07: redaction-\x1b[31mtest-token\n"
        runner = mock.Mock(return_value=pr_engine.ExecResult(0, raw_log, ""))
        client = pr_engine.GitHubClient(gh_bin="guarded-gh", env={"GH_TOKEN": secret}, runner=runner)

        log = client.failed_job_log("BigSimmo", "ai-rules", 123, 45)
        self.assertEqual(pr_engine.clean_log_tail(log), "Error: [REDACTED]")
        runner.assert_called_once_with(
            ["guarded-gh", "run", "view", "123", "-R", "BigSimmo/ai-rules", "--job", "45", "--log-failed"],
            env={"GH_TOKEN": secret}, timeout=45, input_text=None,
        )
        with self.assertRaisesRegex(pr_engine.PrEngineError, "Invalid GitHub repository or job identifier"):
            client.failed_job_log("BigSimmo", "ai-rules&unsafe", 123, 45)
        self.assertEqual(runner.call_count, 1)

        runner.return_value = pr_engine.ExecResult(1, "", raw_log)
        with self.assertRaisesRegex(pr_engine.PrEngineError, r"Error: \[REDACTED\]") as error:
            client.failed_job_log("BigSimmo", "ai-rules", 123, 45)
        self.assertNotIn(secret, str(error.exception))

    def test_falls_back_to_env_file_https_and_never_leaks_token(self):
        secret = "ghp_" + "superSecretTokenValue99887766"
        with tempfile.TemporaryDirectory() as td:
            env_file = Path(td) / ".env"
            env_file.write_text(f'# comment\nexport GITHUB_TOKEN="{secret}"\n', encoding="utf-8")

            seen_auth = []

            def fake_runner(cmd, **kwargs):
                return pr_engine.ExecResult(1, "", "not logged in")

            def fake_http(url, *, method="GET", headers=None, body=None, timeout=30):
                seen_auth.append(headers.get("Authorization"))
                return 401, f"Bad token {secret}".encode("utf-8"), {}

            client = pr_engine.GitHubClient(
                gh_bin="gh",
                env_file=env_file,
                env={},
                runner=fake_runner,
                http_requester=fake_http,
            )
            with mock.patch("pr_engine.os.name", "posix"):
                self.assertEqual(client.mode, "https")
                with self.assertRaises(pr_engine.PrEngineError) as ctx:
                    client.rest("GET", "/user")
            self.assertEqual(seen_auth, [f"Bearer {secret}"])
            self.assertNotIn(secret, str(ctx.exception))
            self.assertIn("[REDACTED]", str(ctx.exception))

    def test_cross_host_redirect_strips_authorization(self):
        handler = pr_engine._SafeCrossHostRedirectHandler()
        orig_req = urllib.request.Request(
            "https://api.github.com/repos/BigSimmo/ai-rules/actions/jobs/1/logs",
            headers={"Authorization": "Bearer " + "gho_" + "secret123456", "X-GitHub-Api-Version": "2022-11-28"},
        )
        new_req = handler.redirect_request(
            orig_req,
            None,
            302,
            "Found",
            {},
            "https://pipelines.actions.githubusercontent.com/some-blob?sig=xyz",
        )
        self.assertIsNotNone(new_req)
        self.assertFalse(new_req.has_header("Authorization"))
        self.assertFalse(new_req.has_header("X-GitHub-Api-Version"))


class Option1AGateTests(unittest.TestCase):
    def test_owner_gate_patterns(self):
        gated = [
            "supabase/migrations/20261209_add_table.sql",
            "apps/web/supabase/migrations/001.sql",
            "hardstops.mjs",
            "sub/hardstops.py",
            "ward-host-hooks.mjs",
            "protect-ward-flow.mjs",
            "mail-guard.mjs",
            "guard-tripwire.ps1",
            ".claude/settings.json",
            "hooks-src/supermemory_hook.py",
            ".github/workflows/ci.yml",
            "CODEOWNERS",
            ".github/CODEOWNERS",
            "permissions-matrix.json",
        ]
        for path in gated:
            self.assertTrue(pr_engine.is_owner_gated_file(path), f"Expected gated: {path}")

        safe = [
            "tools/pr_engine.py",
            "skills/pr/SKILL.md",
            "src/components/Board.tsx",
            "supabase/functions/hello/index.ts",
            "docs/permissions-matrix-notes.md",
        ]
        for path in safe:
            self.assertFalse(pr_engine.is_owner_gated_file(path), f"Expected non-gated: {path}")


class SweepAndDiagnoseTests(unittest.TestCase):
    def test_sweep_parallel_classification_and_repo_methods(self):
        client = FakeGitHubClient()

        def gql(query, vars_dict):
            repo_name = vars_dict["name"]
            if repo_name == "ai-rules":
                prs = [
                    {
                        "id": "PR_1",
                        "number": 242,
                        "title": "Update hardstops",
                        "url": "https://github.com/BigSimmo/ai-rules/pull/242",
                        "isDraft": False,
                        "isCrossRepository": False,
                        "mergeable": "MERGEABLE",
                        "mergeStateStatus": "CLEAN",
                        "headRefName": "feat/guards",
                        "headRefOid": "abc1234",
                        "baseRefName": "main",
                        "author": {"login": "BigSimmo"},
                        "autoMergeRequest": None,
                        "files": {"totalCount": 1, "nodes": [{"path": "hardstops.mjs"}]},
                        "reviewThreads": {"totalCount": 0, "nodes": []},
                        "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "SUCCESS", "contexts": {"nodes": []}}}}]},
                    }
                ]
                return {
                    "data": {
                        "repository": {
                            "nameWithOwner": "BigSimmo/ai-rules",
                            "mergeCommitAllowed": True,
                            "squashMergeAllowed": True,
                            "rebaseMergeAllowed": False,
                            "autoMergeAllowed": True,
                            "deleteBranchOnMerge": True,
                            "defaultBranchRef": {"name": "main"},
                            "pullRequests": {"totalCount": 1, "nodes": prs},
                        }
                    }
                }
            prs = [
                {
                    "id": "PR_2",
                    "number": 99,
                    "title": "Bump foo",
                    "url": "https://github.com/BigSimmo/PsychSift/pull/99",
                    "isDraft": False,
                    "isCrossRepository": False,
                    "mergeable": "CONFLICTING",
                    "mergeStateStatus": "DIRTY",
                    "headRefName": "dependabot/npm/foo",
                    "headRefOid": "def5678",
                    "baseRefName": "main",
                    "author": {"login": "dependabot[bot]"},
                    "autoMergeRequest": None,
                    "files": {"totalCount": 1, "nodes": [{"path": "package.json"}]},
                    "reviewThreads": {"totalCount": 1, "nodes": [{"isResolved": False}]},
                    "commits": {
                        "nodes": [
                            {
                                "commit": {
                                    "statusCheckRollup": {
                                        "state": "FAILURE",
                                        "contexts": {
                                            "nodes": [
                                                {
                                                    "__typename": "CheckRun",
                                                    "name": "PR required",
                                                    "status": "COMPLETED",
                                                    "conclusion": "FAILURE",
                                                    "detailsUrl": "",
                                                }
                                            ]
                                        },
                                    }
                                }
                            }
                        ]
                    },
                }
            ]
            return {
                "data": {
                    "repository": {
                        "nameWithOwner": f"BigSimmo/{repo_name}",
                        "mergeCommitAllowed": True,
                        "squashMergeAllowed": False,
                        "rebaseMergeAllowed": True,
                        "autoMergeAllowed": False,
                        "deleteBranchOnMerge": False,
                        "defaultBranchRef": {"name": "main"},
                        "pullRequests": {"totalCount": 1, "nodes": prs},
                    }
                }
            }

        client.graphql_handler = gql
        out = pr_engine.cmd_sweep(client, "ai-rules,PsychSift")
        self.assertEqual(out["summary"]["total_repos"], 2)
        self.assertEqual(out["summary"]["total_open_prs"], 2)
        r0, r1 = out["repos"]
        self.assertEqual(r0["allowed_merge_methods"], ["squash", "merge"])
        self.assertTrue(r0["allow_auto_merge"])
        self.assertIn("owner-gate", r0["prs"][0]["labels"])
        self.assertIn("ready-to-merge", r0["prs"][0]["labels"])

        self.assertEqual(r1["allowed_merge_methods"], ["merge", "rebase"])
        self.assertFalse(r1["allow_auto_merge"])
        self.assertEqual(
            set(r1["prs"][0]["labels"]),
            {"merge-conflict", "failing-ci", "unresolved-threads", "dependabot-batch"},
        )

    def test_diagnose_expands_aggregate_checks_classifies_flake_and_merge_tree(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            repos_root = tmp / "repos"
            repos_root.mkdir()
            bare, work, _, head_sha = _create_bare_origin_with_pr(tmp, repo_name="PsychSift", conflict=True)
            # Place a local clone named PsychSift pointing to bare origin
            local_repo = repos_root / "PsychSift"
            subprocess.run(["git", "clone", str(bare), str(local_repo)], check=True, capture_output=True)

            client = FakeGitHubClient()

            def gql(query, vars_dict):
                return {
                    "data": {
                        "repository": {
                            "nameWithOwner": "BigSimmo/PsychSift",
                            "mergeCommitAllowed": True,
                            "squashMergeAllowed": True,
                            "rebaseMergeAllowed": False,
                            "autoMergeAllowed": True,
                            "deleteBranchOnMerge": True,
                            "pullRequest": {
                                "id": "PR_10",
                                "number": 10,
                                "title": "Fix query",
                                "url": "https://github.com/BigSimmo/PsychSift/pull/10",
                                "state": "OPEN",
                                "isDraft": False,
                                "isCrossRepository": True,
                                "mergeable": "CONFLICTING",
                                "mergeStateStatus": "DIRTY",
                                "headRefName": "feat/pr-10",
                                "headRefOid": head_sha,
                                "baseRefName": "main",
                                "headRepository": {"nameWithOwner": "forkuser/PsychSift"},
                                "headRepositoryOwner": {"login": "forkuser"},
                                "author": {"login": "forkuser"},
                                "autoMergeRequest": None,
                                "files": {
                                    "totalCount": 1,
                                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                                    "nodes": [{"path": "supabase/migrations/001.sql", "additions": 5, "deletions": 0, "changeType": "ADDED"}],
                                },
                                "reviewThreads": {
                                    "totalCount": 2,
                                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                                    "nodes": [
                                        {
                                            "id": "PRRT_1",
                                            "isResolved": False,
                                            "isOutdated": False,
                                            "path": "app.txt",
                                            "line": 1,
                                            "startLine": 1,
                                            "comments": {"nodes": [{"id": "C1", "author": {"login": "coderabbitai"}, "body": "Fix me", "createdAt": "2026-12-09T00:00:00Z", "url": "https://x"}]},
                                        },
                                        {
                                            "id": "PRRT_2",
                                            "isResolved": True,
                                            "isOutdated": False,
                                            "path": "app.txt",
                                            "line": 2,
                                            "startLine": 2,
                                            "comments": {"nodes": [{"id": "C2", "author": {"login": "BigSimmo"}, "body": "Done", "createdAt": "2026-12-09T00:00:00Z", "url": "https://x"}]},
                                        },
                                    ],
                                },
                                "commits": {
                                    "nodes": [
                                        {
                                            "commit": {
                                                "statusCheckRollup": {
                                                    "state": "FAILURE",
                                                    "contexts": {
                                                        "nodes": [
                                                            {
                                                                "__typename": "CheckRun",
                                                                "name": "PR required",
                                                                "status": "COMPLETED",
                                                                "conclusion": "FAILURE",
                                                                "detailsUrl": "https://github.com/BigSimmo/PsychSift/actions/runs/500/job/501",
                                                            }
                                                        ]
                                                    },
                                                }
                                            }
                                        }
                                    ]
                                },
                            },
                        }
                    }
                }

            def rest(method, path, payload, raw_text):
                if path.startswith("/repos/BigSimmo/PsychSift/actions/runs?head_sha="):
                    return {
                        "workflow_runs": [
                            {"id": 500, "name": "PR gate", "conclusion": "failure", "html_url": "https://github.com/r/500"},
                            {"id": 600, "name": "Unit tests", "conclusion": "failure", "html_url": "https://github.com/r/600"},
                        ]
                    }
                if path == "/repos/BigSimmo/PsychSift/actions/runs/500/jobs?per_page=100":
                    return {"jobs": [{"id": 501, "name": "PR required", "conclusion": "failure", "steps": []}]}
                if path == "/repos/BigSimmo/PsychSift/actions/runs/600/jobs?per_page=100":
                    return {
                        "jobs": [
                            {
                                "id": 601,
                                "name": "test-suite",
                                "conclusion": "failure",
                                "html_url": "https://github.com/j/601",
                                "steps": [{"name": "Run pytest", "conclusion": "failure"}],
                            }
                        ]
                    }
                if path == "/repos/BigSimmo/PsychSift/actions/jobs/501/logs":
                    return "2026-12-09T01:00:00Z Error: required gate failed because test-suite failed"
                if path == "/repos/BigSimmo/PsychSift/actions/jobs/601/logs":
                    return "2026-12-09T01:00:00Z npm ERR! network ETIMEDOUT registry.npmjs.org"
                raise AssertionError(path)

            client.graphql_handler = gql
            client.rest_handler = rest

            diag = pr_engine.cmd_diagnose(client, "BigSimmo/PsychSift", 10, repos_root=repos_root, mirror_root=tmp / "mirrors")
            self.assertTrue(diag["owner_gate"])
            self.assertEqual(diag["owner_gated_files"], ["supabase/migrations/001.sql"])
            self.assertTrue(diag["isCrossRepository"])
            self.assertEqual(diag["unresolved_thread_count"], 1)
            self.assertEqual(diag["unresolved_threads"][0]["id"], "PRRT_1")
            self.assertEqual(diag["failed_ci"]["aggregate_checks"], ["PR required"])
            self.assertTrue(diag["failed_ci"]["likely_transient_flake"])
            self.assertTrue(any(j["job_id"] == 601 and j["is_flake"] for j in diag["failed_ci"]["failed_jobs"]))
            self.assertTrue(diag["conflict_check"]["checked"])
            self.assertTrue(diag["conflict_check"]["has_conflicts"])
            self.assertIn("app.txt", diag["conflict_check"]["conflicting_files"])


class WorkspaceAndSyncConflictTests(unittest.TestCase):
    def test_fork_quarantined_unless_allow_fork_read_only(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bare, _, _, head_sha = _create_bare_origin_with_pr(tmp, repo_name="Ward-Flow", conflict=False)
            repos_root = tmp / "repos"
            repos_root.mkdir()
            subprocess.run(["git", "clone", str(bare), str(repos_root / "Ward-Flow")], check=True, capture_output=True)
            wt_root = tmp / "wt"

            client = FakeGitHubClient()
            client.graphql_handler = lambda q, v: {
                "data": {
                    "repository": {
                        "nameWithOwner": "BigSimmo/Ward-Flow",
                        "pullRequest": {
                            "id": "PR_10",
                            "number": 10,
                            "isCrossRepository": True,
                            "headRefName": "feat/pr-10",
                            "headRefOid": head_sha,
                            "baseRefName": "main",
                            "headRepository": {"nameWithOwner": "untrusted/Ward-Flow"},
                            "headRepositoryOwner": {"login": "untrusted"},
                            "files": {"pageInfo": {"hasNextPage": False}, "nodes": []},
                            "reviewThreads": {"pageInfo": {"hasNextPage": False}, "nodes": []},
                        },
                    }
                }
            }

            with self.assertRaises(pr_engine.PrEngineError) as ctx:
                pr_engine.cmd_workspace(
                    client,
                    "BigSimmo/Ward-Flow",
                    10,
                    repos_root=repos_root,
                    worktree_root=wt_root,
                    mirror_root=tmp / "mirrors",
                )
            self.assertEqual(ctx.exception.exit_code, pr_engine.EXIT_FORK_BLOCKED)
            self.assertEqual(ctx.exception.code, "FORK_QUARANTINED")

            # Now allow read-only fork inspection
            res = pr_engine.cmd_workspace(
                client,
                "BigSimmo/Ward-Flow",
                10,
                allow_fork_read_only=True,
                repos_root=repos_root,
                worktree_root=wt_root,
                mirror_root=tmp / "mirrors",
            )
            self.assertTrue(res["read_only_fork"])
            self.assertTrue(res["detached"])
            self.assertTrue(Path(res["workdir"]).is_dir())
            self.assertEqual(res["git_identity"]["email"], "123456+BigSimmo@users.noreply.github.com")

    def test_workspace_identity_and_sync_conflict_clean_and_conflicting(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bare, _, _, head_sha = _create_bare_origin_with_pr(tmp, repo_name="ai-rules", conflict=True)
            repos_root = tmp / "repos"
            repos_root.mkdir()
            subprocess.run(["git", "clone", str(bare), str(repos_root / "ai-rules")], check=True, capture_output=True)
            wt_root = tmp / "wt"

            client = FakeGitHubClient()
            client.graphql_handler = lambda q, v: {
                "data": {
                    "repository": {
                        "nameWithOwner": "BigSimmo/ai-rules",
                        "pullRequest": {
                            "id": "PR_10",
                            "number": 10,
                            "isCrossRepository": False,
                            "headRefName": "feat/pr-10",
                            "headRefOid": head_sha,
                            "baseRefName": "main",
                            "files": {"pageInfo": {"hasNextPage": False}, "nodes": []},
                            "reviewThreads": {"pageInfo": {"hasNextPage": False}, "nodes": []},
                        },
                    }
                }
            }

            ws = pr_engine.cmd_workspace(
                client,
                "BigSimmo/ai-rules",
                10,
                repos_root=repos_root,
                worktree_root=wt_root,
                mirror_root=tmp / "mirrors",
            )
            workdir = Path(ws["workdir"])
            self.assertEqual(_git(workdir, "config", "user.name"), "Josh")
            self.assertEqual(_git(workdir, "config", "user.email"), "123456+BigSimmo@users.noreply.github.com")

            # Sync conflict must detect exact file & hunk and refuse commit while <<<<<<< remains
            with self.assertRaises(pr_engine.PrEngineError) as ctx:
                pr_engine.cmd_sync_conflict(client, "BigSimmo/ai-rules", 10, workdir=workdir)
            self.assertEqual(ctx.exception.exit_code, pr_engine.EXIT_CONFLICT)
            self.assertEqual(ctx.exception.data["conflicting_files"], ["app.txt"])
            self.assertIn("app.txt", ctx.exception.data["hunks"])
            self.assertFalse(ctx.exception.data["force_push"])

            # Attempt --commit before resolving markers -> refused
            with self.assertRaises(pr_engine.PrEngineError) as ctx2:
                pr_engine.cmd_sync_conflict(client, "BigSimmo/ai-rules", 10, workdir=workdir, commit_resolved=True)
            self.assertEqual(ctx2.exception.code, "CONFLICT_MARKERS_REMAIN")

            # Resolve conflict cleanly -> --commit succeeds
            (workdir / "app.txt").write_text("merged line1\nline2\n", encoding="utf-8")
            committed = pr_engine.cmd_sync_conflict(client, "BigSimmo/ai-rules", 10, workdir=workdir, commit_resolved=True)
            self.assertEqual(committed["status"], "merged_committed")
            self.assertFalse(committed["force_push"])


class ResolveThreadsTests(unittest.TestCase):
    def test_reply_first_then_resolve_and_verify_zero_unresolved(self):
        client = FakeGitHubClient()
        call_order: list[tuple[str, str]] = []
        resolved_ids: set[str] = set()

        def gql(query, vars_dict):
            if "addPullRequestReviewThreadReply" in query:
                tid = vars_dict["threadId"]
                call_order.append(("reply", tid))
                self.assertTrue(
                    vars_dict["body"].startswith("[fixed] ") or vars_dict["body"].startswith("[addressed] ")
                )
                return {"data": {"addPullRequestReviewThreadReply": {"comment": {"id": f"C_{tid}", "body": vars_dict["body"]}}}}
            if "resolveReviewThread" in query:
                tid = vars_dict["threadId"]
                call_order.append(("resolve", tid))
                resolved_ids.add(tid)
                return {"data": {"resolveReviewThread": {"thread": {"id": tid, "isResolved": True}}}}
            return {
                "data": {
                    "repository": {
                        "nameWithOwner": "BigSimmo/ai-rules",
                        "pullRequest": {
                            "id": "PR_1",
                            "number": 5,
                            "files": {"pageInfo": {"hasNextPage": False}, "nodes": []},
                            "reviewThreads": {
                                "pageInfo": {"hasNextPage": False},
                                "nodes": [
                                    {"id": "T1", "isResolved": "T1" in resolved_ids, "comments": {"nodes": []}},
                                    {"id": "T2", "isResolved": "T2" in resolved_ids, "comments": {"nodes": []}},
                                ],
                            },
                        },
                    }
                }
            }

        client.graphql_handler = gql
        plan = json.dumps(
            [
                {"id": "T1", "status": "fixed", "message": "Added null check", "sha": "abc1234"},
                {"id": "T2", "status": "addressed", "message": "Already guarded upstream"},
            ]
        )
        res = pr_engine.cmd_resolve_threads(client, "BigSimmo/ai-rules", 5, plan)
        self.assertEqual(call_order, [("reply", "T1"), ("resolve", "T1"), ("reply", "T2"), ("resolve", "T2")])
        self.assertEqual(res["unresolved_count"], 0)
        self.assertEqual(res["processed"][0]["body"], "[fixed] Added null check (abc1234)")
        self.assertEqual(res["processed"][1]["body"], "[addressed] Already guarded upstream")

    def test_reply_failure_skips_resolve(self):
        client = FakeGitHubClient()
        call_order: list[str] = []

        def gql(query, vars_dict):
            if "addPullRequestReviewThreadReply" in query:
                call_order.append("reply")
                raise pr_engine.PrEngineError("mutation failed")
            if "resolveReviewThread" in query:
                call_order.append("resolve")
                return {}
            return {
                "data": {
                    "repository": {
                        "pullRequest": {
                            "files": {"pageInfo": {"hasNextPage": False}, "nodes": []},
                            "reviewThreads": {"pageInfo": {"hasNextPage": False}, "nodes": [{"id": "T1", "isResolved": False, "comments": {"nodes": []}}]},
                        }
                    }
                }
            }

        client.graphql_handler = gql
        with self.assertRaises(pr_engine.PrEngineError) as ctx:
            pr_engine.cmd_resolve_threads(client, "BigSimmo/ai-rules", 5, json.dumps([{"id": "T1", "status": "fixed", "message": "x"}]))
        self.assertEqual(call_order, ["reply"])
        self.assertEqual(ctx.exception.data["unresolved_count"], 1)


class RerunDependabotLandCloudTests(unittest.TestCase):
    def test_rerun_flakes_with_wait(self):
        client = FakeGitHubClient()
        poll_count = {"n": 0}

        client.graphql_handler = lambda q, v: {
            "data": {
                "repository": {
                    "pullRequest": {
                        "headRefOid": "sha999",
                        "files": {"pageInfo": {"hasNextPage": False}, "nodes": []},
                        "reviewThreads": {"pageInfo": {"hasNextPage": False}, "nodes": []},
                    }
                }
            }
        }

        def rest(method, path, payload, raw_text):
            poll_count["n"] += 1
            if poll_count["n"] == 1:
                return {"workflow_runs": [{"id": 77, "name": "CI", "status": "completed", "conclusion": "failure"}]}
            return {"workflow_runs": [{"id": 77, "name": "CI", "status": "completed", "conclusion": "success", "html_url": "https://x/77"}]}

        client.rest_handler = rest
        res = pr_engine.cmd_rerun_flakes(client, "BigSimmo/ai-rules", 12, wait=True, timeout=30, sleep_fn=lambda _: None)
        self.assertEqual(client.rerun_calls, [("BigSimmo", "ai-rules", 77)])
        self.assertEqual(res["rerun_count"], 1)
        self.assertFalse(res["timed_out"])
        self.assertEqual(res["final_runs"][0]["conclusion"], "success")

    def test_rerun_flakes_leaves_replaced_runs_alone(self):
        client = FakeGitHubClient()
        runs = [
            {"id": 11, "workflow_id": 1, "event": "pull_request", "conclusion": "cancelled"},
            {"id": 12, "workflow_id": 1, "event": "pull_request", "conclusion": "success"},
            {"id": 21, "workflow_id": 2, "event": "pull_request", "conclusion": "failure"},
            {"id": 22, "workflow_id": 2, "event": "pull_request", "conclusion": None, "status": "in_progress"},
            {"id": 32, "workflow_id": 3, "event": "pull_request", "conclusion": "failure"},
            {"id": 31, "workflow_id": 3, "event": "pull_request", "conclusion": "failure"},
            {"id": 41, "workflow_id": 1, "event": "push", "conclusion": "failure"},
        ]
        client.rest_handler = lambda method, path, payload, raw_text: {"workflow_runs": runs}
        with mock.patch.object(pr_engine, "fetch_pr_xray", return_value={"pr_node": {"headRefOid": "abc"}}):
            pr_engine.cmd_rerun_flakes(client, "BigSimmo/ai-rules", 12)
        self.assertEqual([c[2] for c in client.rerun_calls], [32, 41])

    def test_dependabot_batch_groups_by_shared_error_signature(self):
        client = FakeGitHubClient()

        def gql(query, vars_dict):
            return {
                "data": {
                    "repository": {
                        "nameWithOwner": "BigSimmo/Communication",
                        "mergeCommitAllowed": True,
                        "squashMergeAllowed": True,
                        "rebaseMergeAllowed": False,
                        "autoMergeAllowed": True,
                        "deleteBranchOnMerge": True,
                        "defaultBranchRef": {"name": "main"},
                        "pullRequests": {
                            "totalCount": 3,
                            "nodes": [
                                {
                                    "number": 101,
                                    "title": "Bump a",
                                    "url": "https://x/101",
                                    "headRefName": "dep/a",
                                    "headRefOid": "aaaa111",
                                    "mergeStateStatus": "UNSTABLE",
                                    "author": {"login": "dependabot[bot]"},
                                    "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "FAILURE", "contexts": {"nodes": [{"__typename": "CheckRun", "name": "test", "status": "COMPLETED", "conclusion": "FAILURE", "detailsUrl": "https://github.com/BigSimmo/Communication/actions/runs/1"}]}}}}]},
                                },
                                {
                                    "number": 102,
                                    "title": "Bump b",
                                    "url": "https://x/102",
                                    "headRefName": "dep/b",
                                    "headRefOid": "bbbb222",
                                    "mergeStateStatus": "UNSTABLE",
                                    "author": {"login": "dependabot[bot]"},
                                    "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "FAILURE", "contexts": {"nodes": [{"__typename": "CheckRun", "name": "test", "status": "COMPLETED", "conclusion": "FAILURE", "detailsUrl": "https://github.com/BigSimmo/Communication/actions/runs/2"}]}}}}]},
                                },
                                {
                                    "number": 103,
                                    "title": "Human PR",
                                    "url": "https://x/103",
                                    "headRefName": "feat/x",
                                    "headRefOid": "cccc333",
                                    "mergeStateStatus": "CLEAN",
                                    "author": {"login": "BigSimmo"},
                                    "commits": {"nodes": []},
                                },
                            ],
                        },
                    }
                }
            }

        def rest(method, path, payload, raw_text):
            if "head_sha=aaaa111" in path:
                return {"workflow_runs": [{"id": 1, "conclusion": "failure"}]}
            if "head_sha=bbbb222" in path:
                return {"workflow_runs": [{"id": 2, "conclusion": "failure"}]}
            if "/runs/1/jobs" in path:
                return {"jobs": [{"id": 11, "name": "test", "conclusion": "failure", "steps": []}]}
            if "/runs/2/jobs" in path:
                return {"jobs": [{"id": 22, "name": "test", "conclusion": "failure", "steps": []}]}
            if "/jobs/11/logs" in path:
                return "npm ERR! code ERESOLVE\nnpm ERR! peer react@^18 from foo@1.2.3"
            if "/jobs/22/logs" in path:
                return "npm ERR! code ERESOLVE\nnpm ERR! peer react@^18 from foo@4.5.6"
            raise AssertionError(path)

        client.graphql_handler = gql
        client.rest_handler = rest
        res = pr_engine.cmd_dependabot_batch(client, "BigSimmo/Communication")
        self.assertEqual(res["total_dependabot_prs"], 2)
        self.assertEqual(res["group_count"], 1)
        self.assertEqual([p["number"] for p in res["groups"][0]["prs"]], [101, 102])

    def test_land_enforces_option_1a_dynamic_merge_method_and_cleanup(self):
        client = FakeGitHubClient()
        pr_state = {"state": "OPEN", "files": ["hardstops.mjs"], "mergeStateStatus": "CLEAN", "squash": False, "merge": True, "rebase": False, "auto": True, "pending": False}

        def gql(query, vars_dict):
            contexts = [{"__typename": "CheckRun", "name": "ci", "status": "IN_PROGRESS", "conclusion": "", "detailsUrl": ""}] if pr_state["pending"] else []
            return {
                "data": {
                    "repository": {
                        "nameWithOwner": "BigSimmo/ai-rules",
                        "mergeCommitAllowed": pr_state["merge"],
                        "squashMergeAllowed": pr_state["squash"],
                        "rebaseMergeAllowed": pr_state["rebase"],
                        "autoMergeAllowed": pr_state["auto"],
                        "pullRequest": {
                            "id": "PR_242",
                            "number": 242,
                            "url": "https://github.com/BigSimmo/ai-rules/pull/242",
                            "state": pr_state["state"],
                            "isDraft": False,
                            "isCrossRepository": False,
                            "mergeable": "MERGEABLE",
                            "mergeStateStatus": pr_state["mergeStateStatus"],
                            "headRefName": "feat/242",
                            "headRefOid": "sha242",
                            "baseRefName": "main",
                            "autoMergeRequest": None,
                            "files": {"pageInfo": {"hasNextPage": False}, "nodes": [{"path": f} for f in pr_state["files"]]},
                            "reviewThreads": {"pageInfo": {"hasNextPage": False}, "nodes": []},
                            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "SUCCESS", "contexts": {"nodes": contexts}}}}]},
                        },
                    }
                }
            }

        def merge_handler(rec):
            if not rec["auto"]:
                pr_state["state"] = "MERGED"
            return {"merged": not rec["auto"], "auto_merge_armed": rec["auto"], "merge_method": rec["method"]}

        client.graphql_handler = gql
        client.merge_handler = merge_handler

        # 1. Option 1A refuses without --owner-approved with exit code 2
        with self.assertRaises(pr_engine.PrEngineError) as ctx:
            pr_engine.cmd_land(client, "BigSimmo/ai-rules", 242)
        self.assertEqual(ctx.exception.exit_code, 2)
        self.assertEqual(ctx.exception.code, "OWNER_GATE_REQUIRED")
        self.assertIn("https://github.com/BigSimmo/ai-rules/pull/242", str(ctx.exception))

        # 2. Routine PR on repo where squash is disallowed dynamically uses --merge!
        pr_state["files"] = ["tools/pr_engine.py"]
        with tempfile.TemporaryDirectory() as td:
            wt_root = Path(td)
            wt_dir = wt_root / "pr-ai-rules-242"
            wt_dir.mkdir()
            res = pr_engine.cmd_land(client, "BigSimmo/ai-rules", 242, cleanup=True, worktree_root=wt_root, repos_root=wt_root / "nope", mirror_root=wt_root / "m")
            self.assertTrue(res["merged"])
            self.assertEqual(res["merge_method"], "merge")
            self.assertFalse(wt_dir.exists())

        # 3. Pending checks + --auto arms auto-merge with --rebase when only rebase is allowed
        pr_state.update({"state": "OPEN", "pending": True, "mergeStateStatus": "BLOCKED", "merge": False, "squash": False, "rebase": True})
        res_auto = pr_engine.cmd_land(client, "BigSimmo/ai-rules", 242, auto=True)
        self.assertTrue(res_auto["auto_merge_armed"])
        self.assertEqual(res_auto["merge_method"], "rebase")

        # 4. gh CLI merge passes --match-head-commit to pin validated head SHA
        gh_calls = []

        def fake_gh_runner(cmd, **kwargs):
            gh_calls.append(list(cmd))
            if cmd[1:] == ["auth", "status"]:
                return pr_engine.ExecResult(0, "Logged in", "")
            return pr_engine.ExecResult(0, "", "")

        gh_client = pr_engine.GitHubClient(gh_bin="gh", env={}, runner=fake_gh_runner)
        gh_res = gh_client.merge_pr("BigSimmo", "ai-rules", 246, method="merge", head_sha="deadbeef1234", auto=True)
        self.assertTrue(gh_res["auto_merge_armed"])
        self.assertTrue(any("--match-head-commit" in c and "deadbeef1234" in c for c in gh_calls))

    def test_bare_mirror_workspace_creates_origin_tracking_refs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            origin, _, base_sha, head_sha = _create_bare_origin_with_pr(root, repo_name="demo")
            mirror = root / "mirrors" / "demo.git"
            wt_root = root / "worktrees"

            res_clone = pr_engine.default_subprocess_runner(
                ["git", "clone", "--bare", str(origin), str(mirror)]
            )
            self.assertEqual(res_clone.returncode, 0, res_clone.stderr)

            client = FakeGitHubClient()
            client.graphql_handler = lambda q, v: {
                "data": {
                    "repository": {
                        "nameWithOwner": "BigSimmo/demo",
                        "mergeCommitAllowed": True,
                        "squashMergeAllowed": False,
                        "rebaseMergeAllowed": False,
                        "autoMergeAllowed": True,
                        "pullRequest": {
                            "id": "PR_99",
                            "number": 99,
                            "url": "https://github.com/BigSimmo/demo/pull/99",
                            "state": "OPEN",
                            "isDraft": False,
                            "isCrossRepository": False,
                            "mergeable": "MERGEABLE",
                            "mergeStateStatus": "CLEAN",
                            "headRefName": "feat/pr-10",
                            "headRefOid": head_sha,
                            "baseRefName": "main",
                            "headRepository": {"nameWithOwner": "BigSimmo/demo"},
                            "autoMergeRequest": None,
                            "files": {"pageInfo": {"hasNextPage": False}, "nodes": [{"path": "README.md"}]},
                            "reviewThreads": {"pageInfo": {"hasNextPage": False}, "nodes": []},
                            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "SUCCESS", "contexts": {"nodes": []}}}}]},
                        },
                    }
                }
            }
            ws = pr_engine.cmd_workspace(
                client,
                "BigSimmo/demo",
                99,
                repos_root=root / "no-repos",
                worktree_root=wt_root,
                mirror_root=root / "mirrors",
            )
            self.assertEqual(ws["head_sha"], head_sha)
            self.assertTrue(Path(ws["workdir"]).is_dir())
            # origin/main must also exist so sync-conflict works in bare-mirror worktrees
            rev_base = pr_engine.default_subprocess_runner(
                ["git", "-C", ws["workdir"], "rev-parse", "--verify", "origin/main"]
            )
            self.assertEqual(rev_base.returncode, 0, rev_base.stderr)
            self.assertEqual(rev_base.stdout.strip(), base_sha)

    def test_cloud_run_and_cli_json_flag(self):
        client = FakeGitHubClient()
        client.graphql_handler = lambda q, v: {
            "data": {
                "repository": {
                    "pullRequest": {
                        "number": 55,
                        "isCrossRepository": False,
                        "headRefName": "feat/heavy",
                        "baseRefName": "main",
                        "files": {"pageInfo": {"hasNextPage": False}, "nodes": []},
                        "reviewThreads": {"pageInfo": {"hasNextPage": False}, "nodes": []},
                    }
                }
            }
        }
        with mock.patch("pr_engine.shutil.which", return_value="cloud-coder"):
            out = pr_engine.cmd_cloud_run(client, "BigSimmo/PsychSift", 55, cmd="npm test", dry_run=True)
        self.assertEqual(out["job"], "coding-runner-max")
        self.assertIn("-Size", out["command"])
        self.assertIn("max", out["command"])
        self.assertIn("shell", out["command"])

        # CLI --json flag works after subcommand
        buf = io.StringIO()
        with mock.patch("pr_engine.shutil.which", return_value="cloud-coder"), contextlib.redirect_stdout(buf):
            rc = pr_engine.main(["cloud-run", "BigSimmo/PsychSift", "55", "--cmd", "npm test", "--dry-run", "--json"], client=client)
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertTrue(parsed["dry_run"])


if __name__ == "__main__":
    unittest.main()
