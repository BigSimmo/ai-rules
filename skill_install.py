"""Create-only Windows skill installation; publish SKILL.md last, never execute it.

Coordinates cooperating owners. Open handles protect known bytes and path identities,
not directory membership against arbitrary noncooperating writers. Partial directories
and append-only recovery receipts are retained on failure; existing targets never resume.
"""
from contextlib import ExitStack
import argparse
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import uuid

if os.name == 'nt':
    import msvcrt
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    kernel.GetFileInformationByHandle.restype = wintypes.BOOL
    kernel.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.SetFileInformationByHandle.restype = wintypes.BOOL

REPARSE, DIRECTORY = 0x400, 0x10
BACKUP, OPEN_REPARSE = 0x02000000, 0x00200000
READ_ATTRIBUTES, GENERIC_READ, DELETE = 0x80, 0x80000000, 0x10000
SHARE_READ, SHARE_WRITE, SHARE_DELETE = 1, 2, 4
OPEN_EXISTING = 3
INVALID = ctypes.c_void_p(-1).value


class FileInfo(ctypes.Structure):
    _fields_ = [('attrs', wintypes.DWORD), ('created', wintypes.FILETIME),
                ('accessed', wintypes.FILETIME), ('written', wintypes.FILETIME),
                ('volume', wintypes.DWORD), ('size_hi', wintypes.DWORD),
                ('size_lo', wintypes.DWORD), ('links', wintypes.DWORD),
                ('index_hi', wintypes.DWORD), ('index_lo', wintypes.DWORD)]


class RenameInfo(ctypes.Structure):
    _fields_ = [('flags', wintypes.DWORD), ('root', wintypes.HANDLE),
                ('length', wintypes.DWORD), ('name', wintypes.WCHAR * 1)]


class Rejected(ValueError):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def absolute(value):
    path = Path(value)
    if not path.is_absolute() or str(path).startswith(('\\\\', '//')):
        raise Rejected('absolute local path required')
    return Path(os.path.abspath(path))


