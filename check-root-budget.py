#!/usr/bin/env python3
"""Strict 24,000-byte budget for startup root instruction content.

Scope (see PUBLIC-PROJECTION.md and adapter-manifest.json, public_projection.
repair_budget_amendment_20261017 and the Antigravity adapter note "24KB single-file/aggregate
budgets"): the bytes this repo places into a natively loaded root instruction file.
  * every source written into a startup root by sync.sh (per file), and
  * every startup root target, summing all blocks sync.sh writes into it (aggregate),
  * public/shared-working-rules.md, embedded in each repository's root AGENTS.md.
    Repository sync checks each complete projected root before writing.
Out of scope by design: global-rules.md (the master, never imported whole), working-rules.md
(on-demand josh-rules-reference skill) and public/shared-context-and-memory.md (the shared
reference the startup detail was moved to). The budget is fixed; never raise it or exempt files.
"""
import argparse, os, re, sys
from pathlib import Path
from sync_delivery import contract, marker, normal
from repository_rule_targets import ROOT_BUDGET as BUDGET
ON_DEMAND_BLOCKS = {"josh-rules-reference"}
root = Path(__file__).resolve().parent


def expanded_len(path):
    data = path.read_bytes()
    # Claude's managed block is a native @import of core.md; count the expanded bytes.
    for imp in re.findall(rb"^@\S*?([\w.-]+\.md)\s*$", data, re.M):
        if (root / imp.decode()).is_file():
            data += (root / imp.decode()).read_bytes()
    return len(data)


def size(name):
    return expanded_len(root / name)


def block_size(name, source):
    # Installed roots also include the begin and end comments and line breaks.
    data = (root / source).read_bytes()
    rendered = b'\n'.join((marker(name, source), normal(data), f'<!-- END:{name} -->'.encode(), b''))
    return len(rendered) + size(source) - len(data)  # include expanded imports


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--installed', action='store_true',
                    help='Also check live installed root instruction files under HOME against the 24,000-byte budget.')
    args = ap.parse_args(argv)

    targets = {}
    optional = set()
    for row in contract(root)['blocks']:
        block, src, dest = row['name'], row['source'], '$HOME/' + row['target']
        if block not in ON_DEMAND_BLOCKS:
            targets.setdefault(dest, []).append((block, src))
            if row.get('optional') is True:
                optional.add(dest)
    if not targets:
        sys.exit("check-root-budget: no sync.sh targets parsed; refusing to pass")

    rows = {s: size(s) for srcs in targets.values() for _, s in srcs}
    rows["public/shared-working-rules.md"] = size("public/shared-working-rules.md")
    rows.update({f"[aggregate] {d}": sum(block_size(name, src) for name, src in srcs) for d, srcs in targets.items()})

    missing = []
    if args.installed:
        home = Path(os.environ.get('HOME', Path.home()))
        for dest in targets:
            rel = dest.removeprefix('$HOME/')
            p = home / rel
            if not p.is_file():
                if dest in optional:
                    print(f"SKIP       - / {BUDGET} [installed] {dest} (optional target, file not found)")
                    continue
                missing.append(f"[installed] {dest}")
            else:
                rows[f"[installed] {dest}"] = expanded_len(p)

    over = 0
    for name, n in sorted(rows.items()):
        ok = n <= BUDGET
        over += not ok
        print(f"{'OK  ' if ok else 'OVER'} {n:>7} / {BUDGET} {name}")
    for name in missing:
        over += 1
        print(f"MISS       - / {BUDGET} {name}")
    sys.exit(f"{over} root file(s) over the {BUDGET}-byte budget" if over else 0)


if __name__ == '__main__':
    main()
