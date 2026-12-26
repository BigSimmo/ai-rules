#!/usr/bin/env python3
"""Offline unit tests for scripts/repo_gate_test.py ruleset exceptions (B2 J-C, JOSA-1067).

Made-up rulesets and mocked gh responses only; makes no network calls.
"""
from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import repo_gate_test as rg  # noqa: E402


def _ruleset(
    *,
    target: str = "branch",
    enforcement: str = "active",
    include: list[str] | None = None,
    rules: list[dict] | None = None,
    bypass_actors: list[dict] | None = None,
) -> dict:
    return {
        "target": target,
        "enforcement": enforcement,
        "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"] if include is None else include, "exclude": []}},
        "rules": [] if rules is None else rules,
        "bypass_actors": [] if bypass_actors is None else bypass_actors,
    }


BACKUP_RULESET = _ruleset(rules=[{"type": "deletion"}, {"type": "non_fast_forward"}])
FULL_RULESET = _ruleset(
    rules=[
        {"type": "pull_request", "parameters": {"require_code_owner_review": False, "dismiss_stale_reviews_on_push": True}},
        {"type": "deletion"},
        {"type": "non_fast_forward"},
        {"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": rg.SCANNER_CHECK}]}},
    ],
)


class RulesetExceptionTests(unittest.TestCase):
    def test_backup_repo_exceptions_cover_only_approved_checks(self):
        self.assertIn("agent-backups", rg.EXCEPTIONS)
        repo_excs = rg.EXCEPTIONS["agent-backups"]
        self.assertEqual(
            set(repo_excs.keys()),
            {"ruleset: missing pull_request", "ruleset: scanner not required", "CODEOWNERS", "agent rules file"},
        )
        for reason in repo_excs.values():
            self.assertTrue(reason.strip())

    def test_excepted_repo_passes_missing_pr_and_scanner_with_reason_shown(self):
        ok, detail, reason = rg.evaluate_rulesets("agent-backups", [BACKUP_RULESET])
        self.assertTrue(ok)
        self.assertIsNotNone(reason)
        self.assertEqual(reason, rg.EXCEPTIONS["agent-backups"]["ruleset: missing pull_request"])
        self.assertIn("missing pull_request", detail)
        self.assertIn(f"scanner '{rg.SCANNER_CHECK}' not required", detail)

        line = rg.format_result("agent-backups", "ruleset", ok, detail, reason)
        self.assertTrue(line.startswith(f"PASS (exception: {reason})"))
        self.assertIn("agent-backups: ruleset", line)

    def test_different_repo_with_same_ruleset_still_fails(self):
        for repo in ("example-other-repo", "ai-rules"):
            with self.subTest(repo=repo):
                ok, detail, reason = rg.evaluate_rulesets(repo, [BACKUP_RULESET])
                self.assertFalse(ok)
                self.assertIsNone(reason)
                self.assertIn("missing pull_request", detail)
                self.assertIn(f"scanner '{rg.SCANNER_CHECK}' not required", detail)

                line = rg.format_result(repo, "ruleset", ok, detail, reason)
                self.assertTrue(line.startswith(f"FAIL  {repo}: ruleset"))

    def test_excepted_repo_missing_deletion_still_fails(self):
        rs = _ruleset(rules=[{"type": "non_fast_forward"}])
        ok, detail, reason = rg.evaluate_rulesets("agent-backups", [rs])
        self.assertFalse(ok)
        self.assertIsNone(reason)
        self.assertIn("missing deletion", detail)

    def test_excepted_repo_missing_non_fast_forward_still_fails(self):
        rs = _ruleset(rules=[{"type": "deletion"}])
        ok, detail, reason = rg.evaluate_rulesets("agent-backups", [rs])
        self.assertFalse(ok)
        self.assertIsNone(reason)
        self.assertIn("missing non_fast_forward", detail)

    def test_excepted_repo_missing_both_deletion_and_non_fast_forward_still_fails(self):
        rs = _ruleset(rules=[])
        ok, detail, reason = rg.evaluate_rulesets("agent-backups", [rs])
        self.assertFalse(ok)
        self.assertIsNone(reason)
        self.assertIn("missing deletion", detail)
        self.assertIn("missing non_fast_forward", detail)

    def test_code_owner_review_setting_is_not_a_failure_either_way(self):
        for setting in (True, False):
            rules = [dict(r) for r in FULL_RULESET["rules"]]
            rules[0] = {"type": "pull_request", "parameters": {"require_code_owner_review": setting, "dismiss_stale_reviews_on_push": True}}
            with self.subTest(setting=setting):
                self.assertEqual(rg.evaluate_rulesets("agent-estate", [_ruleset(rules=rules)]), (True, "ok", None))

    def test_excepted_repo_other_ruleset_failures_still_fail(self):
        cases = [
            ("bypass_actors", [_ruleset(rules=BACKUP_RULESET["rules"], bypass_actors=[{"actor_id": 1}])], "has bypass actors"),
            ("inactive", [_ruleset(enforcement="disabled", rules=BACKUP_RULESET["rules"])], "not active"),
            ("wrong_branch", [_ruleset(include=["refs/heads/dev"], rules=BACKUP_RULESET["rules"])], "does not cover the default branch"),
            ("tag_target", [_ruleset(target="tag", rules=BACKUP_RULESET["rules"])], "not a branch ruleset"),
            ("no_rulesets", [], "no ruleset on the repo"),
            (
                "pr_keeps_stale_reviews",
                [
                    _ruleset(
                        rules=[
                            {"type": "pull_request", "parameters": {"require_code_owner_review": False, "dismiss_stale_reviews_on_push": False}},
                            {"type": "deletion"},
                            {"type": "non_fast_forward"},
                        ]
                    )
                ],
                "stale reviews not dismissed",
            ),
        ]
        for label, rulesets, expected in cases:
            with self.subTest(case=label):
                ok, detail, reason = rg.evaluate_rulesets("agent-backups", rulesets)
                self.assertFalse(ok)
                self.assertIsNone(reason)
                self.assertIn(expected, detail)

    def test_excepted_repo_full_ruleset_passes_without_exception_label(self):
        ok, detail, reason = rg.evaluate_rulesets("agent-backups", [FULL_RULESET])
        self.assertTrue(ok)
        self.assertEqual(detail, "ok")
        self.assertIsNone(reason)
        line = rg.format_result("agent-backups", "ruleset", ok, detail, reason)
        self.assertEqual(line, "PASS  agent-backups: ruleset (ok)")

    def test_excepted_repo_passes_when_one_of_multiple_rulesets_matches(self):
        tag_rs = _ruleset(target="tag", rules=[])
        ok, _detail, reason = rg.evaluate_rulesets("agent-backups", [tag_rs, BACKUP_RULESET])
        self.assertTrue(ok)
        self.assertEqual(reason, rg.EXCEPTIONS["agent-backups"]["ruleset: missing pull_request"])

    def test_check_repo_and_main_report_approved_backup_exceptions(self):
        def fake_gh(path: str):
            if path == f"repos/{rg.OWNER}/agent-backups":
                return 0, {"visibility": "private"}
            if path == f"repos/{rg.OWNER}/agent-backups/rulesets":
                return 0, [{"id": 101}]
            if path == f"repos/{rg.OWNER}/agent-backups/rulesets/101":
                return 0, BACKUP_RULESET
            return 1, "not found"

        expected_reason = rg.EXCEPTIONS["agent-backups"]["ruleset: missing pull_request"]
        with mock.patch.object(rg, "gh", side_effect=fake_gh):
            rows = rg.check_repo("agent-backups")
        by_name = {name: (good, why, exc) for name, good, why, exc in rows}
        self.assertEqual(by_name["private"][0], True)
        self.assertIsNone(by_name["private"][2])
        self.assertEqual(by_name["ruleset"][0], True)
        self.assertEqual(by_name["ruleset"][2], expected_reason)
        self.assertEqual(by_name["CODEOWNERS"], (True, "missing", "josh 20 Dec"))
        self.assertEqual(by_name["agent rules file"], (True, "AGENTS.md missing", "josh 20 Dec"))

        buf = io.StringIO()
        with (
            mock.patch.object(rg, "gh", side_effect=fake_gh),
            mock.patch.object(rg, "self_approval_test", return_value=(True, "1 test, 0 failed")),
            mock.patch.object(rg, "ruleset_exception_test", return_value=(True, "ok")),
            contextlib.redirect_stdout(buf),
        ):
            rc = rg.main(["--repos", "agent-backups"])
        out = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("PASS (exception: josh 20 Dec)  agent-backups: ruleset", out)
        self.assertIn("PASS (exception: josh 20 Dec)  agent-backups: CODEOWNERS (missing)", out)
        self.assertIn("PASS (exception: josh 20 Dec)  agent-backups: agent rules file (AGENTS.md missing)", out)