def relative(value):
    if not isinstance(value, str) or '\\' in value or ':' in value:
        raise Rejected('invalid relative file path')
    p = PurePosixPath(value)
    reserved = re.compile(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', re.I)
    if (p.is_absolute() or not p.parts or p.as_posix() != value
            or any(x in ('.', '..') or x.endswith((' ', '.')) or reserved.match(x)
                   or any(c in x for c in '<>"|?*') or any(ord(c) < 32 for c in x) for x in p.parts)):
        raise Rejected('path escape or noncanonical Windows file path')
    return Path(*p.parts)


def no_reparse(path):
    info = os.lstat(path)
    if getattr(info, 'st_file_attributes', 0) & REPARSE or stat.S_ISLNK(info.st_mode):
        raise Rejected(f'reparse/symbolic link rejected: {path}')
    return info


def information(handle):
    result = FileInfo()
    if not kernel.GetFileInformationByHandle(handle, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    if result.attrs & REPARSE:
        raise Rejected('opened reparse point rejected')
    return result


def identity(handle):
    i = information(handle)
    return i.volume, i.index_hi, i.index_lo


def opened(path, stack, access, share, *, directory=False):
    no_reparse(path)
    flags = OPEN_REPARSE | (BACKUP if directory else 0)
    h = kernel.CreateFileW(str(path), access, share, None, OPEN_EXISTING, flags, None)
    if h == INVALID:
        raise ctypes.WinError(ctypes.get_last_error())
    stack.callback(kernel.CloseHandle, h)
    i = information(h)
    if bool(i.attrs & DIRECTORY) != directory:
        raise Rejected('wrong opened path type')
    return h


def pin_chain(path, stack, pinned):
    for p in (*reversed(path.parents), path):
        key = os.path.normcase(str(p))
        if key not in pinned:
            pinned[key] = opened(p, stack, READ_ATTRIBUTES, SHARE_READ | SHARE_WRITE, directory=True)
    return pinned[os.path.normcase(str(path))]


def locked_file(path, stack, *, for_rename=False):
    # A single read+DELETE handle permits its own file rename without allowing
    # other writers/deleters. No directory containing open descendants is moved.
    no_reparse(path)
    h = kernel.CreateFileW(str(path), GENERIC_READ | (DELETE if for_rename else 0),
                           SHARE_READ, None, OPEN_EXISTING, OPEN_REPARSE, None)
    if h == INVALID:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if information(h).attrs & DIRECTORY:
            raise Rejected('regular file required')
        fd = msvcrt.open_osfhandle(h, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(h)
        raise
    stream = os.fdopen(fd, 'rb')
    stack.callback(stream.close)
    return stream


def verified_read(stream, spec):
    if os.fstat(stream.fileno()).st_size != spec['size']:
        raise Rejected('content hash/size mismatch or changed source')
    stream.seek(0)
    data = stream.read(spec['size'] + 1)
    if len(data) != spec['size'] or digest(data) != spec['sha256']:
        raise Rejected('content hash/size mismatch or changed source')
    if b'\r' in data or not data.endswith(b'\n'):
        raise Rejected('expected LF-only source bytes')
    data.decode('utf-8')
    return data


def scan(root, expected):
    no_reparse(root)
    allowed_dirs = {p.as_posix() for rel in expected for p in PurePosixPath(rel).parents
                    if p.as_posix() != '.'}
    found = set()
    for folder, dirs, files in os.walk(root, followlinks=False):
        no_reparse(folder)
        for name in dirs:
            p = Path(folder, name)
            no_reparse(p)
            if p.relative_to(root).as_posix() not in allowed_dirs:
                raise Rejected(f'unexpected directory: {p}')
        for name in files:
            p = Path(folder, name)
            rel = p.relative_to(root).as_posix()
            if not stat.S_ISREG(no_reparse(p).st_mode) or rel not in expected:
                raise Rejected(f'unexpected file: {p}')
            found.add(rel)
    if found != set(expected):
        raise Rejected('source/target file set changed')


def publish_file_no_replace(stream, target):
    encoded = str(target).encode('utf-16-le')
    buf = ctypes.create_string_buffer(max(ctypes.sizeof(RenameInfo), RenameInfo.name.offset + len(encoded) + 2))
    info = ctypes.cast(buf, ctypes.POINTER(RenameInfo)).contents
    info.flags, info.root, info.length = 0, None, len(encoded)
    ctypes.memmove(ctypes.addressof(buf) + RenameInfo.name.offset, encoded, len(encoded))
    h = msvcrt.get_osfhandle(stream.fileno())
    if not kernel.SetFileInformationByHandle(h, 3, buf, len(buf)):
        error = ctypes.get_last_error()
        if error in (80, 183):
            raise FileExistsError(error, 'destination already exists', str(target))
        raise ctypes.WinError(error)


class CoordinatedOwner:
    """Hold a retained exact-target ownership record at the coordinator's path.

    Cooperating callers must use the SAME record path, independently of scratch.
    This is an ownership reservation, not authority or adversarial isolation.
    """
    def __init__(self, path, target, owner):
        self.path, self.target = absolute(path), absolute(target)
        if not isinstance(owner, str) or not owner.strip() or len(owner) > 200:
            raise Rejected('explicit bounded coordinator owner required')
        if self.path.is_relative_to(self.target):
            raise Rejected('coordinator record must be outside the installation target')
        self.owner = owner
        self._stack = None

    def __enter__(self):
        if os.name != 'nt' or self._stack is not None:
            raise Rejected('new Windows coordinator context required')
        stack = ExitStack()
        try:
            pin_chain(self.path.parent, stack, {})
            data = (json.dumps({'format': 'skill-owner-v1', 'owner': self.owner,
                                'target': os.path.normcase(str(self.target)),
                                'reservation': uuid.uuid4().hex}, sort_keys=True) + '\n').encode('utf-8')
            with self.path.open('xb') as f:
                f.write(data); f.flush(); os.fsync(f.fileno())
            self._spec = {'sha256': digest(data), 'size': len(data)}
            self._stream = locked_file(self.path, stack)
            verified_read(self._stream, self._spec)
            self._identity = identity(msvcrt.get_osfhandle(self._stream.fileno()))
            self._stack = stack
            self.check()
            return self
        except BaseException:
            self._stack = None
            stack.close()
            raise

    def check(self):
        if self._stack is None:
            raise Rejected('coordinator reservation is not held')
        verified_read(self._stream, self._spec)
        with ExitStack() as stack:
            h = opened(self.path, stack, READ_ATTRIBUTES, SHARE_READ | SHARE_WRITE | SHARE_DELETE)
            if identity(h) != self._identity:
                raise Rejected('coordinator record pathname identity changed')

    def __exit__(self, *exc):
        stack, self._stack = self._stack, None
        return stack.__exit__(*exc)


def install(source, target, scratch, expected, owner, ownership_check, *, before_marker=None,
            before_publish=None, after_publish=None):
    if os.name != 'nt':
        raise Rejected('Windows native handles required; no fallback installation')
    source, target, scratch = map(absolute, (source, target, scratch))
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', target.name) or not owner.strip():
        raise Rejected('bounded skill name and explicit owner required')
    expected = {k: dict(v) for k, v in expected.items()}
    if not expected or len(expected) > 100 or 'SKILL.md' not in expected:
        raise Rejected('bounded manifest with SKILL.md required')
    folded = set()
    for rel, spec in expected.items():
        relative(rel)
        if rel.casefold() in folded or (rel != 'SKILL.md' and Path(rel).name.casefold() == 'skill.md'):
            raise Rejected('case alias or nested discovery entrypoint rejected')
        folded.add(rel.casefold())
        if (set(spec) != {'sha256', 'size'} or not re.fullmatch(r'[0-9a-f]{64}', spec['sha256'])
                or type(spec['size']) is not int or spec['size'] < 0):
            raise Rejected('invalid exact file specification')
    if sum(x['size'] for x in expected.values()) > 1024 * 1024:
        raise Rejected('bounded source package required')
    for a, b in ((source, target), (source, scratch), (target, scratch)):
        if a.is_relative_to(b) or b.is_relative_to(a):
            raise Rejected('source, scratch and destination scopes overlap')
    transaction = uuid.uuid4().hex
    published = False
    with ExitStack() as stack:
        pinned = {}
        parent = pin_chain(target.parent, stack, pinned)
        parent_id = identity(parent)
        pin_chain(source, stack, pinned)
        pin_chain(scratch, stack, pinned)
        if os.path.lexists(target):
            raise FileExistsError(f'destination already exists: {target}')
        ownership_check()
        scan(source, expected)
        streams, content = {}, {}
        for rel, spec in expected.items():
            pin_chain((source / relative(rel)).parent, stack, pinned)
            streams[rel] = locked_file(source / relative(rel), stack)
            content[rel] = verified_read(streams[rel], spec)
        text = content['SKILL.md'].decode('utf-8')
        parts = text.split('---\n', 2)
        if len(parts) != 3 or parts[0] != '':
            raise Rejected('SKILL.md needs bounded simple YAML frontmatter')
        names = re.findall(r'^name: ([a-z0-9-]+)$', parts[1], re.M)
        descriptions = re.findall(r'^description: (\S.*)$', parts[1], re.M)
        if names != [target.name] or len(descriptions) != 1:
            raise Rejected('frontmatter name/description must match the reviewed target')
        # Stable per-target claim coordinates this scratch's cooperating writers.
        # It is retained, including after failure, and never silently taken over.
        claim = scratch / ('claim-' + digest(os.path.normcase(str(target)).encode()) + '.json')
        receipt = scratch / ('transaction-' + transaction + '.jsonl')
        with claim.open('xb') as f:
            f.write((json.dumps({'owner': owner, 'target': str(target), 'receipt': str(receipt)}) + '\n').encode())
            f.flush(); os.fsync(f.fileno())
        log = stack.enter_context(receipt.open('x', encoding='utf-8', newline='\n'))

        def record(state, **fields):
            log.write(json.dumps({'state': state, 'owner': owner, 'target': str(target),
                                  'published': published, **fields}, sort_keys=True) + '\n')
            log.flush(); os.fsync(log.fileno())

        record('claimed', source=str(source), expected=expected)
        try:
            ownership_check()
            target.mkdir(exist_ok=False)
            target_handle = pin_chain(target, stack, pinned)
            target_id = identity(target_handle)
            record('partial-directory-created', identity=list(target_id))
            if os.lstat(scratch).st_dev != os.lstat(target.parent).st_dev:
                raise Rejected('entrypoint scratch and target must share a volume')
            support = {k: v for k, v in expected.items() if k != 'SKILL.md'}
            directories = sorted({p for rel in support for p in relative(rel).parents if str(p) != '.'},
                                 key=lambda p: (len(p.parts), str(p)))
            for rel in directories:
                p = target / rel
                p.mkdir(exist_ok=False)
                pin_chain(p, stack, pinned)
            installed = {}
            for rel in sorted(support):
                p = target / relative(rel)
                with p.open('xb') as f:
                    f.write(content[rel]); f.flush(); os.fsync(f.fileno())
                installed[rel] = locked_file(p, stack)
                verified_read(installed[rel], expected[rel])
            marker = scratch / ('entrypoint-' + transaction + '.pending')
            with marker.open('xb') as f:
                f.write(content['SKILL.md']); f.flush(); os.fsync(f.fileno())
            marker_stream = locked_file(marker, stack, for_rename=True)
            verified_read(marker_stream, expected['SKILL.md'])
            record('ready-without-entrypoint', identity=list(target_id))
            if before_marker is not None:
                before_marker(target)
            if before_publish is not None:
                before_publish(target)
            ownership_check()
            if identity(parent) != parent_id or identity(target_handle) != target_id:
                raise Rejected('held directory identity changed')
            # Fresh pathname identities, not merely re-querying the held handles.
            for path, wanted in ((target.parent, parent_id), (target, target_id)):
                if identity(opened(path, stack, READ_ATTRIBUTES, SHARE_READ | SHARE_WRITE,
                                   directory=True)) != wanted:
                    raise Rejected('directory pathname identity changed')
            scan(source, expected)
            scan(target, support)
            for rel, spec in expected.items():
                verified_read(streams[rel], spec)
            for rel, stream in installed.items():
                verified_read(stream, expected[rel])
            verified_read(marker_stream, expected['SKILL.md'])
            publish_file_no_replace(marker_stream, target / 'SKILL.md')
            published = True
            installed['SKILL.md'] = marker_stream
            record('entrypoint-published', identity=list(target_id))
            if after_publish is not None:
                after_publish(target)
            scan(target, expected)
            for rel, stream in installed.items():
                verified_read(stream, expected[rel])
                h = opened(target / relative(rel), stack, READ_ATTRIBUTES,
                           SHARE_READ | SHARE_WRITE | SHARE_DELETE)
                if identity(h) != identity(msvcrt.get_osfhandle(stream.fileno())):
                    raise Rejected('installed pathname identity differs from held bytes')
            result = {'state': 'published-known-files-verified', 'target': str(target),
                      'receipt': str(receipt), 'claim': str(claim), 'files': expected,
                      'publication': 'SKILL.md-last, no-replace file rename',
                      'directory_membership': 'scan snapshots only; not adversarial isolation',
                      'directory_membership_excluded': False,
                      'native_loader_verified': False}
            record('known-files-verified', identity=list(target_id), directory_membership_excluded=False)
            return result
        except BaseException as exc:
            # An external writer may have supplied an entrypoint even though we
            # never published. Do not label that directory undiscoverable.
            record('failed-after-publication' if published else 'incomplete-before-publication',
                   root_entrypoint_present=os.path.lexists(target / 'SKILL.md'),
                   error_type=type(exc).__name__, error=str(exc))
            raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--inspect-contract', action='store_true', help='Report commissioning gaps without writes.')
    a = p.parse_args()
    if a.inspect_contract:
        print(json.dumps({'state': 'proposal-not-commissioned', 'writes': 0,
                          'directory_membership_excluded': False,
                          'live_ownership_integrated': False, 'native_loader_verified': False}))
        return 0
    p.error('standalone installation disabled pending ownership and membership decisions; no writes made')


if __name__ == '__main__':
    sys.exit(main())
