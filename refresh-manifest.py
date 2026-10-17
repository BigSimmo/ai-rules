"""Record reviewed rule changes in adapter-manifest.json. This is a SIGN-OFF step, not verification.

check-rules-freshness.py compares files with the hashes recorded here, so refreshing the hashes makes
that check pass by construction. Run this only AFTER the change has been reviewed, and never present
a freshness pass that follows a refresh as independent proof. The real checks are sync.sh --check,
test-public-rules.py and test-agent-setup-e2e.mjs.

  python refresh-manifest.py                          list what would change; write nothing
  python refresh-manifest.py --write --reviewed "why" record new hashes with the reviewer's note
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
from pathlib import Path
from repository_rule_targets import CONTEXT_OUTPUT, repository_previous_hashes

ROOT = Path('C:/Users/joshs/ai-rules')


def sha_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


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
    parser.add_argument('--write', action='store_true')
    parser.add_argument('--reviewed', default='')
    parser.add_argument('--private-change-reviewed', action='store_true')
    parser.add_argument('--public-reviewed', action='store_true')
    args = parser.parse_args()
    if args.write and not args.reviewed.strip():
        parser.error('--write needs --reviewed "what was reviewed, by whom"')

    manifest_path = ROOT / 'adapter-manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    pub = load_public_module()
    raw_master = (ROOT / 'global-rules.md').read_bytes()
    changes = []

    def put(container, key, value, label):
        if container.get(key) != value:
            changes.append(f'{label}: {str(container.get(key))[:12]} -> {str(value)[:12]}')
            container[key] = value

    master = manifest['source_master']
    put(master, 'sha256', sha_file(ROOT / 'global-rules.md'), 'source_master.sha256')
    put(master, 'core_sha256', sha_file(ROOT / 'core.md'), 'source_master.core_sha256')
    put(master, 'detail_sha256', sha_file(ROOT / 'working-rules.md'), 'source_master.detail_sha256')
    # Adapter block/version/loading fields belong to their dated receipts.
    # A source-hash registration is not fresh installation or native-loading proof;
    # keep those observations intact and record current source identity above.
    for item in manifest['tracked_files']:
        if Path(item['path']).is_file():
            put(item, 'sha256', sha_file(item['path']), item['path'])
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
        manifest_path.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
        print(f'Wrote {len(recorded)} recorded change(s).')


if __name__ == '__main__':
    main()
