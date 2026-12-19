"""Daily key-leak alarm for Josh's PC and Linux cloud hosts.

Looks for real key values (Windows user/machine environment variables, Linux .env files via --env-file,
or os.environ on non-Windows) inside agent logs and chat transcripts changed since the last run.
Matching happens in this process only: values are never printed, logged, stored or sent.
Only "<file> holds <VARIABLE NAME>" is reported.

Run:   python -I leak_alarm.py            (scan files changed since the last run, alert on new findings)
       python -I leak_alarm.py --dry-run  (scan, print findings by name, send nothing, save nothing)
       python -I leak_alarm.py --test     (self-test with a made-up value; touches nothing real)
       python -I leak_alarm.py --scrub [--path FILE]   (dry run: report how many key values each file holds)
       python -I leak_alarm.py --scrub --apply [--path FILE]   (replace each value with [REDACTED:NAME], no backup)
       python3 -I leak_alarm.py --env-file ~/.hermes/.env --root ~/.hermes --root /opt/data/logs --alert-dir ~/.leak-alarm
Alert: one unassigned Paperclip task per file in Josh Agents / Agent Ops, titled 'Key leak found: <file>'
       (file path and key names only). If Paperclip can't be reached: a Windows notification and an ALERT
       file in the state folder on Windows, or an ALERT-*.txt file in --alert-dir (default ~/.leak-alarm)
       on Linux. Each file and key pair is reported once. Silent when nothing new is found.
"""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

NAME_RE = re.compile(r'(KEY|TOKEN|SECRET|AUTH|PASSWORD|PASSWD|_PAT$|CREDENTIAL)', re.I)
EXPORT_RE = re.compile(r'^export[ \t]+')
VAR_NAME_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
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


def is_windows():
    return sys.platform == 'win32'


def _filter_key_value(name, value):
    """Return cleaned secret value if name/value qualify as a key, else None."""
    if not (isinstance(name, str) and isinstance(value, str) and NAME_RE.search(name)):
        return None
    v = value.strip()
    if v.lower().startswith('bearer '):
        v = v[7:].strip()
    if len(v) >= MIN_LEN and not os.path.isabs(v) and ' ' not in v:
        return v
    return None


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
                    v = _filter_key_value(name, value)
                    if v is not None:
                        found.setdefault(name, v)
        except OSError:
            continue
    return found


def _parse_env_value(raw):
    v = raw.strip()
    if not v:
        return ''
    if raw[0] in ' \t' and v.startswith('#'):
        return ''
    if v[0] == "'":
        end = v.find("'", 1)
        if end != -1:
            rest = v[end + 1:].strip()
            if not rest or rest.startswith('#'):
                return v[1:end]
        return v
    if v[0] == '"':
        i = 1
        while i < len(v):
            if v[i] == '\\' and i + 1 < len(v):
                i += 2
                continue
            if v[i] == '"':
                rest = v[i + 1:].strip()
                if not rest or rest.startswith('#'):
                    return re.sub(r'\\([\\"])', r'\1', v[1:i])
                break
            i += 1
        return v
    m = re.search(r'\s+#', v)
    if m:
        v = v[:m.start()].rstrip()
    return v


def parse_env_text(text):
    """Return raw {name: value} pairs from .env text (ignoring comments, blanks, export prefix, quotes)."""
    pairs = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#'):
            continue
        line = EXPORT_RE.sub('', line)
        if '=' not in line:
            continue
        name, _, raw_val = line.partition('=')
        name = name.strip()
        if not VAR_NAME_RE.match(name):
            continue
        pairs[name] = _parse_env_value(raw_val)
    return pairs


def filter_env_keys(mapping):
    """Filter a {name: value} mapping with the same name and length rules as the Windows registry path."""
    found = {}
    for name, value in mapping.items():
        v = _filter_key_value(name, value)
        if v is not None:
            found[name] = v
    return found


def _read_env_files(paths):
    """Read one or more .env files. Returns (latest_raw_dict, distinct_key_pairs, readable_count)."""
    raw_latest = {}
    pairs = []
    seen_pairs = set()
    readable = 0
    for p in paths:
        path = Path(p).expanduser()
        try:
            text = path.read_text(encoding='utf-8-sig', errors='replace')
        except OSError:
            print(f'warning: could not read env file: {path}', file=sys.stderr)
            continue
        readable += 1
        parsed = parse_env_text(text)
        raw_latest.update(parsed)
        for name, value in parsed.items():
            v = _filter_key_value(name, value)
            if v is not None and (name, v) not in seen_pairs:
                seen_pairs.add((name, v))
                pairs.append((name, v))
        parsed.clear()
    return raw_latest, pairs, readable


