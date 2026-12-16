"""Record reviewed rule changes in adapter-manifest.json. This is a SIGN-OFF step, not verification.

check-rules-freshness.py compares files with the hashes recorded here, so refreshing the hashes makes
that check pass by construction. Run this only AFTER the change has been reviewed, and never present
a freshness pass that follows a refresh as independent proof. The real checks are sync.sh --check,
test-public-rules.py and test-agent-setup-e2e.mjs.

  python refresh-manifest.py                          list what would change; write nothing
  python refresh-manifest.py --check                   verify checkout hashes; write nothing
  python refresh-manifest.py --write --reviewed "why" record new hashes with the reviewer's note
      --path <exact-file>           repeat to register only reviewed files; other rows stay unchanged
      [--private-change-reviewed]   also accept private core/detail drift as reviewed against the
                                    public projection (the public text was checked and needs no change)
      [--public-reviewed]           also accept a changed public/cloud section as reviewed

Replaces the one-off update_manifest.py that lived in an Antigravity scratch folder (2026-10-14),
which also wrote verification claims into the manifest. This script records hashes and the note only.
"""
import argparse
import datetime
import hashlib
import importlib.util
import json
import sys
from pathlib import Path, PureWindowsPath
from repository_rule_targets import CONTEXT_OUTPUT, repository_previous_hashes

# The manifest records paths in the live rules folder. ROOT is wherever this script runs from, so a
# branch worktree can register its own reviewed files; live-folder paths are mapped onto ROOT.
LIVE = Path('C:/Users/joshs/ai-rules')
ROOT = Path(__file__).resolve().parent


def local(path):
    value = Path(path)
    if not value.is_absolute() and PureWindowsPath(path).is_absolute():
        mapped = checkout_path(path)
        if mapped is not None:
            return mapped
    if not value.is_absolute():
        return ROOT / value
    try:
        return ROOT / value.relative_to(LIVE)
    except ValueError:
        return value


def checkout_path(path):
    """Map declared checkout paths without reading installed or repository copies."""
    windows = PureWindowsPath(path)
    native = Path(path)
    if native.is_absolute() and native.is_relative_to(ROOT):
        candidate = native
    elif windows.anchor:
        try:
            candidate = ROOT / windows.relative_to(PureWindowsPath(LIVE))
        except ValueError:
            return None
    else:
        candidate = ROOT.joinpath(*windows.parts)
    if '..' in candidate.relative_to(ROOT).parts or not candidate.resolve().is_relative_to(ROOT):
        raise ValueError(f'Checkout manifest path escapes the rules folder: {path}')
    return candidate


def sha_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def path_key(path):
    value = local(path)
    return str(value.resolve()).casefold() if sys.platform == 'win32' else str(value.resolve())


