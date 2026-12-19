"""Check changed Git postimages for signs of non-public material; never print input."""
import ipaddress
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from urllib.parse import unquote, urlsplit

MAX_FILE = 1024 * 1024
MAX_TOTAL = 16 * MAX_FILE
MAX_CHANGES = 1000
OID = re.compile(rb'(?:[0-9a-f]{40}|[0-9a-f]{64})')
PRIVATE_KEY = re.compile(r'-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----', re.I)
TOKEN = re.compile(
    r'(?<![\w])(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}'
    r'|(?:gh[pousr]_|github_pat_|sm_|hf_|sb_secret_)[A-Za-z0-9_-]{20,}'
    r'|xox[baprs]-[A-Za-z0-9-]{20,}|(?:AKIA|ASIA)[A-Z0-9]{16}'
    r'|AIza[A-Za-z0-9_-]{35}|ops_[A-Za-z0-9_+/=-]{40,}'
    r'|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,})'
    r'|(?i:\bBearer[ \t]+)[A-Za-z0-9._~+/=-]{16,}'
    r'|(?i:\b[\w.-]*(?:api[-_]?key|access[-_]?token|auth[-_]?token|secret[-_]?key'
    r'|client[-_]?secret|password|token)[\"\']?[ \t]*[:=][ \t]*[\"\']?)'
    r'[A-Za-z0-9][A-Za-z0-9._~+/=-]{15,}',
)
URL = re.compile(r'\b[a-z][a-z0-9+.-]{1,24}://[^\s<>\"\'`]+', re.I)
IPV4 = re.compile(r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\d|\.\d)', re.ASCII)
IPV6 = re.compile(r'(?<![\w:])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f:.]{0,15}(?![\w:])', re.I | re.ASCII)
HOST = re.compile(
    r'(?<![\w.-])(?:local(?:host)|(?:[a-z0-9_][a-z0-9_-]*\.)+'
    r'(?:internal|intranet|local(?:host|domain)?|lan|corp|home|private|svc|test|invalid|ts\.net))'
    r'(?![\w-]|\.[\w-])', re.I | re.ASCII,
)
OPAQUE_SUFFIXES = frozenset(('7z apk avif bin bmp bz2 class db deb dll doc docm docx dylib exe gif gz '
                             'heic ico iso jar jpeg jpg lz lz4 m4a mov mp3 mp4 msg npy odp ods odt '
                             'ogg onnx p12 p7b pcap pdf pfx png ppt pptx rar rpm safetensors sqlite '
                             'sqlite3 tar tgz tif tiff wasm wav webm webp xls xlsm xlsx xz zip zst').split())
OPAQUE_STARTS = (b'%PDF-', b'%!PS-', b'version https://git-lfs.github.com/spec/v1')
ENCODED_DATA = re.compile(r'\bdata:[^,\s]{0,128};base64,', re.I)
CONTROLS = re.compile(r'[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]')
# Synthetic test fixtures legitimately hold canary tokens and fake patient records. Only content scanning is
# skipped for these paths (private keys, path names and opaque-file checks still apply).
FIXTURE_DIRS = frozenset(('fixtures', '__fixtures__', 'tests', 'test', '__tests__'))
FIXTURE_NAME = re.compile(r'(?:^|[._-])tests?(?:[._-]|$)', re.I)
CATEGORIES = ('private-key', 'token', 'non-public-host', 'patient-data', 'unscannable')


def git(*args, timeout=30):
    # No candidate Git configuration, attributes, paths, stdout or stderr used as commands.
    return subprocess.run(
        ['git', '-c', 'core.hooksPath=.public-pr-no-hooks', *args],
        capture_output=True, stdin=subprocess.DEVNULL, check=True, timeout=timeout,
        env={**os.environ, 'GIT_NO_REPLACE_OBJECTS': '1', 'GIT_TERMINAL_PROMPT': '0'},
    ).stdout


def oid(value):
    if not OID.fullmatch(value):
        raise ValueError('invalid object id')
    return value.decode('ascii')


def private_ip(value):
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return not address.is_global or address.is_multicast or address.is_reserved


def non_public_host(text):
    # A bare double colon is also common in source code. Still check it as a bracketed URL host.
    ips = (m[0].rstrip('.') for rx in (IPV4, IPV6) for m in rx.finditer(text))
    if HOST.search(text) or any(ip != '::' and private_ip(ip) for ip in ips):
        return True
    for match in URL.finditer(text):
        try:
            host = unquote(urlsplit(match[0]).hostname or '').rstrip('.')
        except ValueError:
            continue
        if host and (('.' not in host and ':' not in host) or HOST.fullmatch(host) or private_ip(host)):
            return True
    return False


def fixture_path(path):
    parts = PurePosixPath(path).parts
    return any(p.lower() in FIXTURE_DIRS for p in parts[:-1]) or bool(FIXTURE_NAME.search(parts[-1]))


def added_lines(fork, head, path):
    # Only lines this PR adds: pre-existing content of an edited file is not the contributor's change.
    out = git('diff-tree', '-p', '-U0', '--no-commit-id', '--no-color', '--no-renames', '--no-ext-diff',
              '--no-textconv', fork, head, '--', b':(literal)' + path)
    lines = []
    for line in out.decode('utf-8', errors='strict').split('\n'):
        if line.startswith('+') and not line.startswith('+++'):
            lines.append(line[1:])
    return '\n'.join(lines)


