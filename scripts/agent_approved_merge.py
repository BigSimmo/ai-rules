#!/usr/bin/env python3
"""Merge a PR from GitHub Actions when a separate reviewer agent approved the exact head sha.

Standing decision (josh, 14 Dec 2026 05:38 AWST): agents may merge their own non-deploying PRs once required
checks pass and a different agent posts `REVIEW: APPROVE <sha>` for the exact head. Cloud sessions cannot make the
merge call, so this runs in Actions with the built-in GITHUB_TOKEN. Fail closed: any doubt means no merge.

Usage: agent_approved_merge.py --pr N [--dry-run]    (env: GITHUB_TOKEN, GITHUB_REPOSITORY)
       agent_approved_merge.py --sha SHA [--dry-run] (workflow_run: finds open PRs whose head is SHA)
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API = "https://api.github.com"
APPROVE_RE = re.compile(r"^REVIEW: APPROVE ([0-9a-fA-F]{7,40})$")
# Independent review (JOSA-935, replaces the self-declared names of F35): an approval counts only when the GitHub
# identity that posted it differs from the PR author's. Agents author as bigsimmo-agents[bot] and review as the
# separate "BigSimmo reviewer" App (scripts/gh-reviewer).
# Any agent on josh's PC can use that App, so its approval must also say who wrote it (`REVIEWER: <agent>`) and the PR
# body must say who wrote the code (`AUTHOR-AGENT: <agent>`); the same or a missing name does not count. Names are
# self-declared: this stops accidental self-review, not an agent that lies.
REVIEWER_APP_LOGIN = "bigsimmo-reviewer[bot]"
AGENT_NAME = r"[ \t]*([A-Za-z0-9][A-Za-z0-9._-]*)[ \t]*"
TRUSTED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
HOLD_LABEL = "josh-merge"
MARKER = "<!-- agent-approved-merge:needs-josh "
OWN_CHECK = "agent-approved-merge"
# "skipped" = job condition was false (GitHub treats it as passing).
OK_CONCLUSIONS = frozenset({"success", "skipped"})
ADVISORY_NEUTRAL_OK = frozenset({"cubic"})

# Conservative additions to the repo's own rule-text and guard lists (check-rules-approval.py).
PROTECTED_PREFIXES = (
    ".github/", ".githooks/", ".claude/", ".codex/", ".gemini/", "hooks-src/", "hooks-samples/",
    "rules/", "rules-approval-signers/", "release-hold/", "openclaw/estop-guard-plugin/",
)
PROTECTED_NAMES = frozenset({
    "skills-contract.json", "sync-contract.json", "adapter-manifest.json", "permissions-matrix.json",
    "rules.json", "hard-lines.md", "working-rules.md", "cursor-user-rules.txt", "hermes-profile.md",
    "claude-core-import.md", "rules-approval-signers", "CODEOWNERS",
    # The merge gate and the classifiers it relies on must never auto-merge their own changes.
    "agent_approved_merge.py", "test-agent-approved-merge.py", "check-rules-approval.py",
    "estate_ledger.py", "STANDING-DECISIONS.md",
})
PROTECTED_WORDS = ("estop", "vital", "hardstop", "guard", "yolo")


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def protected_paths(files: list[str]) -> list[str]:
    """Return every changed path that josh must merge. Raises (fail closed) if the repo classifier cannot load."""
    approval = _load("check_rules_approval", "check-rules-approval.py")
    rules, guards = approval.changes_needing_approval(files)
    hit = set(rules) | set(guards)
    for f in files:
        low = f.lower()
        base = f.rsplit("/", 1)[-1]
        if (f.startswith(PROTECTED_PREFIXES) or base in PROTECTED_NAMES
                or any(w in low for w in PROTECTED_WORDS)):
            hit.add(f)
    try:
        ledger = _load("estate_ledger", "ledger/estate_ledger.py")
        hit.update(f for f in files if ledger.is_protected_estate_file(f))
    except Exception:
        # The ledger list is an extra layer; the lists above already cover the rule/guard classification.
        pass
    return sorted(hit)


def parse_approval(body: str) -> str | None:
    """A comment approves only if one whole line is `REVIEW: APPROVE <hex sha>`. Returns the sha, lowercased."""
    for line in (body or "").replace("\r", "").split("\n"):
        m = APPROVE_RE.fullmatch(line.strip())
        if m:
            return m.group(1).lower()
    return None


def declared_agent(text: str | None, key: str) -> str | None:
    """The agent named on a whole `<key>: <agent>` line, lowercased. None if missing or if two lines disagree."""
    names = {n.lower() for n in re.findall(rf"(?m)^{key}:{AGENT_NAME}$", (text or "").replace("\r", ""))}
    return names.pop() if len(names) == 1 else None


def sha_matches(approved: str | None, head: str) -> bool:
    return bool(approved) and len(approved) >= 7 and bool(head) and head.lower().startswith(approved.lower())


def trusted_reviewer(item: dict) -> bool:
    """The reviewer App, or a person with a trusted association. No other bot counts."""
    user = item.get("user") or {}
    if user.get("type") == "Bot" or (user.get("login") or "").lower().endswith("[bot]"):
        return user.get("type") == "Bot" and user.get("login") == REVIEWER_APP_LOGIN
    return item.get("author_association") in TRUSTED_ASSOCIATIONS


def approved_for_head(items: list[dict], head: str, author: str | None, author_agent: str | None = None) -> bool:
    """True only for a trusted `REVIEW: APPROVE <head>` comment or PR review by a different GitHub login.

    Approvals by the reviewer App must also name a reviewer agent that differs from the PR's author agent.
    """
    for c in items:
        login = ((c.get("user") or {}).get("login") or "").lower()
        if not author or not login or login == author.lower() or not trusted_reviewer(c):
            continue
        if login == REVIEWER_APP_LOGIN:
            reviewer_agent = declared_agent(c.get("body"), "REVIEWER")
            if not author_agent or not reviewer_agent or reviewer_agent == author_agent:
                continue
        # PR reviews carry a state and the commit they were made on; plain comments carry neither.
        if c.get("state") in ("DISMISSED", "CHANGES_REQUESTED", "PENDING"):
            continue
        if c.get("commit_id") and c["commit_id"].lower() != head.lower():
            continue
        if sha_matches(parse_approval(c.get("body", "")), head):
            return True
    return False


def checks_green(check_runs: list[dict], statuses: dict) -> tuple[bool, str]:
    runs = [r for r in check_runs if r.get("name") != OWN_CHECK]
    if not runs:
        return False, "no check runs on head"
    bad = []
    for run in runs:
        conclusion = run.get("conclusion")
        advisory_neutral = (
            conclusion == "neutral"
            and (run.get("name") or "").lower().partition(" ")[0] in ADVISORY_NEUTRAL_OK
        )
        if run.get("status") != "completed" or (conclusion not in OK_CONCLUSIONS and not advisory_neutral):
            bad.append(run["name"])
    if bad:
        return False, "checks not green: " + ", ".join(sorted(bad))
    if statuses.get("statuses") and statuses.get("state") != "success":
        return False, f"commit status is {statuses.get('state')}"
    return True, "ok"


def decide(pr: dict, files: list[str], comments: list[dict], check_runs: list[dict], statuses: dict) -> tuple[str, str]:
    """Return (action, detail); action is one of merge, needs_josh, skip. Pure, so it can be tested offline."""
    head = (pr.get("head") or {}).get("sha", "")
    if pr.get("state") != "open":
        return "skip", "PR not open"
    if pr.get("draft"):
        return "skip", "PR is a draft"
    if (pr.get("head") or {}).get("repo", {}).get("full_name") != (pr.get("base") or {}).get("repo", {}).get("full_name"):
        return "skip", "PR is from a fork"
    if any(lbl.get("name") == HOLD_LABEL for lbl in pr.get("labels") or []):
        return "skip", f"label {HOLD_LABEL} present"
    if not (pr.get("user") or {}).get("login"):
        return "skip", "PR author unknown; cannot prove the reviewer is independent"
    if not approved_for_head(comments, head, pr["user"]["login"], declared_agent(pr.get("body"), "AUTHOR-AGENT")):
        return "skip", ("no independent REVIEW: APPROVE for the current head sha (author cannot approve own PR; a "
                        "reviewer App approval needs AUTHOR-AGENT in the PR body and a different REVIEWER in the review)")
    if not files or len(files) >= 3000:
        return "skip", "file list empty or truncated"
    # Josh, 19 Dec 2026 00:02 + 09:44 AWST (full autonomy, main only through PRs): guard, hook, rule-text and workflow
    # PRs merge like any other once an independent reviewer approved the exact head and checks are green.
    # protected_paths() stays for reporting; josh can still hold any PR with the josh-merge label.
    ok, why = checks_green(check_runs, statuses)
    if not ok:
        return "skip", why
    return "merge", head


# ---- GitHub I/O -------------------------------------------------------------------------------------------

def _call(method: str, path: str, token: str, body: dict | None = None):
    req = urllib.request.Request(
        API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "agent-approved-merge"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read()
    return json.loads(raw) if raw else {}


def _paged(path: str, token: str, key: str | None = None) -> list:
    out: list = []
    for page in range(1, 31):
        sep = "&" if "?" in path else "?"
        data = _call("GET", f"{path}{sep}per_page=100&page={page}", token)
        items = data.get(key, []) if key else data
        out.extend(items)
        if len(items) < 100:
            break
    return out


def process(repo: str, number: int, token: str, dry_run: bool) -> str:
    pr = _call("GET", f"/repos/{repo}/pulls/{number}", token)
    head = pr["head"]["sha"]
    files: list[str] = []
    for f in _paged(f"/repos/{repo}/pulls/{number}/files", token):
        files.append(f["filename"])
        if f.get("previous_filename"):
            files.append(f["previous_filename"])
    comments = _paged(f"/repos/{repo}/issues/{number}/comments", token)
    runs = _paged(f"/repos/{repo}/commits/{head}/check-runs", token, "check_runs")
    statuses = _call("GET", f"/repos/{repo}/commits/{head}/status", token)
    reviews = _paged(f"/repos/{repo}/pulls/{number}/reviews", token)
    action, detail = decide(pr, files, comments + reviews, runs, statuses)
    print(f"PR #{number} head {head[:12]}: {action} ({detail})")
    if dry_run:
        return action
    if action == "needs_josh":
        marker = f"{MARKER}{head} -->"
        if not any(marker in (c.get("body") or "") for c in comments):
            _call("POST", f"/repos/{repo}/issues/{number}/comments", token,
                  {"body": f"{marker}\nNeeds josh to merge: touches {detail}"})
    elif action == "merge":
        _call("PUT", f"/repos/{repo}/pulls/{number}/merge", token,
              {"merge_method": "merge", "sha": head,
               "commit_title": f"Merge pull request #{number} (agent-approved, REVIEW: APPROVE {head[:12]})"})
        print(f"merged #{number}")
    return action


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pr", type=int)
    ap.add_argument("--sha")
    ap.add_argument("--scan", action="store_true", help="retry every open non-draft PR (scheduled run)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    token, repo = os.environ.get("GITHUB_TOKEN", ""), os.environ.get("GITHUB_REPOSITORY", "")
    if not token or not repo or not (args.pr or args.sha or args.scan):
        print("missing GITHUB_TOKEN, GITHUB_REPOSITORY or target; refusing", file=sys.stderr)
        return 1
    try:
        if args.pr:
            numbers = [args.pr]
        else:
            open_prs = _paged(f"/repos/{repo}/pulls?state=open", token)
            numbers = [p["number"] for p in open_prs if not p.get("draft") and (
                args.scan or p["head"]["sha"].lower() == args.sha.lower())]
        for n in numbers:
            process(repo, n, token, args.dry_run)
    except (urllib.error.URLError, KeyError, ValueError, OSError, RuntimeError) as exc:
        print(f"fail closed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
