"""Weekly check for loose key files on Josh's PC. Lists FILE NAMES ONLY; never opens or reads a user file.

Looks in Downloads, Desktop and Documents (and the Recycle Bin) for names that look like loose secrets
(*.pem, id_rsa*, .env*, *credentials*.json ...). Reports path, size, modified date and the matching pattern.
The only file ever opened is a Recycle Bin "$I" metadata file (Windows bookkeeping, holds the original name).

Run:   python -I keyfile_check.py                 (plain lines: path, size, modified, pattern)
       python -I keyfile_check.py --json
       python -I keyfile_check.py --root DIR      (repeatable; replaces the default folders, skips the Recycle Bin)
       python -I keyfile_check.py --paperclip     (post ONE task 'Loose key files found: N', paths only)
Exit:  0 nothing found, 3 something found, 4 found and --paperclip could not post (ALERT file written instead).
"""
import argparse, fnmatch, hashlib, json, os, struct, subprocess, sys, time, urllib.request
from pathlib import Path

HOME = Path(os.environ.get('USERPROFILE') or Path.home())
NAME_PATTERNS = ['*.pem', '*.key', '*.ppk', '*.p12', '*.pfx', '*.jks', '*.kdbx', 'id_rsa*', 'id_ed25519*',
                 'id_ecdsa*', '*.env', '.env*', '*credentials*.json', '*service-account*.json', '*secret*',
                 '*token*.txt', '*apikey*', '*api_key*', '*password*.txt']
DB_PATTERNS = ['*.sqlite', '*.db']  # only under a folder named like restore/drill (restore-drill DB copies)
DB_FOLDER_WORDS = ('restore', 'drill')
SKIP_EXACT = {'.git', 'node_modules'}
SKIP_WORDS = ('clinical', 'patient', 'health wa')
SKIP_EXACT_NAMES = frozenset({
    'browser-secret-guard.mjs',
    'check-client-bundle-secrets.mjs',
    'client-bundle-secret-redaction.test.ts',
    'vendored-filter-prose-secrets.test.ts',
    'cloud-secrets.map.example',
    'fetch-cloud-secrets.sh',
    '.env.example',
    'secret-scan.yml',
    'secret-scan.log',
    'hermes_secret.py',
    'secrets_launch.py',
    'before-secrets_launch.py',
})
SKIP_PATH_SUFFIXES = (
    ('certifi', 'cacert.pem'),
    ('registry', 'data-map', 'secrets-and-keys.json'),
    ('registry', 'automations', 'pc-hermes-secrets-refresh.json'),
    ('vitest', '.vitest-secret-token'),
    ('fixtures', 'mcp-config-audit', 'secrets.json'),
    ('fixtures', 'mcp-config-audit', 'secrets.toml'),
    ('fixtures', 'mcp-config-audit', 'secrets.yaml'),
)
PAPERCLIP_PROJECT_ID = '1b13d837-f873-485f-8cf1-6908672beaea'  # Josh Agents (JOSA) / Agent Ops
PAPERCLIP_KEY_VAR = 'PAPERCLIP_AGENT_KEY_HERMES_LOCAL'
USER_AGENT = 'keyfile-check/1 (ai-rules)'  # Cloudflare in front of Paperclip refuses Python's default


def skip_dir(name):
    low = name.lower()
    return low in SKIP_EXACT or any(w in low for w in SKIP_WORDS)


def private_name(name):
    low = name.lower()
    return any(w in low for w in SKIP_WORDS)


def is_false_positive(name, folders=()):
    low = name.lower()
    if low in SKIP_EXACT_NAMES:
        return True
    parts = tuple(f.lower() for f in folders) + (low,)
    return any(len(parts) >= len(suf) and parts[-len(suf):] == suf for suf in SKIP_PATH_SUFFIXES)


