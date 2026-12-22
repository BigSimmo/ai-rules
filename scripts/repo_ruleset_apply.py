#!/usr/bin/env python3
"""B2 (JOSA-1012): put the shared default-branch-safety ruleset on a repo (create, or update the existing one).

Usage: python scripts/repo_ruleset_apply.py REPO [REPO ...] [--dry-run] [--backup-dir DIR]
       python scripts/repo_ruleset_apply.py --undo REPO [REPO ...] [--backup-dir DIR]
Before any write the prior state is saved as DIR/REPO.json (default ~/.ai-rules-backups/josa-1012, outside the checkout): the old ruleset body
when one existed (the first backup is kept; later applies never overwrite it), or {"created_id": N} when this run created it. --undo reads that file: it PUTs the old body back, or
deletes the created ruleset. --dry-run writes nothing (no backup, no API write).
Shared profile = what repo_gate_test.py checks: PR required, stale reviews dismissed, no
deletion or non-fast-forward, no bypass actors, GitGuardian required.
Code-owner review is off by Josh's decision of 21 Dec 2026 (docs/STANDING-DECISIONS.md, Repository safeguards).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
import re
import subprocess
import sys
from pathlib import Path

OWNER = "BigSimmo"
# Outside the (public) checkout so live ruleset JSON can never be committed by accident.
DEFAULT_BACKUP_DIR = str(Path.home() / ".ai-rules-backups" / "josa-1012")
WRITABLE = ("name", "target", "enforcement", "bypass_actors", "conditions", "rules")
NAME = "default-branch-safety"
PROFILE = {
    "name": NAME, "target": "branch", "enforcement": "active", "bypass_actors": [],
    "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
    "rules": [
        {"type": "deletion"}, {"type": "non_fast_forward"},
        {"type": "pull_request", "parameters": {
            "required_approving_review_count": 0, "dismiss_stale_reviews_on_push": True, "require_code_owner_review": False,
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


def _valid_repo(repo: str) -> bool:
    # Allowlist (GitHub repo-name characters); also blocks drive-relative names like "C:x" on Windows.
    # Never "." or ".." (path traversal) and never dash-leading (gh would read it as a flag); a leading dot is allowed (".github").
    return bool(re.fullmatch(r"(?!\.\.?$)[A-Za-z0-9._][A-Za-z0-9._-]*", repo or "")) and ".." not in repo


def _save(backup_dir: str, repo: str, data: dict) -> None:
    """Write the pre-apply backup once; never overwrite an existing one so --undo restores the true original."""
    d = Path(backup_dir)
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{repo}.json"
    if f.exists():
        return
    f.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _consume(f: Path) -> None:
    """After a fully successful undo, retire the backup (kept for audit, never deleted) so the next apply saves a fresh one."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    n = 0
    while True:  # never overwrite an earlier retired backup (Windows rename raises, POSIX would overwrite)
        dest = f.with_name(f"{f.stem}.undone-{stamp}{'-' + str(n) if n else ''}.json")
        if not dest.exists():
            break
        n += 1
    f.rename(dest)


def _is_404(out: str) -> bool:
    return bool(re.search(r"\b404\b", out))


def apply(repo: str, dry: bool, backup_dir: str = DEFAULT_BACKUP_DIR) -> str:
    if not _valid_repo(repo):
        return f"{repo!r}: invalid repo name"
    rc, out = gh(f"repos/{OWNER}/{repo}/rulesets")
    if rc:
        return f"{repo}: cannot list rulesets ({out.strip()[:80]})"
    existing = [r for r in json.loads(out) if r["name"] == NAME]
    if dry:
        return f"{repo}: would {'update ' + str(existing[0]['id']) if existing else 'create'}"
    if existing:
        rc, out = gh(f"repos/{OWNER}/{repo}/rulesets/{existing[0]['id']}")
        if rc:
            return f"{repo}: FAILED to back up existing ruleset ({out.strip()[:80]})"
        old = json.loads(out)
        _save(backup_dir, repo, {k: old[k] for k in ("id", *WRITABLE) if k in old})
        rc, out = gh(f"repos/{OWNER}/{repo}/rulesets/{existing[0]['id']}", "-X", "PUT", body=PROFILE)
    else:
        rc, out = gh(f"repos/{OWNER}/{repo}/rulesets", "-X", "POST", body=PROFILE)
        if not rc:
            _save(backup_dir, repo, {"created_id": json.loads(out)["id"]})
    return f"{repo}: {'FAILED ' + out.strip()[:120] if rc else 'ok id=' + str(json.loads(out)['id'])}"


def undo(repo: str, backup_dir: str = DEFAULT_BACKUP_DIR) -> str:
    if not _valid_repo(repo):
        return f"{repo!r}: invalid repo name"
    f = Path(backup_dir) / f"{repo}.json"
    if not f.is_file():
        return f"{repo}: no backup at {f}"
    saved = json.loads(f.read_text(encoding="utf-8"))
    if "created_id" in saved:
        rc, out = gh(f"repos/{OWNER}/{repo}/rulesets/{saved['created_id']}", "-X", "DELETE")
        if rc and _is_404(out):
            _consume(f)  # already gone: retire the backup so the next apply saves a fresh one
            return f"{repo}: created ruleset {saved['created_id']} already gone; backup retired"
        if not rc:
            _consume(f)
        return f"{repo}: {'FAILED ' + out.strip()[:120] if rc else 'undone (deleted ' + str(saved['created_id']) + ')'}"
    rc, out = gh(f"repos/{OWNER}/{repo}/rulesets/{saved['id']}", "-X", "PUT", body={k: saved[k] for k in WRITABLE if k in saved})
    if rc and _is_404(out):
        _consume(f)  # the original ruleset was deleted by hand; nothing to restore into; retire the stale backup
        return f"{repo}: ruleset {saved['id']} no longer exists; nothing restored; backup retired (see .undone file)"
    if not rc:
        _consume(f)
    return f"{repo}: {'FAILED ' + out.strip()[:120] if rc else 'undone (restored ' + str(saved['id']) + ')'}"


if __name__ == "__main__":
    argv = sys.argv[1:]
    bdir = DEFAULT_BACKUP_DIR
    if "--backup-dir" in argv:
        k = argv.index("--backup-dir")
        if k + 1 >= len(argv) or argv[k + 1].startswith("--"):
            print("usage: repo_ruleset_apply.py REPO [REPO ...] [--dry-run] [--undo] [--backup-dir DIR] (--backup-dir needs a value)",
                  file=sys.stderr)
            sys.exit(2)
        bdir = argv[k + 1]
        del argv[k:k + 2]
    if "--undo" in argv and "--dry-run" in argv:
        print("usage: --undo and --dry-run cannot be combined (undo always writes)", file=sys.stderr)
        sys.exit(2)
    repos = [a for a in argv if not a.startswith("--")]
    for r in repos:
        print(undo(r, bdir) if "--undo" in argv else apply(r, "--dry-run" in argv, bdir))
