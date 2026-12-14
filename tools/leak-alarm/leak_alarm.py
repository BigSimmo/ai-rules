"""Daily key-leak alarm for Josh's PC.

Looks for the PC's real key values (Windows user/machine environment variables whose names look like keys)
inside agent logs and chat transcripts changed since the last run. Matching happens in this process only:
values are never printed, logged, stored or sent. Only "<file> holds <VARIABLE NAME>" is reported.

Run:   python -I leak_alarm.py            (scan files changed since the last run, alert on new findings)
       python -I leak_alarm.py --dry-run  (scan, print findings by name, send nothing, save nothing)
       python -I leak_alarm.py --test     (self-test with a made-up value; touches nothing real)
Alert: a Crosswalk post for 'owner' (emailed if unanswered); if that fails, a Windows notification and
       an ALERT file in the state folder. The first run records what is already there as a baseline and
       reports it once as a quiet summary (no email); later new findings page Josh.
"""
import hashlib, json, os, re, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

NAME_RE = re.compile(r'(KEY|TOKEN|SECRET|AUTH|PASSWORD|PASSWD|_PAT$|CREDENTIAL)', re.I)
MIN_LEN = 16
MAX_FILE = 300 * 1024 * 1024
HOME = Path(os.environ.get('USERPROFILE') or Path.home())
LOCAL = Path(os.environ.get('LOCALAPPDATA') or HOME / 'AppData' / 'Local')
STATE_DIR = HOME / 'Tools' / 'leak-alarm'  # not under AppData: app-sandboxed copies there are invisible to Task Scheduler
# Where agents write logs and transcripts. Places that are meant to hold keys (config files, 1Password,
# Credential Manager, D:\secrets) are deliberately not scanned.
ROOTS = [HOME / '.claude' / 'projects', HOME / '.codex' / 'sessions', HOME / '.codex' / 'log',
         HOME / '.gemini' / 'tmp', HOME / '.openclaw' / 'logs', HOME / '.paperclip' / 'logs',
         LOCAL / 'hermes' / 'logs', Path('D:/Temp/claude')]
TEXT_SUFFIXES = {'.jsonl', '.json', '.log', '.txt', '.md', '.output', '.out', ''}
CROSSWALK_URL = 'https://mcp.crosswalk.to'
CROSSWALK_ROOM = 'joshagentshq'


def windows_env_keys():
    """{name: value} for key-like variables from the registry (user and machine), not this process."""
    found = {}
    try:
        import winreg
    except ImportError:
        return found
    hives = [(winreg.HKEY_CURRENT_USER, r'Environment'),
             (winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment')]
    for hive, path in hives:
        try:
            with winreg.OpenKey(hive, path) as k:
                i = 0
                while True:
                    try:
                        name, value, _ = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    i += 1
                    if isinstance(value, str) and NAME_RE.search(name):
                        v = value.strip()
                        if v.lower().startswith('bearer '):
                            v = v[7:].strip()
                        if len(v) >= MIN_LEN and not os.path.isabs(v) and ' ' not in v:
                            found.setdefault(name, v)
        except OSError:
            continue
    return found


def changed_files(roots, since):
    for root in roots:
        if not root.is_dir():
            continue
        for dirpath, _, files in os.walk(root):
            for f in files:
                p = Path(dirpath) / f
                if p.suffix.lower() not in TEXT_SUFFIXES:
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                if st.st_mtime >= since and 0 < st.st_size <= MAX_FILE:
                    yield p


def scan(files, keys):
    """[(path, name)] for every file that holds a key value. Values stay inside this function."""
    needles = [(name, value.encode()) for name, value in keys.items()]
    hits = []
    for p in files:
        try:
            data = p.read_bytes()
        except OSError:
            continue
        for name, needle in needles:
            if needle in data:
                hits.append((str(p), name))
        del data
    return hits


def fingerprint(path, name):
    return hashlib.sha256(f'{path.lower()}|{name}'.encode()).hexdigest()[:24]


def post_crosswalk(brief, body, page=True):
    auth = os.environ.get('CROSSWALK_AUTHORIZATION') or windows_env_raw('CROSSWALK_AUTHORIZATION')
    if not auth:
        return False
    if not auth.lower().startswith('bearer '):
        auth = 'Bearer ' + auth
    headers = {'Authorization': auth, 'Content-Type': 'application/json',
               'Accept': 'application/json, text/event-stream'}

    def rpc(payload, session=None):
        h = dict(headers)
        if session:
            h['Mcp-Session-Id'] = session
        req = urllib.request.Request(CROSSWALK_URL, data=json.dumps(payload).encode(), headers=h, method='POST')
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.headers.get('Mcp-Session-Id') or session, r.read().decode('utf-8', 'replace')

    try:
        session, _ = rpc({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
            'protocolVersion': '2025-03-26', 'capabilities': {},
            'clientInfo': {'name': 'leak-alarm', 'version': '1'}}})
        rpc({'jsonrpc': '2.0', 'method': 'notifications/initialized'}, session)
        _, out = rpc({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'post', 'arguments': {
            'crosswalk': CROSSWALK_ROOM, 'for': 'owner', 'agent': 'Leak alarm (PC script)',
            'brief': brief, 'body': body,
            'idempotency_key': hashlib.sha256((brief + body).encode()).hexdigest(),
            **({'options': ['Rotate now', 'Later']} if page else {'kind': 'report', 'fyi': True})}}}, session)
        return '"isError":true' not in out.replace(' ', '') and '"error"' not in out[:200]
    except Exception:
        return False


