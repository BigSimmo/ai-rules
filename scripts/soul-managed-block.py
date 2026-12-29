#!/usr/bin/env python3
"""Write the installed rules into the managed block of a host's SOUL.md, and nothing else.

  soul-managed-block.py --soul FILE --source FILE [--block-name NAME | --legacy-markers] [--dry-run] [--append-if-missing]
  soul-managed-block.py --soul FILE --undo [--block-name NAME | --legacy-markers] [--dry-run]

Only the bytes between the two marker lines change (default block name: josh-hermes-shared-core, matching
sync_cloud_fast.py, sync-cloud-rules.ps1, and openclaw/hosted_health.mjs):
  <!-- BEGIN:josh-hermes-shared-core -->  ...  <!-- END:josh-hermes-shared-core -->
Annotated BEGIN lines such as <!-- BEGIN:josh-hermes-shared-core source=core.md --> also match the default or
--block-name marker. Pass --legacy-markers for the older <!-- BEGIN ai-rules managed block --> pair.
A marker counts only on a line of its own (spaces or tabs around it are allowed); a marker quoted inside other
text is ordinary text. Each marker line must appear exactly once, BEGIN before END. Everything outside is kept
byte for byte. A missing marker pair is refused (exit 3) unless --append-if-missing is given, which appends a new
block at the end of the file (and only when neither marker line is present). A changed file is first copied to
<FILE>.ai-rules-bak.<block name>-<10-digit sequence> (default block included), or
<FILE>.ai-rules-legacy-bak-<10-digit sequence> for --legacy-markers; the newest 10 per block are kept. Older
<FILE>.ai-rules-bak-<10-digit sequence> files are read only by --legacy-markers --undo. --undo puts the managed block back to what it held in the newest backup and removes that backup, so repeating
it steps further back; text outside the block is kept as it is now (edits made after the update survive). Before it
writes, the current file is copied to <FILE>.ai-rules-pre-undo.<block name>-<10-digit sequence> (or
.ai-rules-legacy-pre-undo- for the legacy block; newest 10 kept). When the newest backup had no block (the run
that appended it), --undo removes the appended block. No backup exits 66.
A no-change run writes nothing. The file is replaced atomically through a new temp file in the same directory,
keeping its mode, owner and group (the owner and group are set back when the runner may; otherwise they are left
as the runner's). Mutating runs (writes and --undo) serialize their complete read-modify-write cycle using an
exclusive OS lock on .<FILE>.ai-rules-lock in the same directory. A symlinked SOUL.md is refused, and SOUL.md must already exist.
Exit: 0 ok / unchanged / dry run, 1 refused or failed, 3 markers missing, 64 usage, 66 no backup.
"""
import argparse
import contextlib
import errno
import hashlib
import os
import re
import stat
import sys
import tempfile
import time

DEFAULT_BLOCK_NAME = 'josh-hermes-shared-core'
BLOCK_NAME_RE = re.compile(r'^[A-Za-z0-9._-]+$')
LEGACY_BEGIN = b'<!-- BEGIN ai-rules managed block -->'
LEGACY_END = b'<!-- END ai-rules managed block -->'
KEEP = 10
LOCK_TIMEOUT = 30.0


def marker_re(marker, allow_attrs=False):
    # a whole line: optional spaces/tabs, the marker (optionally annotated for BEGIN), optional spaces/tabs, optional CR, then end of line
    if allow_attrs:
        return re.compile(rb'^[ \t]*' + re.escape(marker) + rb'(?:[ \t]+[^>\n\r]+)?[ \t]*-->[ \t]*(\r?)$', re.M)
    return re.compile(rb'^[ \t]*' + re.escape(marker) + rb'[ \t]*(\r?)$', re.M)


def make_markers(block_name=DEFAULT_BLOCK_NAME, legacy=False):
    if legacy:
        return LEGACY_BEGIN, LEGACY_END, marker_re(LEGACY_BEGIN), marker_re(LEGACY_END)
    if not BLOCK_NAME_RE.fullmatch(block_name):
        die(f'invalid --block-name {block_name!r} (allowed: letters, digits, ., _, -)', 64)
    prefix = f'<!-- BEGIN:{block_name}'.encode('ascii')
    begin = prefix + b' -->'
    end = f'<!-- END:{block_name} -->'.encode('ascii')
    return begin, end, marker_re(prefix, allow_attrs=True), marker_re(end)


