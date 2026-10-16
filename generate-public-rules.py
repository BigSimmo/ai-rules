"""Scoped, offline public projection; private text is never copied to output."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile
import os


def sha(data):
    return hashlib.sha256(data).hexdigest()


def section(raw, name):
    begin = f'<!-- BEGIN:global-rules-{name} -->'.encode()
    end = f'<!-- END:global-rules-{name} -->'.encode()
    lines = raw.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.rstrip(b'\r\n') == begin]
    ends = [i for i, line in enumerate(lines) if line.rstrip(b'\r\n') == end]
    if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
        raise ValueError(f'invalid {name} markers')
    body = b''.join(lines[starts[0] + 1:ends[0]])
    if not body.strip():
        raise ValueError(f'empty {name} section')
    return body


PROHIBITED = (
    r'(?i)\bjosh\w*\b|\bbigsimmo\b',
    r'(?i)notion|collection://|app://|sediment://|skill://',
    r'(?i)\b[a-z]:[\\/]|\\\\[a-z0-9]|/(?:home|Users)/',
    r'(?i)\.codex|\.claude|\.agents|\.memory',
    r'(?i)[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}',
    r'(?i)sk-[a-z0-9_-]{12,}|gh[pousr]_[a-z0-9]{12,}|-----BEGIN .*PRIVATE KEY-----',
    r'(?i)[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',
)


def public_bytes(raw, policy, selected='public', approved_hash=None):
    # Check private source drift without emitting private content.
    for name, expected in policy['reviewed_private_sections_sha256'].items():
        if sha(section(raw, name)) != expected:
            raise ValueError(f'{name} source drift: reconcile public projection before generation')
    output = section(raw, selected).decode('utf-8').replace('\r\n', '\n').strip('\n') + '\n'
    if any(re.search(pattern, output) for pattern in PROHIBITED):
        raise ValueError('prohibited private-content pattern in public section')
    data = output.encode('utf-8')
    # Explicit reviewed byte allowlist closes gaps left by pattern detection.
    if sha(data) != (approved_hash or policy['approved_public_sha256']):
        raise ValueError('public text differs from approved projection; review required')
    return data


def run_one(root, policy, selected, destination, approved_hash, check=False):
    data = public_bytes((root / 'global-rules.md').read_bytes(), policy, selected, approved_hash)
    target = root / destination
    if target.is_symlink() or target.parent.is_symlink():
        raise ValueError('public output symlinks are unsupported')
    if target.exists():
        if target.read_bytes() != data:
            raise ValueError('public output drift: preserve changed file and review before replacement')
        print(f'same {destination}')
        return 0
    if check:
        raise ValueError(f'missing {destination}')
    target.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.public-rules-', delete=False) as temp:
        temporary = Path(temp.name)
        temp.write(data)
    try:
        current_policy = json.loads((root / 'adapter-manifest.json').read_text(encoding='utf-8'))['public_projection']
        if current_policy != policy or public_bytes((root / 'global-rules.md').read_bytes(), policy, selected, approved_hash) != data:
            raise ValueError('source changed during generation')
        if target.exists():
            raise ValueError('output appeared during generation; preserve it')
        os.link(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    print(f'created {destination}')
    return 0


def run(root, check=False):
    policy = json.loads((root / 'adapter-manifest.json').read_text(encoding='utf-8'))['public_projection']
    if policy['schema_version'] != 1 or policy['status'] != 'approved-local-only':
        raise ValueError('unsupported or unapproved projection policy')
    if policy['output'] != 'public/shared-working-rules.md':
        raise ValueError('unexpected public output destination')
    outputs=[('public',policy['output'],policy['approved_public_sha256'])]
    for reference in policy.get('references', []):
        if reference['section'] != 'cloud' or reference['output'] != 'public/shared-context-and-memory.md':
            raise ValueError('unexpected reference destination or section')
        outputs.append((reference['section'],reference['output'],reference['approved_sha256']))
    # Validate every source and existing output before any output mutation.
    for selected,destination,approved_hash in outputs:
        data=public_bytes((root/'global-rules.md').read_bytes(),policy,selected,approved_hash)
        target=root/destination
        if target.is_symlink() or target.parent.is_symlink():
            raise ValueError('public output symlinks are unsupported')
        if target.exists() and target.read_bytes()!=data:
            raise ValueError('public output drift: preserve changed file and review before replacement')
        if check and not target.exists():
            raise ValueError(f'missing {destination}')
    for selected,destination,approved_hash in outputs:
        run_one(root,policy,selected,destination,approved_hash,check)
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    try:
        raise SystemExit(run(args.root, args.check))
    except (ValueError, OSError, KeyError, UnicodeError) as error:
        print(f'PUBLIC PROJECTION BLOCKED: {error}')
        raise SystemExit(1)
