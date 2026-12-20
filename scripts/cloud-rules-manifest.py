#!/usr/bin/env python3
"""Deterministic manifest of the rule files a cloud host installs (no network, no writes).

  python scripts/cloud-rules-manifest.py            print the manifest JSON
  python scripts/cloud-rules-manifest.py --hash     print only the manifest sha256

The hash covers the sorted (path, sha256) pairs, with LF normalisation so Windows and Linux
checkouts agree. GitHub Actions publishes it as the `cloud-rules/manifest` commit status on every
push to main; scripts/cloud-rules-pull.sh recomputes it from the fetched commit and refuses to
install unless the two match.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Text rule files a host reads. Generated mirrors are included; hooks, guards and secrets are not.
# This script is installed with them, so scripts/rules-session-report.sh hashes a session's loaded rules with
# the copy that came from the same verified commit, not with a possibly stale neighbouring checkout.
INSTALL_SET = [
    'core.md',
    'hard-lines.md',
    'working-rules.md',
    'curated-supermemory-saving.md',
    'clinical-rag-agent-keys.md',
    'core-facts.md',
    'public/shared-working-rules.md',
    'public/shared-context-and-memory.md',
    'scripts/cloud-rules-manifest.py',
]


def check_paths(paths):
    for p in paths:
        parts = p.split('/')
        if not p or p.startswith('/') or '\\' in p or any(x in ('', '.', '..') for x in parts):
            raise ValueError(f'unsafe path in INSTALL_SET: {p!r}')


def sha(data):
    return hashlib.sha256(data.replace(b'\r\n', b'\n')).hexdigest()


def build(root=ROOT):
    check_paths(INSTALL_SET)
    files = [{'path': p, 'sha256': sha((root / p).read_bytes())} for p in sorted(INSTALL_SET)]
    canonical = '\n'.join(f"{f['path']}  {f['sha256']}" for f in files).encode()
    return {'schema': 1, 'files': files, 'manifest_sha256': hashlib.sha256(canonical).hexdigest()}


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--hash', action='store_true')
    ap.add_argument('--root', type=Path, default=ROOT)
    a = ap.parse_args()
    try:
        m = build(a.root)
    except (OSError, ValueError) as e:
        print(f'manifest blocked: {e}', file=sys.stderr)
        sys.exit(2)
    print(m['manifest_sha256'] if a.hash else json.dumps(m, indent=2))
