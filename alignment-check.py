"""One daily alignment check, one line per area, one machine-readable result file (plan v9 6.21-6.23).

Areas this script computes itself: rules_sync (rules sync check), skills (skills delivery check),
rules_freshness (read-only freshness check; project repositories compared at their origin/main), cloud_rules (read-only: core.md vs the fingerprint Hermes Cloud last reported). Other lanes write their own area file
(<dir>/areas/<area>.json, same shape) and the aggregator reads them: plugin_pins (lane G),
doc_links (lane H), hooks (lane Q), agent_parity (lane G). A missing or stale (over 26 hours) area file is amber, never silent.

States: green (aligned), amber (drift or no recent report), red (a real conflict or a failing check).
--fix regenerates drifted generated files when the checkout is current and alerts on remaining drift.
Default is report only. Result: <dir>/alignment-latest.json and one
line appended to <dir>/alignment-history.jsonl. Times are the PC clock. Exit 0 green, 1 amber, 2 red, 3 could not write the result.
Usage: python alignment-check.py [--fix] [--fast] [--dir PATH]  (--fast reuses the latest plugin-pins report)
"""
import argparse, json, os, re, subprocess, sys, time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_DIR = Path('C:/Users/joshs/Backups/claude-work/agent-estate/alignment')
BASH = 'C:/Program Files/Git/bin/bash.exe'
EXTERNAL = ['plugin_pins', 'agent_parity', 'doc_links', 'hooks']
EST = 'C:/Users/joshs/Backups/claude-work/agent-estate'
# Area writers (lanes G and Q): each writes its own area file plus its own report files in the estate folder
# (nothing outside it); run in this order, 5 minutes each; no new writer starts after 9 minutes (worst case about 14 minutes plus the base run).
# A failure or timeout leaves the old file (it goes amber after 26 hours), never silent green.
WRITERS = [
    ('plugin_pins', ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(ROOT / 'scripts' / 'write-plugin-pins-status.ps1')]),
    ('agent_parity', [sys.executable, '-I', str(ROOT / 'scripts' / 'manifest_parity.py')]),
    ('hooks', [sys.executable, '-I', str(ROOT / 'scripts' / 'hooks_alignment.py')]),
    ('doc_links', [sys.executable, '-I', str(ROOT / 'alignment-doc-links.py')]),
]
# The daily full check refreshes plugin pins. Fast runs still validate its receipt age.
FAST_WRITERS = [
    ('agent_parity', [sys.executable, '-I', str(ROOT / 'scripts' / 'manifest_parity.py')]),
    ('hooks', [sys.executable, '-I', str(ROOT / 'scripts' / 'hooks_alignment.py')]),
    ('doc_links', [sys.executable, '-I', str(ROOT / 'alignment-doc-links.py'), '--fast']),
]
WRITER_TIMEOUT = 300
WRITERS_BUDGET = 540  # seconds for all writers together; later ones are skipped and noted (the task limit must exceed this plus the base run)
STALE_AFTER = timedelta(hours=26)
RANK = {'green': 0, 'amber': 1, 'red': 2}


def run(cmd):
    p = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8', errors='replace', timeout=600)
    return p.returncode, p.stdout