class OwnerDecisionExceptionTests(unittest.TestCase):
    def test_public_repo_exceptions_cover_only_visibility(self):
        self.assertEqual(set(rg.EXCEPTIONS["ai-rules"]), {"private"})
        self.assertEqual(set(rg.EXCEPTIONS["agent-estate"]), {"private"})
        self.assertEqual(set(rg.EXCEPTIONS["edge-platform"]), {"private"})
        self.assertEqual(set(rg.EXCEPTIONS["hermes-agent"]), {"private", "ruleset: scanner not required"})

    def test_public_visibility_passes_with_reason(self):
        name, ok, why, reason = rg._apply_check_exception("ai-rules", "private", False, "visibility=public")
        self.assertTrue(ok)
        self.assertIn("lock-down", reason)

    def test_other_public_repo_still_fails(self):
        name, ok, why, reason = rg._apply_check_exception("josh-mcp-gateway", "private", False, "visibility=public")
        self.assertFalse(ok)
        self.assertIsNone(reason)

    def test_hermes_agent_missing_pr_rule_still_fails(self):
        no_pr = dict(BACKUP_RULESET)
        ok, detail, reason = rg.evaluate_rulesets("hermes-agent", [no_pr])
        self.assertFalse(ok)
        self.assertIn("missing pull_request", detail)


if __name__ == "__main__":
    unittest.main()
