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
# A verdict line: `REVIEW: APPROVE <sha>` or `REVIEW: CHANGES <sha>` (`REVIEWER:` also accepted), starting in column 0.
# The sha must not run on into more hex. What follows the sha is checked by _clean_note() for APPROVE.
VERDICT_RE = re.compile(r"^REVIEW(?:ER)?: (APPROVE|CHANGES) ([0-9a-fA-F]{7,40})(?![0-9a-fA-F])(.*)$")
# Text after an approving sha is allowed only as one short parenthesised note, e.g. `(claude-duet, all findings
# fixed)`. A note that could attach a condition, retract the approval or carry another verdict turns the line into a
# hold (it blocks, like CHANGES). Josh, 20 Dec 2026: an approval with conditions attached must not count.
NOTE_RE = re.compile(r"[ \t]+\(([^()]{1,120})\)")
NOTE_REFUSE_RE = re.compile(
    r"review(?:er)?\s*:|\bchanges\b|n't\b|\b(?:once|after|when|whenever|if|unless|until|till|pending|provided|"
    r"providing|assuming|assume|but|except|excepting|subject\s+to|conditional|conditionally|conditions?|only|not|no|"
    r"yet|before|later|however|though|although|need|needs|must|should|todo|tbd|wip|hold|wait|blocker|blocking)\b",
    re.I)
FENCE_RE = re.compile(r"^( *)(`{3,}|~{3,})")
# Independent review (F35, JOSA-1012): every agent shares one GitHub login, so the login cannot tell author from
# reviewer. Names are self-declared (honour-system convention, not a security boundary; a second GitHub identity,
# F51, is the real fix) and the PR body is read at merge time. The PR body declares `AUTHOR-AGENT: <name>`; the approval comment declares `REVIEWER: <name>`.
AUTHOR_AGENT_RE = re.compile(r"^AUTHOR-AGENT:[ \t]*([A-Za-z0-9._-]+)[ \t]*$", re.M)
REVIEWER_RE = re.compile(r"^REVIEWER:[ \t]*([A-Za-z0-9._-]+)[ \t]*$", re.M)
# `REVIEWER: APPROVE` / `REVIEWER: CHANGES` on their own are verdict words, never a reviewer's name.
NOT_REVIEWER_NAMES = frozenset({"approve", "changes"})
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


def visible_lines(body: str) -> list[str]:
    """Lines outside fenced code blocks, with only trailing whitespace removed (indented lines stay indented).

    A fence opens on any line starting (after any spaces) with three or more backticks or tildes, and closes only on a
    line of the same character, at least as long, indented at most three spaces, with nothing else on it. An
    unclosed fence hides the rest of the comment (fail closed).
    """
    out: list[str] = []
    fence: tuple[str, int] | None = None
    for raw in (body or "").replace("\r", "").split("\n"):
        line = raw.rstrip()
        m = FENCE_RE.match(line)
        if fence is None:
            if m:
                fence = (m.group(2)[0], len(m.group(2)))
                continue
            out.append(line)
        elif (m and len(m.group(1)) <= 3 and m.group(2)[0] == fence[0] and len(m.group(2)) >= fence[1]
              and line.strip() == m.group(2)):
            fence = None
    return out


def _clean_note(rest: str) -> bool:
    """True when the text after an approving sha is empty or one short, unconditional parenthesised note."""
    if rest == "":
        return True
    m = NOTE_RE.fullmatch(rest)
    return bool(m) and not NOTE_REFUSE_RE.search(m.group(1))


def parse_verdicts(body: str) -> list[tuple[str, str]]:
    """Every verdict line in a comment as (verdict, lowercased sha); verdict is `approve` or `changes`.

    Only column-0 lines outside fenced code count. An APPROVE line with any trailing text other than a clean note
    (see _clean_note) is a conditional or doubtful approval and is reported as `changes`, so it blocks.
    """
    out: list[tuple[str, str]] = []
    for line in visible_lines(body):
        m = VERDICT_RE.fullmatch(line)
        if not m:
            continue
        word, sha, rest = m.group(1), m.group(2).lower(), m.group(3)
        out.append(("approve" if word == "APPROVE" and _clean_note(rest) else "changes", sha))
    return out


def parse_approval(body: str) -> str | None:
    """The sha of the first clean `REVIEW: APPROVE <sha>` line (lowercased), or None. See parse_verdicts."""
    for verdict, sha in parse_verdicts(body):
        if verdict == "approve":
            return sha
    return None


def sha_matches(approved: str | None, head: str) -> bool:
    return bool(approved) and len(approved) >= 7 and bool(head) and head.lower().startswith(approved.lower())


def declared_agent(text: str, regex: re.Pattern) -> str | None:
    m = regex.search((text or "").replace("\r", ""))
    return m.group(1).lower() if m else None


def declared_reviewer(body: str) -> str | None:
    """The first `REVIEWER: <name>` line outside fenced code, ignoring the verdict words approve and changes."""
    for line in visible_lines(body):
        m = REVIEWER_RE.fullmatch(line)
        if m and m.group(1).lower() not in NOT_REVIEWER_NAMES:
            return m.group(1).lower()
    return None


def review_state(comments: list[dict], head: str, author: str | None,
                 author_agent: str | None = None) -> str:
    """Return `changes`, `approved` or `none` for the current head.

    Trusted comments are read in order. Each reviewer (login plus declared REVIEWER name) has one verdict for the head:
    their latest comment with a verdict line for it. Within one comment, any CHANGES (or conditional approval) for the
    head beats an approval. If any reviewer's latest verdict is CHANGES, the merge is blocked.

    An approval counts only from a different party than the PR author. Different login: accepted. Same login (the
    shared agent account): accepted only when the PR declares its author agent, the comment declares a REVIEWER, and
    the two names differ. Anything else is self-approval.
    """
    latest: dict[tuple[str, str | None], str] = {}
    for c in comments:
        if c.get("author_association") not in TRUSTED_ASSOCIATIONS:
            continue
        user = c.get("user") or {}
        if user.get("type") == "Bot" and user.get("login") == "github-actions[bot]":
            continue
        verdicts = {v for v, sha in parse_verdicts(c.get("body", "")) if sha_matches(sha, head)}
        if not verdicts:
            continue
        key = ((user.get("login") or "").lower(), declared_reviewer(c.get("body", "")))
        latest[key] = "changes" if "changes" in verdicts else "approve"
    if any(v == "changes" for v in latest.values()):
        return "changes"
    for (login, reviewer), verdict in latest.items():
        if verdict != "approve":
            continue
        if author and login == author.lower():
            if not author_agent or not reviewer or reviewer == author_agent.lower():
                continue
        return "approved"
    return "none"


def approved_for_head(comments: list[dict], head: str, author: str | None,
                      author_agent: str | None = None) -> bool:
    """True only for an independent approval of the head with no standing CHANGES (see review_state)."""
    return review_state(comments, head, author, author_agent) == "approved"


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
    state = review_state(comments, head, (pr.get("user") or {}).get("login"),
                         declared_agent(pr.get("body", ""), AUTHOR_AGENT_RE))
    if state == "changes":
        return "skip", "a reviewer's latest verdict for the current head is REVIEW: CHANGES (or a conditional approval)"
    if state != "approved":
        return "skip", "no independent REVIEW: APPROVE for the current head sha (author cannot approve own PR)"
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
    action, detail = decide(pr, files, comments, runs, statuses)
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
