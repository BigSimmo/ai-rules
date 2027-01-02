#!/usr/bin/env python3
"""Merge a PR from GitHub Actions when its review requirement is met for the exact head sha.

Risk-based review (Josh, 21 Dec 2026): high-risk PRs (high_risk_paths) need a separate reviewer agent's
`REVIEW: APPROVE <sha>`; low-risk PRs merge on green checks plus the author agent's `SELF-REVIEW: PASS <full sha>`
(with `REVIEWER: <AUTHOR-AGENT name>`); an outside approval does not replace it on a low-risk PR.
Two levels (Josh, 21 Dec 2026 18:02 AWST): top-level PRs (top_risk_paths or `RISK: top`) always need an agent's
REVIEW: APPROVE; other high-risk PRs may pass on a clean automatic Codex review of the head plus the self-review.

Standing decision (josh, 14 Dec 2026 05:38 AWST): agents may merge their own non-deploying PRs once required
checks pass and a different agent posts `REVIEW: APPROVE <sha>` for the exact head. Cloud sessions cannot make the
merge call, so this runs in Actions with the built-in GITHUB_TOKEN. Fail closed: any doubt means no merge.

Reviewer format (fail closed). Approve with a column-0 line `REVIEW: APPROVE <full head sha>` and nothing after it, or
only an allow-listed note such as `(all findings fixed)` (see NOTE_PHRASES), plus a line `REVIEWER: <name>`. Marker
keywords are matched case-insensitively. Declaration lines (`AUTHOR-AGENT`, `REVIEWER`, `RISK: high` / `RISK: top`) may
carry trailing text after the name or risk word. Put remarks on later lines: anything else after an approving sha
makes the line a hold that blocks the merge. Any line that reads like `REVIEW: CHANGES` for the head, with or without
a sha, also blocks, including in prose, quotes, unclosed fences and HTML comments; only a closed column-0 fenced
block hides it. A condition written on a later line is not read.

Review cap (Josh, 21 Dec 2026 18:52 AWST; enforced, JOSA-1658). After two review rounds, a `REVIEW: CHANGES`
finding blocks only when an independent reviewer marks that holding comment as a safety hole: a column-0 `SAFETY:`
line, or `RISK: top` (patient data/PHI, secrets/keys, ESTOP, an approval or identity bypass). The author's own
safety label does not count. Any other finding does not block once an independent reviewer has approved the exact
head and the author has recorded one column-0 `FOLLOW-UP:` line (a Paperclip id such as JOSA-123, or a github.com
issue or pull URL). A new head still needs that approval. Checks, ESTOP, the patient filter and owner override are
unchanged: a standing changes verdict still blocks an owner override, and a failing check still blocks.

Two rounds at most (Josh, 22 Dec 2026 22:36 AWST): after a second round that asks for changes, the author's
`MUST-FIX-CLOSED: <full head sha>` with a `TEST:` line replaces a third review (see must_fix_closed).

Usage: agent_approved_merge.py --pr N [--dry-run]    (env: GITHUB_TOKEN, GITHUB_REPOSITORY)
       agent_approved_merge.py --sha SHA [--dry-run] (workflow_run: finds open PRs whose head is SHA)
"""
from __future__ import annotations

import argparse
import base64
import importlib.util
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API = "https://api.github.com"
# A clean approval line: `REVIEW: APPROVE <sha>` (`REVIEWER: APPROVE <sha>` also accepted), in column 0, ASCII only.
# Matched case-insensitively. The sha must not run on into more hex. Only an allow-listed note (see _clean_note)
# may follow it; any other trailing text is a hold.
APPROVE_RE = re.compile(r"^REVIEW(?:ER)?: APPROVE ([0-9a-fA-F]{7,40})(?![0-9a-fA-F])(.*)$", re.I)
# Josh, 20 Dec 2026: an approval with conditions attached must not count. Text after an approving sha is an
# allow-list, not a deny-list: nothing at all, or ` (item, item)` where each item is one of NOTE_PHRASES, `round N`
# or the REVIEWER name the same comment declares. ASCII only. Anything else turns the line into a hold that blocks.
NOTE_RE = re.compile(r"[ \t]+\(([ -'*-~]{1,120})\)")
NOTE_PHRASES = frozenset({
    "all findings fixed", "findings fixed", "re-review", "re-reviewed", "after-the-fact", "independent review",
    "independent reviewer", "verified",
})
NOTE_ROUND_RE = re.compile(r"round [1-9][0-9]?")
# Hold detection (fail closed). After _normalise(), a line that is not a clean approval line is a hold when it starts
# with `review:` (any spacing, any case, any text after it); starts with `reviewer: approve...` followed by a sha
# (a malformed or conditional approval); starts with `request(ed) changes` / `changes requested`; or contains
# `review(er): (request) changes` anywhere. A bare `REVIEWER: <name>` line is not a hold; trailing remarks still are
# if they themselves read as CHANGES or a conditional approval.
HOLD_START_RE = re.compile(
    r"^(?:review\s*:|reviewer\s*:\s*approv\w*\b.*?(?<![0-9a-z])[0-9a-f]{6}|"
    r"(?:request(?:ed|ing)?\s+changes|changes\s+requested)\b)")
HOLD_ANY_RE = re.compile(r"review(?:er)?\s*:\s*(?:request(?:ed|ing)?\s+)?changes")
HEX_TOKEN_RE = re.compile(r"(?<![0-9a-z])[0-9a-f]{6,40}(?![0-9a-z])")
# Letters from other scripts that look like Latin ones, folded to Latin for hold detection only (approvals must be
# plain ASCII anyway).
CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p", "\u0441": "c", "\u0443": "y", "\u0445": "x",
    "\u0456": "i", "\u0455": "s", "\u0458": "j", "\u04bb": "h", "\u0501": "d", "\u051b": "q", "\u051d": "w",
    "\u0410": "a", "\u0412": "b", "\u0415": "e", "\u041a": "k", "\u041c": "m", "\u041d": "h", "\u041e": "o",
    "\u0420": "p", "\u0421": "c", "\u0422": "t", "\u0425": "x", "\u0406": "i", "\u0405": "s", "\u0408": "j",
    "\u03b1": "a", "\u03b5": "e", "\u03bf": "o", "\u03c1": "p", "\u03c5": "u", "\u03b9": "i", "\u03ba": "k",
    "\u0391": "a", "\u0392": "b", "\u0395": "e", "\u0396": "z", "\u0397": "h", "\u0399": "i", "\u039a": "k",
    "\u039c": "m", "\u039d": "n", "\u039f": "o", "\u03a1": "p", "\u03a4": "t", "\u03a5": "y", "\u03a7": "x",
})
# CommonMark fences: 0-3 spaces of indent (a tab or 4+ spaces is an indented code line, not a fence), then 3+
# backticks or tildes. A backtick fence's info string may not contain a backtick (that line is inline code).
FENCE_RE = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")
# Independent review (F35, JOSA-1012): every agent shares one GitHub login, so the login cannot tell author from
# reviewer. Names are self-declared (honour-system convention, not a security boundary; a second GitHub identity,
# F51, is the real fix) and the PR body is read at merge time. The PR body declares `AUTHOR-AGENT: <name>`; the approval comment declares `REVIEWER: <name>`.
# Case-insensitive; the name is the first token, and trailing text on the same line is ignored.
AUTHOR_AGENT_RE = re.compile(r"^AUTHOR-AGENT:[ \t]*([A-Za-z0-9._-]+)(?![A-Za-z0-9._-]).*$", re.I | re.M)
REVIEWER_RE = re.compile(r"^REVIEWER:[ \t]*([A-Za-z0-9._-]+)(?![A-Za-z0-9._-])(.*)$", re.I)
# Words that read as a verdict or a retraction are never a reviewer's name (compared case-folded, . _ - removed).
NOT_REVIEWER_NAMES = frozenset({
    "approve", "approved", "approves", "approving", "approval", "lgtm", "sgtm", "change", "changes",
    "changesrequested", "changerequested", "requestchanges", "requestedchanges", "requested", "request", "ok", "okay",
    "yes", "no", "accept", "accepted", "pass", "passed", "fine", "good", "ship", "shipit", "merge", "merged", "reject",
    "rejected", "block", "blocked", "blocking", "hold", "held", "done", "verified", "none", "null", "na", "retract",
    "retracted", "withdraw", "withdrawn", "ignore", "ignored", "superseded", "void", "revoked", "cancelled", "canceled",
})
# Raw HTML blocks whose content GitHub does not show as plain text (CommonMark HTML block type 1).
RAW_HTML_RE = re.compile(r"^ {0,3}<(script|pre|style|textarea)(?:[\s>]|$)")
TRUSTED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
# The BigSimmo agents GitHub App posts the codex agent's reviews; GitHub reports it as CONTRIBUTOR, so the
# association test alone ignores it. This one exact login counts as a trusted reviewer (every other untrusted
# association or login stays ignored). It is a reviewer only: it is never the PR author's own agent.
# The reviews-only App (Josh, 24 Dec 2026 19:45 AWST: "yes, add the reviewer") has never committed, so GitHub gives it no
# association; its fixed account number proves who it is.
REVIEW_APP = {"login": "bigsimmo-reviewer[bot]", "id": 371360510}
TRUSTED_REVIEWER_BOTS = frozenset({"bigsimmo-agents[bot]", REVIEW_APP["login"]})


def trusted_commenter(c: dict) -> bool:
    """A comment from a trusted association, or from one of the two trusted Apps (exact login, type Bot)."""
    user = c.get("user") or {}
    if (user.get("login") or "").lower() == REVIEW_APP["login"]:
        return user.get("type") == "Bot" and type(REVIEW_APP["id"]) is int and user.get("id") == REVIEW_APP["id"]
    if c.get("author_association") in TRUSTED_ASSOCIATIONS:
        return True
    return (user.get("type") == "Bot" and (user.get("login") or "").lower() in TRUSTED_REVIEWER_BOTS
            and c.get("author_association") == "CONTRIBUTOR")
HOLD_LABEL = "josh-merge"


def hold_label(pr: dict) -> str | None:
    """The first label that stops this robot: josh-merge, hold, or an agent's own `hold: <agent>`, in any letter case."""
    for label in pr.get("labels") or []:
        name = str(label.get("name") or "")
        if re.fullmatch(rf"{HOLD_LABEL}|hold(\s*:.*)?", name.strip(), re.I | re.S):
            return name
    return None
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
    "estate_ledger.py", "STANDING-DECISIONS.md", "AGENT-CONTRACT.md",
})
PROTECTED_WORDS = ("estop", "vital", "hardstop", "guard", "yolo")  # whole path tokens, see path_has_word
# Risk-based review (Josh, 21 Dec 2026 17:09 AWST: "only require a review for high risk PRs to prevent this
# backlog"; narrowed 21 Dec 2026 22:22 AWST, friction item 22). A PR is high risk when it touches a protected path
# above, or a path naming the real safety surface: guards and hard stops, ESTOP, the patient filter and PHI
# redaction, secrets and keys, approval files and signers, hooks registered in HOOKS.md, core rule text, workflows
# and this merge bot. Words match WHOLE path tokens (split on / . _ -), plus a plural "s", never loose substrings,
# so token-habits.md, deploy-steps.md, send-to-local, gateway or policy docs are ordinary. Fail closed only inside
# this list. High-risk PRs need an independent `REVIEW: APPROVE <sha>` (or Codex-clean + self-review, or owner
# override + self-review); every other PR merges on green checks and resolved threads.
HIGH_RISK_WORDS = (
    "phi", "patient-filter", "light-filter", "light-finder", "redact", "redaction", "secret", "credential", "onepassword",
    "agentvault", "signer",
    "approve", "approval", "approver", "owner-approval", "hard-line", "hardline", "hard-stop", "hardstop", "emergency-stop",
    "estop", "guard", "guard-proxy", "privacy", "clinical",
)
# Path segments that mark key material without catching words like "monkey" or "keyboard".
HIGH_RISK_SEGMENTS = frozenset({"key", "keys", "pem", "env", "oauth", "estop"})
HIGH_RISK_BASENAMES = frozenset({"core.md", "global-rules.md", "hard-lines.md", "agent-contract.md", "protected.json"})
_TOKEN_SPLIT_RE = re.compile(r"[/._-]+")