BEGIN, END, BEGIN_RE, END_RE = make_markers()
_, _, DEFAULT_BEGIN_RE, DEFAULT_END_RE = make_markers(DEFAULT_BLOCK_NAME, legacy=False)
_, _, LEGACY_BEGIN_RE, LEGACY_END_RE = make_markers(legacy=True)
ANY_BEGIN_RE = re.compile(rb'^[ \t]*<!-- BEGIN:[A-Za-z0-9._-]+(?:[ \t]+[^>\n\r]+)?[ \t]*-->[ \t]*(\r?)$', re.M)
ANY_END_RE = re.compile(rb'^[ \t]*<!-- END:[A-Za-z0-9._-]+ -->[ \t]*(\r?)$', re.M)


def die(msg, code=1):
    print(f'soul-managed-block: {msg}', file=sys.stderr)
    sys.exit(code)


def backup_tags(block_name=DEFAULT_BLOCK_NAME, legacy=False):
    # Every block has its own tag. Plain ai-rules-bak-* files were only ever written by the older script, which knew
    # only the legacy markers, so nothing but the --legacy-markers fallback reads them.
    # Include a short SHA-256 suffix whenever the name contains uppercase ASCII letters so mixed-case names
    # (e.g. `Core` vs `core`) never collide on case-insensitive filesystems such as Windows NTFS.
    if legacy:
        return 'ai-rules-legacy-bak', 'ai-rules-legacy-pre-undo'
    if any('A' <= c <= 'Z' for c in block_name):
        bid = f'{block_name}~{hashlib.sha256(block_name.encode("ascii")).hexdigest()[:12]}'
    else:
        bid = block_name
    return f'ai-rules-bak.{bid}', f'ai-rules-pre-undo.{bid}'


def numbered(real, tag):
    d, base = os.path.split(real)
    pat = re.compile(re.escape(base) + r'\.' + re.escape(tag) + r'-(\d{10})$')
    return sorted((int(m.group(1)), os.path.join(d, n)) for n in os.listdir(d) if (m := pat.match(n)))


def backups(real, tag='ai-rules-bak'):
    return numbered(real, tag)


def next_name(real, tag):
    found = numbered(real, tag)
    n = found[-1][0] + 1 if found else 1
    return f'{real}.{tag}-{n:010d}'


def prune(real, tag):
    for _, old in numbered(real, tag)[:-KEEP]:
        os.unlink(old)


def write_atomic(real, data, st):
    """Write data to a new temp file next to real (O_EXCL, never through a symlink), give it real's mode,
    owner and group where allowed, then rename it over real."""
    d, base = os.path.split(real)
    try:
        fd, tmp = tempfile.mkstemp(prefix=f'.{base}.ai-rules-tmp-', dir=d)
    except OSError as e:
        die(f'cannot write {real}: {e.strerror}')
    try:
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(data)
                f.flush()
                if hasattr(os, 'geteuid') and hasattr(os, 'getegid') and hasattr(os, 'fchown'):
                    if (st.st_uid, st.st_gid) != (os.geteuid(), os.getegid()):
                        try:
                            os.fchown(f.fileno(), st.st_uid, st.st_gid)
                        except (PermissionError, AttributeError):
                            pass  # not permitted (not root): the file stays the runner's
                if hasattr(os, 'fchmod'):
                    os.fchmod(f.fileno(), st.st_mode & 0o7777)
                os.fsync(f.fileno())
            os.replace(tmp, real)
        except OSError as e:
            die(f'cannot write {real}: {e.strerror}')
    finally:
        if os.path.lexists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def find_block(data):
    """Return (begin_match, end_match), or None when neither marker line is present. Dies on a broken layout."""
    bs, es = list(BEGIN_RE.finditer(data)), list(END_RE.finditer(data))
    if not bs and not es:
        return None
    if len(bs) != 1 or len(es) != 1:
        die(f'expected exactly one BEGIN and one END marker line, found {len(bs)} and {len(es)}; file left untouched')
    if es[0].start() < bs[0].start():
        die('END marker comes before BEGIN marker; file left untouched')
    return bs[0], es[0]


