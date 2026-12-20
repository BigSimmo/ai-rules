#!/usr/bin/env python3
"""Write the installed rules into the managed block of a host's SOUL.md, and nothing else.

  soul-managed-block.py --soul FILE --source FILE [--dry-run] [--append-if-missing]
  soul-managed-block.py --soul FILE --undo

Only the bytes between the two marker lines change:
  <!-- BEGIN ai-rules managed block -->  ...  <!-- END ai-rules managed block -->
Each marker must appear exactly once, BEGIN before END. Everything outside is kept byte for byte.
A missing marker pair is refused (exit 3) unless --append-if-missing is given, which appends a new block
at the end of the file (and only when neither marker is present). A changed file is first copied to
<FILE>.ai-rules-bak-<10-digit sequence>; the newest 10 are kept. --undo restores the newest backup and
removes it, so repeating it steps further back; no backup exits 66. A no-change run writes nothing.
The file is replaced atomically with its mode kept; a symlink is followed. SOUL.md must already exist.
Exit: 0 ok / unchanged / dry run, 1 refused or failed, 3 markers missing, 64 usage, 66 no backup.
"""
import argparse
import os
import re
import sys

BEGIN = b'<!-- BEGIN ai-rules managed block -->'
END = b'<!-- END ai-rules managed block -->'
KEEP = 10


def die(msg, code=1):
    print(f'soul-managed-block: {msg}', file=sys.stderr)
    sys.exit(code)


def backups(real):
    d, base = os.path.split(real)
    pat = re.compile(re.escape(base) + r'\.ai-rules-bak-(\d{10})$')
    found = sorted((int(m.group(1)), os.path.join(d, n)) for n in os.listdir(d) if (m := pat.match(n)))
    return found


def write_atomic(real, data, mode):
    tmp = f'{real}.ai-rules-tmp-{os.getpid()}'
    try:
        with open(tmp, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, real)
    except OSError as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        die(f'cannot write {real}: {e.strerror}')


def build(data, body, append):
    nb, ne = data.count(BEGIN), data.count(END)
    if nb == 0 and ne == 0:
        if not append:
            die('no managed block markers in the file; add them or use --append-if-missing', 3)
        nl = b'\r\n' if b'\r\n' in data else b'\n'
        sep = b'' if not data or data.endswith(b'\n') else nl
        block = BEGIN + nl + body.replace(b'\n', nl) + nl + END + nl
        return data + sep + (nl if data else b'') + block
    if nb != 1 or ne != 1:
        die(f'expected exactly one BEGIN and one END marker, found {nb} and {ne}; file left untouched')
    b, e = data.index(BEGIN), data.index(END)
    if e < b:
        die('END marker comes before BEGIN marker; file left untouched')
    nl = b'\r\n' if data[b + len(BEGIN):b + len(BEGIN) + 2] == b'\r\n' else b'\n'
    return data[:b + len(BEGIN)] + nl + body.replace(b'\n', nl) + nl + data[e:]


def main():
    ap = argparse.ArgumentParser(add_help=True, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--soul', required=True)
    ap.add_argument('--source')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--append-if-missing', action='store_true')
    ap.add_argument('--undo', action='store_true')
    try:
        a = ap.parse_args()
    except SystemExit as e:
        sys.exit(64 if e.code else 0)
    if not os.path.isfile(a.soul):
        die(f'{a.soul} does not exist; it is never created')
    real = os.path.realpath(a.soul)
    mode = os.stat(real).st_mode & 0o7777

    if a.undo:
        found = backups(real)
        if not found:
            die('no backup to restore', 66)
        _, newest = found[-1]
        if a.dry_run:
            print(f'would restore {real} from {os.path.basename(newest)} and delete that backup (dry run, nothing written)')
            return
        with open(newest, 'rb') as f:
            old = f.read()
        write_atomic(real, old, mode)
        os.unlink(newest)
        print(f'restored {real} from {os.path.basename(newest)}')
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
    if BEGIN in body or END in body:
        die('source contains a managed block marker; refusing')
    with open(real, 'rb') as f:
        data = f.read()
    new = build(data, body, a.append_if_missing)
    if new == data:
        print('unchanged: managed block already current')
        return
    if a.dry_run:
        print(f'would change {real}: {len(data)} -> {len(new)} bytes, only the managed block (dry run, nothing written)')
        return
    found = backups(real)
    n = found[-1][0] + 1 if found else 1
    bak = f'{real}.ai-rules-bak-{n:010d}'
    write_atomic(bak, data, mode)
    write_atomic(real, new, mode)
    for _, old in backups(real)[:-KEEP]:
        os.unlink(old)
    print(f'updated managed block in {real}; backup {os.path.basename(bak)}; undo: --undo')


if __name__ == '__main__':
    main()