def path_tokens(path: str) -> list[str]:
    return [t for t in _TOKEN_SPLIT_RE.split(path.lower()) if t]


def path_has_word(path: str, words, tokens: list[str] | None = None) -> bool:
    """True when any word (a dash-joined phrase) equals consecutive whole path tokens, optionally plural."""
    tokens = path_tokens(path) if tokens is None else tokens
    for word in words:
        parts = word.lower().split("-")
        for i in range(len(tokens) - len(parts) + 1):
            if all(tokens[i + j] in (parts[j], parts[j] + "s") for j in range(len(parts))):
                return True
    return False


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
                or path_has_word(f, PROTECTED_WORDS)):
            hit.add(f)
    try:
        ledger = _load("estate_ledger", "ledger/estate_ledger.py")
        hit.update(f for f in files if ledger.is_protected_estate_file(f))
    except Exception:
        # The ledger list is an extra layer; the lists above already cover the rule/guard classification.
        pass
    return sorted(hit)


# Judge what a change does, not its folder (Josh, 22 Dec 2026 22:36 AWST): documents and tests never need an outside
# review. Same tests as isDocOrTest in agent-estate's guard-review. In this repository many documents ARE the rules
# agents follow, so rule text, guard files and everything under a protected folder are never treated as documents.
_DOC_RE = re.compile(r"\.(?:md|txt|rst)$")
# A test is known by its own name: a helper or data file in a tests/ or fixtures/ folder may be used by running code.
_TEST_RE = re.compile(r"(?:^|/)test[-_][^/]*\.(?:mjs|cjs|js|ts|py)$|\.(?:test|spec|e2e)\.[a-z0-9]+$|_test\.py$")
_NOT_DOC_BASE_RE = re.compile(r"^(?:agents|claude|gemini|skill)\.md$|^requirements.*\.txt$|^codeowners$")
# Most text outside these folders is installed on agents as instructions (the sync-contract.json sources, public/, the
# skills and their references), so only a README or a page in one of these is an ordinary document. A page the core
# rules send agents to by path is rule text too, wherever it is kept.
DOC_FOLDERS = ("docs/", "archive/", "proposals/", "drafts/")
INSTRUCTION_FOLDERS = ("skills/", "public/")
RULE_TEXTS = ("core.md", "global-rules.md", "hard-lines.md", "working-rules.md", "AGENT-CONTRACT.md")


def ordinary_document(low: str) -> bool:
    """True for a lower-case document path that no agent is told to follow. Raises if the core rules cannot be read."""
    if not _DOC_RE.search(low) or low.startswith(INSTRUCTION_FOLDERS):
        return False
    if not low.startswith(DOC_FOLDERS) and not low.rsplit("/", 1)[-1].startswith("readme"):
        return False
    return not any(low in (ROOT / name).read_text(encoding="utf-8").lower() for name in RULE_TEXTS)


def never_reviewed(path: str) -> bool:
    """True for a document or test that sets no rule and enforces nothing. Raises if the classifier cannot load."""
    low = path.lower()
    base = low.rsplit("/", 1)[-1]
    named = {n.lower() for n in PROTECTED_NAMES} | HIGH_RISK_BASENAMES | TOP_RISK_BASENAMES | {HOOK_REGISTRY.lower()}
    # Text kept in a clinical folder can feed a clinical answer, so it is content, not a note about the work.
    # A protected folder or a script the hook registry names wins over a test-like file name.
    if (base in named or _NOT_DOC_BASE_RE.search(base) or low.startswith(PROTECTED_PREFIXES)
            or (base in registered_hook_names() and not _DOC_RE.search(low))
            or re.search(r"(?:^|/)clinical/", low)):
        return False
    rules, guards = _load("check_rules_approval", "check-rules-approval.py").changes_needing_approval([path])
    if rules or guards:
        return False
    return bool(_TEST_RE.search(low)) or ordinary_document(low)


def high_risk_paths(files: list[str]) -> list[str]:
    """Every changed path that needs a review: protected_paths() plus whole-token HIGH_RISK_WORDS/SEGMENTS."""
    files = [f for f in files if not never_reviewed(f)]
    hit = set(protected_paths(files))
    for f in files:
        if (f.lower().rsplit("/", 1)[-1] in HIGH_RISK_BASENAMES or path_has_word(f, HIGH_RISK_WORDS)
                or HIGH_RISK_SEGMENTS & set(path_tokens(f))):
            hit.add(f)
    return sorted(hit)


SELF_REVIEW_RE = re.compile(r"^SELF-REVIEW: PASS ([0-9a-fA-F]{40})(.*)$", re.I)
RISK_HIGH_RE = re.compile(r"^RISK:[ \t]*high\b.*$", re.I)
RISK_TOP_RE = re.compile(r"^RISK:[ \t]*top\b.*$", re.I)

# Two levels (Josh, 21 Dec 2026 18:02 AWST card "Two levels"): the top level always needs a reviewer agent's
# REVIEW: APPROVE; every other high-risk PR may instead pass on a clean automatic Codex review of the exact head
# plus the author's self-review.
TOP_RISK_WORDS = ("estop", "emergency-stop", "hardstop", "hard-stop", "hard-line", "hardline", "phi",
                  "patient-filter", "light-filter", "light-finder", "redact", "redaction", "secret", "credential",
                  "onepassword", "agentvault",
                  "signer", "approve", "approval", "approver", "owner-approval", "guard-proxy",
                  # Enforcement modules that carry ESTOP or hard-line checks under generic names.
                  "shell-gate", "shell-guard", "guard-adapter", "shared-guard", "cloud-intake")
TOP_RISK_SEGMENTS = frozenset({"key", "keys", "pem", "env", "oauth"})
# The canonical patient-filter/secret pattern spec loaded by patient-filter.mjs and patient_filter.py.
TOP_RISK_BASENAMES = frozenset({"sensitive-patterns.json", "protected.json"})  # protected.json = pc-monitor protected-target list
# Guard code is where ESTOP, the patient filter and hard lines are enforced, often under generic names
# (protect-ward-flow.mjs, memory-guard.mjs). Any guard/protect code file is top level; docs about guards are not.
TOP_RISK_CODE_WORDS = ("guard", "protect")  # registered hooks are matched by name via HOOKS.md
DOC_SUFFIXES = (".md", ".txt", ".rst")
CODEX_BOT = "chatgpt-codex-connector[bot]"
# Any state marker counts, well-formed or not, so a malformed newest state fails closed instead of being skipped.
CODEX_STATE_PREFIX_RE = re.compile(r"<!--\s*codex-review-state:v1")


HOOK_REGISTRY = "HOOKS.md"
HOOK_DIRS = (".githooks/", "hooks-src/", "hooks-samples/", ".claude/hooks/", ".codex/hooks/")
_HOOK_FILE_RE = re.compile(r"[A-Za-z0-9_.-]+\.(?:mjs|cjs|js|ts|py|ps1|sh)\b")


def registered_hook_names() -> set[str]:
    """Basenames of every script the hook registry (HOOKS.md on the default branch) names: hooks whatever their name.

    The workflow checks out the default branch, so a PR cannot drop its own file from this list; HOOKS.md itself is
    top level too. If the registry cannot be read the set is empty and the word rules still apply.
    """
    path = Path(__file__).resolve().parent.parent / HOOK_REGISTRY
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return set()
    return {m.group(0).lower() for m in _HOOK_FILE_RE.finditer(text)}


def top_risk_paths(files: list[str]) -> list[str]:
    """Changed paths at the top level: ESTOP, hard stops, patient filter/PHI, keys/secrets, guard code, hooks, hard lines."""
    hit = []
    hooks = registered_hook_names()
    for f in files:
        if never_reviewed(f):
            continue
        low = f.lower()
        base = low.rsplit("/", 1)[-1]
        if (low == HOOK_REGISTRY.lower() or (base in hooks and not low.endswith(DOC_SUFFIXES))
                or (low.startswith(HOOK_DIRS) and not low.endswith(DOC_SUFFIXES))):
            hit.append(f)
            continue
        code_guard = not low.endswith(DOC_SUFFIXES) and path_has_word(f, TOP_RISK_CODE_WORDS)
        if code_guard or base in TOP_RISK_BASENAMES or path_has_word(f, TOP_RISK_WORDS) or TOP_RISK_SEGMENTS & set(path_tokens(f)):
            hit.append(f)
    return sorted(hit)


def declared_top_risk(body: str, comments: list[dict]) -> bool:
    """A column-0 `RISK: top` line, any case, with optional trailing text, puts the PR in the top level."""
    if any(RISK_TOP_RE.fullmatch(line) for line in visible_lines(body or "")):
        return True
    return any(c.get("author_association") in TRUSTED_ASSOCIATIONS
               and any(RISK_TOP_RE.fullmatch(line) for line in visible_lines(c.get("body") or ""))
               for c in comments)


def codex_clean_for_head(comments: list[dict], head: str) -> bool:
    """True when the automatic Codex review's latest state comment says the exact head has no unresolved findings.

    Only the real GitHub App account counts (login chatgpt-codex-connector[bot], type Bot: `[bot]` logins cannot be
    taken by people or other apps). The code review must be completed on the full head sha with
    has_unresolved_findings false, and a security review on that head must not have unresolved findings either.
    """
    if not head:
        return False
    latest = None
    for c in comments:
        user = c.get("user") or {}
        if user.get("login") != CODEX_BOT or user.get("type") != "Bot":
            continue
        # The bot appends its state marker last; take the last match so text the bot quotes can't stand in for it.
        # The newest marker prefix is chosen before its end is checked, so a truncated newest state fails closed.
        body = c.get("body") or ""
        starts = list(CODEX_STATE_PREFIX_RE.finditer(body))
        if not starts:
            continue
        end = body.find("-->", starts[-1].end())
        raw_when = c.get("updated_at") or c.get("created_at") or ""
        bad_when = bool(raw_when) and _comment_time(raw_when) is None
        when = _time_sort_key(raw_when, fail_late=True)
        if latest is None or when >= latest[0]:
            latest = (when, None if end < 0 or bad_when else body[starts[-1].end():end])
    if latest is None or latest[1] is None:
        return False
    # The newest genuine state is chosen first; if it cannot be read, fail closed (an older clean state never counts).
    try:
        state = json.loads(latest[1].strip())
    except ValueError:
        return False
    if not isinstance(state, dict):
        return False
    latest = (latest[0], state)
    code = latest[1].get("code_review")
    sec = latest[1].get("security_review")
    code = code if isinstance(code, dict) else {}
    sec = sec if isinstance(sec, dict) else {}
    code_sha = code.get("commit_sha") if isinstance(code.get("commit_sha"), str) else ""
    sec_sha = sec.get("commit_sha") if isinstance(sec.get("commit_sha"), str) else ""
    if code_sha.lower() != head.lower() or code.get("status") != "completed":
        return False
    if code.get("has_unresolved_findings") is not False:
        return False
    # A security review on this head must have finished clean; one still running or failed holds the PR.
    if sec_sha.lower() == head.lower() and (sec.get("status") != "completed"
                                             or sec.get("has_unresolved_findings") is not False):
        return False
    return True