def inner_span(data, mb, me):
    """Byte span of the block's content: from just after the BEGIN line's newline to the start of the END line."""
    return mb.end() + 1, me.start()


def find_block_state(data, begin_re, end_re):
    """Return ('valid', (mb, me)), ('missing', None), or ('broken', None) without exiting."""
    bs, es = list(begin_re.finditer(data)), list(end_re.finditer(data))
    if not bs and not es:
        return 'missing', None
    if len(bs) != 1 or len(es) != 1 or es[0].start() < bs[0].start():
        return 'broken', None
    return 'valid', (bs[0], es[0])


def is_legacy_fallback_backup(previous, current):
    """Return True if an un-namespaced ai-rules-bak-* file is compatible with --legacy-markers --undo."""
    leg_state, leg_match = find_block_state(previous, LEGACY_BEGIN_RE, LEGACY_END_RE)
    if leg_state == 'broken':
        return False
    def_state, def_match = find_block_state(previous, DEFAULT_BEGIN_RE, DEFAULT_END_RE)
    def_has = def_state != 'missing'
    cur_def_state, cur_def_match = find_block_state(current, DEFAULT_BEGIN_RE, DEFAULT_END_RE)
    cur_leg_state, cur_leg_match = find_block_state(current, LEGACY_BEGIN_RE, LEGACY_END_RE)
    if leg_state == 'missing':
        # Pre-append legacy backup: neither legacy nor default markers may be present in the backup,
        # and current must hold a valid legacy block with no default block (otherwise the bare backup
        # may belong to default --append-if-missing, or the legacy block was already removed).
        return not def_has and cur_def_state == 'missing' and cur_leg_state == 'valid'
    # leg_state == 'valid'
    if def_has:
        # Both legacy and default markers are present in the backup: only accept if the
        # backup's default block matches current (not a default-block update) and its
        # legacy block differs from current.
        if def_state != 'valid' or cur_def_state != 'valid' or cur_leg_state != 'valid':
            return False
        dps, dpe = inner_span(previous, *def_match)
        dcs, dce = inner_span(current, *cur_def_match)
        if previous[dps:dpe] != current[dcs:dce]:
            return False
        lps, lpe = inner_span(previous, *leg_match)
        lcs, lce = inner_span(current, *cur_leg_match)
        return previous[lps:lpe] != current[lcs:lce]
    if cur_def_state != 'missing' and cur_leg_state == 'valid':
        # Backup has no default markers while current does: if legacy content is unchanged,
        # this backup came from default --append-if-missing rather than a legacy edit.
        lps, lpe = inner_span(previous, *leg_match)
        lcs, lce = inner_span(current, *cur_leg_match)
        if previous[lps:lpe] == current[lcs:lce]:
            return False
    return True


def select_undo_backup(real, bak_tag, legacy, current):
    """Return (path, bytes) for the newest applicable backup, or None when none exists."""
    for _, cand in reversed(backups(real, bak_tag)):
        if os.path.islink(cand) or not os.path.isfile(cand):
            continue
        with open(cand, 'rb') as f:
            previous = f.read()
        return cand, previous
    if not legacy:
        return None
    cur_leg_state, _ = find_block_state(current, LEGACY_BEGIN_RE, LEGACY_END_RE)
    if cur_leg_state == 'missing':
        return None
    for _, cand in reversed(backups(real, 'ai-rules-bak')):
        if os.path.islink(cand) or not os.path.isfile(cand):
            continue
        with open(cand, 'rb') as f:
            previous = f.read()
        if is_legacy_fallback_backup(previous, current):
            return cand, previous
    return None


def has_any_block_marker(chunk):
    return bool(
        ANY_BEGIN_RE.search(chunk) or ANY_END_RE.search(chunk)
        or LEGACY_BEGIN_RE.search(chunk) or LEGACY_END_RE.search(chunk)
    )


