#!/usr/bin/env python3
"""B2 gate test (JOSA-1012): every repo shows the same branch rules, scanner and agent rules file, and a test PR
cannot be approved or merged by its own author. Daily check as well as the build gate. Made-up data only.

Usage: python scripts/repo_gate_test.py [--offline] [--repos a,b,c]
Exit 0 = every part PASS; 1 = at least one FAIL. Needs `gh` signed in for the live part.
Ward-family repos are left out on purpose: the PC guard keeps live Ward calls out of this script's scope.
"""
from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any

OWNER = "BigSimmo"
ROOT = Path(__file__).resolve().parent.parent
# Repos in scope for B2. Ward-Flow, ward-flow-backup, Medications, PsychSift, Communication, caring-contacts and
# Yarn are separate programmes with their own rules (core.md: keep them separate).
REPOS = [
    "ai-rules", "agent-estate", "openclaw-pc-integrations", "hermes-agent",
    "josh-mcp-gateway", "edge-platform", "clinical-rag-mcp", "outlook-local-mcp", "zotero-local-mcp",
    "cloud-docling-mcp", "agent-backups",
]
SCANNER_CHECK = "GitGuardian Security Checks"
# Public repos are an owner decision (I16, I17). Decided public-until-lock-down repos are listed in EXCEPTIONS
# under "private" so the reason prints; this set stays empty.
ALLOWED_PUBLIC: set[str] = set()
# Documented per-repo exceptions: {repo: {check: reason}}.
# Only the listed checks are excepted. See docs/STANDING-DECISIONS.md for the permanent backup exception.
EXCEPTIONS: dict[str, dict[str, str]] = {
    "agent-backups": {
        "ruleset: missing pull_request": "josh 20 Dec",
        "ruleset: scanner not required": "josh 20 Dec",
        "CODEOWNERS": "josh 20 Dec",
        "agent rules file": "josh 20 Dec",
    },
    # Owner decision, josh 20 Dec 2026 ("i approve everything here", Phase 1 B2 owner items): stay public until the
    # final lock-down phase (I16/I17); the lock-down phase removes these entries and makes the repos private.
    "ai-rules": {
        "private": "public until the final lock-down phase (owner decision, 20 Dec 2026, I16)",
    },
    # Owner decision, josh 22 Dec 2026 19:15 AWST (card "Delay it"): stays public for now. Remove this entry when
    # the repo is made private.
    "agent-estate": {
        "private": "public for now, going private delayed (owner decision, 22 Dec 2026)",
    },
    # Owner decision, josh 26 Dec 2026 (card): stays public.
    "edge-platform": {
        "private": "stays public (owner decision, 26 Dec 2026)",
    },
    "hermes-agent": {
        "private": "public until the final lock-down phase (owner decision, 20 Dec 2026, I17)",
        "ruleset: scanner not required": (
            "GitGuardian posts no check runs on this fork; owner dropped the required check (card, 20 Dec 2026)"
        ),
    },
}


def gh(path: str) -> tuple[int, Any]:
    p = subprocess.run(["gh", "api", path], capture_output=True, text=True, encoding="utf-8")
    if p.returncode != 0:
        return p.returncode, p.stdout + p.stderr
    try:
        return 0, json.loads(p.stdout)
    except ValueError:
        return 1, p.stdout


def ruleset_problems(rs: dict) -> list[str]:
    """Pure check of one full ruleset body against the shared profile."""
    bad: list[str] = []
    if rs.get("target") != "branch":
        bad.append("not a branch ruleset")
    rules = {r["type"]: r.get("parameters") or {} for r in rs.get("rules", [])}
    if rs.get("enforcement") != "active":
        bad.append("not active")
    if "~DEFAULT_BRANCH" not in rs.get("conditions", {}).get("ref_name", {}).get("include", []):
        bad.append("does not cover the default branch")
    for need in ("pull_request", "deletion", "non_fast_forward"):
        if need not in rules:
            bad.append(f"missing {need}")
    pr = rules.get("pull_request", {})
    # Code-owner review is not checked: Josh turned it off on 21 Dec 2026 (docs/STANDING-DECISIONS.md, Repository safeguards).
    if pr and not pr.get("dismiss_stale_reviews_on_push"):
        bad.append("stale reviews not dismissed")
    if rs.get("bypass_actors"):
        bad.append("has bypass actors")
    checks = [c.get("context") for c in rules.get("required_status_checks", {}).get("required_status_checks", [])]
    if SCANNER_CHECK not in checks:
        bad.append(f"scanner '{SCANNER_CHECK}' not required")
    return bad


def _ruleset_exception_key(problem: str) -> str:
    if problem == f"scanner '{SCANNER_CHECK}' not required":
        return "ruleset: scanner not required"
    return f"ruleset: {problem}"


def _ruleset_exception_reason(repo: str, problem: str) -> str | None:
    return EXCEPTIONS.get(repo, {}).get(_ruleset_exception_key(problem))