def declared_high_risk(body: str, comments: list[dict]) -> bool:
    """True when the PR body or any trusted comment has a column-0 `RISK: high` line.

    Matched case-insensitively; trailing text after `high` still raises the risk. Path lists miss behaviour risk
    (code that deletes branches, reassigns live jobs). Anyone trusted, the author or a reviewer, can raise a PR to
    high risk this way; nothing lowers it (risk-based review, 21 Dec 2026).
    """
    if any(RISK_HIGH_RE.fullmatch(line) for line in visible_lines(body or "")):
        return True
    return any(c.get("author_association") in TRUSTED_ASSOCIATIONS
               and any(RISK_HIGH_RE.fullmatch(line) for line in visible_lines(c.get("body") or ""))
               for c in comments)


# Owner override (Josh, 21 Dec 2026 20:39 AWST: "I can override to agent review if i state in the chat"). When Josh
# says in his Claude chat that a named PR may skip the outside agent review, the author agent records it on the PR as a
# column-0 `OWNER-OVERRIDE: <full head sha>` line with a `JOSH-WORDS: "<his exact words>" (<date time> AWST)` line in
# the same comment. It replaces only the agent review: green checks, the author's own self-review and resolved threads
# are still required, and a standing REVIEW: CHANGES still blocks. Never write one without Josh's own words.
OWNER_OVERRIDE_RE = re.compile(r"^OWNER-OVERRIDE: ([0-9a-fA-F]{40})$")
JOSH_WORDS_RE = re.compile(
    r'^JOSH-WORDS: "([^"]{3,})" \((?:.+AWST|https://claude\.ai/[^\s()]+)\)$')  # a time, or a link to his chat message
# His words must name this PR and give permission: "Yes, override and merge PR 9", "override the review on PRs 8 and 9",
# "approve PR 9", or "I give explicit permission to merge PR 9". "I approve" without the PR number does not count.
# "Skip PR 9" can mean leave it alone, so it doesn't count; nor does a question, a refusal, a condition, a quote, or
# relayed wording such as "Josh said: approve PR 9". Same owner-override record as agent-estate's guard-review.
GRANT_RE = re.compile(
    r"(?:(?:yes|ok|okay)[,.!:]? )?(?:please |i )?override "
    r"(?:(?:the|my|agent|guard|outside|independent|reviews?|checks?|blockers?|and|merge|on|for|of|prs?|pull requests?) )*"
    r"(#?[0-9]+(?:(?:, and|,| and)(?: prs?| pull requests?)? #?[0-9]+)*)"
    r"(?: and merge(?: it| them| both)?)?(?:,? (?:please|now))?[.!]?", re.I)
PERMISSION_GRANT_RE = re.compile(
    r"(?:(?:yes|ok|okay)[,.!:]? )?(?:please )?"
    r"(?:i approve|approve|approved|"
    r"i give(?: you)?(?: explicit| full)? permission|you have my(?: explicit| full)? permission|"
    r"explicit permission|full permission|permission granted|i grant(?: you)?(?: explicit| full)? permission|"
    r"yes,? merge|please merge|merge|merging)"
    r"(?: (?:to|for|on|of|the|this|that))?"
    r"(?: (?:merge|merging|override|review|agent|the|blockers?|and|on))*"
    r" (?:(?:prs?|pull requests?) )?#?"
    r"(#?[0-9]+(?:(?:, and|,| and)(?: prs?| pull requests?)? #?[0-9]+)*)"
    r"(?: and merge(?: it| them| both)?)?(?:,? (?:please|now))?[.!]?", re.I)
RELAYED_WORDS_RE = re.compile(
    r'^\s*(?:>|"|\u201c|\'|\u2018)'
    r'|\b(?:josh|he|she|they|owner|agent|user)\s+(?:said|wrote|replied|approved|quoted)\b'
    r'|"[^"]{2,}"|\u201c[^\u201d]{2,}\u201d',
    re.I)


def grants_override(words: str, number: int) -> bool:
    text = " ".join((words or "").split())
    if not text or "?" in text or RELAYED_WORDS_RE.search(words or "") or RELAYED_WORDS_RE.search(text):
        return False
    for rx in (GRANT_RE, PERMISSION_GRANT_RE):
        m = rx.fullmatch(text)
        if m and int(number) in {int(n) for n in re.findall(r"[0-9]+", m.group(1))}:
            return True
    return False


# "Yes, merge PR 9 when green" (Josh, 31 Dec 2026 22:04 AWST: "my yes with a condition counts once that condition is met").
# Only a condition about the checks or the review can ever be met here, because only those can this script see for itself. The
# author's column-0 line `CONDITION-MET: <his exact condition> | <how> | <full head sha>` is needed too, but is never proof.
# Same rule as agent-estate's guard-review (conditionalGrant).
CONDITIONAL_RE = re.compile(r"(.*?),? ((?:but )?(?:only )?(?:when|once|after|if|as soon as|provided|following|on|unless|until|before|subject to)"
                            r" (.+?))[.!]?", re.I)
NEVER_SEEN_RE = re.compile(r"(?:but )?(?:only )?(?:unless|until|before)\b", re.I)
CHECKS_COND_RE = re.compile(r"(?:(?:it(?:'s| is)|they(?:'re| are)) )?(?:(?:all |the )*(?:ci|checks?|tests?|builds?) )?"
                            r"(?:(?:is|are|have|has) )?(?:all )?(?:green|pass(?:es|ed|ing)?)", re.I)
REVIEW_COND_RE = re.compile(r"(?:(?:it(?:'s| is| has been)) )?(?:(?:a|an|the|independent|outside) )*(?:review(?:ed)?|approval|approved)"
                            r"(?: (?:is done|passes|approves it|approves))?", re.I)
CONDITION_MET_RE = re.compile(r"^CONDITION-MET: (\S.*?) \| (\S.{2,}?) \| ([0-9a-fA-F]{40})$")


def _plain_condition(text: str) -> str:
    return " ".join(re.sub("[\u2018\u2019]", "'", text).split()).lower()


def conditional_grant(words: str, number: int) -> tuple[str, set[str]] | None:
    """(his condition, what must be true: "checks" and/or "review"), or None when the words are not a yes with a condition.
    An empty set means a condition this script can't see, so it is never met here."""
    text = " ".join(re.sub("[\u2018\u2019]", "'", words or "").split())
    m = CONDITIONAL_RE.fullmatch(text)
    if not m or "?" in text or RELAYED_WORDS_RE.search(words or "") or not grants_override(m.group(1), number):
        return None
    kinds = {"checks" if CHECKS_COND_RE.fullmatch(p) else "review" if REVIEW_COND_RE.fullmatch(p) else ""
             for p in re.split(r" and (?:(?:when|once|after|if) )?", m.group(3), flags=re.I)}
    return m.group(2), set() if "" in kinds or NEVER_SEEN_RE.match(m.group(2)) else kinds


def condition_seen(condition: str, needs: set[str], comments: list[dict], author: str, since: str, head: str, seen: set[str]) -> bool:
    if not needs or not needs <= seen:
        return False
    for c in comments:
        if (c.get("author_association") not in TRUSTED_ASSOCIATIONS or (c.get("created_at") or "") < since
                or ((c.get("user") or {}).get("login") or "").lower() != author.lower()):
            continue
        for m in map(CONDITION_MET_RE.fullmatch, visible_lines(c.get("body") or "")):
            if m and _plain_condition(m.group(1)) == _plain_condition(condition) and m.group(3).lower() == head.lower():
                return True
    return False


def owner_override_for_head(comments: list[dict], head: str, author: str | None, number: int | None,
                            current: str = "", seen: set[str] | frozenset[str] = frozenset(), unmet: list[str] | None = None) -> bool:
    """`current` is the PR's head now and `seen` what this run found true there; a condition he set is added to `unmet` when it
    isn't met yet. True when the author's trusted login posted OWNER-OVERRIDE for the exact head with Josh's quoted words, which
    must name this PR by number and give permission to proceed."""
    if not author or not head or not number:
        return False
    for c in comments:
        if c.get("author_association") not in TRUSTED_ASSOCIATIONS:
            continue
        if ((c.get("user") or {}).get("login") or "").lower() != author.lower():
            continue
        lines = visible_lines(c.get("body") or "")
        words = [m.group(1) for m in map(JOSH_WORDS_RE.fullmatch, lines) if m]
        if not any(m and m.group(1).lower() == head.lower() for m in map(OWNER_OVERRIDE_RE.fullmatch, lines)):
            continue
        if any(grants_override(w, number) for w in words):
            return True
        for condition, needs in filter(None, (conditional_grant(w, number) for w in words)):
            if condition_seen(condition, needs, comments, author, c.get("created_at") or "", current, set(seen)):
                return True
            if unmet is not None:
                unmet.append(condition)
    return False


def self_reviewed_for_head(comments: list[dict], head: str, author: str | None,
                           author_agent: str | None = None) -> bool:
    """True when the PR's declared author agent posted its own column-0 `SELF-REVIEW: PASS <full head sha>`.

    Only counts for low-risk PRs (see decide). Every agent shares one GitHub login, so the login alone cannot show
    which agent self-reviewed: the PR body must declare `AUTHOR-AGENT: <name>` and the same comment must declare
    `REVIEWER: <that name>`, from the author's own trusted login. Strict like approvals: visible lines only, full
    40-character sha, so an older head's self-review never carries over to a new push. The marker is matched
    case-insensitively; after the sha only an allow-listed note may follow (same fail-closed rule as APPROVE).
    """
    if not author or not head or not author_agent:
        return False
    for c in comments:
        if c.get("author_association") not in TRUSTED_ASSOCIATIONS:
            continue
        if ((c.get("user") or {}).get("login") or "").lower() != author.lower():
            continue
        body = c.get("body") or ""
        reviewer = declared_reviewer(body)
        if (reviewer or "").lower() != author_agent.lower():
            continue
        for line in visible_lines(body):
            m = SELF_REVIEW_RE.fullmatch(line)
            if m and m.group(1).lower() == head.lower() and _self_review_rest_ok(m.group(2), reviewer):
                return True
    return False


def _fence_open(line: str) -> tuple[str, int] | None:
    """(char, length) when the line opens a CommonMark fenced code block, else None."""
    m = FENCE_RE.match(line)
    if not m:
        return None
    run, info = m.group(2), m.group(3)
    if run[0] == "`" and "`" in info:
        return None  # ```word``` on one line is inline code, not a fence
    return run[0], len(run)


def _fence_closes(line: str, fence: tuple[str, int]) -> bool:
    m = FENCE_RE.match(line)
    return bool(m) and m.group(2)[0] == fence[0] and len(m.group(2)) >= fence[1] and m.group(3).strip() == ""


def visible_lines(body: str) -> list[str]:
    """Lines an approval or a REVIEWER declaration may come from, with only trailing whitespace removed.

    Strict, because an approval must fail closed: lines inside fenced code (an unclosed fence hides the rest), inside
    an HTML comment (`<!--` anywhere on a line hides from there until a line containing `-->`; unclosed hides the
    rest) or inside a raw `<script>`, `<pre>`, `<style>` or `<textarea>` block are dropped.
    """
    out: list[str] = []
    fence: tuple[str, int] | None = None
    raw_end: str | None = None
    for raw in (body or "").replace("\r", "").split("\n"):
        line = raw.rstrip()
        if fence is not None:
            if _fence_closes(line, fence):
                fence = None
            continue
        if raw_end is not None:
            if raw_end in line.lower():
                raw_end = None
            continue
        opened = _fence_open(line)
        if opened:
            fence = opened
            continue
        low = line.lower()
        start = low.find("<!--")
        if start != -1:
            if "-->" not in low[start + 4:]:
                raw_end = "-->"
            continue  # a line with a comment in it is never a clean verdict line anyway
        m = RAW_HTML_RE.match(low)
        if m:
            if f"</{m.group(1)}>" not in low:
                raw_end = f"</{m.group(1)}>"
            continue
        out.append(line)
    return out


