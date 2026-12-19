"""Daily key-leak alarm for Josh's PC.

Looks for the PC's real key values (Windows user/machine environment variables whose names look like keys)
inside agent logs and chat transcripts changed since the last run. Matching happens in this process only:
values are never printed, logged, stored or sent. Only "<file> holds <VARIABLE NAME>" is reported.

Run:   python -I leak_alarm.py            (scan files changed since the last run, alert on new findings)
       python -I leak_alarm.py --dry-run  (scan, print findings by name, send nothing, save nothing)
       python -I leak_alarm.py --test     (self-test with a made-up value; touches nothing real)
       python -I leak_alarm.py --scrub [--path FILE]   (dry run: report how many key values each file holds)
       python -I leak_alarm.py --scrub --apply [--path FILE]   (replace each value with [REDACTED:NAME], no backup)
Alert: one unassigned Paperclip task per file in Josh Agents / Agent Ops, titled 'Key leak found: <file>'
       (file path and key names only). If Paperclip can't be reached: a Windows notification and an ALERT
       file in the state folder. Each file and key pair is reported once. Silent when nothing new is found.
"""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, tempfile, time, urllib.request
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
PAPERCLIP_PROJECT_ID = '1b13d837-f873-485f-8cf1-6908672beaea'  # Josh Agents (JOSA) / Agent Ops
PAPERCLIP_KEY_VAR = 'PAPERCLIP_AGENT_KEY_HERMES_LOCAL'  # Hermes Local watches PC health
# Cloudflare in front of Paperclip refuses Python's default User-Agent (error 1010), so name the client.
USER_AGENT = 'leak-alarm/1 (ai-rules)'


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


def is_link_dir(path):
    """True for a symlinked directory or a Windows junction/reparse point (never walked)."""
    if os.path.islink(path):
        return True
    isj = getattr(os.path, 'isjunction', None)
    if isj and isj(path):
        return True
    try:
        attrs = getattr(os.lstat(path), 'st_file_attributes', 0)
    except OSError:
        return False
    return bool(attrs & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT


def changed_files(roots, since, on_symlink=None):
    for root in roots:
        if not root.is_dir():
            continue
        for dirpath, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = [d for d in dirs if not is_link_dir(os.path.join(dirpath, d))]
            for f in files:
                p = Path(dirpath) / f
                if p.suffix.lower() not in TEXT_SUFFIXES:
                    continue
                if p.is_symlink():
                    if on_symlink:
                        on_symlink(p)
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


def env_value(name):
    return os.environ.get(name) or windows_env_raw(name)


def create_paperclip_issue(path, names):
    """One unassigned Agent Ops task per file. Sends the file path and key names only."""
    url, company, key = env_value('PAPERCLIP_API_URL'), env_value('PAPERCLIP_COMPANY_ID'), env_value(PAPERCLIP_KEY_VAR)
    if not (url and company and key):
        return False
    body = {
        'title': f'Key leak found: {path}'[:240],
        'description': issue_text(path, names),
        'projectId': PAPERCLIP_PROJECT_ID, 'status': 'todo', 'priority': 'high',
        'idempotencyKey': 'leak-alarm-' + fingerprint(path, '|'.join(sorted(names))),
    }
    req = urllib.request.Request(f"{url.rstrip('/')}/api/companies/{company}/issues", data=json.dumps(body).encode(),
                                 headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json',
                                          'User-Agent': USER_AGENT},
                                 method='POST')
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return 200 <= r.status < 300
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


def issue_text(path, names):
    return (f'The daily leak alarm on the PC found the value of these keys in `{path}`:\n\n'
            + '\n'.join(f'- {n}' for n in sorted(names))
            + '\n\nKey values were never read out, stored or sent. To fix: replace each key (checklists in '
              '%USERPROFILE%\\pc-checklists), then delete or archive the file if it is no longer needed. '
              'Source: ai-rules tools/leak-alarm.')


def group_by_file(hits):
    files = {}
    for path, name in hits:
        files.setdefault(path, set()).add(name)
    return files


def run(dry_run=False):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    state_file = STATE_DIR / 'state.json'
    state = json.loads(state_file.read_text(encoding='utf-8')) if state_file.exists() else {}
    since = state['last_run'] - 3600 if 'last_run' in state else 0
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
    for path, names in sorted(group_by_file(new).items()):
        if create_paperclip_issue(path, names):
            print(f'Paperclip task created: {len(names)} key name(s) in {path}')
        else:
            alert = notify_fallback(f'Key leak found: {path}', issue_text(path, names))
            print(f'Paperclip unreachable; local alert written: {alert}')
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
        text = issue_text(*next(iter(group_by_file(hits).items())))
        assert fake not in text and 'FAKE_API_KEY' in text
        assert fingerprint(str(a), 'X') == fingerprint(str(a).upper(), 'X')
    print('self-test ok')
    return 0