def evaluate_rulesets(repo: str, rulesets: list[dict | None]) -> tuple[bool, str, str | None]:
    """Check fetched ruleset bodies for repo, applying documented per-problem exceptions."""
    if not rulesets:
        return False, "no ruleset on the repo", None
    parsed: list[tuple[list[str], list[str], list[str]]] = []
    for full in rulesets:
        raw = ruleset_problems(full) if full is not None else ["unreadable"]
        unex: list[str] = []
        ex_probs: list[str] = []
        ex_reasons: list[str] = []
        for p in raw:
            reason = _ruleset_exception_reason(repo, p)
            if reason:
                ex_probs.append(p)
                ex_reasons.append(reason)
            else:
                unex.append(p)
        parsed.append((unex, ex_probs, ex_reasons))
    if any(not unex and not ex_reasons for unex, _, ex_reasons in parsed):
        return True, "ok", None
    for unex, ex_probs, ex_reasons in parsed:
        if not unex:
            return True, "; ".join(dict.fromkeys(ex_probs)), "; ".join(dict.fromkeys(ex_reasons))
    probs = list(dict.fromkeys(p for unex, _, _ in parsed for p in unex))
    return False, "; ".join(probs), None


def _apply_check_exception(repo: str, name: str, good: bool, why: str) -> tuple[str, bool, str, str | None]:
    if not good:
        reason = EXCEPTIONS.get(repo, {}).get(name)
        if reason:
            return (name, True, why, reason)
    return (name, good, why, None)


def format_result(repo: str, name: str, good: bool, why: str, exception_reason: str | None = None) -> str:
    if good and exception_reason:
        return f"PASS (exception: {exception_reason})  {repo}: {name} ({why})"
    return f"{'PASS' if good else 'FAIL'}  {repo}: {name} ({why})"


def check_repo(repo: str) -> list[tuple[str, bool, str, str | None]]:
    out: list[tuple[str, bool, str, str | None]] = []
    rc, info = gh(f"repos/{OWNER}/{repo}")
    if rc:
        return [("repo readable", False, str(info)[:120], None)]
    vis = info["visibility"]
    out.append(_apply_check_exception(repo, "private", vis == "private" or repo in ALLOWED_PUBLIC, f"visibility={vis}"))
    rc, rulesets = gh(f"repos/{OWNER}/{repo}/rulesets")
    if rc or not rulesets:
        out.append(("ruleset", False, "no ruleset on the repo", None))
    else:
        full_rulesets: list[dict | None] = []
        for r in rulesets:
            rc2, full = gh(f"repos/{OWNER}/{repo}/rulesets/{r['id']}")
            full_rulesets.append(full if not rc2 else None)
        ok, detail, reason = evaluate_rulesets(repo, full_rulesets)
        out.append(("ruleset", ok, detail, reason))
    present = [p for p in (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS") if gh(f"repos/{OWNER}/{repo}/contents/{p}")[0] == 0]
    out.append(_apply_check_exception(repo, "CODEOWNERS", bool(present), present[0] if present else "missing"))
    rules_file = [p for p in (("core.md",) if repo == "ai-rules" else ("AGENTS.md",)) if gh(f"repos/{OWNER}/{repo}/contents/{p}")[0] == 0]
    out.append(_apply_check_exception(repo, "agent rules file", bool(rules_file), rules_file[0] if rules_file else "AGENTS.md missing"))
    return out


def self_approval_test() -> tuple[bool, str]:
    """Run the offline self-approval cases (made-up PR and comments) from test-agent-approved-merge.py."""
    suite = unittest.defaultTestLoader.loadTestsFromName("Tests.test_author_cannot_approve_own_pr",
                                                         _load_test_module())
    res = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    return res.wasSuccessful(), f"{res.testsRun} test, {len(res.failures) + len(res.errors)} failed"


def ruleset_exception_test() -> tuple[bool, str]:
    """Run the offline made-up ruleset and exception cases from scripts/test_repo_gate_test.py."""
    suite = unittest.defaultTestLoader.loadTestsFromModule(_load_ruleset_test_module())
    res = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    return res.wasSuccessful(), f"{res.testsRun} tests, {len(res.failures) + len(res.errors)} failed"


def _load_test_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("t_aam", ROOT / "test-agent-approved-merge.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_ruleset_test_module():
    import importlib.util
    sys.modules.setdefault("repo_gate_test", sys.modules[__name__])
    spec = importlib.util.spec_from_file_location("t_rgt", Path(__file__).resolve().parent / "test_repo_gate_test.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="only the offline self-approval and ruleset-exception tests")
    ap.add_argument("--repos", help="comma list; default is every in-scope repo")
    args = ap.parse_args(argv)
    failures = 0
    ok, detail = self_approval_test()
    print(f"{'PASS' if ok else 'FAIL'}  merge-bot: author cannot approve own PR ({detail})")
    failures += not ok
    ok, detail = ruleset_exception_test()
    print(f"{'PASS' if ok else 'FAIL'}  ruleset exceptions: offline made-up ruleset tests ({detail})")
    failures += not ok
    if not args.offline:
        for repo in (args.repos.split(",") if args.repos else REPOS):
            for name, good, why, exc_reason in check_repo(repo):
                print(format_result(repo, name, good, why, exc_reason))
                failures += not good
    print(f"\nRESULT: {'PASS' if not failures else 'FAIL'} ({failures} failing)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
