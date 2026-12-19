#!/usr/bin/env python3
"""One-off, step 1 of the core-facts rollout (B14).

Sync stops on missing markers, so the josh-core-facts block must exist in each
host file BEFORE sync-contract.json lists it. This inserts the block (with the
current core-facts.md as its body, so the watcher sees no local edit) at the end
of each host file that lacks it. Idempotent; backs up each changed file.

  python scripts/seed_core_facts_markers.py --check   # report only (default)
  python scripts/seed_core_facts_markers.py --write   # insert, with .bak-b14 backup
Undo: restore the .bak-b14 copy (or delete the inserted block).
Step 2 (separate PR): add the six josh-core-facts blocks to sync-contract.json.
"""
import argparse, os, shutil, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from sync_delivery import lock, marker, normal, safe_path, temporary  # noqa: E402

NAME, SOURCE = 'josh-core-facts', 'core-facts.md'
TARGETS = ('.claude/CLAUDE.md', '.codex/AGENTS.md', '.gemini/GEMINI.md',
           '.copilot/copilot-instructions.md', '.grok/rules/josh-shared-core.md',
           'AppData/Local/hermes/SOUL.md')


def block(nl=b'\n'):
    body = normal((ROOT / SOURCE).read_bytes())
    return marker(NAME, SOURCE) + nl + body.replace(b'\n', nl) + nl + f'<!-- END:{NAME} -->'.encode() + nl


def seed(home, write=False):
    if not write:
        return _seed(home, False)
    with lock(Path(home) / '.rules-sync-lock'):
        return _seed(home, True)


def _seed(home, write):
    results = []
    for rel in TARGETS:
        p = Path(home) / rel
        if not p.is_file():
            results.append((rel, 'absent')); continue
        try:
            safe_path(p)  # file and every parent, incl. Windows junctions
        except ValueError:
            results.append((rel, 'refused-symlink')); continue
        data = p.read_bytes()
        has_begin = f'<!-- BEGIN:{NAME} '.encode() in data
        has_end = f'<!-- END:{NAME} -->'.encode() in data
        if has_begin and has_end:
            results.append((rel, 'present')); continue
        if has_begin or has_end:
            results.append((rel, 'broken-markers')); continue
        if not write:
            results.append((rel, 'would-insert')); continue
        nl = b'\r\n' if b'\r\n' in data else b'\n'
        shutil.copy2(p, p.with_name(p.name + '.bak-b14'))
        sep = b'' if data.endswith(nl) or not data else nl
        tmp = temporary(p, data + sep + nl + block(nl))
        os.replace(tmp, p)
        results.append((rel, 'inserted'))
    return results


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--home', default=str(Path.home()))
    g = ap.add_mutually_exclusive_group()
    g.add_argument('--check', action='store_true')
    g.add_argument('--write', action='store_true')
    a = ap.parse_args(argv)
    res = seed(a.home, write=a.write)
    for rel, status in res:
        print(f'{status:16} {rel}')
    bad = [s for _, s in res if s in ('broken-markers', 'refused-symlink')]
    return 1 if bad else 0


if __name__ == '__main__':
    raise SystemExit(main())