def hold_lines(body: str) -> list[str]:
    """Lines a hold (CHANGES) may come from. Lenient, because a hold must fail closed too: only a fenced block that
    opens in column 0 and is properly closed is skipped. Unclosed fences, HTML comments and indentation hide nothing.
    """
    lines = [raw.rstrip() for raw in (body or "").replace("\r", "").split("\n")]
    out: list[str] = []
    i = 0
    while i < len(lines):
        opened = _fence_open(lines[i]) if lines[i][:1] in ("`", "~") else None
        if opened:
            end = next((j for j in range(i + 1, len(lines)) if _fence_closes(lines[j], opened)), None)
            if end is not None:
                i = end + 1
                continue
        out.append(lines[i])
        i += 1
    return out


def _normalise(line: str) -> str:
    """Fold a line for hold detection: NFKC, look-alike letters to Latin, invisible format characters removed, any
    whitespace (NBSP included) to one space, markdown emphasis (* ` ~) removed and _ to a space, case-folded, and
    leading punctuation (quotes, bullets, headings) stripped."""
    text = unicodedata.normalize("NFKC", line).translate(CONFUSABLES)
    text = "".join("" if unicodedata.category(ch) == "Cf" else (" " if ch.isspace() else ch) for ch in text)
    text = re.sub(r"[*`~]", "", text).replace("_", " ")
    text = re.sub(r" +", " ", text).casefold()
    return re.sub(r"^[^0-9a-z]+", "", text).rstrip()


def _clean_note(rest: str, reviewer: str | None) -> bool:
    """True when the text after an approving sha is empty or an allow-listed note (see NOTE_RE)."""
    if rest == "":
        return True
    m = NOTE_RE.fullmatch(rest)
    if not m:
        return False
    for item in m.group(1).split(","):
        item = re.sub(r"[ \t]+", " ", item.strip()).lower()
        if not (item in NOTE_PHRASES or NOTE_ROUND_RE.fullmatch(item) or (reviewer and item == reviewer)):
            return False
    return True


def _self_review_rest_ok(rest: str, reviewer: str | None) -> bool:
    """True when text after a self-review sha is empty or an allow-listed note (see _clean_note)."""
    return rest == "" or rest.isspace() or _clean_note(rest, reviewer)


def _approval_sha(line: str, reviewer: str | None) -> str | None:
    """The lowercased sha when the line is a clean approval line (any head), else None."""
    m = APPROVE_RE.fullmatch(line)
    if not m or not _clean_note(m.group(2), reviewer):
        return None
    return m.group(1).lower()


def parse_approvals(body: str) -> list[str]:
    """Every clean approval sha in a comment (lowercased). Only visible, column-0 lines count; see visible_lines."""
    reviewer = declared_reviewer(body)
    return [sha for sha in (_approval_sha(line, reviewer) for line in visible_lines(body)) if sha]


def parse_approval(body: str) -> str | None:
    """The sha of the first clean approval line (lowercased), or None. See parse_approvals."""
    shas = parse_approvals(body)
    return shas[0] if shas else None


def _is_hold_line(line: str, reviewer: str | None) -> bool:
    """True for a line that reads as CHANGES, a malformed verdict or a conditional approval (see HOLD_START_RE).

    A clean approval line is never a hold, even indented or `>`-quoted (so quoting someone's approval neither
    approves nor blocks). A REVIEWER line with no trailing text is likewise not a hold. Trailing remarks on a
    REVIEWER line are checked as their own verdict, so both `REVIEWER: claude REVIEW: CHANGES <sha>` and
    `REVIEWER: claude REVIEW: APPROVE <sha> once CI is green` still block.
    """
    bare = re.sub(r"^[ \t>]+", "", line)
    if _approval_sha(bare, reviewer):
        return False
    m = REVIEWER_RE.fullmatch(bare)
    if m and _reviewer_name(bare):
        rest = m.group(2).strip()
        if rest == "":
            return False
        if _is_hold_line(rest, reviewer):
            return True
    norm = _normalise(line)
    return bool(HOLD_START_RE.match(norm) or HOLD_ANY_RE.search(norm))


def holds_for_head(body: str, head: str) -> bool:
    """True when the comment holds the merge for this head (fail closed).

    A hold line (see _is_hold_line) counts for the head when it names a sha of 6+ hex digits that starts the head, or
    names no other sha at all (a bare `REVIEW: CHANGES` blocks). It is read as being about another head only when it
    names a sha that does not start the head: 12+ hex characters, or 7-11 with at least one digit (so a hex-looking
    word such as `defaced` is not mistaken for a sha).
    """
    head = (head or "").lower()
    reviewer = declared_reviewer(body)
    for line in hold_lines(body):
        if not _is_hold_line(line, reviewer):
            continue
        tokens = HEX_TOKEN_RE.findall(_normalise(line))
        if any(head.startswith(t) for t in tokens):
            return True
        if not any(len(t) >= 12 or (len(t) >= 7 and re.search(r"[0-9]", t)) for t in tokens):
            return True
    return False


def sha_matches(approved: str | None, head: str) -> bool:
    return bool(approved) and len(approved) >= 7 and bool(head) and head.lower().startswith(approved.lower())


def declared_agent(text: str, regex: re.Pattern) -> str | None:
    m = regex.search((text or "").replace("\r", ""))
    return m.group(1).lower() if m else None


def _reviewer_name(line: str) -> str | None:
    """The name on a valid `REVIEWER: <name>` line, or None. The marker is case-insensitive and trailing text after
    the name is ignored. Names must start with a letter and must not read as a verdict or a retraction
    (NOT_REVIEWER_NAMES, compared case-folded with . _ - removed)."""
    m = REVIEWER_RE.fullmatch(line)
    if not m:
        return None
    name = m.group(1).lower().strip("._-")
    if not name[:1].isalpha() or re.sub(r"[._-]", "", name) in NOT_REVIEWER_NAMES:
        return None
    return name


def declared_reviewer(body: str) -> str | None:
    """The first valid `REVIEWER: <name>` line among the visible lines (see visible_lines and _reviewer_name)."""
    for line in visible_lines(body):
        name = _reviewer_name(line)
        if name:
            return name
    return None


def _review_comment_parts(comments: list[dict]):
    """Trusted comments the verdict walk reads, skipping the merge bot's own github-actions notes."""
    for c in comments:
        if not trusted_commenter(c):
            continue
        user = c.get("user") or {}
        if user.get("type") == "Bot" and user.get("login") == "github-actions[bot]":
            continue
        body = c.get("body") or ""
        login = (user.get("login") or "").lower()
        yield c, login, declared_reviewer(body), body


def eligible_reviewer(c: dict, author: str | None, author_agent: str | None) -> bool:
    """True when this comment is an independent reviewer, the same test a clean approval must pass.

    The author's login counts only when the comment names a REVIEWER other than the PR's AUTHOR-AGENT (every agent
    shares one GitHub login). The shared agents App must name a reviewer that is not the author agent. A self-approval
    is not eligible and never clears anyone's CHANGES.
    """
    if not trusted_commenter(c):
        return False
    user = c.get("user") or {}
    if user.get("type") == "Bot" and user.get("login") == "github-actions[bot]":
        return False
    login = (user.get("login") or "").lower()
    reviewer = declared_reviewer(c.get("body") or "")
    if author and login == author.lower():
        if not author_agent or not reviewer or reviewer == author_agent.lower():
            return False
    if login in TRUSTED_REVIEWER_BOTS and (not reviewer or not author_agent or reviewer == author_agent.lower()):
        return False
    return True


# A safety hole is a mark the reviewer puts on the holding comment. Any non-empty SAFETY token blocks, so a typo
# cannot waive a real hole. Expected tokens: phi, patient, patient-filter, secret, key, estop, approval, identity,
# top, guard, hard-line. `RISK: top` on that same comment is the same mark. The author's own label never counts.
SAFETY_LINE_RE = re.compile(r"^SAFETY:[ \t]*\S.*$", re.I)


def safety_mark(body: str) -> bool:
    """True when a visible column-0 line marks the comment as a safety hole."""
    for line in visible_lines(body):
        if SAFETY_LINE_RE.fullmatch(line) or RISK_TOP_RE.fullmatch(line):
            return True
    return False


def is_any_hold(body: str) -> bool:
    """True when the comment carries any hold line (for any head)."""
    reviewer = declared_reviewer(body)
    return any(_is_hold_line(line, reviewer) for line in hold_lines(body))


def reviewer_safety_hold(comments: list[dict], heads: list[str], author: str | None,
                         author_agent: str | None) -> bool:
    """True when an independent reviewer has a standing safety-marked hold not yet explicitly resolved.

    A safety-marked hold on any head persists across later unmarked REVIEW: CHANGES comments and across
    new commits / changed diffs until that same reviewer explicitly posts a later clean approval for one
    of the current `heads`. A SAFETY or `RISK: top` line on the author's own comment does not count, and
    a safety line not on a holding comment does not either.
    """
    latest: dict[tuple[str, str | None], bool] = {}
    for c, login, reviewer, body in _review_comment_parts(comments):
        key = (login, reviewer)
        if is_any_hold(body):
            if eligible_reviewer(c, author, author_agent) and safety_mark(body):
                latest[key] = True
            continue
        if not any(sha_matches(sha, h) for sha in parse_approvals(body) for h in heads):
            continue
        if not eligible_reviewer(c, author, author_agent):
            continue
        latest[key] = False
    return any(latest.values())


def review_state(comments: list[dict], head: str, author: str | None,
                 author_agent: str | None = None, ignore_holds: bool = False, hold_only=()) -> str:
    """Return `changes`, `approved` or `none` for the current head.

    Trusted comments are read in order. A reviewer is their login plus the REVIEWER name their comment declares.
    - A comment that holds the head (holds_for_head) records CHANGES for its reviewer. Holds always count, whoever
      posts them; eligibility rules apply to approvals only. A hold beats an approval in the same comment.
    - A clean approval of the head records APPROVE for its reviewer only when it is eligible, and so clears only that
      same reviewer's earlier CHANGES. An ineligible approval (self-approval) records nothing and overwrites nothing.
    If any reviewer's latest record is CHANGES, the merge is blocked; otherwise any APPROVE record approves.

    Eligible: a different login than the PR author; or, on the same (shared agent) login, the PR declares its author
    agent, the comment declares a REVIEWER, and the two names differ.

    ignore_holds is only for the review-cap waiver, after reviewer_safety_hold has already said there is no
    safety hole. Hold comments are then skipped entirely: they do not block and they do not clear an earlier approval.
    hold_only lists further commits whose holds count but whose approvals don't: an approval there clears nothing.
    """
    heads = [head] if isinstance(head, str) else list(head)
    latest: dict[tuple[str, str | None], str] = {}
    for c, login, reviewer, body in _review_comment_parts(comments):
        key = (login, reviewer)
        if any(holds_for_head(body, h) for h in [*heads, *hold_only]):
            if not ignore_holds:
                latest[key] = "changes"
            continue
        if not any(sha_matches(sha, h) for sha in parse_approvals(body) for h in heads):
            continue
        if not eligible_reviewer(c, author, author_agent):
            continue
        latest[key] = "approve"
    if any(v == "changes" for v in latest.values()):
        return "changes"
    return "approved" if any(v == "approve" for v in latest.values()) else "none"