def env_file_raw(paths):
    """Read raw {name: value} pairs from one or more .env files (later files win)."""
    raw, pairs, _ = _read_env_files(paths)
    pairs.clear()
    return raw


def env_file_keys(paths):
    """{name: value} for key-like variables loaded from one or more .env files."""
    raw = env_file_raw(paths)
    keys = filter_env_keys(raw)
    raw.clear()
    return keys


def environ_keys(mapping=None):
    """{name: value} for key-like variables from os.environ (non-Windows fallback when no --env-file)."""
    source = os.environ if mapping is None else mapping
    return filter_env_keys(source)


def load_keys(env_files=None):
    """Load {name: value} from --env-file, Windows registry, or (non-Windows) os.environ."""
    if env_files:
        return env_file_keys(env_files)
    if is_windows():
        return windows_env_keys()
    return environ_keys()


def resolve_roots(roots=None):
    if roots:
        return [Path(r).expanduser() for r in roots]
    return ROOTS


def resolve_state_dir(alert_dir=None):
    if alert_dir:
        return Path(alert_dir).expanduser()
    if is_windows():
        return STATE_DIR
    return Path.home() / '.leak-alarm'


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


def _is_dotenv_name(name):
    low = name.lower()
    return low == '.env' or low.startswith('.env.')


def _resolve_skip_paths(skip_paths):
    skipped = set()
    for sp in (skip_paths or ()):
        try:
            skipped.add(Path(sp).expanduser().resolve())
        except OSError:
            continue
    return skipped


def _is_skipped_path(path, skipped):
    if not skipped:
        return False
    try:
        return path.resolve() in skipped
    except OSError:
        return False


def _iter_key_pairs(keys):
    return keys.items() if isinstance(keys, dict) else keys


def changed_files(roots, since, on_symlink=None, skip_paths=None):
    skipped = _resolve_skip_paths(skip_paths)
    for root in roots:
        if not root.is_dir():
            continue
        for dirpath, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = [d for d in dirs if not is_link_dir(os.path.join(dirpath, d))]
            for f in files:
                p = Path(dirpath) / f
                if _is_dotenv_name(p.name) or p.suffix.lower() not in TEXT_SUFFIXES:
                    continue
                if p.is_symlink():
                    if on_symlink:
                        on_symlink(p)
                    continue
                if _is_skipped_path(p, skipped):
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                if st.st_mtime >= since and 0 < st.st_size <= MAX_FILE:
                    yield p


def scan(files, keys):
    """[(path, name)] for every file that holds a key value. Values stay inside this function."""
    needles = [(name, value.encode('utf-8', 'surrogateescape')) for name, value in _iter_key_pairs(keys)]
    hits = []
    for p in files:
        try:
            data = p.read_bytes()
        except OSError:
            continue
        seen_names = set()
        for name, needle in needles:
            if name not in seen_names and needle in data:
                seen_names.add(name)
                hits.append((str(p), name))
        del data
    return hits


def fingerprint(path, name):
    return hashlib.sha256(f'{path.lower()}|{name}'.encode()).hexdigest()[:24]


def env_value(name, env_raw=None):
    val = os.environ.get(name)
    if val:
        return val
    if env_raw and env_raw.get(name):
        return env_raw.get(name)
    return windows_env_raw(name) if is_windows() else None


def create_paperclip_issue(path, names, env_raw=None):
    """One unassigned Agent Ops task per file. Sends the file path and key names only."""
    url = env_value('PAPERCLIP_API_URL', env_raw)
    company = env_value('PAPERCLIP_COMPANY_ID', env_raw)
    key = env_value(PAPERCLIP_KEY_VAR, env_raw)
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


