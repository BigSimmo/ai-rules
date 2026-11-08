"""Cooperative operator-attested Ward fetch admission; no network or credential access.

The same-account store is trusted configuration, not authenticated human evidence.
Registration records an operator's reviewed attestation; native metadata proves only
primary-session placement. This module never derives permission from approval prose.
"""
import argparse
from contextlib import closing
import datetime as dt
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile

STORE = Path.home() / '.codex/hooks/ward-provider-read-approvals.json'
NATIVE = Path.home() / '.codex/state_5.sqlite'
MAX_BYTES = 32768
WARD_URLS = {'https://github.com/BigSimmo/Ward-Flow', 'https://github.com/BigSimmo/Ward-Flow.git'}
KEYS = {'schemaVersion', 'kind', 'actorSessionId', 'subjectSessionId', 'approvalReference',
        'issuedAt', 'expiresAt', 'cwd', 'checkoutPath', 'commonGitDirectory',
        'originFetchUrls', 'originPushUrls', 'allowedCommands', 'spending'}
SELECTOR = re.compile(r'^(?:GIT_(?:DIR|WORK_TREE|COMMON_DIR|NAMESPACE|CONFIG(?:_[A-Z0-9_]+)?)|GH_(?:HOST|REPO))$', re.I)
UUID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')



CURRENT_SESSION = '01a1aa21-0f65-7400-9ebe-e7f225efc1a0'
CURRENT_KIND = 'cloud-access-01a1aa21'
CURRENT_COMMANDS = {
    'gh --version',
    'gh api --hostname github.com user --jq .login',
    "gh api --hostname github.com repos/BigSimmo/Ward-Flow --jq '{full_name: .full_name, default_branch: .default_branch, permissions: .permissions}'",
    'git -C D:/Repos/Ward-Flow ls-remote --exit-code origin HEAD',
    'railway --version', 'railway whoami --json',
    'railway login', 'railway login --browserless',
    'railway login --help', 'railway list --help', 'railway list --json',
}
CURRENT_LINK = 'link_6a770a4f2e108191918c4dbec307e858'


def current_mcp(payload):
    # Exact exposed connector and arguments; no other account or provider operation.
    return (payload.get('tool_name') in {
        'mcp__railway__whoami', 'mcp__railway__list_projects',
        'mcp__codex_apps__railway_whoami', 'mcp__codex_apps__railway_list_projects',
        'mcp__codex_apps__railway__whoami', 'mcp__codex_apps__railway__list_projects',
    } and payload.get('tool_input') == {'link_id': CURRENT_LINK})


def canonical(value):
    if isinstance(value, str) and os.name == 'nt':
        if value.startswith('\\\\?\\'):
            value = value[4:]
        if not re.match(r'^[A-Za-z]:[/\\]', value):
            raise ValueError('only Windows drive-absolute paths supported')
    if not isinstance(value, str) or not value or not Path(value).is_absolute():
        raise ValueError('absolute path required')
    lexical = os.path.normcase(os.path.abspath(value))
    resolved_path = str(Path(value).resolve(strict=True))
    if os.name == 'nt' and resolved_path.startswith('\\\\?\\'):
        resolved_path = resolved_path[4:]
    resolved = os.path.normcase(resolved_path)
    if lexical != resolved:
        raise ValueError('aliased or reparse path')
    return resolved


def load_json(path):
    path = Path(path)
    canonical(str(path))
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError('invalid JSON file')
    return decode(path.read_text(encoding='utf-8'))