def approved_for_head(comments: list[dict], head: str, author: str | None,
                      author_agent: str | None = None) -> bool:
    """True only for an independent approval of the head with no standing CHANGES (see review_state)."""
    return review_state(comments, head, author, author_agent) == "approved"


def checks_green(check_runs: list[dict], statuses: dict) -> tuple[bool, str]:
    runs = [r for r in check_runs if r.get("name") != OWN_CHECK]
    # GitHub cancels a check's older run when a newer one starts, and the old one stays on the commit for good. It is
    # left out once a newer run of the same check has passed. A failed run always counts.
    def key(run):
        return ((run.get("app") or {}).get("id"), run.get("name"))
    newest: dict = {}
    for run in runs:
        if run.get("status") == "completed" and run.get("conclusion") == "success":
            newest[key(run)] = max(newest.get(key(run), 0), run.get("id") or 0)
    runs = [r for r in runs if not (r.get("status") == "completed" and r.get("conclusion") in ("cancelled", "stale")
                                    and (r.get("id") or 0) < newest.get(key(r), 0))]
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


_PAPERCLIP_ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9]{1,9}-\d+\Z")
_GITHUB_TASK_RE = re.compile(
    r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/(?:issues|pull)/\d+/?\Z", re.I)
_FOLLOW_UP_RE = re.compile(r"^FOLLOW-UP:[ \t]*(\S+)(?:[ \t].*)?$", re.I)
_CHANGES_BLOCK = "a reviewer's latest verdict for the current head is REVIEW: CHANGES (or a conditional approval)"


def follow_up_target(line: str) -> str | None:
    """The task id or GitHub issue/pull URL on a column-0 FOLLOW-UP line, else None.

    Records a task the author has already filed. This gate does not create one.
    """
    m = _FOLLOW_UP_RE.fullmatch(line)
    if not m:
        return None
    target = m.group(1).rstrip(").,")
    if _PAPERCLIP_ID_RE.fullmatch(target) or _GITHUB_TASK_RE.fullmatch(target):
        return target
    return None


def author_follow_up(pr: dict, comments: list[dict], author: str | None, author_agent: str | None) -> bool:
    """True when the author recorded one linked follow-up, in the PR body or in their own comment.

    A comment that counts as an independent reviewer does not record it, including on the shared login.
    """
    if any(follow_up_target(line) for line in visible_lines(pr.get("body") or "")):
        return True
    if not author:
        return False
    for c, login, _reviewer, body in _review_comment_parts(comments):
        if login != author.lower() or eligible_reviewer(c, author, author_agent):
            continue
        if any(follow_up_target(line) for line in visible_lines(body)):
            return True
    return False


def cap_waive_changes(pr: dict, comments: list[dict], reviews, head: str, heads: list[str],
                      author: str | None, author_agent: str | None) -> tuple[bool, str]:
    """From round 3, waive non-safety holds when the exact head is approved and one follow-up is recorded.

    Returns (waived, reason). A reviewer-marked safety hole is never waived. At or under the cap, nothing is waived.
    """
    if review_rounds(comments, reviews) <= REVIEW_CAP_ROUNDS:
        return False, _CHANGES_BLOCK
    if reviewer_safety_hold(comments, heads, author, author_agent):
        return False, ("a reviewer marked a safety hole (patient data/PHI, secrets/keys, ESTOP, "
                       "approval or identity bypass, or RISK: top); it still blocks after the review cap")
    # Exact head only: a same-diff carry-over, or an approval of an older commit, does not waive findings on new code.
    if review_state(comments, [head], author, author_agent, ignore_holds=True) != "approved":
        return False, ("review cap: non-safety findings do not block, but this head still needs an "
                       "independent REVIEW: APPROVE of the exact head")
    if not author_follow_up(pr, comments, author, author_agent):
        return False, ("review cap: non-safety findings need one linked follow-up from the author "
                       "(column-0 FOLLOW-UP: JOSA-123 or a github.com issue/pull URL)")
    return True, ""


# Two rounds at most (Josh, 22 Dec 2026 22:36 AWST). Once two commits have had an independent verdict and the last one
# was CHANGES, the author fixes each must-fix, proves it with a test, and posts these column-0 lines in one comment:
#   MUST-FIX-CLOSED: <full head sha>
#   TEST: <what proves it>
#   REVIEWER: <the AUTHOR-AGENT name>
# Only the PR's own commits count as rounds. Unless that reviewer has since approved the current head, every commit any
# reviewer sent back must be one of this PR's own, and its reviewed code must have changed. A hold that names no such commit can't be closed this way.
# Whether each finding is truly fixed is the author's word plus the named test: Josh's rule allows no third review.
# An open must-fix is never treated as approved. Same lines as agent-estate's guard-review.
CLOSED_RE = re.compile(r"^MUST-FIX-CLOSED: ([0-9a-fA-F]{40})$")
TEST_LINE_RE = re.compile(r"^TEST: \S.{2,}$")


def must_fix_closed(comments: list[dict], heads: list[str], author: str | None, author_agent: str | None,
                    pr_commits=(), changed_since=()) -> bool:
    """True when round two asked for changes and the author has since closed every must-fix for the current head."""
    if not author or not author_agent:
        return False
    own = {s.lower() for s in pr_commits}
    changed = {s.lower() for s in changed_since}
    judged: set[str] = set()
    last = None
    outstanding: dict[tuple[str, str | None], set[str]] = {}  # commits each reviewer sent back; "" = none of this PR's
    closed = False
    for c, login, reviewer, body in _review_comment_parts(comments):
        if is_any_hold(body):
            closed = False  # any later hold, whoever posts it, reopens the matter
            last = "changes" if eligible_reviewer(c, author, author_agent) else "unknown"
            shas: set[str] = set()
            for line in hold_lines(body):  # each hold line on its own: one that names no commit of this PR can't be closed
                if _is_hold_line(line, reviewer):
                    shas |= ({t for t in HEX_TOKEN_RE.findall(_normalise(line)) if len(t) == 40} & own) or {""}
            outstanding.setdefault((login, reviewer), set()).update(shas)
            if last == "changes":
                judged |= shas - {""}
        elif parse_approvals(body) and eligible_reviewer(c, author, author_agent):
            approved = {s for s in parse_approvals(body) if len(s) == 40}
            judged |= approved & own
            if approved & {h.lower() for h in heads}:  # approving any other commit clears nothing
                outstanding.pop((login, reviewer), None)
            last, closed = "approve", False
        elif login == author.lower() and reviewer == author_agent.lower():
            lines = visible_lines(body)
            named = {m.group(1).lower() for m in map(CLOSED_RE.fullmatch, lines) if m}
            if named & {h.lower() for h in heads} and any(TEST_LINE_RE.fullmatch(line) for line in lines):
                closed = True
    fixed = bool(outstanding) and set().union(*outstanding.values()) <= changed
    return closed and last == "changes" and fixed and len(judged) >= REVIEW_CAP_ROUNDS


def decide(pr: dict, files: list[str], comments: list[dict], check_runs: list[dict], statuses: dict,
           same_diff: tuple[str, ...] | list[str] = (), reviews: list | tuple = (),
           pr_commits: list | tuple = (), changed_since: list | tuple = (),
           unproven: list | tuple = ()) -> tuple[str, str]:
    """Return (action, detail); action is one of merge, needs_josh, skip. Pure, so it can be tested offline.

    same_diff: earlier heads whose PR diff against the current base is byte-for-byte the same (see same_diff_heads).
    Their verdicts (approvals, self-reviews and holds) count as if posted for the current head; Codex states do not.
    reviews: pull-request reviews. Codex bot reviews on distinct commits count toward the review cap.
    pr_commits: the PR's own commits. changed_since: earlier heads proven to differ from this one in reviewed code.
    Without these two the author can't close a must-fix.
    unproven: earlier heads that could not be compared with this one. Their holds still block; their approvals don't count.
    """
    head = (pr.get("head") or {}).get("sha", "")
    heads = [head] + [s for s in same_diff if re.fullmatch(r"[0-9a-f]{40}", s or "")]
    if pr.get("state") != "open":
        return "skip", "PR not open"
    if pr.get("draft"):
        return "skip", "PR is a draft"
    if (pr.get("head") or {}).get("repo", {}).get("full_name") != (pr.get("base") or {}).get("repo", {}).get("full_name"):
        return "skip", "PR is from a fork"
    if held := hold_label(pr):
        return "skip", f"label {held} present"
    author = (pr.get("user") or {}).get("login")
    if not author:
        return "skip", "PR author unknown; cannot prove the reviewer is independent"
    author_agent = declared_agent(pr.get("body", ""), AUTHOR_AGENT_RE)
    rounds = review_rounds(comments, reviews)
    closed = must_fix_closed(comments, heads, author, author_agent, pr_commits, changed_since)
    if not closed and rounds > REVIEW_CAP_ROUNDS and reviewer_safety_hold(comments, heads, author, author_agent):
        return "skip", ("a reviewer marked a safety hole (patient data/PHI, secrets/keys, ESTOP, "
                        "approval or identity bypass, or RISK: top); it still blocks after the review cap")
    state = review_state(comments, heads, author, author_agent)
    if closed:
        state = "approved"
    elif state == "changes":
        waived, why = cap_waive_changes(pr, comments, reviews, head, heads, author, author_agent)
        if not waived:
            return "skip", why
        state = "approved"
    elif unproven and review_state(comments, heads, author, author_agent, hold_only=unproven) == "changes":
        return "skip", ("a REVIEW: CHANGES names an earlier commit that could not be compared with the current head, so it "
                        "still blocks until that reviewer approves the current head")
    if not files or len(files) >= 3000:
        return "skip", "file list empty or truncated"
    # The top level is worked out first: a top path or `RISK: top` is always high risk, even when no high-risk
    # path matched (for example scripts/install.sh).
    top = top_risk_paths(files) or (["RISK: top declared"] if declared_top_risk(pr.get("body", ""), comments) else [])
    risky = high_risk_paths(files) or top
    if not risky and declared_high_risk(pr.get("body", ""), comments):
        risky = ["RISK: high declared"]
    if risky:
        unmet: list[str] = []
        seen = {"checks"} if checks_green(check_runs, statuses)[0] else set()   # a review he waits for is the "approved" case
        if state == "approved":
            verdict = "MUST-FIX-CLOSED after two review rounds" if closed else "REVIEW: APPROVE"
        elif (any(owner_override_for_head(comments, h, author, pr.get("number"), head, seen, unmet) for h in heads)
              and any(self_reviewed_for_head(comments, h, author, author_agent) for h in heads)):
            verdict = "OWNER-OVERRIDE + SELF-REVIEW: PASS"
        elif unmet and (top or not codex_clean_for_head(comments, head)):
            return "skip", (f"Josh's yes has a condition not met yet: \"{unmet[0]}\"; it needs a CONDITION-MET line for the "
                            "current head, and the checks or review he named must really be done")
        elif top:
            return "skip", ("top-level PR (" + ", ".join(top[:3]) + (", ..." if len(top) > 3 else "")
                            + ") needs an independent agent REVIEW: APPROVE for the current head sha, or Josh's plain "
                            'instruction naming this PR ("Yes, override and merge PR 9") with OWNER-OVERRIDE and SELF-REVIEW')
        # A Codex state never carries over (its security review is per head): only the exact head's clean state counts.
        elif (codex_clean_for_head(comments, head)
              and any(self_reviewed_for_head(comments, h, author, author_agent) for h in heads)):
            verdict = "CODEX-REVIEW: CLEAN + SELF-REVIEW: PASS"
        else:
            return "skip", ("high-risk PR (" + ", ".join(risky[:3]) + (", ..." if len(risky) > 3 else "")
                            + ") needs a REVIEW: APPROVE from any other agent, or a clean automatic Codex review "
                            "(comment @codex review) of the current head plus the author's SELF-REVIEW: PASS")
    else:
        # After round 2, new code needs an independent current-head approval even on low-risk paths.
        if rounds > REVIEW_CAP_ROUNDS and state != "approved":
            return "skip", ("review cap: new code after round "
                            f"{REVIEW_CAP_ROUNDS} needs an independent REVIEW: APPROVE of the exact head")
        # Low risk (Josh, 21 Dec 2026 22:22 AWST, friction item 23): green checks and resolved threads are enough. A
        # standing REVIEW: CHANGES was already handled above; no SELF-REVIEW line is needed.
        verdict = "LOW-RISK: green checks"
    # Josh, 19 Dec 2026 00:02 + 09:44 AWST (full autonomy, main only through PRs): guard, hook, rule-text and workflow
    # PRs merge like any other once an independent reviewer approved the exact head and checks are green.
    # protected_paths() stays for reporting; anyone can still hold a PR with the josh-merge or hold label.
    ok, why = checks_green(check_runs, statuses)
    if not ok:
        return "skip", why
    return "merge", verdict


# Review cap (Josh, 21 Dec 2026 18:52 AWST; AGENT-CONTRACT.md; enforced, JOSA-1658). At most two review rounds per PR.
# From round 3, decide() blocks only for a reviewer-marked safety hole. Other findings do not block once the exact
# head is approved and the author has recorded one FOLLOW-UP. This counter is what decide() uses. A round is one
# trusted comment carrying a column-0 REVIEW verdict, or one automatic Codex review (a pull request review by the
# Codex bot) on a distinct commit. An untrusted comment is not a round. The note below only explains a PR that is
# still blocked; it is not itself a verdict.
REVIEW_CAP_ROUNDS = 2
REVIEW_CAP_MARKER = "<!-- agent-approved-merge:review-cap -->"
VERDICT_LINE_RE = re.compile(r"^REVIEW(?:ER)?: (?:APPROVE|CHANGES)\b", re.I)
# with_formal_reviews keeps each entry's body as posted under this key, so review_rounds still counts a verdict whose
# approval lines it dropped. Approvals and holds are read from "body" only.
ROUND_BODY = "_round_body"


def review_rounds(comments: list[dict], reviews: list[dict]) -> int:
    """Count review rounds: trusted verdict comments plus Codex bot reviews on distinct commits.

    An untrusted comment (association NONE, or any login the approval walk ignores) is not a round. The count
    waives non-safety holds after the cap, so a drive-by verdict must not be able to open that waiver.
    """
    rounds = 0
    for c in comments:
        if not trusted_commenter(c):
            continue
        # A verdict is a round even when with_formal_reviews dropped its approval lines (an edited comment, or a formal
        # review approving another commit): dropping them must take away the approval, not a round of the review cap.
        body = c.get(ROUND_BODY, c.get("body")) or ""
        if REVIEW_CAP_MARKER in body:
            continue
        if any(VERDICT_LINE_RE.match(line) for line in visible_lines(body)):
            rounds += 1
    codex_commits = {r.get("commit_id") for r in reviews
                     if (r.get("user") or {}).get("login") == CODEX_BOT and r.get("commit_id")}
    return rounds + len(codex_commits)


def review_cap_note(rounds: int) -> str:
    return (f"{REVIEW_CAP_MARKER}\nReview cap: this PR has had {rounds} review rounds (cap {REVIEW_CAP_ROUNDS}). "
            "The merge gate enforces the cap. A finding blocks only when an independent reviewer marks that holding "
            "comment with a column-0 SAFETY line, or with RISK: top (patient data, secrets or keys, ESTOP, an "
            "approval or identity bypass). The author's own safety label does not count. Any other finding does not "
            "block once an independent reviewer has approved the exact head and the author has recorded one column-0 "
            "FOLLOW-UP line (a Paperclip id such as JOSA-123, or a github.com issue or pull URL). A new head still "
            "needs that approval. Checks are unchanged. After a second round that asks for changes, the author fixes every "
            "must-fix, proves it with a test and posts MUST-FIX-CLOSED: <full head sha>, TEST: <what proves it> and "
            "REVIEWER: <author agent>, each at the start of a line, in one comment. No third review is needed.")


# Carry-over (Josh, 21 Dec 2026 21:00 AWST: "fix the issue that means push needs a fresh approval... this is causing
# repeated cycles"). A verdict for an earlier head S counts at the current head H when the PR's diff against the
# current base is identical at both: same files, status, resulting blob and patch text. An identical patch plus an
# identical result means an identical starting text, so what was reviewed is exactly what would merge. A missing patch
# (binary or huge file), 300+ files or any API error fails closed to exact-head only. Holds carry over too.
#
# Josh, 22 Dec 2026 22:36 AWST: it also survives edits only to documents and tests (never_reviewed). The remaining files
# must still match exactly, line positions included: a repeated block looks the same wherever it was changed.
def diff_signature(files) -> str | None:
    if not isinstance(files, list) or len(files) >= 300:
        return None
    code, rows = [], []
    for f in files:
        if not all(never_reviewed(p) for p in (f.get("filename") or "", f.get("previous_filename")) if p):
            code.append(f)
        elif f.get("mode") == "100755":  # its text may change freely, but becoming executable (or not) shows here
            rows.append("\0".join([f.get("filename") or "", "100755"]))
        elif f.get("mode") not in (None, "100644", "removed"):
            code.append(f)  # a symlink or submodule is never just a document or test
    for f in code:
        patch = f.get("patch")
        if not isinstance(patch, str) and not (
                f.get("status") == "removed" or (f.get("status") == "renamed" and f.get("changes") == 0)):
            return None
        rows.append("\0".join([f.get("filename") or "", f.get("previous_filename") or "", f.get("status") or "",
                                f.get("sha") or "", patch or "", f.get("mode") or ""]))
    # Never empty: a PR with nothing to review has one fixed signature, so editing its documents changes nothing here.
    return "\1".join(["reviewed part", *sorted(rows)])


def cited_shas(comments: list[dict], reviews: list[dict] = (), pr_commits=()) -> list[str]:
    """Full shas named by trusted verdict lines (approvals, self-reviews, holds) and trusted formal reviews.

    Trust is trusted_commenter, the same test decide() uses, so a hold it would honour is never left out here. A hold
    may name a short sha: it is matched to the PR's own commits."""
    out: list[str] = []
    def add(sha):
        sha = (sha or "").lower()
        if re.fullmatch(r"[0-9a-f]{40}", sha) and sha not in out:
            out.append(sha)
    for c in comments:
        if not trusted_commenter(c):
            continue
        body = c.get("body") or ""
        for sha in parse_approvals(body):
            add(sha)
        for line in visible_lines(body):
            m = SELF_REVIEW_RE.fullmatch(line) or OWNER_OVERRIDE_RE.fullmatch(line) or CLOSED_RE.fullmatch(line)
            if m:
                add(m.group(1))
        for line in hold_lines(body):
            for t in HEX_TOKEN_RE.findall(_normalise(line)):
                add(t)
                for full in pr_commits:
                    if len(t) < 40 and full.lower().startswith(t):
                        add(full)
    for r in reviews or []:
        if trusted_commenter(r):
            add(r.get("commit_id"))
    return out


def compare_heads(head: str, base: str, cited: list[str], compare) -> tuple[list[str], list[str]]:
    """(same, changed): cited shas (at most the last 20) whose diff vs base equals, or differs from, the head's.
    compare(sha) -> files list or raises.

    Any failed or unreadable compare returns two empty lists (no carry-over at all); process() then
    passes every uncompared sha to decide() as unproven, so its holds still block.
    """
    def sig(sha):
        try:
            return diff_signature(compare(sha))
        except Exception:  # noqa: BLE001 - any API error leaves the sha out (fail closed)
            return None
    head = (head or "").lower()
    cands = [s for s in cited if s != head][-20:]
    if not head or not base or not cands:
        return [], []
    want = sig(head)
    if not want:
        return [], []
    same, changed = [], []
    for s in cands:
        got = sig(s)
        if got is None:
            return [], []  # an inconclusive compare disables carry-over entirely: it might hide a hold on that sha
        (same if got == want else changed).append(s)
    return same, changed


def clean_merge_heads(repo: str, token: str, base: str, head: str, shas: list[str], keep_exact: list[str],
                      url: str | None = None) -> tuple[list[str], list[str]]:
    """(same, unproven): the earlier heads whose reviewed work is unchanged in `head` apart from clean base updates.

    Josh, 21 Dec 2026 21:00 AWST: a merge from the base needs no fresh review. compare_heads can't see one when the base
    also edited a file of the PR, so Git repeats the merge. An earlier head counts only when all of this holds:
    - `head` was built on it, and every commit since is a merge or is already on the base branch;
    - `head` and the base branch (`base`: its name or a commit) have one common point, so an update can't quietly undo another;
    - merging it with that common point gives exactly the files of `head`: no conflict, no hand edit;
    - merging it or `head` into the base branch as it is now gives the same files;
    - files in keep_exact are byte-for-byte the same at both.
    `unproven` heads differ only in the last two, or can't be judged: a hold on one still blocks.
    PR objects are only read, never checked out or run. Raises when Git fails.
    """
    url = url or f"https://github.com/{repo}.git"
    with tempfile.TemporaryDirectory(prefix="agent-approved-merge-") as tmp:
        env = {"PATH": os.environ.get("PATH", ""), "HOME": tmp, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}
        if token and token != GH_CLI_TOKEN:
            basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
            env |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
                    "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}"}

        def git(*args: str) -> str:
            return subprocess.run(["git", *args], cwd=tmp, env=env, check=True, capture_output=True, text=True,
                                  encoding="utf-8", timeout=90).stdout.strip()

        def clean(sha: str) -> bool:
            try:
                git("merge-base", "--is-ancestor", sha, head)
                return (git("rev-list", "--no-merges", "--count", head, f"^{sha}", "^refs/heads/base") == "0"
                        and git("merge-tree", "--write-tree", sha, taken) == want)
            except subprocess.CalledProcessError:  # not built on it, or the merge has a conflict
                return False

        def lands_the_same(sha: str) -> bool:
            try:
                return (git("merge-tree", "--write-tree", "refs/heads/base", sha)
                        == git("merge-tree", "--write-tree", "refs/heads/base", head))
            except subprocess.CalledProcessError:  # one of them conflicts with the base branch as it is now
                return False

        def exact(sha: str) -> bool:
            return all(git("ls-tree", sha, "--", f":(literal){p}") == git("ls-tree", head, "--", f":(literal){p}")
                       for p in keep_exact)

        git("init", "-q", "--bare")
        start = base if re.fullmatch(r"[0-9a-f]{40}", base) else f"refs/heads/{base}"
        git("fetch", "-q", "--no-tags", url, f"+{start}:refs/heads/base", f"+{head}:refs/heads/pr")
        taken, want = git("merge-base", "--all", "refs/heads/base", head), git("rev-parse", f"{head}^{{tree}}")
        if not re.fullmatch(r"[0-9a-f]{40}", taken):
            return [], list(shas)
        same, unproven = [], []
        for sha in filter(clean, shas):
            (same if exact(sha) and lands_the_same(sha) else unproven).append(sha)
        return same, unproven