def build(data, body, append):
    found = find_block(data)
    if found is None:
        if not append:
            die('no managed block markers in the file; add them or use --append-if-missing', 3)
        nl = b'\r\n' if b'\r\n' in data else b'\n'
        sep = b'' if not data or data.endswith(b'\n') else nl
        block = BEGIN + nl + body.replace(b'\n', nl) + nl + END + nl
        return data + sep + (nl if data else b'') + block
    mb, me = found
    s, e = inner_span(data, mb, me)
    if has_any_block_marker(data[s:e]):
        die('existing managed block contains nested markers; file left untouched')
    nl = b'\r\n' if mb.group(1) else b'\n'
    return data[:mb.start(1)] + nl + body.replace(b'\n', nl) + nl + data[me.start():]


def undo_content(current, previous):
    """The current file with its managed block put back to what `previous` (a backup) held."""
    cur = find_block(current)
    if cur is None:
        die('the current file has no managed block to put back; restore by hand from the backup if needed')
    prev = find_block(previous)
    if prev is None:
        # the backup predates the block (--append-if-missing added it): remove the block lines
        mb, me = cur
        cs, ce = inner_span(current, mb, me)
        if has_any_block_marker(current[cs:ce]):
            die('current managed block contains nested markers; file left untouched')
        start = mb.start()
        end_line_end = current.find(b'\n', me.end())
        end = len(current) if end_line_end < 0 else end_line_end + 1
        head, tail = current[:start], current[end:]
        # drop the one blank line the append put before the block
        for nl in (b'\r\n', b'\n'):
            if head.endswith(nl + nl):
                head = head[:-len(nl)]
                break
        return head + tail
    ps, pe = inner_span(previous, *prev)
    cs, ce = inner_span(current, *cur)
    if has_any_block_marker(current[cs:ce]) or has_any_block_marker(previous[ps:pe]):
        die('managed block contains nested markers; file left untouched')
    return current[:cs] + previous[ps:pe] + current[ce:]


def lock_path_for(real):
    d, base = os.path.split(real)
    return os.path.join(d, f'.{base}.ai-rules-lock')


def resolve_soul(soul_arg):
    if os.path.islink(soul_arg):
        die(f'{soul_arg} is a symlink; refusing (point --soul at the real file)')
    if not os.path.isfile(soul_arg):
        die(f'{soul_arg} does not exist; it is never created')
    real = os.path.realpath(soul_arg)
    return real, os.stat(real)


@contextlib.contextmanager
def soul_lock(real, st=None, timeout=LOCK_TIMEOUT):
    """Serialize read-modify-write and undo operations on `real` across processes using a stable OS lock sentinel."""
    lpath = lock_path_for(real)
    if os.path.islink(lpath):
        die(f'lock file {lpath} is a symlink; refusing')
    flags = os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0)
    try:
        fd = os.open(lpath, flags, 0o600)
    except OSError as e:
        die(f'cannot open lock {lpath}: {e.strerror or e}')
    try:
        lst = os.fstat(fd)
        if not stat.S_ISREG(lst.st_mode):
            die(f'lock path {lpath} is not a regular file; refusing')
        if st is not None and hasattr(os, 'geteuid'):
            if (st.st_uid, st.st_gid) != (os.geteuid(), os.getegid()):
                try:
                    os.fchown(fd, st.st_uid, st.st_gid)
                except (PermissionError, AttributeError, OSError):
                    pass
            lock_mode = 0o600 | (st.st_mode & 0o060)
            if (lst.st_mode & 0o777) != lock_mode:
                try:
                    os.fchmod(fd, lock_mode)
                except (PermissionError, AttributeError, OSError):
                    pass
        fh = os.fdopen(fd, 'r+b', buffering=0)
    except BaseException:
        os.close(fd)
        raise

    with fh:
        if os.name == 'nt':
            import msvcrt

            def _try_lock():
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)

            def _unlock():
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            def _try_lock():
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

            def _unlock():
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

        deadline = time.monotonic() + timeout
        while True:
            try:
                _try_lock()
                break
            except OSError as e:
                if not isinstance(e, (BlockingIOError, PermissionError)) and e.errno not in (
                    errno.EACCES, errno.EAGAIN, errno.EDEADLK,
                ):
                    die(f'cannot lock {real}: {e.strerror or e}')
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    die(f'timed out waiting for lock on {real}')
                time.sleep(min(0.02, remaining))
        # Keep the sentinel inode stable for contenders; unlocking and closing release the OS lock.
        try:
            yield
        finally:
            try:
                _unlock()
            except OSError:
                pass