def run_writer(cmd, env=None):
    try:
        p = subprocess.run(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8', errors='replace', timeout=WRITER_TIMEOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return p.returncode
    except subprocess.TimeoutExpired:
        return 'timeout'


def run_writers(writers, writer_runner, clock=time.monotonic):
    notes = []
    start = clock()
    for name, cmd in writers:
        if clock() - start > WRITERS_BUDGET:
            notes.append(f'{name} writer skipped (writers over {WRITERS_BUDGET} s); old file kept')
            continue
        try:
            rc = writer_runner(cmd)
        except Exception as exc:
            rc = type(exc).__name__
        # the writers exit 0/1/2 for green/amber/red; anything else is a failed writer
        if rc not in (0, 1, 2):
            notes.append(f'{name} writer failed ({rc}); old file kept')
    return notes


def area(name, state, line, source, now):
    return {'area': name, 'state': state, 'line': line[:160], 'source': source, 'updated_at': now.isoformat(timespec='seconds')}


def rules_sync(runner, fix, now):
    code, out = runner([BASH, str(ROOT / 'sync.sh'), '--check'])
    if code == 0:
        return area('rules_sync', 'green', 'every installed rules copy equals the repository', 'sync.sh --check', now)
    for line in out.splitlines():
        if line.startswith('FAIL extra:') and 'owner review required' in line:
            return area('rules_sync', 'red', line.removeprefix('FAIL extra:'), 'sync.sh --check', now)
    if fix:
        repair_code, repair_out = runner([BASH, str(ROOT / 'sync.sh')])
        code2, out2 = runner([BASH, str(ROOT / 'sync.sh'), '--check'])
        repair_findings = [
            line for line in repair_out.splitlines()
            if line.strip() and not line.startswith(('captured ', 'planned ', 'updated ', 'same ', 'SKILL ABSENT ', 'Applied ', 'Backups saved in:'))
        ]
        # sync_source.py warns when the folder could not update itself or GitHub was unreachable. That alone is
        # something to tidy (amber), never a failed sync (red); the last warning says what was delivered.
        warnings = [line.removeprefix('WARNING').strip() for line in repair_findings if line.startswith('WARNING ')]
        repair_findings = [line for line in repair_findings if not line.startswith('WARNING ')]
        if warnings and repair_code in (0, 1) and not repair_findings:
            return area('rules_sync', 'amber', f'the sync finished with a warning: {warnings[-1]}', 'sync.sh', now)
        repair_skill_only = repair_code == 1 and bool(repair_findings) and all(
            line.startswith('SKILL CONFLICT ') for line in repair_findings
        )
        if (repair_code != 0 or repair_findings) and not repair_skill_only:
            failure = next((line.removeprefix('UPDATE FAILED').strip() for line in repair_findings
                            if line.startswith('UPDATE FAILED ')), '')
            if failure:
                return area('rules_sync', 'red', f'regeneration failed: {failure}', 'sync.sh', now)
            recheck = 'returned clean' if code2 == 0 else f'returned exit {code2}'
            return area('rules_sync', 'red', f'regeneration result unverified (exit {repair_code}); subsequent check {recheck}', 'sync.sh', now)
        if code2 == 0:
            if repair_skill_only:
                return area('rules_sync', 'amber', 'skill conflicts during regeneration; subsequent checks passed', 'sync.sh', now)
            return area('rules_sync', 'green', 'drift regenerated by the sync; now equal', 'sync.sh', now)
        findings = [
            line for line in out2.splitlines()
            if line.strip() and not line.startswith(('same ', 'OPTIONAL ABSENT', 'SKILL ABSENT '))
        ]
        if code2 == 1 and findings and all(
            line.startswith(('SKILL CONFLICT ', 'SKILL DIFFERS '))
            or (line.startswith('DIFFERS ') and '/skills/' in line.replace('\\', '/').lower())
            for line in findings
        ):
            return area('rules_sync', 'amber', 'skill copy issues reported; later sync checks unverified (see skills)', 'sync.sh', now)
        return area('rules_sync', 'red', 'still differs after regenerating: an edit conflicts with the source', 'sync.sh', now)
    n = sum(1 for l in out.splitlines() if l.startswith('DIFFERS'))
    other = [l for l in out.splitlines() if l.strip() and not l.startswith(('same ', 'OPTIONAL ABSENT'))]
    if other and all(l.startswith('SKILL ') for l in other):
        return area('rules_sync', 'amber', 'rules copies equal; only skill copies differ (see skills)', 'sync.sh --check', now)
    if not n:
        return area('rules_sync', 'red', f'sync check failed (exit {code}); generated copies unverified', 'sync.sh --check', now)
    return area('rules_sync', 'amber', f'{n} generated copies differ from the repository (the sync regenerates them)', 'sync.sh --check', now)


def cloud_rules(runner, now):
    # Read-only: compares core.md with the fingerprint Hermes Cloud last reported in its status snapshot; no reading = UNKNOWN, never green.
    code, out = runner(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(ROOT / 'sync-cloud-rules.ps1'), '-Check'])
    line = (out.strip().splitlines() or ['no output'])[-1].strip()
    if code == 0:
        return area('cloud_rules', 'green', line[:160], 'sync-cloud-rules.ps1 -Check', now)
    hint = ' (deliver with sync-cloud-rules.ps1 -Send)' if line.startswith('DIFFERS') else ''
    return area('cloud_rules', 'amber', (line + hint)[:160], 'sync-cloud-rules.ps1 -Check', now)