def _edited(c: dict) -> bool:
    """True when GitHub says the comment changed after it was posted, or its edit timestamp cannot be trusted."""
    updated = c.get("updated_at")
    if updated is None or updated == "":
        return False
    made, changed = _comment_time(c.get("created_at")), _comment_time(updated)
    return made is None or changed is None or changed != made


def _drop_approvals(body: str, keep=None) -> str:
    """The body with each clean column-0 approval line blanked, unless keep(sha) says it may stay.

    Only lines parse_approvals would count are touched; holds, REVIEWER and every other line stay as they are."""
    reviewer = declared_reviewer(body)
    out = []
    for raw in (body or "").replace("\r", "").split("\n"):
        sha = _approval_sha(raw.rstrip(), reviewer)
        out.append("" if sha and not (keep and keep(sha)) else raw)
    return "\n".join(out)


def with_formal_reviews(comments: list[dict], reviews: list[dict]) -> list[dict]:
    """Comments plus trusted formal GitHub reviews, oldest first, so a verdict counts wherever it was posted.

    A formal "Request changes" holds its commit even with no verdict line. A formal "Approve" with no verdict line adds
    nothing. A dismissed or unsent review is left out.

    Edits fail closed. GitHub's REST API shows only a comment's current text and its last edit time, and anyone
    with write access can edit someone else's comment, so:
    - an edited comment that holds counts from its last edit, so a newer hold beats an older approval;
    - an edited comment never approves (its approval lines are dropped), and every other edited comment keeps its
      first-posted place, so re-editing an old approval can neither re-date it after a later hold nor point it at a
      head pushed since; the reviewer posts a new comment instead;
    - a formal review approves only the commit it was submitted on.
    A dropped approval still counts as a review round: each entry keeps its body as posted under ROUND_BODY.
    Removing a hold by editing it away cannot be seen through this API; the hold's author would have to be asked.
    """
    extra = []
    for r in reviews or []:
        if r.get("state") not in ("APPROVED", "CHANGES_REQUESTED", "COMMENTED") or not trusted_commenter(r):
            continue
        commit = (r.get("commit_id") or "").lower()
        posted = r.get("body") or ""
        body = _drop_approvals(posted, lambda sha: bool(commit) and sha_matches(sha, commit))
        if r["state"] == "CHANGES_REQUESTED":
            hold = f"REVIEW: CHANGES {r.get('commit_id') or ''}\n"
            body, posted = hold + body, hold + posted
        if posted.strip():
            extra.append({**r, "body": body, ROUND_BODY: posted, "created_at": r.get("submitted_at")})
    entries = []
    for c in [*comments, *extra]:
        if _edited(c):
            c = {ROUND_BODY: c.get("body") or "", **c, "body": _drop_approvals(c.get("body") or "")}
            hold = is_any_hold(c["body"])
            when = c.get("created_at")
            if hold:  # the later of the two times: an edit time earlier than the post must not move a hold back
                when = max(when, c.get("updated_at"), key=lambda t: _time_sort_key(t, fail_late=True))
        else:
            hold = is_any_hold(c.get("body") or "")
            when = c.get("created_at")
        entries.append((_time_sort_key(when, fail_late=hold), c))
    return [c for _when, c in sorted(entries, key=lambda e: e[0])]


