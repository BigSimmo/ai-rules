#!/usr/bin/env python3
"""One-command helper to prepare, validate, and verify an ai-rules rule-text PR.

Runs in sequence (without touching live installed home directories unless --sandbox-home is given):
  1. check-rules-approval.py guard-file check (fails closed on Lane-2 guard changes unless --allow-guard-check)
  2. sync.sh --local [--check] (plus sync_delivery.py --scope all --sandbox-home when --sandbox-home is set)
  3. check-root-budget.py
  4. refresh-manifest.py --write --reviewed ... (--check when --check-only)
  5. generate-public-rules.py --check
  6. rule_ledger.py check (or append + check when --ledger-id is passed)
  7. test-rules-approval.py + test-sync-delivery.py
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unicodedata
from typing import Any

AWST = timezone(timedelta(hours=8))
GIT_BASH_CANDIDATES = (
    Path("C:/Program Files/Git/bin/bash.exe"),
    Path("C:/Program Files (x86)/Git/bin/bash.exe"),
)


def resolve_bash_exe() -> str:
    """Resolve Git Bash on Windows (never WSL bash.exe) or POSIX bash."""
    if os.name == "nt":
        for candidate in GIT_BASH_CANDIDATES:
            if candidate.is_file():
                return str(candidate)
        found = shutil.which("bash")
        if found and "system32" not in found.lower() and "windowsapps" not in found.lower():
            return found
        raise FileNotFoundError("Git Bash (C:/Program Files/Git/bin/bash.exe) not found")
    found = shutil.which("bash")
    if not found:
        raise FileNotFoundError("bash executable not found on PATH")
    return found


def run_step(
    name: str,
    argv: list[str],
    *,
    cwd: Path,
    timeout: int = 180,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "cwd": str(cwd),
        "stdin": subprocess.DEVNULL,
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
    }
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000
    proc = subprocess.run(argv, **kwargs)
    return {
        "name": name,
        "argv": argv,
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }


def _norm_rel(raw: str) -> str:
    return unicodedata.normalize("NFC", raw.replace("\\", "/").strip())


def discover_changed_files(repo_root: Path, base_ref: str = "origin/main") -> list[str]:
    """Collect changed files from base_ref...HEAD and working tree status in repo_root."""
    probe = run_step("git-check", ["git", "rev-parse", "--is-inside-work-tree"], cwd=repo_root, timeout=15)
    if probe["returncode"] != 0 or probe["stdout"].strip().lower() != "true":
        raise ValueError("change discovery requires a Git working tree")

    changed: set[str] = set()
    ref_check = run_step("git-base", ["git", "rev-parse", "--verify", "--end-of-options", base_ref], cwd=repo_root, timeout=15)
    if ref_check["returncode"] != 0:
        raise ValueError(f"cannot resolve comparison base {base_ref!r}; provide an available --base-ref")
    base_oid = ref_check["stdout"].strip()
    diff_proc = subprocess.run(
        ["git", "-c", "core.quotePath=false", "diff", "-z", "--no-renames", "--name-only", f"{base_oid}...HEAD", "--"],
        cwd=str(repo_root),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=30,
    )
    if diff_proc.returncode != 0:
        detail = diff_proc.stderr.decode("utf-8", "replace").strip()
        raise ValueError(f"comparison diff for {base_ref!r} failed: {detail}")
    for item in diff_proc.stdout.split(b"\0"):
        if item:
            changed.add(_norm_rel(item.decode("utf-8", "replace")))

    status_proc = subprocess.run(
        ["git", "-c", "core.quotePath=false", "status", "--porcelain=v1", "-z"],
        cwd=str(repo_root),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=30,
    )
    if status_proc.returncode != 0:
        raise ValueError("git status failed; working-tree changes could not be inspected")
    tokens = [t.decode("utf-8", "replace") for t in status_proc.stdout.split(b"\0") if t]
    idx = 0
    while idx < len(tokens):
        entry = tokens[idx]
        if len(entry) >= 4 and entry[2] == " ":
            status_xy = entry[:2]
            path_part = entry[3:]
            if path_part:
                changed.add(_norm_rel(path_part))
            if "R" in status_xy or "C" in status_xy:
                idx += 1
                if idx < len(tokens) and tokens[idx]:
                    changed.add(_norm_rel(tokens[idx]))
        idx += 1
    return sorted(changed)


def load_approval_module(repo_root: Path):
    path = repo_root / "check-rules-approval.py"
    spec = importlib.util.spec_from_file_location("check_rules_approval", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def normalized_core_sha256(core_path: Path) -> str:
    text = core_path.read_text(encoding="utf-8").replace("\r\n", "\n").rstrip("\n") + "\n"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def current_git_commit(repo_root: Path) -> str:
    res = run_step("git-head", ["git", "rev-parse", "HEAD"], cwd=repo_root, timeout=15)
    head = res["stdout"].strip()
    if res["returncode"] == 0 and head:
        return head
    return "local-worktree"


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parent, help="Target ai-rules root or worktree")
    ap.add_argument("--sandbox-home", type=Path, help="Optional marked sandbox home for sync_delivery.py --scope all")
    ap.add_argument("--check-only", action="store_true", help="Verify everything read-only without mutating files or manifest")
    ap.add_argument("--allow-guard-check", action="store_true", help="Warn instead of failing if Lane-2 guard files are modified")
    ap.add_argument("--reviewed", default="", help="Review note for refresh-manifest.py --write (required unless --check-only)")
    ap.add_argument("--public-reviewed", action="store_true", help="Pass --public-reviewed to refresh-manifest.py")
    ap.add_argument("--base-ref", default="origin/main", help="Git base ref for changed-file inspection (default: origin/main)")
    ap.add_argument("--ledger-id", default="", help="Optional new rule_ledger.py entry id to append")
    ap.add_argument("--ledger-category", default="", help="Category for --ledger-id (default: rules-rollout)")
    ap.add_argument("--ledger-summary", default="", help="Plain summary for --ledger-id (defaults to --reviewed)")
    ap.add_argument("--ledger-surface", default="", help="Approval surface for --ledger-id (default: local-pr)")
    ap.add_argument("--ledger-approved-words", default="", help="Approved words for --ledger-id (defaults to --reviewed)")
    ap.add_argument("--ledger-supersedes-id", default=None, help="Optional superseded ledger id")
    ap.add_argument("--json", action="store_true", help="Print JSON summary to stdout")
    return ap


def run_workflow(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    repo_root = args.repo_root.resolve()
    if not repo_root.is_dir():
        return {"ok": False, "error": f"--repo-root is not a directory: {repo_root}"}, 2
    if not args.check_only and not args.reviewed.strip():
        return {"ok": False, "error": "--reviewed \"<msg>\" is required unless --check-only is set"}, 2
    if args.check_only and args.ledger_id.strip():
        return {"ok": False, "error": "--ledger-id cannot be combined with --check-only"}, 2

    steps: list[dict[str, Any]] = []
    warnings: list[str] = []

    def fail(message: str, rc: int = 1) -> tuple[dict[str, Any], int]:
        return {"ok": False, "error": message, "warnings": warnings, "steps": steps}, rc

    # 1. Lane-2 guard check via check-rules-approval.py
    try:
        changed_files = discover_changed_files(repo_root, args.base_ref)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        return fail(f"cannot determine changed files: {exc}", 2)
    approval_mod = load_approval_module(repo_root)
    rule_files, guard_files = approval_mod.changes_needing_approval(changed_files)
    approval_res = run_step(
        "check-rules-approval",
        [sys.executable, "-B", str(repo_root / "check-rules-approval.py"), "--files", *changed_files],
        cwd=repo_root,
    )
    steps.append(approval_res)
    if approval_res["returncode"] != 0:
        return fail("check-rules-approval.py failed", approval_res["returncode"])
    if guard_files:
        msg = f"Lane-2 guard file(s) modified: {', '.join(guard_files)}"
        warnings.append(msg)
        if not args.allow_guard_check:
            return fail(
                f"{msg}. Rule-text PR helper refuses Lane-2 guard edits unless --allow-guard-check is passed.",
                2,
            )

    # 2. sync.sh --local [--check] (+ optional sandbox home sync_delivery)
    bash_exe = resolve_bash_exe()
    sync_cmd = [bash_exe, str(repo_root / "sync.sh"), "--local"]
    if args.check_only:
        sync_cmd.append("--check")
    sync_res = run_step("sync-local", sync_cmd, cwd=repo_root)
    steps.append(sync_res)
    if sync_res["returncode"] != 0:
        return fail("sync.sh --local failed", sync_res["returncode"])

    if args.sandbox_home is not None:
        sb_cmd = [
            sys.executable,
            "-B",
            str(repo_root / "sync_delivery.py"),
            "--scope",
            "all",
            "--sandbox-home",
            str(args.sandbox_home),
        ]
        if args.check_only:
            sb_cmd.append("--check")
        sb_res = run_step("sync-sandbox-home", sb_cmd, cwd=repo_root)
        steps.append(sb_res)
        if sb_res["returncode"] != 0:
            return fail("sync_delivery.py --sandbox-home failed", sb_res["returncode"])

    # 3. check-root-budget.py
    budget_res = run_step(
        "check-root-budget",
        [sys.executable, "-B", str(repo_root / "check-root-budget.py")],
        cwd=repo_root,
    )
    steps.append(budget_res)
    if budget_res["returncode"] != 0:
        return fail("check-root-budget.py failed", budget_res["returncode"])

    # 4. refresh-manifest.py (--write when not --check-only)
    manifest_cmd = [sys.executable, "-B", str(repo_root / "refresh-manifest.py")]
    if args.check_only:
        manifest_cmd.append("--check")
    else:
        manifest_cmd.extend(["--write", "--reviewed", args.reviewed.strip(), "--private-change-reviewed"])
        if args.public_reviewed:
            manifest_cmd.append("--public-reviewed")
    manifest_res = run_step("refresh-manifest", manifest_cmd, cwd=repo_root)
    steps.append(manifest_res)
    if manifest_res["returncode"] != 0:
        message = "refresh-manifest.py --check failed" if args.check_only else "refresh-manifest.py failed"
        return fail(message, manifest_res["returncode"])

    # 5. generate-public-rules.py --check
    public_res = run_step(
        "generate-public-rules",
        [sys.executable, "-B", str(repo_root / "generate-public-rules.py"), "--root", str(repo_root), "--check"],
        cwd=repo_root,
    )
    steps.append(public_res)
    if public_res["returncode"] != 0:
        return fail("generate-public-rules.py --check failed", public_res["returncode"])

    # 6. rule_ledger.py append (when --ledger-id passed) + rule_ledger.py check
    ledger_jsonl = repo_root / "ledger" / "rule-ledger.jsonl"
    ledger_md = repo_root / "ledger" / "RULES-LEDGER.md"
    if args.ledger_id.strip():
        core_path = repo_root / "core.md"
        if not core_path.is_file():
            return fail(f"core.md missing at {core_path}", 2)
        summary = args.ledger_summary.strip() or args.reviewed.strip()
        category = args.ledger_category.strip() or "rules-rollout"
        surface = args.ledger_surface.strip() or "local-pr"
        approved_words = args.ledger_approved_words.strip() or args.reviewed.strip()
        files_for_entry = changed_files or ["global-rules.md", "core.md"]
        append_cmd = [
            sys.executable,
            "-B",
            str(repo_root / "rule_ledger.py"),
            "--ledger",
            str(ledger_jsonl),
            "--md",
            str(ledger_md),
            "append",
            "--id",
            args.ledger_id.strip(),
            "--date-awst",
            datetime.now(AWST).isoformat(timespec="seconds"),
            "--category",
            category,
            "--plain-summary",
            summary,
            "--approved-words",
            approved_words,
            "--approval-surface",
            surface,
            "--git-commit",
            current_git_commit(repo_root),
            "--core-sha256",
            normalized_core_sha256(core_path),
            "--files-changed",
            ",".join(files_for_entry),
        ]
        if args.ledger_supersedes_id:
            append_cmd.extend(["--supersedes-id", args.ledger_supersedes_id])
        append_res = run_step("rule-ledger-append", append_cmd, cwd=repo_root)
        steps.append(append_res)
        if append_res["returncode"] != 0:
            return fail("rule_ledger.py append failed", append_res["returncode"])

    ledger_res = run_step(
        "rule-ledger-check",
        [
            sys.executable,
            "-B",
            str(repo_root / "rule_ledger.py"),
            "--ledger",
            str(ledger_jsonl),
            "--md",
            str(ledger_md),
            "check",
        ],
        cwd=repo_root,
    )
    steps.append(ledger_res)
    if ledger_res["returncode"] != 0:
        return fail("rule_ledger.py check failed", ledger_res["returncode"])

    # 7. test-rules-approval.py + test-sync-delivery.py
    tests_res = run_step(
        "unit-tests",
        [sys.executable, "-B", "-m", "unittest", "test-rules-approval.py", "test-sync-delivery.py"],
        cwd=repo_root,
        timeout=240,
    )
    steps.append(tests_res)
    if tests_res["returncode"] != 0:
        return fail("unit tests (test-rules-approval.py / test-sync-delivery.py) failed", tests_res["returncode"])

    return {
        "ok": True,
        "repo_root": str(repo_root),
        "check_only": bool(args.check_only),
        "changed_files": changed_files,
        "rule_files": rule_files,
        "guard_files": guard_files,
        "warnings": warnings,
        "steps": [{"name": s["name"], "returncode": s["returncode"]} for s in steps],
    }, 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    result, rc = run_workflow(args)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for w in result.get("warnings", []):
            print(f"WARN: {w}", file=sys.stderr)
        for s in result.get("steps", []):
            state = "OK" if s["returncode"] == 0 else f"FAIL({s['returncode']})"
            print(f"[{state}] {s['name']}")
        if not result.get("ok"):
            print(f"ERROR: {result.get('error', 'failed')}", file=sys.stderr)
            for s in result.get("steps", []):
                if s.get("returncode", 0) != 0:
                    tail = (s.get("stdout", "") + "\n" + s.get("stderr", "")).strip()
                    if tail:
                        print(tail[-1000:], file=sys.stderr)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
