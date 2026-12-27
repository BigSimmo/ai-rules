"""Declared repository rule targets; offline validation and bounded synchronization."""
import argparse
import json
import hashlib
import os
import re
from pathlib import Path
import tempfile

REPOSITORIES = ('D:/Repos/Database', 'D:/Repos/Ward-Flow',
                'D:/Repos/Caring-contacts', 'D:/Repos/Communication')
BEGIN = b'<!-- BEGIN:shared-cloud-working-rules -->'
END = b'<!-- END:shared-cloud-working-rules -->'
PROJECT_BEGIN = b'<!-- BEGIN:project-context-and-memory -->'
PROJECT_END = b'<!-- END:project-context-and-memory -->'
CONTEXT_OUTPUT = 'public/shared-context-and-memory.md'
ROOT_BUDGET = 24_000
POINTER_MAX_BYTES = 1024
POINTER_REQUIRED_TOKENS = (b'ai-rules', b'core.md')


def validate_pointer(core):
    """Repository AGENTS.md holds a short pointer to ai-rules core.md, never a full rule copy."""
    body = normal(core)
    if not body.strip():
        raise ValueError('empty public rule source')
    if len(body) > POINTER_MAX_BYTES:
        raise ValueError(f'shared rules block must be a short pointer (<= {POINTER_MAX_BYTES} bytes), not a full copy')
    lower = body.lower()
    if any(token not in lower for token in POINTER_REQUIRED_TOKENS):
        raise ValueError('shared rules block must point to ai-rules core.md')
    return body


def repository_previous_hashes(projection):
    """Reviewed deployment lineage is separate from local-generator rollback."""
    previous = projection.get('approved_repository_previous_outputs_sha256', {})
    if not isinstance(previous, dict) or set(previous) - {CONTEXT_OUTPUT}:
        raise ValueError('invalid reviewed repository prior-output destinations')
    hashes = previous.get(CONTEXT_OUTPUT, [])
    if (not isinstance(hashes, list) or len(hashes) > 64 or
            any(not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value) for value in hashes)):
        raise ValueError('invalid reviewed repository prior-output hashes')
    return list(dict.fromkeys(hashes))


def normal(data):
    return data.replace(b'\r\n', b'\n').rstrip(b'\n')


def memory_parts(data):
    """The shared prefix may have one explicit project-owned addendum, no other tail."""
    lines = data.splitlines(keepends=True)
    starts = [i for i,line in enumerate(lines) if line.rstrip(b'\r\n') == PROJECT_BEGIN]
    ends = [i for i,line in enumerate(lines) if line.rstrip(b'\r\n') == PROJECT_END]
    if not starts and not ends:
        return data, b''
    if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
        raise ValueError('invalid project context addendum markers')
    if not b''.join(lines[starts[0]+1:ends[0]]).strip() or b''.join(lines[ends[0]+1:]).strip():
        raise ValueError('empty project context addendum or unrecognized tail')
    return b''.join(lines[:starts[0]]), b''.join(lines[starts[0]:])


def declared_repositories(manifest, allowed=None):
    allowed = {str(Path(p)).replace('\\', '/').lower() for p in (REPOSITORIES if allowed is None else allowed)}
    entries = manifest.get('repository_targets')
    if not isinstance(entries, list) or not entries:
        raise ValueError('missing declared repository_targets')
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict) or type(entry.get('required')) is not bool or not isinstance(entry.get('path'), str):
            raise ValueError('invalid repository target declaration')
        key = str(Path(entry['path'])).replace('\\', '/').lower()
        if key not in allowed or key in seen:
            raise ValueError('unsupported or duplicate repository target')
        seen.add(key)
    if seen != allowed:
        raise ValueError('every configured repository needs a required/optional declaration')
    return entries


def collect_targets(manifest, core, memory, *, read=lambda p: p.read_bytes(), allowed=None):
    plans, skipped = [], []
    core = validate_pointer(core)
    if not memory.strip():
        raise ValueError('empty public rule source')
    for entry in declared_repositories(manifest, allowed):
        repo = Path(entry['path'])
        if not repo.exists() and not entry['required']:
            skipped.append(str(repo))
            continue
        if not repo.is_dir():
            raise ValueError(f'missing required repository: {repo}')
        for relative, source in [('AGENTS.md', core), ('docs/agents/shared-context-and-memory.md', memory)]:
            target = repo / relative
            if not target.is_file() or target.is_symlink():
                raise ValueError(f'missing or unsupported required target: {target}')
            old = read(target)
            if relative == 'AGENTS.md':
                lines = old.splitlines(keepends=True)
                starts = [i for i, line in enumerate(lines) if line.rstrip(b'\r\n') == BEGIN]
                ends = [i for i, line in enumerate(lines) if line.rstrip(b'\r\n') == END]
                if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
                    raise ValueError(f'missing, repeated or reversed managed markers: {target}')
                body = b''.join(lines[starts[0]+1:ends[0]])
                if not body.strip():
                    raise ValueError(f'empty managed section: {target}')
                wanted = b''.join(lines[:starts[0]+1]) + normal(source) + b'\n' + b''.join(lines[ends[0]:])
            else:
                body, addendum = memory_parts(old)
                projection = manifest.get('public_projection', {})
                previous = repository_previous_hashes(projection)
                immediate = projection.get('approved_previous_outputs_sha256', {}).get(CONTEXT_OUTPUT)
                if immediate:
                    previous.append(immediate)
                # Unknown shared-prefix edits or an unmarked tail belong to their
                # author. Only the reviewed prior public bytes can be upgraded.
                if normal(body) != normal(source) and hashlib.sha256(normal(body) + b'\n').hexdigest() not in previous:
                    raise ValueError(f'unrecognized shared context edits; preserve and review: {target}')
                wanted = source + addendum
            matches = normal(body) == normal(source)
            retained = old if matches else wanted
            if relative == 'AGENTS.md' and len(retained) > ROOT_BUDGET:
                raise ValueError(f'repository root exceeds {ROOT_BUDGET} bytes: {target}')
            plans.append(dict(path=target, old=old, wanted=wanted, matches=matches))
    return plans, skipped


def run(root, check=False, *, allowed=None):
    manifest_path = root / 'adapter-manifest.json'
    manifest_bytes = manifest_path.read_bytes()
    core_path, memory_path = (root / 'public' / name for name in ('shared-working-rules.md', 'shared-context-and-memory.md'))
    core, memory = core_path.read_bytes(), memory_path.read_bytes()
    plans, skipped = collect_targets(json.loads(manifest_bytes), core, memory, allowed=allowed)
    for path in skipped:
        print(f'OPTIONAL ABSENT  {path}')
    for plan in plans:
        target = plan['path']
        if plan['matches']:
            print(f'same             {target}')
        elif check:
            print(f'DIFFERS          {target}')
        else:
            if manifest_path.read_bytes() != manifest_bytes or core_path.read_bytes() != core or memory_path.read_bytes() != memory:
                raise ValueError('repository sources changed during synchronization')
            if target.is_symlink() or target.read_bytes() != plan['old']:
                raise ValueError(f'repository target changed during synchronization: {target}')
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.shared-rules-', delete=False) as temp:
                temporary = Path(temp.name)
                temp.write(plan['wanted'])
            try:
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
            print(f'updated          {target}')
    return int(check and any(not plan['matches'] for plan in plans))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    try:
        raise SystemExit(run(args.root, args.check))
    except (OSError, ValueError, KeyError, UnicodeError) as error:
        print(f'REPOSITORY RULES BLOCKED: {error}')
        raise SystemExit(1)
