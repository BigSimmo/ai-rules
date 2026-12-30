#!/usr/bin/env python3
"""Read-only check that every agent runs the same guard code.

Compares each guard file in this checkout, and each installed copy that exists,
with the version on a git ref (default origin/main). It never fetches, writes or
changes anything. Run `git fetch origin` first if you want the newest main.

Exit codes: 0 all match, 1 a mismatch or a checkout behind the ref, 2 usage error.

Usage:
  python -B scripts/check-guard-parity.py [--ref origin/main] [--json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# Guards that agents run in place from the PC checkout, or that are copied out.
GUARDS = [
    "run-ward-shell-hook.mjs",
    "protect-ward-flow.mjs",
    "save-before-delete.mjs",
    "ward-host-hooks.mjs",
    "shared-guard-adapter.mjs",
    "safety-limits.mjs",
    "safety-limits.json",
    "hardstops.mjs",
    "hardstops.py",
    "mail-guard.mjs",
    "memory-guard.mjs",
    "browser-secret-guard.mjs",
    "patient-filter.mjs",
    "patient_filter.py",
    "cloud-dispatch-labels.mjs",
    "cloud_dispatch_labels.py",
    "sensitive-patterns.json",
    "hooks-src/supermemory_hook.py",
    "scripts/hooks-estop-coverage.mjs",
    "hooks-samples/shared-guard-all-tools.hooks.json",
]

# In-repo plugin mirror copies: (label, plugin path, canonical repo file it must equal).
PLUGIN_MIRRORS = [
    ("openclaw estop-guard cloud-intake", "openclaw/estop-guard-plugin/cloud-intake.mjs", "cloud-intake.mjs"),
    ("openclaw estop-guard hardstops", "openclaw/estop-guard-plugin/hardstops.mjs", "hardstops.mjs"),
    ("openclaw estop-guard patient-filter", "openclaw/estop-guard-plugin/patient-filter.mjs", "patient-filter.mjs"),
]
# Cross-repo vendored copies checked when sibling repos exist under --repos-root (default: REPO.parent).
VENDORED_SIBLINGS = [
    ("agent-estate", "pc/worker/vendor/patient-filter.mjs", "patient-filter.mjs"),
    ("agent-estate", "pc/worker/vendor/sensitive-patterns.json", "sensitive-patterns.json"),
    ("edge-platform", "src/vendor/patient-filter.mjs", "patient-filter.mjs"),
    ("edge-platform", "src/vendor/sensitive-patterns.json", "sensitive-patterns.json"),
    ("hermes-agent", "agent/vendor/ai_rules/patient_filter.py", "patient_filter.py"),
    ("hermes-agent", "agent/vendor/ai_rules/sensitive-patterns.json", "sensitive-patterns.json"),
    ("josh-mcp-gateway", "src/vendor/patient-filter.mjs", "patient-filter.mjs"),
    ("josh-mcp-gateway", "src/vendor/sensitive-patterns.json", "sensitive-patterns.json"),
    ("mcp-servers", "servers/switchboard/vendor/patient-filter.mjs", "patient-filter.mjs"),
    ("mcp-servers", "servers/switchboard/vendor/sensitive-patterns.json", "sensitive-patterns.json"),
]
HOME = Path(os.path.expanduser("~"))
# Installed copies: (label, path, repo file it should equal).
INSTALLED = [
    ("Gemini/Antigravity supermemory hook", HOME / ".gemini/config/hooks/supermemory_hook.py", "hooks-src/supermemory_hook.py"),
    ("Grok supermemory hook", HOME / ".grok/hooks/supermemory_hook.py", "hooks-src/supermemory_hook.py"),
]
# Copies that live outside the repo and have no repo twin: report the hash only.
UNTRACKED = [
    ("Codex ward-boundary hook", HOME / ".codex/hooks/ward-boundary.mjs"),
    ("Hermes cloud dispatch guard", Path(os.environ.get("LOCALAPPDATA", str(HOME / "AppData/Local"))) / "hermes/pc-control/_dispatch-cloud-api.py"),
]


def sha(data: bytes) -> str:
    # Hash with line endings normalised, so a Windows CRLF checkout still matches.
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, timeout=30)


def ref_hash(ref: str, rel: str) -> str | None:
    out = git("show", f"{ref}:{rel}")
    return sha(out.stdout) if out.returncode == 0 else None


def file_hash(path: Path) -> str | None:
    try:
        return sha(path.read_bytes())
    except OSError:
        return None


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ref", default="origin/main")
    ap.add_argument("--repos-root", type=Path, default=REPO.parent, help="Directory holding sibling repo checkouts")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if git("rev-parse", "--verify", "--quiet", args.ref).returncode != 0:
        print(f"ref not found: {args.ref}", file=sys.stderr)
        return 2

    rows = []
    behind = git("rev-list", "--count", f"HEAD..{args.ref}")
    behind_n = int(behind.stdout.strip() or 0) if behind.returncode == 0 else None

    for rel in GUARDS:
        want = ref_hash(args.ref, rel)
        have = file_hash(REPO / rel)
        status = "missing-on-ref" if want is None else ("missing" if have is None else ("ok" if have == want else "DIFFERENT"))
        rows.append({"where": "checkout", "file": rel, "status": status, "hash": (have or "")[:12]})

    for label, mirror_rel, canon_rel in PLUGIN_MIRRORS:
        want = ref_hash(args.ref, canon_rel)
        have = file_hash(REPO / mirror_rel)
        status = "missing-on-ref" if want is None else ("missing" if have is None else ("ok" if have == want else "DIFFERENT"))
        rows.append({"where": label, "file": mirror_rel, "status": status, "hash": (have or "")[:12]})

    for repo_name, sib_rel, canon_rel in VENDORED_SIBLINGS:
        sib_path = args.repos_root / repo_name / sib_rel
        have = file_hash(sib_path)
        if have is None:
            continue  # sibling checkout not present on this machine
        want = ref_hash(args.ref, canon_rel)
        status = "missing-on-ref" if want is None else ("ok" if have == want else "DIFFERENT")
        rows.append({"where": f"vendored:{repo_name}", "file": str(sib_path), "status": status, "hash": have[:12]})

    for label, path, rel in INSTALLED:
        have = file_hash(path)
        if have is None:
            continue  # not installed on this machine
        want = ref_hash(args.ref, rel)
        rows.append({"where": label, "file": str(path), "status": "ok" if have == want else "DIFFERENT", "hash": have[:12]})

    for label, path in UNTRACKED:
        have = file_hash(path)
        if have is not None:
            rows.append({"where": label, "file": str(path), "status": "untracked", "hash": have[:12]})

    bad = [r for r in rows if r["status"] in ("DIFFERENT", "missing", "missing-on-ref")]
    result = {"ref": args.ref, "checkout_behind_ref": behind_n, "rows": rows, "ok": not bad and not behind_n}

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        if behind_n:
            print(f"Checkout is {behind_n} commit(s) behind {args.ref}: pull it so in-place guards update.")
        for r in rows:
            print(f"{r['status']:<15} {r['where']:<38} {r['file']} {r['hash']}")
        print("All guards match." if result["ok"] else f"{len(bad)} guard copy(ies) differ from {args.ref}.")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
