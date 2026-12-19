#!/usr/bin/env python3
"""B2 (JOSA-1012): open one PR per repo adding the shared CODEOWNERS and AGENTS.md where missing.

Usage: python scripts/repo_guard_rollout.py REPO [REPO ...]   (needs `gh` signed in; never pushes to the default branch)
"""
from __future__ import annotations

import base64
import json
import subprocess
import sys

OWNER = "BigSimmo"
BRANCH = "claude/josa-1012-guard-rails"
FILES = {
    ".github/CODEOWNERS": (
        "# Keystone files (B2, JOSA-1012): changes need josh's review.\n"
        "# Enforced once the default-branch-safety ruleset has require_code_owner_review on.\n"
        "/.github/CODEOWNERS @BigSimmo\n/AGENTS.md @BigSimmo\n"),
    "AGENTS.md": (
        "# Agent rules for this repo\n\n"
        "Shared rules: `core.md` in https://github.com/BigSimmo/ai-rules (read it first; this file only adds repo-specific notes).\n\n"
        "- Never push to the default branch or force-push. Work on a branch and open a PR.\n"
        "- A PR is approved by a different agent than its author. The PR body says `AUTHOR-AGENT: <name>`; the\n"
        "  reviewer comments `REVIEW: APPROVE <full head sha>` plus a line `REVIEWER: <name>`.\n"
        "- GitGuardian must pass. No keys, tokens or patient data in the repo or its history.\n"
        "- Hard lines (secrets, deletes, clinical, mail, spend, ESTOP) are unchanged; ask Josh once at those.\n"),
}


def gh(*args: str, body: dict | None = None) -> tuple[int, str]:
    cmd = ["gh", "api", *args] + (["--input", "-"] if body is not None else [])
    p = subprocess.run(cmd, input=json.dumps(body) if body is not None else None, capture_output=True, text=True, encoding="utf-8")
    return p.returncode, p.stdout + p.stderr


def rollout(repo: str) -> str:
    rc, out = gh(f"repos/{OWNER}/{repo}", "--jq", ".default_branch")
    if rc:
        return f"{repo}: cannot read repo ({out.strip()[:80]})"
    base = out.strip()
    missing = [p for p in FILES if gh(f"repos/{OWNER}/{repo}/contents/{p}?ref={base}")[0] != 0]
    if not missing:
        return f"{repo}: nothing missing"
    rc, sha = gh(f"repos/{OWNER}/{repo}/git/ref/heads/{base}", "--jq", ".object.sha")
    if rc:
        return f"{repo}: no base sha ({sha.strip()[:80]})"
    rc, out = gh(f"repos/{OWNER}/{repo}/git/refs", "-X", "POST", body={"ref": f"refs/heads/{BRANCH}", "sha": sha.strip()})
    if rc and "already exists" not in out:
        return f"{repo}: branch failed ({out.strip()[:80]})"
    for path in missing:
        rc, out = gh(f"repos/{OWNER}/{repo}/contents/{path}", "-X", "PUT", body={
            "message": f"Add {path} (B2 guard rails, JOSA-1012)\n\nCo-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>",
            "content": base64.b64encode(FILES[path].encode()).decode(), "branch": BRANCH})
        if rc:
            return f"{repo}: write {path} failed ({out.strip()[:80]})"
    pr = subprocess.run(
        ["gh", "pr", "create", "--repo", f"{OWNER}/{repo}", "--base", base, "--head", BRANCH,
         "--title", "B2 guard rails: CODEOWNERS and AGENTS.md (JOSA-1012)",
         "--body", "Adds " + ", ".join(missing) + ".\n\nAUTHOR-AGENT: claude-cli\n\nNo secrets or patient data; text only.\n\n"
                   "🤖 Generated with [Claude Code](https://claude.com/claude-code)"],
        capture_output=True, text=True, encoding="utf-8")
    return f"{repo}: {(pr.stdout or pr.stderr).strip().splitlines()[-1]}"


if __name__ == "__main__":
    for r in sys.argv[1:]:
        print(rollout(r))