def main():
    ap = argparse.ArgumentParser(add_help=True, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--soul', required=True)
    ap.add_argument('--source')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--append-if-missing', action='store_true')
    ap.add_argument('--undo', action='store_true')
    grp = ap.add_mutually_exclusive_group()
    grp.add_argument('--block-name', default=DEFAULT_BLOCK_NAME)
    grp.add_argument('--legacy-markers', action='store_true')
    try:
        a = ap.parse_args()
    except SystemExit as e:
        sys.exit(64 if e.code else 0)
    global BEGIN, END, BEGIN_RE, END_RE
    BEGIN, END, BEGIN_RE, END_RE = make_markers(a.block_name, legacy=a.legacy_markers)
    bak_tag, pre_undo_tag = backup_tags(a.block_name, legacy=a.legacy_markers)
    real, st = resolve_soul(a.soul)

    if a.undo:
        def _do_undo(cur_real, cur_st):
            with open(cur_real, 'rb') as f:
                current = f.read()
            picked = select_undo_backup(cur_real, bak_tag, a.legacy_markers, current)
            if picked is None:
                die('no backup to restore', 66)
            newest, previous = picked
            new = undo_content(current, previous)
            if a.dry_run:
                print(f'would restore the managed block in {cur_real} from {os.path.basename(newest)}, keep text outside it, '
                      f'and delete that backup (dry run, nothing written)')
                return
            if new != current:
                keep = next_name(cur_real, pre_undo_tag)
                write_atomic(keep, current, cur_st)
                write_atomic(cur_real, new, cur_st)
                prune(cur_real, pre_undo_tag)
                note = f'; previous file kept as {os.path.basename(keep)}'
            else:
                note = '; the block already matched, nothing written'
            os.unlink(newest)
            print(f'restored the managed block in {cur_real} from {os.path.basename(newest)}{note}')

        if a.dry_run:
            _do_undo(real, st)
            return
        with soul_lock(real, st):
            locked_real, locked_st = resolve_soul(a.soul)
            if locked_real != real:
                die(f'{a.soul} target changed while waiting for lock; refusing')
            _do_undo(locked_real, locked_st)
        return

    if not a.source:
        die('--source is required', 64)
    try:
        with open(a.source, 'rb') as f:
            body = f.read().replace(b'\r\n', b'\n')
    except OSError as e:
        die(f'cannot read source {a.source}: {e.strerror}')
    body = body.strip(b'\n')
    if not body.strip():
        die('source is empty; refusing to write an empty block')
    if (
        BEGIN_RE.search(body) or END_RE.search(body) or BEGIN in body or END in body
        or ANY_BEGIN_RE.search(body) or ANY_END_RE.search(body)
        or LEGACY_BEGIN_RE.search(body) or LEGACY_END_RE.search(body)
    ):
        die('source contains a managed block marker; refusing')

    def _do_update(cur_real, cur_st):
        with open(cur_real, 'rb') as f:
            data = f.read()
        new = build(data, body, a.append_if_missing)
        if new == data:
            print('unchanged: managed block already current')
            return
        if a.dry_run:
            print(f'would change {cur_real}: {len(data)} -> {len(new)} bytes, only the managed block (dry run, nothing written)')
            return
        bak = next_name(cur_real, bak_tag)
        write_atomic(bak, data, cur_st)
        write_atomic(cur_real, new, cur_st)
        prune(cur_real, bak_tag)
        print(f'updated managed block in {cur_real}; backup {os.path.basename(bak)}; undo: --undo')

    if a.dry_run:
        _do_update(real, st)
        return
    with soul_lock(real, st):
        locked_real, locked_st = resolve_soul(a.soul)
        if locked_real != real:
            die(f'{a.soul} target changed while waiting for lock; refusing')
        _do_update(locked_real, locked_st)


if __name__ == '__main__':
    main()