def decode(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate JSON key')
            result[key] = value
        return result
    if len(raw.encode('utf-8')) > MAX_BYTES:
        raise ValueError('oversize JSON')
    return json.loads(raw, object_pairs_hook=pairs)


def native_primary(session, cwd, database=NATIVE):
    if not isinstance(session, str) or not UUID.fullmatch(session):
        raise ValueError('invalid native session')
    with closing(sqlite3.connect(Path(database).resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
        db.execute('PRAGMA query_only=ON')
        rows = db.execute('SELECT id,cwd,source,thread_source FROM threads WHERE id=? LIMIT 2', (session,)).fetchall()
        parent = db.execute('SELECT parent_thread_id FROM thread_spawn_edges WHERE child_thread_id=? LIMIT 1', (session,)).fetchall()
    if len(rows) != 1 or parent:
        raise ValueError('unverified primary')
    ident, native_cwd, source, thread_source = rows[0]
    if ident != session or thread_source != 'user' or canonical(native_cwd) != canonical(cwd):
        raise ValueError('native placement mismatch')
    if not isinstance(source, str) or not source:
        raise ValueError('missing source')
    if source.startswith('{'):
        source = decode(source)
        if not isinstance(source, dict) or 'subagent' in source or 'parent_thread_id' in source:
            raise ValueError('child source')
    elif source not in {'cli', 'vscode', 'exec', 'appServer', 'desktop'}:
        raise ValueError('unknown native source')


def clean_environment(environment):
    if any(value and (SELECTOR.fullmatch(key) or
                     (key.upper().startswith('GIT_') and key.upper() not in {'GIT_LFS_PATH', 'GIT_PAGER'} and not (key.upper() == 'GIT_OPTIONAL_LOCKS' and value == '0')))
           for key, value in environment.items()):
        raise ValueError('competing repository selector')


def repository(checkout):
    clean_environment(os.environ)
    directory = canonical(checkout)
    def git(*args):
        return subprocess.run(['git', '-C', directory, *args], check=True,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True, timeout=3,
                              env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0'}).stdout.strip()
    if canonical(git('rev-parse', '--show-toplevel')) != directory:
        raise ValueError('checkout must be repository root')
    common = canonical(git('rev-parse', '--path-format=absolute', '--git-common-dir'))
    fetch = git('remote', 'get-url', '--all', 'origin').splitlines()
    push = git('remote', 'get-url', '--push', '--all', 'origin').splitlines()
    if not fetch or not push or any(url not in WARD_URLS for url in fetch + push):
        raise ValueError('wrong Ward origin')
    config = git('config', '--null', '--list')
    values = {}
    for item in config.split('\x00'):
        if not item:
            continue
        key, separator, value = item.partition('\n')
        if not separator:
            raise ValueError('malformed Git config')
        values.setdefault(key.lower(), []).append(value)
    if values.get('remote.origin.fetch') != ['+refs/heads/*:refs/remotes/origin/*']:
        raise ValueError('unexpected origin fetch refspec')
    # Existing Git-for-Windows system trust bundle is not a new trust grant.
    # Every other effective CA setting, including host-specific overrides, denies.
    ca_values = values.get('http.sslcainfo')
    if ca_values is not None:
        installed_ca = 'C:/Program Files/Git/mingw64/etc/ssl/certs/ca-bundle.crt'
        if len(ca_values) != 1 or ca_values[0].replace('\\', '/').lower() != installed_ca.lower() or not Path(installed_ca).is_file() or canonical(ca_values[0]) != canonical(installed_ca):
            raise ValueError('unexpected CA trust override')
        del values['http.sslcainfo']
    unsafe = re.compile(r'^(?:url\.|protocol\.|submodule\.|fetch\.recursesubmodules$|'
                        r'extensions\.worktreeconfig$|core\.sshcommand$|'
                        r'remote\.origin\.(?:uploadpack|proxy|vcs|mirror|promisor|partialclonefilter|tagopt)$|'
                        r'http\..*(?:proxy|sslverify|sslcainfo|sslcapath|extraheader|followredirects)$)', re.I)
    if any(unsafe.search(key) for key in values):
        raise ValueError('unsafe Git transport configuration')
    return directory, common, fetch, push


def timestamp(value):
    if not isinstance(value, str) or not value.endswith('Z'):
        raise ValueError('UTC timestamp required')
    parsed = dt.datetime.fromisoformat(value[:-1] + '+00:00')
    if parsed.utcoffset() != dt.timedelta(0):
        raise ValueError('UTC timestamp required')
    return parsed


def command_options(checkout):
    # Keep parsing deliberately smaller than a shell grammar. Every byte must match.
    if any(c in checkout for c in '\r\n\x00\'"`$%;|&<>'):
        raise ValueError('unsupported command path')
    paths = {checkout, checkout.replace('\\', '/')}
    return {f'git -C {quote}{path}{quote} fetch {dry}origin'
            for path in paths for quote in ('"', "'") for dry in ('', '--dry-run ')}


def validate(receipt, *, now=None, native=native_primary, inspect=repository):
    if not isinstance(receipt, dict) or set(receipt) != (KEYS | {'allowedMcpOperations'} if receipt.get('kind') == CURRENT_KIND else KEYS):
        raise ValueError('receipt schema')
    if type(receipt['schemaVersion']) is not int or receipt['schemaVersion'] != 1 or receipt['kind'] not in {'operator-attestation', CURRENT_KIND}:
        raise ValueError('receipt version')
    if not isinstance(receipt['actorSessionId'], str) or not UUID.fullmatch(receipt['actorSessionId']):
        raise ValueError('invalid actor session')
    reference = receipt['approvalReference']
    if not isinstance(reference, str) or not 1 <= len(reference) <= 256 or any(ord(c) < 32 for c in reference):
        raise ValueError('approval reference required')
    spending = receipt['spending']
    if not isinstance(spending, dict) or set(spending) != {'newBillableRunsApproved', 'maxAdditionalSpendUsd'} or spending['newBillableRunsApproved'] is not False or type(spending['maxAdditionalSpendUsd']) is not int or spending['maxAdditionalSpendUsd'] != 0:
        raise ValueError('spending boundary')
    now = now or dt.datetime.now(dt.timezone.utc)
    issued, expires = timestamp(receipt['issuedAt']), timestamp(receipt['expiresAt'])
    if not issued <= now < expires or not dt.timedelta(0) < expires - issued <= dt.timedelta(hours=4):
        raise ValueError('receipt expired or invalid duration')
    cwd = canonical(receipt['cwd'])
    native(receipt['subjectSessionId'], cwd)
    # An operator acting from a different primary chat is still checked at its own
    # declared native cwd, resolved by the registration entrypoint, never by prose.
    actual, common, fetch, push = inspect(receipt['checkoutPath'])
    if canonical(receipt['checkoutPath']) != actual or canonical(receipt['commonGitDirectory']) != common:
        raise ValueError('repository identity mismatch')
    for key, observed in [('originFetchUrls', fetch), ('originPushUrls', push)]:
        if receipt[key] != observed or not observed or any(url not in WARD_URLS for url in observed):
            raise ValueError('origin mismatch')
    current = receipt['kind'] == CURRENT_KIND
    if current and (receipt['subjectSessionId'] != CURRENT_SESSION or receipt['actorSessionId'] != CURRENT_SESSION or canonical(receipt['checkoutPath']) != canonical('D:/Repos/Ward-Flow')):
        raise ValueError('current task binding')
    if current:
        operations = receipt['allowedMcpOperations']
        if not isinstance(operations, list) or len(set(operations)) != len(operations) or any(not isinstance(op, str) or op not in {'railway.whoami', 'railway.list_projects'} for op in operations):
            raise ValueError('unsupported MCP operation')
    commands = receipt['allowedCommands']
    if not isinstance(commands, list) or not 1 <= len(commands) <= (len(CURRENT_COMMANDS) if current else 2) or len(set(commands)) != len(commands) or any(not isinstance(c, str) or c not in (CURRENT_COMMANDS if current else command_options(receipt['checkoutPath'])) for c in commands):
        raise ValueError('unsupported command')
    return receipt


def actor_native_cwd(session, database=NATIVE):
    if not isinstance(session, str) or not UUID.fullmatch(session):
        raise ValueError('invalid actor')
    with closing(sqlite3.connect(Path(database).resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
        db.execute('PRAGMA query_only=ON')
        rows = db.execute('SELECT cwd FROM threads WHERE id=? LIMIT 2', (session,)).fetchall()
    if len(rows) != 1:
        raise ValueError('unknown actor')
    native_primary(session, rows[0][0], database)
    return rows[0][0]


def store_records(value):
    if not isinstance(value, dict) or set(value) != {'schemaVersion', 'approvals'} or type(value['schemaVersion']) is not int or value['schemaVersion'] != 1 or not isinstance(value['approvals'], list) or len(value['approvals']) > 32:
        raise ValueError('store schema')
    return value['approvals']


def register(receipt):
    validate(receipt)
    if os.environ.get('CODEX_THREAD_ID') and os.environ['CODEX_THREAD_ID'] != receipt['actorSessionId']:
        raise ValueError('actor host session mismatch')
    actor_native_cwd(receipt['actorSessionId'])
    def amend(previous):
        approvals = [row for row in previous if row.get('subjectSessionId') != receipt['subjectSessionId']]
        if len(approvals) >= 32:
            raise ValueError('store full')
        return approvals + [receipt]
    update_store(amend)


def revoke(subject, actor=None):
    if not isinstance(subject, str) or not UUID.fullmatch(subject):
        raise ValueError('invalid subject session')
    host_actor = os.environ.get('CODEX_THREAD_ID')
    actor = actor or host_actor
    if not actor or (host_actor and host_actor != actor):
        raise ValueError('current actor required')
    actor_native_cwd(actor)
    update_store(lambda previous: [row for row in previous if row.get('subjectSessionId') != subject])


def update_store(amend):
    ancestor = STORE.parent
    while not ancestor.exists():
        ancestor = ancestor.parent
    canonical(str(ancestor))
    STORE.parent.mkdir(parents=True, exist_ok=True)
    canonical(str(STORE.parent))
    lock = STORE.with_suffix('.lock')
    temporary = None
    # Exclusive lock; never delete another process's lock or retry uncertain writes.
    owned_lock = lock.open('x', encoding='utf-8')
    try:
        previous = store_records(load_json(STORE)) if STORE.exists() else []
        if any(not isinstance(row, dict) for row in previous):
            raise ValueError('malformed existing approval')
        approvals = amend(previous)
        if len(approvals) > 32:
            raise ValueError('store full')
        raw = json.dumps({'schemaVersion': 1, 'approvals': approvals}, indent=2) + '\n'
        if len(raw.encode()) > MAX_BYTES:
            raise ValueError('store too large')
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=STORE.parent, delete=False) as target:
            temporary = Path(target.name)
            target.write(raw)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, STORE)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        owned_lock.close()
        lock.unlink()


def decide(payload, *, approvals=None, native=native_primary, inspect=repository, now=None, environment=None, platform=None):
    try:
        clean_environment(os.environ if environment is None else environment)
        if not isinstance(payload, dict) or set(payload) - {'session_id', 'thread_id', 'cwd', 'tool_name', 'tool_input', 'hook_event_name', 'turn_id'}:
            return False
        mcp = current_mcp(payload)
        native_bash = payload.get('tool_name') == 'Bash'
        if native_bash:
            # Observed Windows Codex compatibility envelope omits the actual
            # shell and per-call workdir. Exact -C command binding still applies.
            if (platform or sys.platform) != 'win32' or payload.get('hook_event_name') != 'PreToolUse' or not isinstance(payload.get('turn_id'), str) or not UUID.fullmatch(payload['turn_id']):
                return False
        elif not mcp and payload.get('tool_name') not in {'exec_command', 'functions.exec_command'}:
            return False
        session = payload.get('session_id')
        if not session or ('thread_id' in payload and payload['thread_id'] != session):
            return False
        host_session = (os.environ if environment is None else environment).get('CODEX_THREAD_ID')
        if host_session and host_session != session:
            return False
        cwd = canonical(payload.get('cwd'))
        native(session, cwd)
        data = payload.get('tool_input')
        if not isinstance(data, dict):
            return False
        if mcp:
            pass
        elif native_bash:
            if set(data) != {'command'}:
                return False
        elif set(data) - {'command', 'cmd', 'workdir'} or ('cmd' in data) == ('command' in data) or 'workdir' not in data:
            return False
        if 'workdir' in data and canonical(data['workdir']) != cwd:
            return False
        command = data.get('cmd', data.get('command'))
        records = store_records(load_json(STORE)) if approvals is None else approvals
        matching = [row for row in records if isinstance(row, dict) and row.get('subjectSessionId') == session]
        if len(matching) != 1:
            return False
        receipt = validate(matching[0], now=now, native=native, inspect=inspect)
        if mcp:
            return receipt['kind'] == CURRENT_KIND and canonical(receipt['cwd']) == cwd and ('railway.list_projects' if payload['tool_name'].endswith('list_projects') else 'railway.whoami') in receipt['allowedMcpOperations']
        return canonical(receipt['cwd']) == cwd and isinstance(command, str) and command in receipt['allowedCommands']
    except Exception:
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)
    sub.add_parser('decide')
    register_parser = sub.add_parser('register')
    register_parser.add_argument('--receipt', required=True)
    revoke_parser = sub.add_parser('revoke')
    revoke_parser.add_argument('--subject-session', required=True)
    revoke_parser.add_argument('--actor-session')
    args = parser.parse_args()
    if args.mode == 'decide':
        try:
            result = decide(decode(sys.stdin.read(MAX_BYTES + 1)))
        except Exception:
            result = False
        print('true' if result else 'false')
    elif args.mode == 'revoke':
        try:
            revoke(args.subject_session, args.actor_session)
        except Exception:
            print('Revocation refused; verify exact subject and native current actor.', file=sys.stderr)
            return 1
        print('Removed exact subject admission; other subjects preserved.')
    else:
        try:
            register(load_json(args.receipt))
        except Exception:
            print('Registration refused; validate reviewed operator receipt and native metadata.', file=sys.stderr)
            return 1
        print('Registered cooperative operator attestation; not native approval authentication.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