def skills(runner, fix, now):
    code, out = runner([sys.executable, str(ROOT / 'sync_delivery.py'), '--scope', 'skills', '--check'])
    conflicts = [l for l in out.splitlines() if 'SKILL CONFLICT' in l]
    if conflicts:
        return area('skills', 'red', f'{len(conflicts)} skill copies were changed by an agent since delivery: not overwritten, needs a decision', 'sync_delivery.py --scope skills', now)
    if code == 0:
        return area('skills', 'green', 'every installed skill copy equals the repository (absent copies skipped)', 'sync_delivery.py --scope skills', now)
    if fix:
        _, repair = runner([sys.executable, str(ROOT / 'sync_delivery.py'), '--scope', 'skills'])
        held = next((l for l in repair.splitlines() if l.startswith('WARNING ') and 'on hold' in l), '')
        if held:
            return area('skills', 'amber', held.removeprefix('WARNING').strip(), 'sync_delivery.py --scope skills', now)
        code2, out2 = runner([sys.executable, str(ROOT / 'sync_delivery.py'), '--scope', 'skills', '--check'])
        if code2 == 0:
            return area('skills', 'green', 'skill drift regenerated from the repository', 'sync_delivery.py --scope skills', now)
        return area('skills', 'red', 'skills still differ after delivery', 'sync_delivery.py --scope skills', now)
    if any(l.startswith('WARNING ') and 'on hold' in l for l in out.splitlines()):
        held = next(l for l in out.splitlines() if l.startswith('WARNING ') and 'on hold' in l)
        return area('skills', 'amber', held.removeprefix('WARNING').strip(), 'sync_delivery.py --scope skills --check', now)
    n = sum(1 for l in out.splitlines() if l.startswith(('SKILL DIFFERS', 'SKILL MISSING')))
    if not n:
        return area('skills', 'red', f'skills check failed (exit {code}); copies unverified', 'sync_delivery.py --scope skills --check', now)
    return area('skills', 'amber', f'{n} skill copies are behind the repository (the sync delivers them)', 'sync_delivery.py --scope skills', now)


def freshness(runner, now):
    code, out = runner([sys.executable, str(ROOT / 'check-rules-freshness.py')])
    try:
        d = json.loads(out)
        if not isinstance(d, dict): raise ValueError('not an object')
    except ValueError:
        return area('rules_freshness', 'red', 'the freshness check could not run', 'check-rules-freshness.py', now)
    status = d.get('status', '')
    bad = [f for f in d.get('files', []) if f.get('matches_recorded_hash') is False or 'blocked' in f]
    gen = [g for g in d.get('generation_checks', []) if not g.get('matches_source_section')]
    if status.startswith('blocked'):
        return area('rules_freshness', 'red', 'the freshness check is blocked: ' + str(d.get('blocker', '')), 'check-rules-freshness.py', now)
    if not bad and not gen and code == 0:
        return area('rules_freshness', 'green', 'recorded hashes and generated sections all match', 'check-rules-freshness.py', now)
    return area('rules_freshness', 'amber', f'{len(bad)} files differ from their recorded hash, {len(gen)} generated sections behind', 'check-rules-freshness.py', now)


ESTATE_COPY_STATE = Path(EST) / 'alignment' / 'estate-copy-state.json'
NOTION_STATE = Path(EST) / 'notion' / 'estate-settings-state.json'


def rules_watch(runner, fix, now):
    # Agent edits to the shared part of a generated rules file: captured as proposals and restored (--fix), else reported.
    code, out = runner([sys.executable, str(ROOT / 'rules-watch.py')] + ([] if fix else ['--check']))
    last = (out.strip().splitlines() or [''])[-1]
    if code == 0:
        return area('rules_watch', 'green', 'every shared rules part equals its source', 'rules-watch.py', now)
    if code == 1 and fix:
        return area('rules_watch', 'amber', last.replace('AMBER ', '')[:160], 'rules-watch.py', now)
    if code == 1:
        n = sum(1 for l in out.splitlines() if l.startswith('EDITED'))
        return area('rules_watch', 'amber', f'{n} shared rules part(s) edited by an agent (rules-watch.py captures and restores)', 'rules-watch.py --check', now)
    return area('rules_watch', 'red', (last.replace('RED   ', '') or 'rules watch failed')[:160], 'rules-watch.py', now)