def same_diff_heads(head: str, base: str, cited: list[str], compare) -> list[str]:
    return compare_heads(head, base, cited, compare)[0]


def with_modes(files, tree):
    """The compared files, each with its Git file mode: a patch doesn't show a mode change, such as made executable.
    Raises when the tree listing is missing, cut short or lacks a file, so no verdict carries over."""
    if tree.get("truncated") is not False:
        raise ValueError("incomplete Git tree")
    modes = {t["path"]: t["mode"] for t in tree["tree"]}
    return [{**f, "mode": "removed" if f.get("status") == "removed" else modes[f["filename"]]} for f in files]


# ---- GitHub I/O -------------------------------------------------------------------------------------------

GH_CLI_TOKEN = "__GH_CLI__"


def _call(method: str, path: str, token: str, body: dict | None = None):
    if token == GH_CLI_TOKEN:
        if method != "GET":
            raise ValueError("gh-cli mode is strictly read-only (GET only)")
        gh_bin = shutil.which("gh") or "gh"
        proc = subprocess.run(
            [gh_bin, "api", "--method", "GET", path.lstrip("/")],
            capture_output=True, text=True, encoding="utf-8", timeout=30, check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"gh api GET {path} failed with exit {proc.returncode}")
        return json.loads(proc.stdout) if proc.stdout.strip() else {}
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
            return out
    if path.split("?", 1)[0].endswith("/files"):
        return out
    raise RuntimeError(f"pagination limit reached for {path}")


_DECISION_LOG = None


def _get_decision_log():
    global _DECISION_LOG
    if _DECISION_LOG is None:
        root = str(ROOT)
        if root not in sys.path:
            sys.path.insert(0, root)
        import approval_record as ar  # noqa: PLC0415
        _DECISION_LOG = ar.DecisionLog()
    return _DECISION_LOG


def review_decider(comments: list[dict], heads: list[str] | str, author: str | None,
                   author_agent: str | None, verdict: str) -> str:
    """Return the actual decider slug for a merge or CHANGES decision (never the raw gate description)."""
    if verdict == "OWNER-OVERRIDE + SELF-REVIEW: PASS":
        return "josh"
    if verdict.startswith("CODEX-REVIEW: CLEAN"):
        return "codex"
    if verdict.startswith("LOW-RISK"):
        return "policy:low-risk"
    head_list = [heads] if isinstance(heads, str) else list(heads)
    if verdict == "CHANGES":
        holder = None
        for c in comments:
            if not trusted_commenter(c):
                continue
            user = c.get("user") or {}
            if user.get("type") == "Bot" and user.get("login") == "github-actions[bot]":
                continue
            body = c.get("body") or ""
            if any(holds_for_head(body, h) for h in head_list):
                holder = declared_reviewer(body) or (user.get("login") or "").lower() or None
        return holder or "unknown-reviewer"
    approver = None
    for c in comments:
        if not trusted_commenter(c):
            continue
        user = c.get("user") or {}
        if user.get("type") == "Bot" and user.get("login") == "github-actions[bot]":
            continue
        body = c.get("body") or ""
        login = (user.get("login") or "").lower()
        reviewer = declared_reviewer(body)
        if any(holds_for_head(body, h) for h in head_list):
            continue
        if not any(sha_matches(sha, h) for sha in parse_approvals(body) for h in head_list):
            continue
        if author and login == author.lower():
            if not author_agent or not reviewer or reviewer == author_agent.lower():
                continue
        if login in TRUSTED_REVIEWER_BOTS and (not reviewer or not author_agent or reviewer == author_agent.lower()):
            continue
        approver = reviewer or login or None
    return approver or "unknown-reviewer"


def observed_pr_decision(pr: dict, files: list[str], comments: list[dict],
                         same_diff: tuple[str, ...] | list[str] = ()) -> tuple[str, str] | None:
    """Detect an explicit approval or CHANGES verdict for a PR head, even when held or awaiting checks."""
    head = (pr.get("head") or {}).get("sha", "")
    author = (pr.get("user") or {}).get("login")
    if not head or not author:
        return None
    heads = [head] + [s for s in same_diff if re.fullmatch(r"[0-9a-f]{40}", s or "")]
    author_agent = declared_agent(pr.get("body", ""), AUTHOR_AGENT_RE)
    state = review_state(comments, heads, author, author_agent)
    if state == "changes":
        return "changes", review_decider(comments, heads, author, author_agent, "CHANGES")
    if state == "approved":
        return "merge", review_decider(comments, heads, author, author_agent, "REVIEW: APPROVE")
    if (any(owner_override_for_head(comments, h, author, pr.get("number")) for h in heads)
            and any(self_reviewed_for_head(comments, h, author, author_agent) for h in heads)):
        return "merge", "josh"
    top = top_risk_paths(files) or (["RISK: top declared"] if declared_top_risk(pr.get("body", ""), comments) else [])
    if not top and (codex_clean_for_head(comments, head)
                    and any(self_reviewed_for_head(comments, h, author, author_agent) for h in heads)):
        return "merge", "codex"
    return None


def record_pr_decision(*, repo: str, number: int, head: str, action: str, decider: str,
                       decision_log=None, at=None) -> dict | None:
    """Append an agent PR approval/rejection decision to the private decision log (never blocks or breaks merges)."""
    if action not in ("merge", "changes"):
        return None
    if os.environ.get("GITHUB_ACTIONS") == "true" and not os.environ.get("APPROVAL_DECISION_LOG_PATH", "").strip():
        print("WARNING: hosted runner log is discarded with the job; durable record comes from --record-decisions on a private host", file=sys.stderr)
    if decision_log is None:
        try:
            decision_log = _get_decision_log()
        except Exception as exc:
            print(f"WARNING: PR decision log unavailable ({type(exc).__name__})", file=sys.stderr)
            return None
    try:
        return decision_log.record(
            request_id=f"pr-{number}",
            action=f"{repo}#{number}@{head}",
            decision="yes" if action == "merge" else "no",
            decider=decider,
            channel="github-pr",
            recorded_by="agent-approved-merge",
            at=at,
        )
    except Exception as exc:
        print(f"WARNING: PR decision not logged ({type(exc).__name__})", file=sys.stderr)
        return None


_UTC_MIN = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)


def _comment_time(stamp) -> datetime.datetime | None:
    """Parse a timezone-aware ISO-8601 timestamp into UTC, else None."""
    if not isinstance(stamp, str):
        return None
    text = stamp.strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(text)
        if dt.tzinfo is None:
            return None
        return dt.astimezone(datetime.timezone.utc)
    except (ValueError, OverflowError):
        return None


def _time_sort_key(stamp, *, fail_late: bool = False) -> tuple[int, datetime.datetime, int]:
    """Sort key comparing aware UTC instants, never raw ISO strings (handles offsets, fractions, bad stamps)."""
    dt = _comment_time(stamp)
    if dt is not None:
        return (1, dt, 1 if fail_late else 0)
    if fail_late and stamp is not None and stamp != "":
        return (2, _UTC_MIN, 1)
    return (0, _UTC_MIN, 0)


def comment_decisions(pr: dict, files: list[str], comments: list[dict]) -> list[tuple]:
    """Every approval or CHANGES verdict in a PR's comment history, as (head, action, decider, at)."""
    current = ((pr.get("head") or {}).get("sha") or "").lower()
    candidates = list(dict.fromkeys([current, *cited_shas(comments)]))
    out: list[tuple] = []
    for i, c in enumerate(comments):
        if not trusted_commenter(c):
            continue
        body = c.get("body") or ""
        heads = cited_shas([c]) or [h for h in candidates
                                    if any(sha_matches(sha, h) for sha in parse_approvals(body))]
        # A verdict naming no full sha (short sha, bare hold, Codex state) is judged against the current head.
        for head in heads or [current]:
            view = {**pr, "head": {"sha": head}}
            # The comment alone first, so an approval is not hidden by another reviewer's standing hold.
            obs = observed_pr_decision(view, files, [c])
            if obs is None:
                cum = observed_pr_decision(view, files, comments[:i + 1])
                if cum is None or cum == observed_pr_decision(view, files, comments[:i]):
                    continue
                obs = cum
            out.append((head, *obs, _comment_time(c.get("created_at") or c.get("updated_at"))))
    return out