def is_library_code(dirpath, name, folders, pattern):
    """Published program code that only has 'secret' in its name. Never applies to key, .env or credential names."""
    low = name.lower()
    if pattern != '*secret*' or any(fnmatch.fnmatchcase(low, p) for p in NAME_PATTERNS if p != '*secret*'):
        return False
    if low.endswith(('.d.ts', '.js.map', '.d.ts.map')):
        return True
    if low.endswith('.js'):  # compiled package output always sits beside its map or type file
        return any(os.path.isfile(os.path.join(dirpath, n)) for n in (name + '.map', name[:-3] + '.d.ts'))
    return low.endswith('.py') and 'site-packages' in (f.lower() for f in folders)


def is_link_dir(path):
    if os.path.islink(path):
        return True
    isj = getattr(os.path, 'isjunction', None)
    return bool(isj and isj(path))


def match_pattern(name, folders=()):
    low = name.lower()
    for pat in NAME_PATTERNS:
        if fnmatch.fnmatchcase(low, pat):
            return pat
    if any(w in f.lower() for f in folders for w in DB_FOLDER_WORDS):
        for pat in DB_PATTERNS:
            if fnmatch.fnmatchcase(low, pat):
                return pat
    return None


def entry(path, pattern, original=None):
    st = os.stat(path)  # metadata only
    e = {'path': str(path), 'size': st.st_size, 'pattern': pattern,
         'modified': time.strftime('%Y-%m-%d %H:%M', time.localtime(st.st_mtime))}
    if original:
        e['original'] = original
    return e


def scan_root(root, stats=None):
    root = Path(root)
    found = []
    if not root.is_dir():
        return found
    for dirpath, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if not skip_dir(d) and not is_link_dir(os.path.join(dirpath, d))]
        rel = Path(dirpath).relative_to(root).parts
        folders = (root.name,) + rel
        for f in files:
            pat = match_pattern(f, folders)
            if pat and (is_false_positive(f, folders) or is_library_code(dirpath, f, folders, pat)):
                continue
            if pat and private_name(f):
                if stats is not None:
                    stats['filtered'] = stats.get('filtered', 0) + 1
                continue
            if pat:
                try:
                    found.append(entry(Path(dirpath) / f, pat))
                except OSError:
                    continue
    return found


def original_name(meta_path):
    """Original file name from a Recycle Bin $I file (Windows metadata, not user content). None if unreadable."""
    try:
        with open(meta_path, 'rb') as f:
            head = f.read(24)
            version = struct.unpack_from('<q', head)[0]
            if version == 2:
                n = struct.unpack('<I', f.read(4))[0]
                raw = f.read(min(n, 1024) * 2)
            else:
                raw = f.read(520)
    except (OSError, struct.error):
        return None
    text = raw.decode('utf-16-le', 'replace').split('\0')[0]
    return text.replace('\\', '/').rsplit('/', 1)[-1] or None


def scan_recycle(bin_dir, stats=None):
    found = []
    bin_dir = Path(bin_dir)
    try:
        names = os.listdir(bin_dir)
    except OSError:
        return found
    for n in names:
        if not n.startswith('$R'):
            continue
        orig = original_name(bin_dir / ('$I' + n[2:]))
        pat = match_pattern(orig or n) or match_pattern(n)
        if pat and is_false_positive(orig or n):
            continue
        if pat and (private_name(orig or '') or private_name(n)):
            if stats is not None:
                stats['filtered'] = stats.get('filtered', 0) + 1
            continue
        if pat:
            try:
                found.append(entry(bin_dir / n, pat, orig))
            except OSError:
                continue
    return found


def current_user_sid():
    try:
        r = subprocess.run(['whoami', '/user', '/fo', 'csv', '/nh'], capture_output=True, text=True, timeout=15)
        return r.stdout.strip().split(',')[-1].strip('"') or None
    except Exception:
        return None


def default_roots():
    return [HOME / 'Downloads', HOME / 'Desktop', HOME / 'Documents']


def default_recycle_dirs():
    if os.name != 'nt':
        return []
    base = Path(os.environ.get('SystemDrive', 'C:') + '\\') / '$Recycle.Bin'
    sid = current_user_sid()
    return [base / sid] if sid else []