def _age_hours(path, key, now):
    d = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    dt = datetime.fromisoformat(str(d[key]))
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return (now - dt).total_seconds() / 3600, d


def rules_batch(runner, now):
    # Plan Amendment 12: Josh's weekly rules batch (amber only when status fails or proposals wait over 7 days).
    code, out = runner([sys.executable, str(ROOT / 'rules-batch.py'), 'status'])
    line = (out.strip().splitlines() or ['no status'])[-1]
    if code:
        return area('rules_batch', 'amber', ('rules batch status failed: ' + line)[:160], 'rules-batch.py status', now)
    waiting_long = re.search(r'waiting for Josh .*?(\d+) day', line)
    state = 'amber' if (waiting_long and int(waiting_long.group(1)) > 7) else 'green'
    return area('rules_batch', state, line[:160], 'rules-batch.py status', now)


def estate_copy(now, estate_state=None, notion_state=None):
    # Estate records pushed to the private GitHub repository (or intentionally retired), and the Notion settings page regenerated, within 26 hours.
    problems = []
    retired = False
    try:
        h, d = _age_hours(estate_state or ESTATE_COPY_STATE, 'checked_at', now)
        res = d.get('result')
        if res in ('retired', 'disabled'):
            retired = True
        elif res not in ('pushed', 'unchanged'):
            problems.append('GitHub copy: ' + str(d.get('line', res))[:80])
        elif h > 26:
            problems.append(f'GitHub copy last pushed {int(h)} h ago')
    except (OSError, ValueError, KeyError):
        problems.append('GitHub copy: no push recorded yet')
    try:
        h, d = _age_hours(notion_state or NOTION_STATE, 'generated_at', now)
        if h > 26:
            problems.append(f'Notion settings page {int(h)} h old')
    except (OSError, ValueError, KeyError):
        problems.append('Notion settings page: not generated yet')
    if not problems:
        if retired:
            return area('estate_copy', 'green', 'GitHub copy intentionally retired (24 Nov secret-scan safety); Notion settings page regenerated within 26 hours', 'estate-copy-state + notion/estate-settings', now)
        return area('estate_copy', 'green', 'estate records pushed and Notion settings page regenerated within 26 hours', 'estate-push.ps1 + notion/estate-settings', now)
    return area('estate_copy', 'amber', '; '.join(problems)[:160], 'estate-push.ps1 + notion/estate-settings', now)


def external(adir, name, now):
    p = adir / 'areas' / f'{name}.json'
    if not p.exists():
        return area(name, 'amber', 'no report from the owning lane yet', 'areas/' + name + '.json', now)
    try:
        d = json.loads(p.read_text(encoding='utf-8'))
        if not isinstance(d, dict): raise ValueError('not an object')
        state = d['state']
        if state not in RANK: raise ValueError('state')
        updated = datetime.fromisoformat(d['updated_at'])
        if updated.tzinfo is not None: updated = updated.astimezone().replace(tzinfo=None)
    except (ValueError, KeyError, OSError, TypeError, AttributeError):
        return area(name, 'amber', 'the area file is unreadable or malformed', 'areas/' + name + '.json', now)
    if updated > now + timedelta(minutes=5):
        return area(name, 'amber', 'last report is dated in the future: check the owning lane clock', 'areas/' + name + '.json', now)
    if now - updated > STALE_AFTER:
        return area(name, 'amber', 'last report is older than 26 hours: ' + str(d.get('line', ''))[:100], 'areas/' + name + '.json', now)
    return {'area': name, 'state': state, 'line': str(d.get('line', ''))[:160], 'source': str(d.get('source', 'areas/' + name + '.json')), 'updated_at': updated.isoformat(timespec='seconds')}


