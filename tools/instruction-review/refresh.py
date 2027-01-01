"""Review managed instructions. Only data from the verified published branch is consumed."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from collections import defaultdict
import argparse
from contextlib import nullcontext
import hashlib
import re
import json
import os
import subprocess
import sys


HERE = Path(__file__).resolve().parent
if not (HERE / 'sync_delivery.py').exists():
    sys.path.insert(0, str(HERE.parents[1]))
import sync_delivery as delivery
from managed_sections import plan
CONFIG = HERE if (HERE/'sync-contract.json').is_file() else HERE.parents[1]

HOME = Path.home()
REPO = HOME / 'ai-rules-sync'
STATE = HOME / 'AppData/Local/AgentInstructionReview/state'
STOP = HOME / 'AppData/Local/hermes/ESTOP'
PERTH = timezone(timedelta(hours=8))
REMOTE = 'https://github.com/BigSimmo/ai-rules.git'
# Fetch into a dedicated ref so hourly reviews never move origin/main ahead of HEAD (alignment-run.ps1 checks HEAD == origin/main).
REVIEW_REF = 'refs/instruction-review/main'


def week(now):
    local = now.astimezone(PERTH) - timedelta(hours=8)
    return (local.date() - timedelta(days=(local.weekday()+1) % 7)).isoformat()


def save(path, value):
    tmp = delivery.temporary(path, json.dumps(value, indent=2, sort_keys=True).encode())
    os.replace(tmp, path)


def git(*args, data=None):
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never')
    return subprocess.run(['git', '--no-replace-objects', '--no-optional-locks', '-C', str(REPO), *args],
                          input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env=env, timeout=180, check=True).stdout


def remote_head():
    if git('remote', 'get-url', 'origin').decode().strip() != REMOTE:
        raise ValueError('unexpected origin')
    sha, ref = git('ls-remote', '--exit-code', '--refs', 'origin', 'refs/heads/main').split()
    if ref != b'refs/heads/main' or len(sha) != 40:
        raise ValueError('unverified release')
    return sha.decode('ascii')


def snapshots(revision, filenames, include_history=True):
    # Only merge snapshots on main are candidates for automatic replacement.
    history = git('log', '--first-parent', '--merges', '-40', '--format=%H', revision).decode().split() if include_history else []
    keys = [(r, f) for r in dict.fromkeys([revision]+history) for f in filenames]
    raw = git('cat-file', '--batch', data=''.join(f'{r}:{f}\n' for r,f in keys).encode())
    pos = 0
    versions = defaultdict(list)
    for r, f in keys:
        end = raw.index(b'\n', pos)
        header = raw[pos:end].split()
        pos = end+1
        if header[-1] == b'missing' and r != revision:
            continue
        if len(header) != 3 or header[1] != b'blob':
            raise ValueError('invalid release data')
        length = int(header[-1])
        value = raw[pos:pos+length].decode('utf-8')
        pos += length+1
        if value.strip() and value not in versions[f]:
            versions[f].append(value)
        elif not value.strip() and r == revision:
            raise ValueError('empty source')
    return versions


class Targets(dict):
    """Target -> blocks, plus the targets the contract marks optional."""
    optional = frozenset()


def has_revision(revision):
    for ref in (REVIEW_REF, 'refs/remotes/origin/main'):
        try:
            if git('rev-parse', '--verify', ref).decode().strip() == revision:
                return True
        except subprocess.CalledProcessError:
            continue
    return False


def source(fetch):
    delivery.safe_path(REPO)
    revision = remote_head()
    if fetch and not has_revision(revision):
        git('fetch', '--no-tags', '--refmap=', 'origin', f'refs/heads/main:{REVIEW_REF}')
    if not has_revision(revision):
        raise ValueError('release not available locally')
    published = snapshots(revision, ['sync-contract.json','global-rules.md','hard-lines.md'], include_history=False)
    mapping = published['sync-contract.json'][0].encode()
    if delivery.normal(mapping) != delivery.normal((CONFIG/'sync-contract.json').read_bytes()):
        raise ValueError('delivery mapping changed')
    contract = delivery.contract(CONFIG, mapping)['blocks']
    versions = snapshots(revision, sorted({x[key] for x in contract for key in ('source', 'previous_source') if key in x}
                                          | set(delivery.DERIVED_RULES.values())))
    master = published['global-rules.md'][0].encode()
    protected = published['hard-lines.md'][0].encode()
    if delivery.normal(protected) != delivery.normal((CONFIG/'hard-lines.md').read_bytes()):
        raise ValueError('protected source changed')
    generated = {}
    for section, filename in delivery.DERIVED_RULES.items():
        lines, a, b = delivery.span(master, f'<!-- BEGIN:global-rules-{section} -->'.encode(),
                                   f'<!-- END:global-rules-{section} -->'.encode())
        raw = b''.join(lines[a+1:b])
        if section == 'core':
            raw = delivery.compose_core_section(raw, lambda: generated['hard-lines.md'])
        generated[filename] = raw
        if delivery.normal(raw) != delivery.normal(versions[filename][0].encode()):
            raise ValueError('generated source mismatch')
    targets = Targets()
    optional = set()
    for row in contract:
        targets.setdefault(row['target'], {})
        if row.get('optional'):
            optional.add(row['target'])
        desired, *older = versions[row['source']]
        if 'previous_source' in row:  # the block was last delivered from another file
            older = [*older, *versions[row['previous_source']]]
        if row['source']=='core.md':
            boundary = delivery.normal(protected).decode()
            if boundary not in desired.replace('\r\n','\n'):
                raise ValueError('missing owner boundaries')
            older = [s for s in older if boundary in s.replace('\r\n','\n')]
        targets[row['target']][row['name']] = (desired, older)
    targets.optional = frozenset(optional)
    return revision, targets


def inspect(home, targets):
    findings, changes = {}, []
    for rel, blocks in targets.items():
        p = home/rel
        if rel in getattr(targets, 'optional', ()) and not os.path.lexists(p):
            continue  # absent optional target: skipped, not unavailable
        try:
            delivery.safe_path(p)
            if p.stat().st_nlink != 1:
                raise ValueError('linked target')
            before = p.read_bytes()
            after, flags = plan(before.decode('utf-8'), blocks)
            if after.encode() != before:
                changes.append((p, before, after.encode()))
        except (ValueError, OSError):
            flags = dict.fromkeys(blocks, 'unavailable')
        findings[rel] = flags
    claude = findings.get('.claude/CLAUDE.md', {})
    if claude.get('josh-rules-core') == 'current':
        imported = home/'ai-rules/core.md'
        try:
            delivery.safe_path(imported)
            expected = targets['.codex/AGENTS.md']['josh-rules-core'][0]
            directive = targets['.claude/CLAUDE.md']['josh-rules-core'][0].strip()
            if (directive != '@'+imported.as_posix() or
                    imported.read_text(encoding='utf-8').rstrip('\n') != expected.rstrip('\n')):
                claude['josh-rules-core'] = 'import differs'
        except (KeyError, OSError, ValueError):
            claude['josh-rules-core'] = 'import unavailable'
    return findings, changes


def install(changes, verify):
    # Verify each actual replacement within the existing writer's rollback window.
    def checked_replace(tmp, path):
        check_stop()
        os.replace(tmp, path)
    for batch in (changes[:1], changes[1:]):
        if not batch:
            continue
        verify()
        delivery.apply({p:old for p,old,_ in batch}, batch, checked_replace)


def report_queue(state, problems, summary, period, publish, *, complete=True):
    pending = state.setdefault('pending', {})
    prior = state.get('active', {})
    now = {} if complete else prior.copy()
    for problem in sorted(problems):
        if problem in prior:
            now[problem] = prior[problem]
            continue
        state['serial'] = state.get('serial', 0)+1
        key = f"instruction-{problem}-{period}-{state['serial']}"
        now[problem] = key
        pending[key] = ['Instruction review · '+problem, 'JOSA-704. '+problem+'. Preserve local changes. Review the local receipt before closing.']
    state['active'] = now
    # A failed check cannot establish recovery. Never replay resolved reports.
    history = state.setdefault('recovered', {})
    if complete:
        for key in list(pending):
            if key.startswith('instruction-') and key not in now.values():
                history[key] = {'payload': pending.pop(key), 'week': period}
    if state.get('week') != period:
        pending['weekly-'+period] = ['Weekly instruction review · '+period, summary]
        state['week'] = period
    # The local-only lookup also reconciles receipts arriving after recovery.
    if publish is confirmed_receipt:
        for key, entry in history.items():
            if key in state.get('published', {}):
                continue
            try:
                receipt = confirmed_receipt(key, *entry['payload'])
            except (OSError, KeyError, ValueError, TypeError):
                continue
            state.setdefault('published', {})[key] = receipt
    for key, args in list(pending.items()):
        try:
            receipt = publish(key, *args)
        except FileNotFoundError:
            continue
        except Exception:
            if publish is not confirmed_receipt:
                break
            state.setdefault('receipt_errors', {})[key] = 'invalid or unavailable receipt'
            continue
        state.get('receipt_errors', {}).pop(key, None)
        state.setdefault('published', {})[key] = receipt
        del pending[key]


def confirmed_receipt(key, title, body):
    """Consume only the local receipt written after private MCP readback."""
    marker = hashlib.sha256(key.encode()).hexdigest()
    path = STATE/'receipts'/(marker+'.json')
    delivery.safe_path(path)
    record = json.loads(path.read_bytes())
    if record['key'] != key or not re.fullmatch(r'JOSA-[1-9]\d*', record['identifier']):
        raise ValueError('receipt mismatch')
    return record['identifier']


def weekly_review(revision):
    # Review-only signals, never enough evidence to rewrite unmanaged prose.
    checks = {
        'legacy spend wording': r'(?:Composio|Crosswalk) US\$10/mo',
        'duplicate approval': r'(?:then a Confirm card|require[s]? a second agent|approval of the exact commit before)',
        'retired confirmation': r'(?:2-step SHA|two-step Telegram|Confirm & Send Now)',
    }
    hits = []
    files = ['hermes-profile.md','global-rules.md','working-rules.md','post-merge-cloud-sync.ps1',
             'skills/adversarial-review/SKILL.md','README.md','HOOKS.md','sync-cloud-rules.ps1','sync_cloud_fast.py']
    for filename, bodies in snapshots(revision, files, include_history=False).items():
        for i,line in enumerate(bodies[0].splitlines(),1):
            for label,expr in checks.items():
                if re.search(expr,line,re.I) and not re.search(r'\b(retired|former|replaced|superseded|old)\b',line,re.I):
                    hits.append([filename,i,label])
    return hits


def signal_new(count):
    """User-session warning with no source text, credentials or agent content."""
    command = ("$s=New-Object -ComObject WScript.Shell; "
               f"$null=$s.Popup('Instruction review found {count} new exception(s). "
               "Check the local review and JOSA-704.',15,'Agent instructions',48)")
    subprocess.Popen([str(Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'),
                      '-NoProfile','-WindowStyle','Hidden','-Command',command],
                     creationflags=subprocess.CREATE_NO_WINDOW)

def check_stop():
    if os.path.lexists(STOP):
        raise RuntimeError('owner stop')


def follow_up(records):
    return [name for name, row in records.items()
            if row["status"] not in ("manual-pause", "retired", "docs-only")
            and row.get("native_runtime") != "verified"
            and not (name == "OpenClaw Local" and row["status"] == "installed"
                     and row.get("native_runtime") == "node-only")]


def run(preview=False, *, probe_cloud=False):
    check_stop()
    now = datetime.now(PERTH)
    period = week(now)
    status_file = STATE/'latest.json'
    state = json.loads(status_file.read_bytes()) if status_file.exists() else {}
    issues = []
    flags = {}
    revision = 'unverified'
    updated = []
    try:
        revision, targets = source(not preview)
        def verify():
            check_stop()
            if remote_head() != revision:
                raise ValueError('source moved')
        with delivery.lock(HOME/'.rules-sync-lock') if not preview else nullcontext():
            flags, changes = inspect(HOME, targets)
            if changes and not preview:
                install(changes, verify)
                flags, left = inspect(HOME, targets)
                if left:
                    raise ValueError('unverified replacements')
                updated = [str(p.relative_to(HOME)) for p,_,_ in changes]
        for rel, values in flags.items():
            for name, flag in values.items():
                if flag not in ('current','updated'):
                    issues.append(f'{rel.split("/")[0]} {name} {flag}')
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        issues.append('release or delivery needs review '+type(exc).__name__)
    if revision != 'unverified' and (state.get('review_period') != period or state.get('review_revision') != revision):
        try:
            state['wording'] = weekly_review(revision)
            state['review_period'] = period
            state['review_revision'] = revision
        except (ValueError, OSError, subprocess.SubprocessError):
            issues.append('weekly source review incomplete')
    from fleet import inventory
    check_stop()
    state['fleet'] = inventory(revision, probe_cloud=probe_cloud and not preview and bool(flags),
                               local_receipt={'revision':revision, 'checked_at':now.isoformat(), 'sections':flags})
    for client, record in state['fleet'].items():
        if record['status'] == 'drift':
            issues.append(client+' published text differs')
    if revision != 'unverified' and flags and not preview:
        packet = {'revision': revision, 'instructions': REMOTE.removesuffix('.git')+'/blob/'+revision+'/core.md',
                  'action': 'Compare only shared text. Preserve local protections. Verify in a fresh session.',
                  'routes': follow_up(state['fleet'])}
        save(STATE/'manual-review.json', packet)
    for filename, _, category in state.get('wording', []):
        issues.append(filename+' '+category)
    complete = (revision != 'unverified' and state.get('review_revision') == revision
                and state.get('review_period') == period and bool(flags)
                and not any(i.startswith('release or delivery') or i.endswith(' unavailable') for i in issues)
                and all(state['fleet'][name]['installed'] != 'unverified'
                        for name in state['fleet'] if name+' published text differs' in state.get('active', {})))
    if not complete:
        issues.extend(state.get('active', {}))
    issues = sorted(set(issues))
    count = sum(v=='current' for item in flags.values() for v in item.values())
    total_sections = sum(len(item) for item in flags.values()) or 18
    summary = (f'JOSA-704 · {now.date()} Perth. Published revision {revision[:12]}. '
               f'{count}/{total_sections} managed sections match on disk. {len(updated)} files updated. '
               f'{len(issues)} local exceptions. Fresh session loading requires native evidence. '
               f"{len(state['fleet'])} routes reviewed. {len(follow_up(state['fleet']))} active clients need native verification.")
    print(summary)
    print(json.dumps(flags))
    if preview:
        return int(bool(issues))
    check_stop()
    state.update(checked_at=now.isoformat(), revision=revision, sections=flags,
                 updated=updated, problems=issues)
    new_issues = set(issues)-set(state.get('active', {}))
    report_queue(state, issues, summary, period, confirmed_receipt, complete=complete)
    save(status_file, state)
    if new_issues and sys.platform=='win32':
        signal_new(len(new_issues))
    print(json.dumps({'pending':len(state['pending']), 'receipts':list(state.get('published',{}).values())[-8:]}))
    # A completed review may have advisory findings.
    return int(bool(set(issues) - {f+' '+c for f, _, c in state.get('wording', [])}))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--preview', action='store_true')
    args = parser.parse_args()
    check_stop()
    if args.preview:
        return run(True)
    delivery.safe_path(STATE)
    STATE.mkdir(parents=True, exist_ok=True)
    with delivery.lock(STATE/'active.lock'):
        return run(probe_cloud=True)


if __name__ == '__main__':
    sys.exit(main())