def env_value(name):
    v = os.environ.get(name)
    if v:
        return v
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Environment') as k:
            return winreg.QueryValueEx(k, name)[0]
    except Exception:
        return None


def post_paperclip_task(title, description, idem_seed):
    """One Agent Ops task (same approach and env vars as tools/leak-alarm). Paths only; no file contents."""
    url, company, key = env_value('PAPERCLIP_API_URL'), env_value('PAPERCLIP_COMPANY_ID'), env_value(PAPERCLIP_KEY_VAR)
    if not (url and company and key):
        return False
    body = {'title': title[:240], 'description': description, 'projectId': PAPERCLIP_PROJECT_ID,
            'status': 'todo', 'priority': 'medium',
            'idempotencyKey': 'keyfile-check-' + hashlib.sha256(idem_seed.encode()).hexdigest()[:24]}
    req = urllib.request.Request(f"{url.rstrip('/')}/api/companies/{company}/issues", data=json.dumps(body).encode(),
                                 headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json',
                                          'User-Agent': USER_AGENT}, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return 200 <= r.status < 300
    except Exception:
        return False


def task_text(found):
    lines = [f"- `{e['path']}`" + (f" (was `{e['original']}`)" if e.get('original') else '') for e in found]
    return ('The weekly keyfile check found files whose names look like loose keys or secrets. File contents were '
            'never read.\n\n' + '\n'.join(lines) + '\n\nTo fix: move real keys into the password manager, delete the '
            'loose copy (empty the Recycle Bin too), and replace any key that was exposed. Source: ai-rules tools/keyfile-check.')


def write_alert(alert_dir, found):
    d = Path(alert_dir)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f'ALERT-{time.strftime("%Y%m%d-%H%M")}.txt'
    p.write_text(f'Loose key files found: {len(found)}\n\n' + task_text(found) + '\n', encoding='utf-8')
    return p


def main(argv=None):
    ap = argparse.ArgumentParser(description='List loose key files by name only.')
    ap.add_argument('--root', action='append', default=[], help='folder to scan (repeatable); replaces the defaults')
    ap.add_argument('--recycle', action='append', default=[], help='a Recycle Bin folder to scan (repeatable)')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--paperclip', action='store_true', help="post one task listing the paths (nothing if none found)")
    ap.add_argument('--alert-dir', help='where the ALERT file goes if Paperclip is unreachable (default: Tools\\keyfile-check)')
    a = ap.parse_args(argv)
    roots = [Path(r) for r in a.root] or default_roots()
    recycle = [Path(r) for r in a.recycle] or ([] if a.root else default_recycle_dirs())
    found = []
    stats = {}
    for r in roots:
        found += scan_root(r, stats)
    for r in recycle:
        found += scan_recycle(r, stats)
    found.sort(key=lambda e: e['path'].lower())
    if a.json:
        print(json.dumps(found, indent=2))
    else:
        for e in found:
            extra = f"\t(was {e['original']})" if e.get('original') else ''
            print(f"{e['path']}\t{e['size']}\t{e['modified']}\t{e['pattern']}{extra}")
        print(f'{len(found)} loose key file name(s) found')
    if stats.get('filtered'):
        print(f"{stats['filtered']} skipped by privacy filter", file=sys.stderr if a.json else sys.stdout)
    if found and a.paperclip:
        ok = post_paperclip_task(f'Loose key files found: {len(found)}', task_text(found),
                                 time.strftime('%G-W%V') + '|' + '|'.join(e['path'].lower() for e in found))
        if ok:
            print('Paperclip task created', file=sys.stderr if a.json else sys.stdout)
        else:
            try:
                alert = write_alert(a.alert_dir or HOME / 'Tools' / 'keyfile-check', found)
                print(f'Paperclip unreachable or not configured; local alert written: {alert}',
                      file=sys.stderr if a.json else sys.stdout)
            except OSError:
                print('Paperclip unreachable and local alert could not be written', file=sys.stderr)
            return 4
    return 3 if found else 0


if __name__ == '__main__':
    sys.exit(main())