def check_repo_lag(root=ROOT):
    try:
        p = subprocess.run(
            ['git', '-C', str(root), 'rev-list', '--count', 'HEAD..origin/main'],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding='utf-8', errors='replace', timeout=30,
        )
        if p.returncode != 0:
            return None
        return int(p.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def repo_lag(now, lag_fn=check_repo_lag):
    behind = lag_fn()
    if behind is None:
        return area('repo_lag', 'amber', 'STALE_CHECKOUT: git rev-list failed (--fix suppressed)', 'git rev-list HEAD..origin/main', now)
    if behind > 0:
        return area('repo_lag', 'amber', f'STALE_CHECKOUT: ai-rules HEAD is {behind} commit(s) behind origin/main (--fix suppressed)', 'git rev-list HEAD..origin/main', now)
    return area('repo_lag', 'green', 'ai-rules HEAD matches or leads local origin/main', 'git rev-list HEAD..origin/main', now)


def aggregate(adir, fix=False, runner=run, now=None, writers=None, writer_runner=run_writer, estate_state=None, notion_state=None, lag_fn=None):
    live_clock = now is None
    now = now or datetime.now()
    adir = Path(adir); (adir / 'areas').mkdir(parents=True, exist_ok=True)
    effective_runner = writer_runner
    if writers and writer_runner is run_writer:
        writer_env = dict(os.environ, ALIGNMENT_AREA_DIR=str((adir / 'areas').resolve()))
        effective_runner = lambda cmd: run_writer(cmd, env=writer_env)
    writer_notes = run_writers(writers, effective_runner) if writers else []
    def safe(name, fn):
        try:
            return fn()
        except Exception as exc:
            return area(name, 'red', f'check could not run: {type(exc).__name__}', 'alignment-check.py', now)
    rl = safe('repo_lag', lambda: repo_lag(now, lag_fn or check_repo_lag))
    effective_fix = fix and rl['state'] == 'green'
    sk = safe('skills', lambda: skills(runner, effective_fix, now))
    rs = safe('rules_sync', lambda: rules_sync(runner, effective_fix, now))
    areas = [rl, rs, sk, safe('rules_freshness', lambda: freshness(runner, now)), safe('cloud_rules', lambda: cloud_rules(runner, now)),
             safe('rules_watch', lambda: rules_watch(runner, effective_fix, now)), safe('estate_copy', lambda: estate_copy(now, estate_state, notion_state)),
             safe('rules_batch', lambda: rules_batch(runner, now))]
    # A writer may finish several minutes after the scan started. Keep the
    # existing clock-skew and expiry limits, measured when reading its report.
    if live_clock:
        now = datetime.now()
    areas += [safe(n, lambda n=n: external(adir, n, now)) for n in EXTERNAL]
    overall = max((a['state'] for a in areas), key=lambda s: RANK[s])
    if writer_notes and overall == 'green': overall = 'amber'
    reds = [a['area'] for a in areas if a['state'] == 'red']; ambers = [a['area'] for a in areas if a['state'] == 'amber']
    headline = {'green': 'all areas aligned', 'amber': 'watch: ' + ', '.join(ambers + (['area writers'] if writer_notes else [])), 'red': 'attention: ' + ', '.join(reds)}[overall]
    result = {'schema': 1, 'checked_at': now.isoformat(timespec='seconds'), 'clock': 'PC clock', 'overall': overall, 'headline': headline, 'areas': areas, 'writer_notes': writer_notes}
    tmp = adir / 'alignment-latest.json.tmp'
    tmp.write_text(json.dumps(result, indent=2), encoding='utf-8')
    os.replace(tmp, adir / 'alignment-latest.json')
    with open(adir / 'alignment-history.jsonl', 'a', encoding='utf-8') as h:
        h.write(json.dumps({'checked_at': result['checked_at'], 'overall': overall, 'areas': {a['area']: a['state'] for a in areas}}) + '\n')
    return result


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('--fix', action='store_true'); ap.add_argument('--dir', default=str(DEFAULT_DIR)); ap.add_argument('--fast', action='store_true', help='reuse the daily plugin-pins report and run the other fast area writers')
    a = ap.parse_args()
    try:
        r = aggregate(a.dir, a.fix, writers=FAST_WRITERS if a.fast else WRITERS)
    except Exception as exc:
        print(f'alignment check could not write its result: {type(exc).__name__}: {exc}')
        sys.exit(3)
    for x in r['areas']: print(f"{x['state']:6} {x['area']:16} {x['line']}")
    for n in r.get('writer_notes', []): print('note   ' + n)
    print(f"overall {r['overall']}: {r['headline']}")
    sys.exit(RANK[r['overall']])