def notify_fallback(brief, body, alert_dir=None):
    target_dir = resolve_state_dir(alert_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M")
    alert = target_dir / f'ALERT-{stamp}.txt'
    n = 2
    while alert.exists():
        alert = target_dir / f'ALERT-{stamp}-{n}.txt'
        n += 1
    alert.write_text(brief + '\n\n' + body + '\n', encoding='utf-8')
    if is_windows():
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
    if is_windows():
        return (f'The daily leak alarm on the PC found the value of these keys in `{path}`:\n\n'
                + '\n'.join(f'- {n}' for n in sorted(names))
                + '\n\nKey values were never read out, stored or sent. To fix: replace each key (checklists in '
                  '%USERPROFILE%\\pc-checklists), then delete or archive the file if it is no longer needed. '
                  'Source: ai-rules tools/leak-alarm.')
    return (f'The daily leak alarm on this host found the value of these keys in `{path}`:\n\n'
            + '\n'.join(f'- {n}' for n in sorted(names))
            + '\n\nKey values were never read out, stored or sent. To fix: replace each key, then delete or '
              'archive the file if it is no longer needed. Source: ai-rules tools/leak-alarm.')


def group_by_file(hits):
    files = {}
    for path, name in hits:
        files.setdefault(path, set()).add(name)
    return files


def run(dry_run=False, env_files=None, roots=None, alert_dir=None):
    state_dir = resolve_state_dir(alert_dir)
    state_file = state_dir / 'state.json'
    state = json.loads(state_file.read_text(encoding='utf-8')) if state_file.exists() else {}
    since = state['last_run'] - 3600 if 'last_run' in state else 0
    started = time.time()
    env_raw = {}
    keys = []
    try:
        if env_files:
            env_raw, keys, readable = _read_env_files(env_files)
            if readable == 0:
                print('error: no readable --env-file; state not updated', file=sys.stderr)
                return 2
        else:
            keys = load_keys()
        try:
            hits = scan(changed_files(resolve_roots(roots), since, skip_paths=env_files), keys)
        finally:
            keys.clear()
        seen = set(state.get('seen', []))
        new = [(p, n) for p, n in hits if fingerprint(p, n) not in seen]
        if dry_run:
            for p, n in new:
                print(f'{n}\t{p}')
            print(f'{len(new)} new finding(s); nothing sent or saved (dry run)')
            return 0
        for path, names in sorted(group_by_file(new).items()):
            created = create_paperclip_issue(path, names, env_raw=env_raw) if env_raw else create_paperclip_issue(path, names)
            if created:
                print(f'Paperclip task created: {len(names)} key name(s) in {path}')
            else:
                alert = notify_fallback(f'Key leak found: {path}', issue_text(path, names), alert_dir=alert_dir)
                print(f'Paperclip unreachable; local alert written: {alert}')
    finally:
        env_raw.clear()
        keys.clear()
    state_dir.mkdir(parents=True, exist_ok=True)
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
    for name, v in _iter_key_pairs(keys):
        if len(v) < MIN_LEN:
            continue
        raw = v.encode('utf-8', 'surrogateescape')
        out.append((name, raw))
        esc = json.dumps(v)[1:-1].encode('utf-8', 'surrogateescape')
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


def run_scrub(apply=False, only_path=None, env_files=None, roots=None):
    if env_files:
        env_raw, keys, readable = _read_env_files(env_files)
        env_raw.clear()
        if readable == 0:
            print('error: no readable --env-file', file=sys.stderr)
            return 2
    else:
        keys = load_keys()
    needles = build_needles(keys)
    keys.clear()
    if not needles:
        print('no key values loaded')
        return 2
    symlinks = []
    skipped_env = _resolve_skip_paths(env_files)
    if only_path:
        target = Path(only_path).expanduser()
        if _is_skipped_path(target, skipped_env):
            print(f'skipped (env file): {target}')
            files = []
        else:
            files = [target]
    else:
        files = changed_files(resolve_roots(roots), 0, on_symlink=symlinks.append, skip_paths=env_files)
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
    ap.add_argument('--env-file', action='append', dest='env_files', metavar='PATH',
                    help='read KEY=VALUE lines from a .env file (repeatable)')
    ap.add_argument('--root', action='append', dest='roots', metavar='DIR',
                    help='directory to scan (repeatable; overrides default scan roots)')
    ap.add_argument('--alert-dir', metavar='DIR',
                    help='folder for state and ALERT-*.txt when Paperclip is unreachable (Linux default: ~/.leak-alarm)')
    a = ap.parse_args(argv)
    if (a.apply or a.path) and not a.scrub:
        ap.error('--apply and --path only work with --scrub')
    if a.dry_run and a.apply:
        ap.error('--dry-run cannot be combined with --apply')
    if a.test:
        return self_test()
    if a.scrub:
        return run_scrub(apply=a.apply, only_path=a.path, env_files=a.env_files, roots=a.roots)
    return run(dry_run=a.dry_run, env_files=a.env_files, roots=a.roots, alert_dir=a.alert_dir)


if __name__ == '__main__':
    sys.exit(main())