def load_public_module():
    spec = importlib.util.spec_from_file_location('public_rules', ROOT / 'generate-public-rules.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def reviewed_output_upgrades(root, projection, desired):
    """Bind an approved upgrade to known old bytes, never to an unknown edited output."""
    previous = dict(projection.get('approved_previous_outputs_sha256', {}))
    for destination, old_hash, new_hash in desired:
        if destination not in ('public/shared-working-rules.md', 'public/shared-context-and-memory.md'):
            raise ValueError('Unexpected public output destination')
        target = root / destination
        if target.is_symlink() or target.parent.is_symlink():
            raise ValueError('Public output symlinks are unsupported')
        if old_hash == new_hash or not target.exists():
            continue
        actual = sha_file(target)
        if actual not in (old_hash, new_hash):
            raise ValueError('Public output has unreviewed edits; preserve it before approving an upgrade')
        if actual == old_hash:
            previous[destination] = old_hash
    return previous


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    parser.add_argument('--reviewed', default='')
    parser.add_argument('--private-change-reviewed', action='store_true')
    parser.add_argument('--public-reviewed', action='store_true')
    parser.add_argument('--path', action='append', dest='paths',
                        help='Exact reviewed file, relative to the rules folder or absolute; repeat as needed')
    args = parser.parse_args()
    if args.check and (args.paths or args.reviewed or args.private_change_reviewed or args.public_reviewed):
        parser.error('--check verifies the checkout without sign-off or path options')
    if args.write and not args.reviewed.strip():
        parser.error('--write needs --reviewed "what was reviewed, by whom"')

    manifest_path = ROOT / 'adapter-manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    source_files = {'sha256': ROOT / 'global-rules.md', 'core_sha256': ROOT / 'core.md',
                    'detail_sha256': ROOT / 'working-rules.md'}
    selected = {path_key(value) for value in args.paths} if args.paths else None
    if selected is not None:
        known = {path_key(item['path']) for item in manifest['tracked_files']}
        known.update(path_key(value) for value in source_files.values())
        unknown = selected - known
        if unknown:
            parser.error('--path must name an exact declared source/tracked file: ' + ', '.join(sorted(unknown)))
        if (args.private_change_reviewed or args.public_reviewed) and path_key(source_files['sha256']) not in selected:
            parser.error('Reviewing public/private source sections also requires --path global-rules.md')

    def owns(path):
        return selected is None or path_key(path) in selected

    pub = load_public_module()
    raw_master = (ROOT / 'global-rules.md').read_bytes()
    changes = []

    def put(container, key, value, label):
        if container.get(key) != value:
            changes.append(f'{label}: {str(container.get(key))[:12]} -> {str(value)[:12]}')
            container[key] = value

    master = manifest['source_master']
    for key, source in source_files.items():
        if owns(source):
            put(master, key, sha_file(source), 'source_master.' + key)
    # Adapter block/version/loading fields belong to their dated receipts.
    # A source-hash registration is not fresh installation or native-loading proof;
    # keep those observations intact and record current source identity above.
    for item in manifest['tracked_files']:
        if not owns(item['path']):
            continue
        tracked_path = checkout_path(item['path']) if args.check else local(item['path'])
        if tracked_path is None:
            continue
        if tracked_path.is_file():
            put(item, 'sha256', sha_file(tracked_path), item['path'])
        else:
            changes.append(f"MISSING tracked file {item['path']} (left as recorded)")

    projection = manifest['public_projection']
    private_now = {'core': pub.sha(pub.section(raw_master, 'core')), 'detail': pub.sha(pub.section(raw_master, 'detail'))}
    if projection['reviewed_private_sections_sha256'] != private_now:
        if args.private_change_reviewed:
            put(projection, 'reviewed_private_sections_sha256', private_now, 'public_projection.reviewed_private_sections')
        else:
            changes.append('PENDING private core/detail drift: review the public projection, then pass --private-change-reviewed')
    def output_hash(section):
        return pub.sha(pub.section(raw_master, section).decode('utf-8').replace('\r\n', '\n').strip('\n').encode('utf-8') + b'\n')
    public_now = output_hash('public')
    cloud_now = output_hash('cloud')
    refs = projection.get('references') or []
    public_changed = projection['approved_public_sha256'] != public_now or (refs and refs[0].get('approved_sha256') != cloud_now)
    if public_changed:
        if args.public_reviewed:
            desired = [(projection['output'], projection['approved_public_sha256'], public_now)]
            desired += [(ref['output'], ref['approved_sha256'], cloud_now) for ref in refs]
            previous = reviewed_output_upgrades(ROOT, projection, desired)
            put(projection, 'approved_previous_outputs_sha256', previous, 'public_projection.approved_previous_outputs')
            # Repositories may still run an older reviewed projection after more
            # than one local generation. Retain exact approved deployment lineage;
            # never enroll arbitrary bytes from a repository or current output.
            repository_previous = repository_previous_hashes(projection)
            for destination, old_hash, new_hash in desired:
                if destination == CONTEXT_OUTPUT and old_hash != new_hash and old_hash not in repository_previous:
                    repository_previous.append(old_hash)
            candidate = {CONTEXT_OUTPUT: repository_previous}
            repository_previous_hashes({'approved_repository_previous_outputs_sha256': candidate})
            put(projection, 'approved_repository_previous_outputs_sha256', candidate, 'public_projection.approved_repository_previous_outputs')
            put(projection, 'approved_public_sha256', public_now, 'public_projection.approved_public_sha256')
            if refs:
                put(refs[0], 'approved_sha256', cloud_now, 'public_projection.references[0].approved_sha256')
        else:
            changes.append('PENDING public/cloud section changed: review it, then pass --public-reviewed (repos then need sync.sh --repos and their own PRs)')

    for line in changes:
        print(line)
    if not changes:
        print('No changes: the manifest already matches the files.')
    if args.check:
        return int(bool(changes))
    if not args.write:
        print('(dry run: nothing written)')
        return
    recorded = [c for c in changes if not c.startswith(('PENDING', 'MISSING'))]
    if recorded:
        now = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        manifest['last_updated'] = now[:10]
        manifest['last_manifest_refresh'] = {
            'utc': now,
            'reviewed': args.reviewed.strip(),
            'recorded_changes': recorded,
            'note': 'Sign-off of reviewed changes. A freshness pass after this refresh is not independent verification.',
        }
        manifest_path.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8', newline='\n')
        print(f'Wrote {len(recorded)} recorded change(s).')


if __name__ == '__main__':
    sys.exit(main())
