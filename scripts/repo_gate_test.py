#!/usr/bin/env python3
"""B2 gate test (JOSA-1012): every repo shows the same branch rules, scanner and agent rules file, and a test PR
cannot be approved or merged by its own author. Daily check as well as the build gate. Made-up data only.

Usage: python scripts/repo_gate_test.py [--offline] [--repos a,b,c]
Exit 0 = every part PASS; 1 = at least one FAIL. Needs `gh` signed in for the live part.
Ward-family repos are left out on purpose: the PC guard keeps live Ward calls out of this script's scope.
"""
from __future__ import annotations

import argparse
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
    "ai-rules", "agent-estate", "openclaw-hermes-config-backups", "openclaw-pc-integrations", "hermes-agent",
    "josh-mcp-gateway", "cloudflare-edge-hub", "clinical-rag-mcp", "outlook-local-mcp", "zotero-local-mcp",
    "cloud-docling-mcp", "openclaw-backups-enc",
]
SCANNER_CHECK = "GitGuardian Security Checks"
# Public repos are an owner decision (I16, I17), reported as FAIL until Josh decides or they are made private.
ALLOWED_PUBLIC: set[str] = set()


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
    if pr and not pr.get("require_code_owner_review"):
        bad.append("code-owner review off")
    if pr and not pr.get("dismiss_stale_reviews_on_push"):
        bad.append("stale reviews not dismissed")
    if rs.get("bypass_actors"):
        bad.append("has bypass actors")
    checks = [c.get("context") for c in rules.get("required_status_checks", {}).get("required_status_checks", [])]
    if SCANNER_CHECK not in checks:
        bad.append(f"scanner '{SCANNER_CHECK}' not required")
    return bad


def check_repo(repo: str) -> list[tuple[str, bool, str]]:
    out: list[tuple[str, bool, str]] = []
    rc, info = gh(f"repos/{OWNER}/{repo}")
    if rc:
        return [("repo readable", False, str(info)[:120])]
    vis = info["visibility"]
    out.append(("private", vis == "private" or repo in ALLOWED_PUBLIC, f"visibility={vis}"))
    rc, rulesets = gh(f"repos/{OWNER}/{repo}/rulesets")
    if rc or not rulesets:
        out.append(("ruleset", False, "no ruleset on the repo"))
    else:
        results = []
        for r in rulesets:
            rc2, full = gh(f"repos/{OWNER}/{repo}/rulesets/{r['id']}")
            results.append(ruleset_problems(full) if not rc2 else ["unreadable"])
        probs = [] if any(not x for x in results) else [p for x in results for p in x]
        out.append(("ruleset", not probs, "; ".join(dict.fromkeys(probs)) or "ok"))
    present = [p for p in (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS") if gh(f"repos/{OWNER}/{repo}/contents/{p}")[0] == 0]
    out.append(("CODEOWNERS", bool(present), present[0] if present else "missing"))
    rules_file = [p for p in (("core.md",) if repo == "ai-rules" else ("AGENTS.md",)) if gh(f"repos/{OWNER}/{repo}/contents/{p}")[0] == 0]
    out.append(("agent rules file", bool(rules_file), rules_file[0] if rules_file else "AGENTS.md missing"))
    return out


def self_approval_test() -> tuple[bool, str]:
    """Run the offline self-approval cases (made-up PR and comments) from test-agent-approved-merge.py."""
    suite = unittest.defaultTestLoader.loadTestsFromName("Tests.test_author_cannot_approve_own_pr",
                                                         _load_test_module())
    res = unittest.TextTestRunner(stream=open("nul" if sys.platform == "win32" else "/dev/null", "w"), verbosity=0).run(suite)
    return res.wasSuccessful(), f"{res.testsRun} test, {len(res.failures) + len(res.errors)} failed"


def _load_test_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("t_aam", ROOT / "test-agent-approved-merge.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="only the self-approval logic test")
    ap.add_argument("--repos", help="comma list; default is every in-scope repo")
    args = ap.parse_args(argv)
    failures = 0
    ok, detail = self_approval_test()
    print(f"{'PASS' if ok else 'FAIL'}  merge-bot: author cannot approve own PR ({detail})")
    failures += not ok
    if not args.offline:
        for repo in (args.repos.split(",") if args.repos else REPOS):
            for name, good, why in check_repo(repo):
                print(f"{'PASS' if good else 'FAIL'}  {repo}: {name} ({why})")
                failures += not good
    print(f"\nRESULT: {'PASS' if not failures else 'FAIL'} ({failures} failing)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
