#!/usr/bin/env python3
"""B2 (JOSA-1012): put the shared default-branch-safety ruleset on a repo (create, or update the existing one).

Usage: python scripts/repo_ruleset_apply.py REPO [REPO ...] [--dry-run]
Undo (one step): delete the created ruleset id printed here, or PUT back the JSON saved in Backups/claude-work/josa-1012.
Shared profile = what repo_gate_test.py checks: PR required, code-owner review, stale reviews dismissed, no
deletion or non-fast-forward, no bypass actors, GitGuardian required.
"""
from __future__ import annotations

import json
import subprocess
import sys

OWNER = "BigSimmo"
NAME = "default-branch-safety"
PROFILE = {
    "name": NAME, "target": "branch", "enforcement": "active", "bypass_actors": [],
    "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
    "rules": [
        {"type": "deletion"}, {"type": "non_fast_forward"},
        {"type": "pull_request", "parameters": {
            "required_approving_review_count": 0, "dismiss_stale_reviews_on_push": True, "require_code_owner_review": True,
            "require_last_push_approval": False, "required_review_thread_resolution": False,
            "allowed_merge_methods": ["merge", "squash", "rebase"]}},
        {"type": "required_status_checks", "parameters": {
            "strict_required_status_checks_policy": False, "do_not_enforce_on_create": False,
            "required_status_checks": [{"context": "GitGuardian Security Checks"}]}},
    ],
}


def gh(*args: str, body: dict | None = None) -> tuple[int, str]:
    p = subprocess.run(["gh", "api", *args] + (["--input", "-"] if body is not None else []),
                       input=json.dumps(body) if body is not None else None, capture_output=True, text=True, encoding="utf-8")
    return p.returncode, p.stdout + p.stderr


def apply(repo: str, dry: bool) -> str:
    rc, out = gh(f"repos/{OWNER}/{repo}/rulesets")
    if rc:
        return f"{repo}: cannot list rulesets ({out.strip()[:80]})"
    existing = [r for r in json.loads(out) if r["name"] == NAME]
    if dry:
        return f"{repo}: would {'update ' + str(existing[0]['id']) if existing else 'create'}"
    if existing:
        rc, out = gh(f"repos/{OWNER}/{repo}/rulesets/{existing[0]['id']}", "-X", "PUT", body=PROFILE)
    else:
        rc, out = gh(f"repos/{OWNER}/{repo}/rulesets", "-X", "POST", body=PROFILE)
    return f"{repo}: {'FAILED ' + out.strip()[:120] if rc else 'ok id=' + str(json.loads(out)['id'])}"


if __name__ == "__main__":
    dry = "--dry-run" in sys.argv
    for r in [a for a in sys.argv[1:] if not a.startswith("--")]:
        print(apply(r, dry))
