#!/usr/bin/env python3
"""Show what changed in the shared rules and skills since a date, and prepare a revert.

Usage:
  python -B scripts/rules_at.py "2026-12-15 09:00"            # dry run (Perth time)
  python -B scripts/rules_at.py 3f2a9c1                       # dry run against a commit
  python -B scripts/rules_at.py "2026-12-15" --branch revert-rules-tue

Default is a dry run: it prints which rule and skill files changed since then.
With --branch NAME it creates a local branch from the current HEAD and restores
the changed files to their state at that time (staged, not committed). Open a
normal PR from it. It never pushes, never commits, never touches main directly,
and refuses to run over uncommitted changes.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PERTH = timezone(timedelta(hours=8))
DEFAULT_PATHS = [
    "global-rules.md", "core.md", "core-facts.md", "working-rules.md", "hard-lines.md",
    "AGENT-CONTRACT.md", "skills-contract.json", "skills", "docs/STANDING-DECISIONS.md",
    "docs/AGENT-HANDBOOK.md",
]
PROTECTED = {"main", "master"}


class RulesAtError(Exception):
    pass


def git(repo: Path, *args: str, check: bool = True) -> str:
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RulesAtError(f"git {' '.join(args)}: {p.stderr.strip()}")
    return p.stdout


def parse_when(value: str) -> datetime | None:
    """A date or date-time in Perth time (or with an explicit offset); None if not a date."""
    if not re.match(r"^\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise RulesAtError(f"Cannot read date: {value!r} (use YYYY-MM-DD or 'YYYY-MM-DD HH:MM', Perth time)")
    return dt if dt.tzinfo else dt.replace(tzinfo=PERTH)


def resolve_rev(repo: Path, when: str) -> tuple[str, str]:
    dt = parse_when(when)
    if dt is None:
        rev = git(repo, "rev-parse", "--verify", f"{when}^{{commit}}", check=False).strip()
        if not rev:
            raise RulesAtError(f"Unknown commit: {when!r}")
        return rev, f"commit {rev[:10]}"
    # A bare date means the start of that day.
    rev = git(repo, "rev-list", "-1", f"--before={dt.isoformat()}", "HEAD").strip()
    if not rev:
        raise RulesAtError(f"No commit on or before {dt.isoformat()}")
    return rev, f"{rev[:10]} (last commit before {dt.astimezone(PERTH):%Y-%m-%d %H:%M} Perth)"


def changes(repo: Path, rev: str, paths: list[str]) -> list[tuple[str, str]]:
    out = git(repo, "diff", "--name-status", "--no-renames", rev, "HEAD", "--", *paths)
    rows = []
    for line in out.splitlines():
        status, _, name = line.partition("\t")
        rows.append((status, name))
    return rows


def run(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    rev, label = resolve_rev(repo, args.when)
    paths = args.paths or DEFAULT_PATHS
    rows = changes(repo, rev, paths)
    print(f"Rules at {label}; compared with HEAD {git(repo, 'rev-parse', '--short', 'HEAD').strip()}")
    if not rows:
        print("No rule or skill files changed since then.")
        return 0
    names = {"M": "changed", "A": "added since (would be removed)", "D": "deleted since (would be restored)"}
    for status, name in rows:
        print(f"  {names.get(status, status):34} {name}")
    if not args.branch:
        print(f"\nDry run: nothing changed. To prepare a revert: --branch NAME")
        return 0
    if args.branch in PROTECTED or args.branch.startswith("origin/"):
        raise RulesAtError("Refusing to use a protected branch name; pick a new feature branch name.")
    if git(repo, "status", "--porcelain", "--untracked-files=no").strip():
        raise RulesAtError("Uncommitted changes present; commit or move them first.")
    if git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{args.branch}", check=False).strip():
        raise RulesAtError(f"Branch {args.branch!r} already exists.")
    restore = [n for s, n in rows if s in ("M", "D")]
    tracked = set(git(repo, "ls-files", "-z", "--", *restore).split("\0"))
    clash = []
    for n in restore:
        if n in tracked:
            continue
        parts = Path(n).parts
        # The file itself, or a parent that is now a file, exists untracked or ignored.
        if any((repo.joinpath(*parts[:i])).exists() and not repo.joinpath(*parts[:i]).is_dir()
               for i in range(1, len(parts) + 1)) or (repo / n).exists():
            clash.append(n)
    if clash:
        raise RulesAtError("Untracked or ignored files would be overwritten; move them first: " + ", ".join(clash))
    git(repo, "checkout", "-b", args.branch)
    remove = [n for s, n in rows if s == "A"]
    if restore:
        git(repo, "checkout", rev, "--", *restore)
    if remove:
        git(repo, "rm", "-q", "--", *remove)
    print(f"\nBranch {args.branch} created with {len(rows)} file(s) restored and staged (not committed).")
    print("Next: review `git diff --cached`, commit, push the branch and open a PR. Never push main.")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("when", help="Date/time in Perth time (YYYY-MM-DD[ HH:MM]) or a commit")
    ap.add_argument("--branch", help="Create this local branch and restore the files on it")
    ap.add_argument("--paths", nargs="+", help="Limit to these paths (default: the rule and skill files)")
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent))
    try:
        return run(ap.parse_args(argv))
    except RulesAtError as e:
        print(f"rules_at: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
