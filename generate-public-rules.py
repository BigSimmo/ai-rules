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


def temporary_bytes(target, data):
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.public-rules-', delete=False) as temp:
        temp.write(data)
        temp.flush()
        os.fsync(temp.fileno())
        return Path(temp.name)


def run(root, check=False, *, replace=os.replace):
    policy = json.loads((root / 'adapter-manifest.json').read_text(encoding='utf-8'))['public_projection']
    source_bytes = (root / 'global-rules.md').read_bytes()
    if policy['schema_version'] != 1 or policy['status'] != 'approved-local-only':
        raise ValueError('unsupported or unapproved projection policy')
    if policy['output'] != 'public/shared-working-rules.md':
        raise ValueError('unexpected public output destination')
    outputs=[('public',policy['output'],policy['approved_public_sha256'])]
    for reference in policy.get('references', []):
        if reference['section'] != 'cloud' or reference['output'] != 'public/shared-context-and-memory.md':
            raise ValueError('unexpected reference destination or section')
        outputs.append((reference['section'],reference['output'],reference['approved_sha256']))
    prior = policy.get('approved_previous_outputs_sha256', {})
    destinations = {destination for _, destination, _ in outputs}
    if (not isinstance(prior, dict) or set(prior) - destinations or
            any(not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value) for value in prior.values())):
        raise ValueError('invalid reviewed prior-output hashes')
    if len(destinations) != len(outputs):
        raise ValueError('duplicate public output destination')
    # Validate every source and output before mutation. Old hashes are reviewed
    # transitions, not a force flag. Check mode still fails until the upgrade is applied.
    plan = []
    for selected,destination,approved_hash in outputs:
        data=public_bytes(source_bytes,policy,selected,approved_hash)
        target=root/destination
        if target.is_symlink() or target.parent.is_symlink():
            raise ValueError('public output symlinks are unsupported')
        old = target.read_bytes() if target.exists() else None
        if old is not None and old != data and sha(old) != prior.get(destination):
            raise ValueError('public output drift: preserve changed file and review before replacement')
        if check and old != data:
            raise ValueError(f'{"missing" if old is None else "approved upgrade pending"} {destination}')
        plan.append(dict(selected=selected, destination=destination, approved_hash=approved_hash,
                         target=target, data=data, old=old))
    if check:
        for item in plan:
            print(f'same {item["destination"]}')
        return 0
    staged = []
    applied = []
    try:
        for item in plan:
            if item['old'] == item['data']:
                continue
            item['target'].parent.mkdir(exist_ok=True)
            item['temporary'] = temporary_bytes(item['target'], item['data'])
            staged.append(item)
            if item['old'] is not None:
                item['backup'] = temporary_bytes(item['target'], item['old'])
        for item in staged:
            current_policy = json.loads((root / 'adapter-manifest.json').read_text(encoding='utf-8'))['public_projection']
            if current_policy != policy or (root / 'global-rules.md').read_bytes() != source_bytes or any(public_bytes(source_bytes, policy,
                    entry['selected'], entry['approved_hash']) != entry['data'] for entry in plan):
                raise ValueError('source changed during generation')
            for entry in plan:
                target = entry['target']
                expected = entry['data'] if entry in applied else entry['old']
                if target.is_symlink() or target.parent.is_symlink() or (target.read_bytes() if target.exists() else None) != expected:
                    raise ValueError('output changed during generation; preserve it')
            target = item['target']
            if item['old'] is None:
                os.link(item['temporary'], target)  # No-overwrite creation.
            else:
                replace(item['temporary'], target)  # Atomic per-file replacement.
            applied.append(item)
    except Exception:
        failures = []
        for item in reversed(applied):
            target = item['target']
            try:
                if target.is_symlink() or target.read_bytes() != item['data']:
                    raise ValueError('output changed after replacement')
                if item['old'] is None:
                    target.unlink()
                else:
                    os.replace(item['backup'], target)
            except (OSError, ValueError):
                # Keep the exact old bytes if another writer prevents rollback.
                item['retain_backup'] = True
                failures.append(item['destination'])
        if failures:
            raise ValueError('rollback incomplete; preserve .public-rules-* recovery files for: ' + ', '.join(failures))
        raise
    finally:
        for item in staged:
            item['temporary'].unlink(missing_ok=True)
            if 'backup' in item and not item.get('retain_backup'):
                item['backup'].unlink(missing_ok=True)
    for item in plan:
        state = 'same' if item['old'] == item['data'] else 'created' if item['old'] is None else 'upgraded'
        print(f'{state} {item["destination"]}')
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