def record_history(repo: str, token: str, since_days: int, decision_log=None) -> int:
    """Copy recent PR verdicts from GitHub (the durable source) into the private log on a persistent host.

    Read-only on GitHub, and repeats append nothing. Returns non-zero if any decision could not be stored.
    """
    if os.environ.get("GITHUB_ACTIONS") == "true" and not os.environ.get("APPROVAL_DECISION_LOG_PATH", "").strip():
        print("refusing: run --record-decisions on a persistent private host, not a hosted runner", file=sys.stderr)
        return 1
    decision_log = decision_log or _get_decision_log()
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=since_days)
    failed = count = 0
    for page in range(1, 31):
        batch = _call("GET", f"/repos/{repo}/pulls?state=all&sort=updated&direction=desc&per_page=100&page={page}",
                      token)
        recent = [p for p in batch if (_comment_time(p.get("updated_at")) or cutoff) >= cutoff]
        for item in recent:
            number = item["number"]
            pr = _call("GET", f"/repos/{repo}/pulls/{number}", token)
            files: list[str] = []
            for f in _paged(f"/repos/{repo}/pulls/{number}/files", token):
                files += [x for x in (f.get("filename"), f.get("previous_filename")) if x]
            found = comment_decisions(pr, files, _paged(f"/repos/{repo}/issues/{number}/comments", token))
            head = pr["head"]["sha"].lower()
            merged_by = ((pr.get("merged_by") or {}).get("login") or "").lower()
            if (pr.get("merged_at") and merged_by == "github-actions[bot]"
                    and not any(h == head and a == "merge" for h, a, _, _ in found)):
                found.append((head, "merge", "policy:low-risk", _comment_time(pr["merged_at"])))
            for head, action, decider, at in found:
                res = record_pr_decision(repo=repo, number=number, head=head, action=action, decider=decider,
                                         decision_log=decision_log, at=at)
                failed += res is None or res["queued_retry"]
                count += bool(res and res["written"])
        if len(batch) < 100 or len(recent) < len(batch):
            break
    print(f"recorded {count} new decision(s), {failed} failure(s)")
    return 1 if failed else 0


def _report_held(line: str) -> None:
    print(line)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"- {line}\n")


# A merge GitHub refuses (HTTP 405) can be passing (a conflict) or permanent (merge commits switched off, a ruleset).
# One comment per PR head records the first refusal (its created_at) and the last loud failure (the alarm line).
REFUSED_MARKER = "<!-- agent-approved-merge:merge-refused "
REFUSED_ALARM_RE = re.compile(r"^<!-- agent-approved-merge:merge-refused-alarm (\S+) -->$", re.M)
REFUSED_GRACE = datetime.timedelta(hours=2)
REFUSED_ALARM_EVERY = datetime.timedelta(days=1)


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def refusal_message(exc: urllib.error.HTTPError) -> str:
    """GitHub's own reason as one short plain line: no mentions, markup or line breaks."""
    try:
        text = json.loads(exc.read()).get("message")
    except (AttributeError, KeyError, OSError, ValueError):
        text = None
    text = re.sub(r"[^\w .,:;()/'\"-]+", " ", text if isinstance(text, str) else "")
    return " ".join(text.split())[:200] or "no reason given"


def _own_refusal(comment: dict, head: str) -> bool:
    """Only this workflow's comment (or a trusted one) counts, so nobody else can silence the alarm."""
    user = comment.get("user") or {}
    ours = user.get("login") == "github-actions[bot]" and user.get("type") == "Bot"
    return (ours or trusted_commenter(comment)) and (comment.get("body") or "").startswith(f"{REFUSED_MARKER}{head} -->")


def refusal_body(refusal: dict, alarm: datetime.datetime | None = None) -> str:
    alarm_line = f"<!-- agent-approved-merge:merge-refused-alarm {alarm.isoformat()} -->\n" if alarm else ""
    return (f"{REFUSED_MARKER}{refusal['head']} -->\n{alarm_line}GitHub refused to merge this PR (HTTP 405). "
            f"GitHub's message: `{refusal['message']}`. It stays unmerged and is retried on later runs.")


def note_refusal(repo: str, number: int, head: str, token: str, comments: list[dict], message: str) -> dict:
    refusal = {"number": number, "head": head, "message": message, "since": _now(), "alarm": None}
    mine = next((c for c in comments if _own_refusal(c, head)), None)
    if mine is None:
        mine = _call("POST", f"/repos/{repo}/issues/{number}/comments", token, {"body": refusal_body(refusal)})
    else:
        # An unreadable time counts as old: a doubtful record must not keep the alarm quiet.
        refusal["since"] = _comment_time(mine.get("created_at"))
        found = REFUSED_ALARM_RE.search(mine.get("body") or "")
        refusal["alarm"] = _comment_time(found[1]) if found else None
    return {**refusal, "comment": mine["id"]}


def raise_refusals(repo: str, token: str, refusals: list[dict], all_refused: bool) -> bool:
    """True when this run must fail: a refusal has lasted, or nothing could merge. Once a day per PR head."""
    now, failed = _now(), False
    for r in refusals:
        if not all_refused and r["since"] and now - r["since"] < REFUSED_GRACE:
            continue
        if r["alarm"] and datetime.timedelta(0) <= now - r["alarm"] < REFUSED_ALARM_EVERY:
            continue
        print(f"PR #{r['number']} head {r['head'][:12]}: GitHub still refuses the merge: {r['message']}", file=sys.stderr)
        failed = True
        _call("PATCH", f"/repos/{repo}/issues/comments/{r['comment']}", token, {"body": refusal_body(r, now)})
    if failed and all_refused:
        print("every eligible PR was refused; check the repository's merge settings and rulesets", file=sys.stderr)
    return failed


def stop_holds() -> bool:
    """True unless Josh's emergency stop page clearly says "not stopped" right now. Anything else holds the merge."""
    try:
        return subprocess.run(["node", str(Path(__file__).with_name("check-stop-page.mjs"))], stdout=subprocess.DEVNULL,
                              timeout=30).returncode != 0
    except (OSError, subprocess.SubprocessError):
        return True


def process(repo: str, number: int, token: str, dry_run: bool, refusals: list[dict] | None = None) -> str:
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
    comments = with_formal_reviews(comments, reviews)
    base = (pr.get("base") or {}).get("sha", "")
    commits = [c.get("sha") or "" for c in _paged(f"/repos/{repo}/pulls/{number}/commits", token)]
    cited = cited_shas(comments, reviews, commits)
    same, changed = compare_heads(head, base, cited,
                                  lambda sha: with_modes(
                                      _call("GET", f"/repos/{repo}/compare/{base}...{sha}", token)["files"],
                                      _call("GET", f"/repos/{repo}/git/trees/{sha}?recursive=1", token)))
    rest = [s for s in cited if s != head.lower() and s not in same][-20:]
    if rest and base:
        try:
            merged, doubtful = clean_merge_heads(repo, token, pr["base"].get("ref") or base, head, rest, protected_paths(files))
        except (OSError, subprocess.SubprocessError):  # nothing is proven: no approval carries over, and every hold still blocks
            merged, doubtful = [], rest
        same, changed = [*same, *merged], [s for s in changed if s not in [*merged, *doubtful]]
    unproven = [s for s in cited if s != head.lower() and s not in same and s not in changed]
    if same:
        print(f"PR #{number}: verdicts carry over from same-diff heads {', '.join(s[:12] for s in same)}")
    action, detail = decide(pr, files, comments, runs, statuses, same, reviews, commits, changed, unproven)
    print(f"PR #{number} head {head[:12]}: {action} ({detail})")
    rounds = review_rounds(comments, reviews)
    flag = action != "merge" and rounds > REVIEW_CAP_ROUNDS and not any(
        REVIEW_CAP_MARKER in (c.get("body") or "") for c in comments)
    if flag:
        print(f"PR #{number}: review cap passed ({rounds} rounds)")
    if dry_run:
        return action
    if flag:
        _call("POST", f"/repos/{repo}/issues/{number}/comments", token, {"body": review_cap_note(rounds)})
    author = (pr.get("user") or {}).get("login")
    author_agent = declared_agent(pr.get("body", ""), AUTHOR_AGENT_RE)
    heads = [head, *same]
    if action == "needs_josh":
        marker = f"{MARKER}{head} -->"
        if not any(marker in (c.get("body") or "") for c in comments):
            _call("POST", f"/repos/{repo}/issues/{number}/comments", token,
                  {"body": f"{marker}\nNeeds josh to merge: touches {detail}"})
    elif action == "merge":
        if stop_holds():  # asked again here: a stop can come while earlier PRs are being read
            _report_held(f"PR #{number} head {head[:12]}: held, the emergency stop is on or its page can't be read")
            return "held"
        try:
            _call("PUT", f"/repos/{repo}/pulls/{number}/merge", token,
                  {"merge_method": "merge", "sha": head,
                   "commit_title": f"Merge pull request #{number} (agent-approved, {detail} {head[:12]})"})
        except urllib.error.HTTPError as exc:
            if exc.code != 405:
                raise
            # 405: GitHub will not merge it (conflict, ruleset, merge settings). It stays unmerged; the next run retries,
            # and raise_refusals() fails the run when the refusal lasts.
            message = refusal_message(exc)
            _report_held(f"PR #{number} head {head[:12]}: held, GitHub refused the merge (HTTP 405): {message}")
            refusal = note_refusal(repo, number, head, token, comments, message)
            if refusals is not None:
                refusals.append(refusal)
            return "held"
        record_pr_decision(repo=repo, number=number, head=head, action="merge",
                           decider=review_decider(comments, heads, author, author_agent, detail))
        print(f"merged #{number}")
    elif "REVIEW: CHANGES" in detail:
        record_pr_decision(repo=repo, number=number, head=head, action="changes",
                           decider=review_decider(comments, heads, author, author_agent, "CHANGES"))
    else:
        obs = observed_pr_decision(pr, files, comments, same)
        if obs is not None:
            record_pr_decision(repo=repo, number=number, head=head, action=obs[0], decider=obs[1])
    return action


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pr", type=int)
    ap.add_argument("--sha")
    ap.add_argument("--scan", action="store_true", help="retry every open non-draft PR (scheduled run)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--record-decisions", action="store_true",
                    help="persistent private host: copy recent PR verdicts into the private decision log")
    ap.add_argument("--use-gh-cli", action="store_true",
                    help="with --record-decisions, read GitHub via `gh api` instead of GITHUB_TOKEN (never calls gh auth token)")
    ap.add_argument("--since-days", type=int, default=14)
    args = ap.parse_args(argv)
    if args.use_gh_cli and not args.record_decisions:
        print("--use-gh-cli is only allowed with --record-decisions; refusing", file=sys.stderr)
        return 1
    token = GH_CLI_TOKEN if args.use_gh_cli else os.environ.get("GITHUB_TOKEN", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not token or not repo or not (args.pr or args.sha or args.scan or args.record_decisions):
        print("missing GITHUB_TOKEN, GITHUB_REPOSITORY or target; refusing", file=sys.stderr)
        return 1
    try:
        if args.record_decisions:
            return record_history(repo, token, args.since_days)
        if args.pr:
            numbers = [args.pr]
        else:
            open_prs = _paged(f"/repos/{repo}/pulls?state=open", token)
            numbers = [p["number"] for p in open_prs if not p.get("draft") and (
                args.scan or p["head"]["sha"].lower() == args.sha.lower())]
        refusals: list[dict] = []
        actions = [process(repo, n, token, args.dry_run, refusals) for n in numbers]
        # Only a scan sees every open PR, so only a scan can tell that nothing at all could merge.
        if refusals and raise_refusals(repo, token, refusals, all_refused=args.scan and "merge" not in actions):
            return 1
    except (urllib.error.URLError, KeyError, ValueError, OSError, RuntimeError) as exc:
        print(f"fail closed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