def scan_text(text, patient_check, spec, hits, content=True):
    if PRIVATE_KEY.search(text):
        hits.add('private-key')
    if not content:
        return
    if TOKEN.search(text) or any(re.match(r'[^@/\s]+:[^@/\s]+@', urlsplit_authority(m[0]))
                                 for m in URL.finditer(text)):
        hits.add('token')
    if non_public_host(text):
        hits.add('non-public-host')
    # Never provide source_path: the shared filter's synthetic-fixture allowlist does not apply here.
    add_filter_hits(patient_check(text, spec=spec), hits)


def add_filter_hits(result, hits):
    # The shared filter also reports secrets; those are a token hit here. Any other reason, or a block with no
    # stated reason, stays a patient-data hit so nothing the filter blocks is let through.
    if not result['blocked']:
        return
    reasons = set(result.get('reasons') or ())
    if 'secret' in reasons:
        hits.add('token')
    if not reasons or reasons - {'secret'}:
        hits.add('patient-data')


def urlsplit_authority(value):
    return value.split('://', 1)[1].split('/', 1)[0].split('?', 1)[0].split('#', 1)[0]


def changes(base, head):
    # Multiple best merge bases are ambiguous for this check; don't silently select one.
    fork, = git('merge-base', '--all', base, head).splitlines()
    raw = git('diff-tree', '--no-commit-id', '-r', '--raw', '-z', '--no-renames',
              '--no-abbrev', '--no-ext-diff', '--no-textconv', oid(fork), head, '--')
    if not raw:
        return
    fields = raw.split(b'\0')
    if fields.pop() != b'' or len(fields) % 2 or len(fields) > MAX_CHANGES * 2:
        raise ValueError('invalid or oversized tree delta')
    fork = oid(fork)
    entries = iter(fields)
    for header, path in zip(entries, entries, strict=True):
        _, mode, _, blob, status = header.split()
        if status not in (b'A', b'D', b'M', b'T') or not path:
            raise ValueError('unexpected tree delta')
        if status != b'D':
            yield mode, oid(blob), path, status, fork


def scan(base, head, patient_check, spec):
    hits = set()
    budget = MAX_TOTAL
    for mode, blob, path, status, fork in changes(base, head):
        try:
            name = path.decode('utf-8', errors='strict')
        except UnicodeError:
            hits.add('unscannable')
            continue
        decoded_name = unquote(name)
        # Filenames may themselves be sensitive. Treat underscores as optional patient word separators.
        scan_text(name, patient_check, spec, hits)
        if decoded_name != name:
            scan_text(decoded_name, patient_check, spec, hits)
        if '_' in decoded_name:
            add_filter_hits(patient_check(decoded_name.replace('_', ' '), spec=spec), hits)
        if (CONTROLS.search(decoded_name) or any(c in decoded_name for c in '\r\n\t\f')
                or mode not in (b'100644', b'100755')
                or PurePosixPath(decoded_name).suffix.lower()[1:] in OPAQUE_SUFFIXES):
            hits.add('unscannable')
            continue
        size = int(git('cat-file', '-s', blob))
        if size > MAX_FILE or size > budget:
            hits.add('unscannable')
            continue
        budget -= size
        data = git('cat-file', 'blob', blob)
        if len(data) != size:
            raise ValueError('inconsistent blob size')
        if data.startswith(OPAQUE_STARTS):
            hits.add('unscannable')
            continue
        try:
            text = data.decode('utf-8-sig', errors='strict')
        except UnicodeError:
            hits.add('unscannable')
            continue
        if CONTROLS.search(text):
            hits.add('unscannable')
            continue
        if ENCODED_DATA.search(text):
            hits.add('unscannable')
        # Fixture paths skip content checks except private keys; other files scan added lines only.
        is_fixture = fixture_path(decoded_name)
        if status in (b'M', b'T'):
            try:
                text = added_lines(fork, head, path)
            except UnicodeError:
                hits.add('unscannable')
                continue
        scan_text(text, patient_check, spec, hits, content=not is_fixture)
    return hits


def main(args):
    try:
        if len(args) not in (2, 3):
            raise ValueError('expected base and head object ids')
        base, head = (oid(value.encode('ascii')) for value in args[:2])
        if len(args) == 3:
            number = args[2]
            if not re.fullmatch(r'[1-9][0-9]{0,11}', number):
                raise ValueError('invalid pull request number')
            # Public, base-repository origin only. Fetch objects, never check out the contributor tree.
            git('fetch', '--quiet', '--no-tags', '--no-recurse-submodules', '--no-auto-gc',
                'origin', f'refs/pull/{number}/head', timeout=90)
            if oid(git('rev-parse', '--verify', 'FETCH_HEAD').strip()) != head:
                raise ValueError('pull request ref moved')
        for revision in (base, head):
            if git('cat-file', '-t', revision).strip() != b'commit':
                raise ValueError('expected a commit')
        # Under Python isolated mode, add only the trusted checkout containing this script.
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from patient_filter import check_patient_data, load_patient_spec

        spec = load_patient_spec()
        if spec.get('degraded'):
            raise ValueError('patient filter policy unavailable')
        hits = scan(base, head, check_patient_data, spec)
    except Exception:
        # Exception strings can contain paths, subprocess output or candidate text.
        print('Public PR check could not complete.')
        return 2
    if hits:
        print('Public PR check blocked: ' + ', '.join(c for c in CATEGORIES if c in hits) + '.')
        return 1
    print('Public PR check passed.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
