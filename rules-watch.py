"""Rules-file watch (capture and promote). Josh, lane B chat, 23 Nov 2026: yes to "Tripwire on rules files" and
"Capture and promote".

Every generated rules file in sync-contract.json has a shared part, the block between its
BEGIN/END markers, and the agent's own notes, everything outside the block. When an agent has edited the shared part:
  1. the edit is saved as a proposal in ai-rules/proposals/ (a diff against the source);
  2. the installed edit is preserved; other sections at a known released version can sync.
Routine rule-text proposals follow the normal Lane 1 PR path. Protected changes retain their
existing approval checks and tripwire coverage.

  python rules-watch.py            capture conflicts and refresh known released copies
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
INVALID = set()
PUBLISHED_REF = 'refs/remotes/origin/main'


def short(data):
    return hashlib.sha256(normal(data) + b'\n').hexdigest()[:8]


def slug(text):
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')[:60]


def blocks(root=ROOT, home=HOME, snapshot=None, selected=None):
    """Yield (row, path, data, lines, a, b, body, wanted) for every present managed block."""
    for row in contract(root)['blocks']:
        if selected is not None and (row['target'],row['name']) not in selected:
            continue
        path = home / row['target']
        if snapshot is None:
            if not path.exists():
                continue
            data = path.read_bytes()
        else:
            data = snapshot[path]
        try:
            lines, a, b = span(data, f"<!-- BEGIN:{row['name']} ".encode(), f"<!-- END:{row['name']} -->".encode(), True)
        except ValueError:
            INVALID.add(row['target'])  # missing or doubled markers: never guessed at, reported red
            continue
        body = b''.join(lines[a + 1:b])
        source = root / row['source']
        wanted = source.read_bytes() if snapshot is None else snapshot[source]
        yield row, path, data, lines, a, b, body, wanted


_PUBLISHED = {}


def installed_body(data):
    return data.replace(b'\r\n',b'\n')


def released_body(data):
    return normal(data)+b'\n'


def _git_file_blobs(root, hashes, source):
    """Fetch `h:source` contents for all `hashes` in a single `git cat-file --batch` call."""
    if not hashes:
        return []
    req = ''.join(f'{h}:{source}\n' for h in hashes).encode('utf-8')
    r = subprocess.run(['git', '-C', str(root), 'cat-file', '--batch'], input=req, capture_output=True, timeout=30)
    if r.returncode != 0:
        return []
    out = r.stdout
    blobs = []
    pos = 0
    n = len(out)
    while pos < n:
        nl = out.find(b'\n', pos)
        if nl == -1:
            break
        hdr = out[pos:nl].split()
        pos = nl + 1
        if len(hdr) >= 3 and hdr[1] == b'blob':
            size = int(hdr[2])
            blobs.append(out[pos:pos + size])
            pos += size + 1  # skip trailing LF after blob payload
    return blobs


def published_sources(root, source, revision=None):
    """Read the tracked release tip and first-parent merge snapshots.

    Intermediate commits can reach the first-parent history in a fast-forward.
    The local delivery hash ring records writes without publication provenance.
    """
    ref = revision or PUBLISHED_REF
    key = (str(root), source, ref)
    if key not in _PUBLISHED:
        seen = set()
        try:
            out = subprocess.run(
                ['git', '-C', str(root), 'log', '--first-parent', '--format=%H %P', ref],
                check=True, capture_output=True, text=True, timeout=30,
            )
            ancestry = (line.split() for line in out.stdout.splitlines())
            snapshots = [fields[0] for index, fields in enumerate(ancestry) if index == 0 or len(fields) > 2]
            for blob in _git_file_blobs(root, snapshots, source):
                seen.add(released_body(blob))
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        _PUBLISHED[key] = seen
    return _PUBLISHED[key]


def edited(root=ROOT, home=HOME, revision=None, snapshot=None):
    return [x for x in blocks(root, home, snapshot)
            if installed_body(x[6]) != released_body(x[7])
            and not any(installed_body(x[6]) in published_sources(root, x[0][key], revision)
                        for key in ('source', 'previous_source') if key in x[0])]


def capture(item, now):
    """Save the proposal for owner review and reuse it if this edit recurs."""
    row, _path, _data, _lines, _start, _end, body, wanted = item
    NL = chr(10)
    old = normal(wanted).decode('utf-8', 'replace').split(NL)
    new = normal(body).decode('utf-8', 'replace').split(NL)
    diff = NL.join(difflib.unified_diff(old, new, f"{row['source']} (source)", f"{row['target']} (agent edit)", lineterm=''))
    edit_id = f"{short(body)}-{slug(row['target'])}-{slug(row['name'])}"
    PROPOSALS.mkdir(parents=True, exist_ok=True)
    prop = next((q for q in PROPOSALS.rglob('*.md') if f'Edit id: {edit_id}' in q.read_text(encoding='utf-8', errors='replace')), None)
    if prop is None:
        prop = PROPOSALS / f"{now.strftime('%Y%m%d-%H%M%S-%f')}-{edit_id}.md"
        prop.write_text(NL.join([
            f"# Rules proposal from {row['target']}", '',
            f"- Detected: {now.strftime('%d %b %Y %H:%M')} (PC clock)",
            f"- Block: {row['name']} (source `{row['source']}`)",
            f"- Edit id: {edit_id}",
            f"- Source version: {short(wanted)}; edited copy: {short(body)}",
            '- Status: captured; installed edit preserved.', '',
            'Review under the current rollout lane. Protected changes require their existing approval.', '',
            '```diff', diff, '```', '']), encoding='utf-8', newline=NL)
    return prop


def restore(root=ROOT, home=HOME):
    """Refresh only known released versions through the normal sync."""
    r = subprocess.run([sys.executable, str(root / 'sync_delivery.py'), '--scope', 'all'], capture_output=True, text=True,
                       timeout=120, env=dict(os.environ, HOME=str(home)))
    return r.returncode, (r.stdout + r.stderr).strip()


def stamps(root=ROOT, home=HOME):
    rows = []
    for row, path, data, lines, a, b, body, wanted in blocks(root, home):
        rows.append({'target': row['target'], 'block': row['name'], 'source_version': short(wanted),
                     'copy_version': short(body), 'current': installed_body(body) == released_body(wanted)})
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
    found = edited() if a.check else [x for x in blocks(ROOT, HOME) if installed_body(x[6]) != released_body(x[7])]
    if INVALID:
        line = 'markers missing or doubled (fix by hand, then run the sync): ' + ', '.join(sorted(INVALID))
        if not a.check:
            write_state('red', line, stamps(), now)
        print('RED   ' + line)
        return 2
    if a.check:
        for x in found:
            print(f"EDITED           {x[0]['target']} ({x[0]['name']})")
        return int(bool(found))
    # Only the locked delivery decides which sections can be replaced or must be preserved.
    code, out = restore() if found else (0, '')
    props = [line for line in out.splitlines() if line.startswith('captured         ')]
    rows = stamps()
    left = [row for row in rows if not row['current']]
    conflicts = [line for line in out.splitlines() if line.startswith('RULE CONFLICT ')]
    if code == 1 and conflicts and not INVALID and not any(
        line.startswith(('UPDATE FAILED', 'SKILL CONFLICT')) for line in out.splitlines()
    ):
        line = f'{len(conflicts)} locally changed or ambiguous section(s) preserved in place'
        write_state('amber', line, rows, now)
        for detail in props + conflicts:
            print(detail)
        print('AMBER ' + line)
        return 1
    if left or code or INVALID:
        line = f"restore FAILED: {len(left)} stale block(s), {len(INVALID)} invalid target(s): {out[-200:]}"
        write_state('red', line, rows, now)
        print('RED   ' + line)
        return 2
    write_state('green', 'every shared rules part equals its source', rows, now)
    print('green every shared rules part equals its source')
    return 0


if __name__ == '__main__':
    sys.exit(main())
