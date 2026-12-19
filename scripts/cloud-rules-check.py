#!/usr/bin/env python3
"""Cloud-native rules freshness and consistency run (Linux, no PC, no secrets, no network).

Runs the repository's existing Python checks and fails visibly. Used by
.github/workflows/cloud-rules-freshness.yml and runnable locally:  python scripts/cloud-rules-check.py

Hard checks fail the run. Two counted checks (stale dated claims, dead documentation links) fail only
if they get WORSE than scripts/cloud-rules-check-baseline.json, so existing debt is visible but does not
mask new regressions; lower the baseline when you fix some (the run tells you).
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / 'scripts' / 'cloud-rules-check-baseline.json'


def run(argv):
    p = subprocess.run([sys.executable, '-B', *argv], cwd=ROOT, capture_output=True, text=True, timeout=300)
    return p.returncode, (p.stdout + p.stderr).strip()


def count(pattern, text):
    m = re.findall(pattern, text)
    return int(m[-1]) if m else None


HARD = [
    ('generated public mirrors equal their source (generate-public-rules.py --check)', ['generate-public-rules.py', '--check'],
     'run: python generate-public-rules.py (after refresh-manifest.py --write --public-reviewed for an approved wording change)'),
    ('freshness: generated mirrors + recorded source hashes (check-rules-freshness.py --repo-only)', ['check-rules-freshness.py', '--repo-only'],
     'a mirror differs from global-rules.md: regenerate it; never hand-edit generated files'),
    ('rule ledger consistent (rule_ledger.py check)', ['rule_ledger.py', 'check'], 'see ledger/RULES-LEDGER.md'),
    ('MCP function ledger matches manifest (mcp/generate-fn-ledger.py --check)', ['mcp/generate-fn-ledger.py', '--check'],
     'run: python mcp/generate-fn-ledger.py'),
    ('shared skills index current (scripts/generate-skills-index.py --check)', ['scripts/generate-skills-index.py', '--check'],
     'run: python scripts/generate-skills-index.py'),
    ('cloud install manifest computes (scripts/cloud-rules-manifest.py)', ['scripts/cloud-rules-manifest.py', '--hash'],
     'a file in INSTALL_SET is missing'),
]


def main():
    base = json.loads(BASELINE.read_text()) if BASELINE.exists() else {}
    rows, failed = [], 0
    for name, argv, hint in HARD:
        rc, out = run(argv)
        ok = rc == 0
        failed += not ok
        rows.append((ok, name, '' if ok else f'{hint}\n{out[-1500:]}'))
    counted = [
        ('stale dated claims (check-stale-docs.py)', ['check-stale-docs.py'], r'(\d+) possible stale item', 'stale_docs'),
        ('dead doc links in this checkout (check-doc-links.py --checkout-links)', ['check-doc-links.py', '--checkout-links', '.'], r'(\d+) problem', 'doc_links'),
    ]
    notes = []
    for name, argv, pat, key in counted:
        rc, out = run(argv)
        n = count(pat, out)
        if n is None:
            n = 0 if rc == 0 else None
        limit = base.get(key)
        if n is None or limit is None:
            ok, detail = False, f'could not read count or baseline ({key})\n{out[-800:]}'
        elif n > limit:
            ok, detail = False, f'{n} > baseline {limit}: new problems introduced\n{out[-1500:]}'
        else:
            ok, detail = True, ''
            if n < limit:
                notes.append(f'{key} improved ({n} < baseline {limit}): lower scripts/cloud-rules-check-baseline.json')
        failed += not ok
        rows.append((ok, f'{name} [{n} / baseline {limit}]', detail))
    lines = ['## Cloud rules freshness', '']
    for ok, name, detail in rows:
        lines.append(f"- {'PASS' if ok else 'FAIL'}  {name}")
        if detail:
            lines.append('  ```\n  ' + detail.replace('\n', '\n  ') + '\n  ```')
    lines += [''] + [f'- NOTE {n}' for n in notes]
    text = '\n'.join(lines)
    print(text)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as f:
            f.write(text + '\n')
    if failed and os.environ.get('GITHUB_ACTIONS'):
        for ok, name, detail in rows:
            if not ok:
                print(f'::error title=Rules freshness failed::{name}')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
