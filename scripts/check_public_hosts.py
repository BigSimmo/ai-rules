#!/usr/bin/env python3
"""Public-repo content check (B2 F52, JOSA-1012).

ai-rules is public. Private service host names (subdomains of the owner's domain) must not spread into more files.
Files that already name them are listed in scripts/public-hosts-allowlist.json with their current count; a new file
naming one, or a listed file naming more than before, fails. To fix a failure, write a placeholder such as
<paperclip-host> or keep the detail in the private agent-estate repo. The full clean-up happens when ai-rules goes
private (final phase).

Usage: python3 scripts/check_public_hosts.py [--write-allowlist]
Exit 0 = pass, 1 = new host names found.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALLOWLIST = ROOT / "scripts" / "public-hosts-allowlist.json"
SELF = {"scripts/public-hosts-allowlist.json", "scripts/check_public_hosts.py", "scripts/test_check_public_hosts.py"}


def count_hosts(text: str, domain: str) -> int:
    pat = re.compile(r"(?<![A-Za-z0-9-])[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\." + re.escape(domain) + r"(?![A-Za-z0-9-])",
                     re.IGNORECASE)
    return len(pat.findall(text))


def file_counts(root: Path, files: list[str], domain: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for name in files:
        if name in SELF:
            continue
        try:
            data = (root / name).read_bytes()
        except OSError:
            continue
        if b"\x00" in data[:8192]:
            continue
        n = count_hosts(data.decode("utf-8", "replace"), domain)
        if n:
            out[name] = n
    return out


def check(root: Path, files: list[str], cfg: dict) -> list[str]:
    allowed = cfg.get("files", {})
    bad = []
    for name, n in sorted(file_counts(root, files, cfg["domain"]).items()):
        cap = allowed.get(name, 0)
        if n > cap:
            bad.append(f"{name}: {n} > {cap} private host name(s); use a placeholder")
    return bad


def tracked(root: Path) -> list[str]:
    return subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True, check=True).stdout.splitlines()


def main(argv: list[str]) -> int:
    cfg = json.loads(ALLOWLIST.read_text(encoding="utf-8"))
    files = tracked(ROOT)
    if "--write-allowlist" in argv:
        cfg["files"] = file_counts(ROOT, files, cfg["domain"])
        ALLOWLIST.write_text(json.dumps(cfg, indent=2, sort_keys=False) + "\n", encoding="utf-8")
        print(f"wrote {len(cfg['files'])} files")
        return 0
    bad = check(ROOT, files, cfg)
    for line in bad:
        print("FAIL " + line)
    print(f"public host check: {'FAIL' if bad else 'PASS'} ({len(bad)} file(s) over their limit)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