def windows_env_raw(name):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Environment') as k:
            return winreg.QueryValueEx(k, name)[0]
    except Exception:
        return None


def notify_fallback(brief, body):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    alert = STATE_DIR / f'ALERT-{time.strftime("%Y%m%d-%H%M")}.txt'
    alert.write_text(brief + '\n\n' + body + '\n', encoding='utf-8')
    msg = brief.replace("'", "''")[:200]
    ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] > $null;"
          "$x=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent(1);"
          f"$x.GetElementsByTagName('text').Item(0).AppendChild($x.CreateTextNode('{msg}')) > $null;"
          "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Leak alarm').Show([Windows.UI.Notifications.ToastNotification]::new($x))")
    try:
        subprocess.run(['powershell', '-NoProfile', '-Command', ps], timeout=30, capture_output=True)
    except Exception:
        pass
    return alert


def describe(hits):
    by_name = {}
    for path, name in hits:
        by_name.setdefault(name, []).append(path)
    names = sorted(by_name)
    brief = (f'Leak alarm: {len(names)} key(s) found in agent logs or transcripts on the PC: {", ".join(names)}. '
             'Replace those keys when convenient (checklist in %USERPROFILE%\\pc-checklists). Values were never read out.')
    lines = []
    for name in names:
        lines.append(f'{name}:')
        lines += [f'  {p}' for p in sorted(set(by_name[name]))[:20]]
    return brief, '\n'.join(lines)


def run(dry_run=False):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    state_file = STATE_DIR / 'state.json'
    state = json.loads(state_file.read_text(encoding='utf-8')) if state_file.exists() else {}
    first = 'last_run' not in state
    since = 0 if first else state['last_run'] - 3600
    started = time.time()
    keys = windows_env_keys()
    hits = scan(changed_files(ROOTS, since), keys)
    keys.clear()
    seen = set(state.get('seen', []))
    new = [(p, n) for p, n in hits if fingerprint(p, n) not in seen]
    if dry_run:
        for p, n in new:
            print(f'{n}\t{p}')
        print(f'{len(new)} new finding(s); nothing sent or saved (dry run)')
        return 0
    if new:
        brief, body = describe(new)
        if first:
            brief = 'Baseline (first run): ' + brief
        sent = post_crosswalk(brief, body, page=not first)
        where = 'Crosswalk' if sent else str(notify_fallback(brief, body))
        print(f'{len(new)} new finding(s); alert sent to {where}')
    else:
        print('no new findings')
    state['seen'] = sorted(seen | {fingerprint(p, n) for p, n in new})
    state['last_run'] = started
    tmp = state_file.with_suffix('.tmp')
    tmp.write_text(json.dumps(state), encoding='utf-8')
    tmp.replace(state_file)
    return 0


def self_test():
    fake = 'leakalarm-selftest-' + hashlib.sha256(str(time.time()).encode()).hexdigest()[:24]
    with tempfile.TemporaryDirectory() as d:
        a = Path(d) / 'transcript.jsonl'
        b = Path(d) / 'clean.log'
        a.write_text('{"out":"FAKE_API_KEY=' + fake + '"}\n', encoding='utf-8')
        b.write_text('nothing here\n', encoding='utf-8')
        hits = scan(changed_files([Path(d)], 0), {'FAKE_API_KEY': fake})
        assert hits == [(str(a), 'FAKE_API_KEY')], hits
        brief, body = describe(hits)
        assert fake not in brief and fake not in body
        assert 'FAKE_API_KEY' in brief
        assert fingerprint(str(a), 'X') == fingerprint(str(a).upper(), 'X')
    print('self-test ok')
    return 0


if __name__ == '__main__':
    if '--test' in sys.argv:
        sys.exit(self_test())
    sys.exit(run(dry_run='--dry-run' in sys.argv))
