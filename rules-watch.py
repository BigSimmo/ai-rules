"""Rules-file watch (capture and promote). Josh, lane B chat, 23 Nov 2026: yes to "Tripwire on rules files" and
"Capture and promote".

Every generated rules file (the 15 managed blocks in sync-contract.json) has a shared part, the block between its
BEGIN/END markers, and the agent's own notes, everything outside the block. When an agent has edited the shared part:
  1. the edit is saved as a proposal in ai-rules/proposals/ (a diff against the source);
  2. the lines the agent added are appended to that file's own notes, so the agent keeps what it wrote;
  3. the shared part is restored from the source by the normal sync (sync_delivery.py).
A weekly review (rules-proposals-weekly.ps1) turns the proposals into one pull request; good ones are promoted into
global-rules.md by that PR. Hard-line files (global-rules.md, core.md, the guards) stay on the tripwire, alert-on-edit.

  python rules-watch.py            capture, move, restore; prints one line per captured file
  python rules-watch.py --check    report only (exit 1 if any shared part was edited)
  python rules-watch.py --stamps   version stamp per agent: the source's short hash and whether the copy carries it
Writes rules-watch-state.json under the estate alignment folder for the alignment check and /pcstatus.
"""
import argparse, datetime, difflib, hashlib, json, os, re, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from sync_delivery import contract, normal, span  # noqa: E402

HOME = Path(os.environ.get('HOME', Path.home()))
STATE = Path(os.environ.get('RULES_WATCH_STATE', 'C:/Users/joshs/Backups/claude-work/agent-estate/alignment/rules-watch-state.json'))
PROPOSALS = Path(os.environ.get('RULES_WATCH_PROPOSALS', ROOT / 'proposals'))
NOTES_HEADING = '## Own notes (moved from the shared rules block by rules-watch)'


def short(data):
    return hashlib.sha256(normal(data) + b'\n').hexdigest()[:8]


def slug(text):
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')[:60]


def blocks(root=ROOT, home=HOME):
    """Yield (row, path, data, lines, a, b, body, wanted) for every present managed block."""
    for row in contract(root)['blocks']:
        path = home / row['target']
        if not path.exists():
            continue
        data = path.read_bytes()
        lines, a, b = span(data, f"<!-- BEGIN:{row['name']} ".encode(), f"<!-- END:{row['name']} -->".encode(), True)
        body = b''.join(lines[a + 1:b])
        wanted = (root / row['source']).read_bytes()
        yield row, path, data, lines, a, b, body, wanted


def edited(root=ROOT, home=HOME):
    return [x for x in blocks(root, home) if normal(x[6]) != normal(x[7])]


def capture(item, now, root=ROOT):
    """Save the proposal and move the agent's added lines into its own notes. Returns the proposal path."""
    row, path, data, lines, a, b, body, wanted = item
    old = normal(wanted).decode('utf-8', 'replace').split('\n')
    new = normal(body).decode('utf-8', 'replace').split('\n')
    diff = '\n'.join(difflib.unified_diff(old, new, f"{row['source']} (source)", f"{row['target']} (agent edit)", lineterm=''))
    added = [l for l in new if l.strip() and l not in set(old)]
    PROPOSALS.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime('%Y%m%d-%H%M%S')
    prop = PROPOSALS / f"{stamp}-{slug(row['target'])}.md"
    prop.write_text(
        f"# Rules proposal from {row['target']}\n\n"
        f"- Detected: {now.strftime('%d %b %Y %H:%M')} (PC clock)\n- Block: {row['name']} (source `{row['source']}`)\n"
        f"- Source version: {short(wanted)}; edited copy: {short(body)}\n"
        f"- Status: captured; the agent's added lines were moved into its own notes and the shared part restored.\n\n"
        f"Review: promote into global-rules.md through a pull request, or close as not adopted.\n\n```diff\n{diff}\n```\n",
        encoding='utf-8', newline='\n')
    if added:
        nl = b'\r\n' if b'\r\n' in data else b'\n'
        text = data.decode('utf-8', 'replace')
        block = (f"\n{NOTES_HEADING}\n" if NOTES_HEADING not in text else '\n')
        block += f"<!-- {now.strftime('%d %b %Y %H:%M')}: from the shared block; proposal proposals/{prop.name} -->\n"
        block += '\n'.join(added) + '\n'
        out = normal(data) + nl + block.replace('\n', nl.decode()).encode('utf-8')
        path.write_bytes(out)
    return prop


def restore(root=ROOT, home=HOME):
    """Restore shared parts through the normal sync (update-only; blocks are rewritten from their sources)."""
    r = subprocess.run([sys.executable, str(root / 'sync_delivery.py'), '--scope', 'all'], capture_output=True, text=True,
                       timeout=120, env=dict(os.environ, HOME=str(home), RULES_WATCH_INNER='1'))
    return r.returncode, (r.stdout + r.stderr).strip()


def stamps(root=ROOT, home=HOME):
    rows = []
    for row, path, data, lines, a, b, body, wanted in blocks(root, home):
        rows.append({'target': row['target'], 'block': row['name'], 'source_version': short(wanted),
                     'copy_version': short(body), 'current': normal(body) == normal(wanted)})
    return rows


def write_state(result, line, rows, now):
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_suffix('.tmp')
        tmp.write_text(json.dumps({'result': result, 'line': line, 'checked_at': now.isoformat(timespec='seconds'),
                                   'stamps': rows}, indent=2), encoding='utf-8')
        os.replace(tmp, STATE)
    except OSError:
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--stamps', action='store_true')
    a = ap.parse_args(argv)
    now = datetime.datetime.now()
    if a.stamps:
        rows = stamps()
        cur = sum(r['current'] for r in rows)
        core = short((ROOT / 'core.md').read_bytes())
        print(f"rules core v{core}: {cur}/{len(rows)} copies current")
        for r in rows:
            if not r['current']:
                print(f"  behind: {r['target']} ({r['block']} v{r['copy_version']}, source v{r['source_version']})")
        return 0
    found = edited()
    if a.check:
        for x in found:
            print(f"EDITED           {x[0]['target']} ({x[0]['name']})")
        return int(bool(found))
    props = [capture(x, now) for x in found]
    code, out = restore() if found else (0, '')
    left = edited()
    rows = stamps()
    if left or code:
        line = f"{len(found)} shared rules part(s) edited; restore FAILED for {len(left)}: {out[-200:]}"
        write_state('red', line, rows, now)
        print('RED   ' + line)
        return 2
    if found:
        line = f"{len(found)} agent edit(s) to the shared rules saved as proposals and restored: " + ', '.join(x[0]['target'] for x in found)
        write_state('amber', line, rows, now)
        for p in props:
            print(f"captured         {p.name}")
        print('AMBER ' + line)
        return 1
    write_state('green', 'every shared rules part equals its source', rows, now)
    print('green every shared rules part equals its source')
    return 0


if __name__ == '__main__':
    sys.exit(main())