RECENT_SECS = 600  # files written in the last 10 minutes may still be open in an agent: leave them


def build_needles(keys):
    """[(name, bytes)] longest first: the raw value plus its JSON-escaped form when that differs.
    Short values are never scrubbed. UTF-16 files are not covered."""
    out = []
    for name, v in keys.items():
        if len(v) < MIN_LEN:
            continue
        raw = v.encode()
        out.append((name, raw))
        esc = json.dumps(v)[1:-1].encode()
        if esc != raw:
            out.append((name, esc))
    return sorted(out, key=lambda x: -len(x[1]))


def _stamp(path):
    st = os.stat(path)
    return st.st_size, st.st_mtime_ns


def scrub_file(path, needles, apply, now=None):
    """Replace key values in one file. Returns ([(name, count)], status); status is 'ok', 'skipped' (locked,
    unreadable, or changed while scrubbing), 'recent' or 'symlink'. Bytes in, bytes out, so everything else in
    the file is kept exactly. Values stay inside this function."""
    if os.path.islink(path):
        return [], 'symlink'
    try:
        before = _stamp(path)
        if (now if now is not None else time.time()) - before[1] / 1e9 < RECENT_SECS:
            return [], 'recent'
        data = path.read_bytes()
    except OSError:
        return [], 'skipped'
    by_bytes = {}
    for name, needle in needles:
        by_bytes.setdefault(needle, name)
    if not by_bytes:
        return [], 'ok'
    pattern = re.compile(b'|'.join(re.escape(n) for n in sorted(by_bytes, key=lambda x: -len(x))))
    counts = {}

    def repl(m):
        name = by_bytes[m.group(0)]
        counts[name] = counts.get(name, 0) + 1
        return f'[REDACTED:{name}]'.encode()

    new_data = pattern.sub(repl, data)
    del data
    found = sorted(counts.items())
    if not found or not apply:
        return found, 'ok'
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + '.', suffix='.scrub')
        with os.fdopen(fd, 'wb') as f:
            f.write(new_data)
        try:
            shutil.copymode(path, tmp)
        except OSError:
            pass
        if _stamp(path) != before or os.path.islink(path):  # written to since we read it: leave it alone
            return found, 'skipped'
        os.replace(tmp, path)
        tmp = None
    except OSError:  # includes PermissionError: file locked or folder not writable
        return found, 'skipped'
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    return found, 'ok'


def run_scrub(apply=False, only_path=None):
    keys = windows_env_keys()
    needles = build_needles(keys)
    keys.clear()
    if not needles:
        print('no key values loaded')
        return 2
    symlinks = []
    files = [Path(only_path)] if only_path else changed_files(ROOTS, 0, on_symlink=symlinks.append)
    done = skipped = 0
    for p in files:
        found, status = scrub_file(p, needles, apply)
        if status == 'symlink':
            print(f'skipped (symlink): {p}')
            continue
        if status == 'recent':
            skipped += 1
            print(f'skipped (recently written): {p}')
            continue
        if status == 'skipped':
            skipped += 1
            print(f'skipped (locked, unwritable, unreadable or changed): {p}')
            continue
        for name, n in found:
            print(f"{'scrubbed' if apply else 'would scrub'} {n} occurrences of {name} in {p}")
        done += bool(found)
    for p in symlinks:
        print(f'skipped (symlink): {p}')
    print(f"{done} file(s) {'scrubbed' if apply else 'would be scrubbed'}; {skipped} skipped"
          + ('' if apply else ' (dry run; add --apply to write)'))
    return 3 if skipped else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description='Daily key-leak alarm and transcript scrubber.')
    ap.add_argument('--test', action='store_true')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--scrub', action='store_true', help='replace key values with [REDACTED:NAME] (dry run unless --apply)')
    ap.add_argument('--apply', action='store_true', help='with --scrub: actually write the files')
    ap.add_argument('--path', help='with --scrub: only this one file')
    a = ap.parse_args(argv)
    if (a.apply or a.path) and not a.scrub:
        ap.error('--apply and --path only work with --scrub')
    if a.dry_run and a.apply:
        ap.error('--dry-run cannot be combined with --apply')
    if a.test:
        return self_test()
    if a.scrub:
        return run_scrub(apply=a.apply, only_path=a.path)
    return run(dry_run=a.dry_run)


if __name__ == '__main__':
    sys.exit(main())
