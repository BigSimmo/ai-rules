"""Offline native fixtures, retained in TEMP for recovery inspection; no skill execution."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import skill_install as w


@unittest.skipUnless(os.name == 'nt', 'native Windows publication tests')
class InstallTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='skill-install-test-'))
        self.source, self.parent, self.scratch = [self.root / x for x in ('source', 'skills', 'scratch')]
        for p in (self.source, self.parent, self.scratch):
            p.mkdir()
        self.target = self.parent / 'synthetic-skill'
        self.data = {'SKILL.md': b'---\nname: synthetic-skill\ndescription: Synthetic fixture only\n---\n',
                     'scripts/helper.py': b'# synthetic; never executed\n',
                     'references/example.md': b'synthetic reference\n'}
        self.write_source()

    def write_source(self):
        for rel, data in self.data.items():
            p = self.source / rel
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(data)
        self.expected = {rel: {'sha256': w.digest(data), 'size': len(data)} for rel, data in self.data.items()}

    def install(self, **kwargs):
        return w.install(self.source, self.target, self.scratch, self.expected,
                         'synthetic-owner', kwargs.pop('ownership_check', lambda: None), **kwargs)

    def events(self):
        return [json.loads(line) for p in self.scratch.glob('transaction-*.jsonl')
                for line in p.read_text(encoding='utf-8').splitlines()]

    def junction(self, link, target):
        command = f'"{os.environ["COMSPEC"]}" /d /c mklink /J "{link}" "{target}"'
        r = subprocess.run(command, capture_output=True, text=True, timeout=20)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)

    def test_success_publishes_entrypoint_only_after_complete_support(self):
        def inspect(target):
            self.assertFalse((target / 'SKILL.md').exists())
            self.assertEqual(set(self.data) - {'SKILL.md'},
                             {p.relative_to(target).as_posix() for p in target.rglob('*') if p.is_file()})
            for rel in self.data.keys() - {'SKILL.md'}:
                self.assertEqual(self.data[rel], (target / rel).read_bytes())
        result = self.install(before_marker=inspect)
        self.assertEqual('published-known-files-verified', result['state'])
        self.assertFalse(result['directory_membership_excluded'])
        self.assertEqual('known-files-verified', self.events()[-1]['state'])
        for rel, data in self.data.items():
            self.assertEqual(data, (self.target / rel).read_bytes())
            self.assertEqual(data, (self.source / rel).read_bytes())

    def test_source_and_support_bytes_cannot_change_at_publication(self):
        def attack(target):
            for p in [self.source / x for x in self.data] + [target / 'scripts/helper.py']:
                with self.assertRaises(PermissionError):
                    p.write_bytes(b'unreviewed\n')
        self.install(before_publish=attack)

    def test_published_marker_and_support_remain_locked(self):
        def attack(target):
            for rel in self.data:
                with self.assertRaises(PermissionError):
                    (target / rel).write_bytes(b'unreviewed\n')
        self.install(after_publish=attack)

    def test_existing_target_even_empty_is_never_taken_over(self):
        self.target.mkdir()
        before = self.target.stat().st_ino
        with self.assertRaises(FileExistsError):
            self.install()
        self.assertEqual(before, self.target.stat().st_ino)
        self.assertEqual([], list(self.scratch.iterdir()))

    def test_target_race_preserves_other_owner_files(self):
        calls = []
        def owner():
            calls.append(True)
            if len(calls) == 2:
                self.target.mkdir()
                (self.target / 'sentinel').write_bytes(b'other owner')
        with self.assertRaises(FileExistsError):
            self.install(ownership_check=owner)
        self.assertEqual(b'other owner', (self.target / 'sentinel').read_bytes())

    def test_native_file_publication_cannot_overwrite_racing_marker(self):
        native = w.publish_file_no_replace
        def race(stream, target):
            target.write_bytes(b'other owner marker')
            return native(stream, target)
        with patch.object(w, 'publish_file_no_replace', side_effect=race):
            with self.assertRaises(FileExistsError):
                self.install()
        self.assertEqual(b'other owner marker', (self.target / 'SKILL.md').read_bytes())
        self.assertFalse(self.events()[-1]['published'])
        self.assertTrue(self.events()[-1]['root_entrypoint_present'])

    def test_interruption_retains_undiscoverable_partial_and_receipt(self):
        def interrupt(target):
            raise RuntimeError('synthetic interruption')
        with self.assertRaisesRegex(RuntimeError, 'synthetic interruption'):
            self.install(before_marker=interrupt)
        self.assertFalse((self.target / 'SKILL.md').exists())
        self.assertTrue((self.target / 'scripts/helper.py').exists())
        self.assertEqual('incomplete-before-publication', self.events()[-1]['state'])
        self.assertFalse(self.events()[-1]['root_entrypoint_present'])
        with self.assertRaises(FileExistsError):
            self.install()

    def test_after_publication_failure_is_reported_honestly_without_cleanup(self):
        def interrupt(target):
            raise RuntimeError('synthetic post-publication interruption')
        with self.assertRaisesRegex(RuntimeError, 'post-publication'):
            self.install(after_publish=interrupt)
        self.assertTrue((self.target / 'SKILL.md').exists())
        self.assertEqual('failed-after-publication', self.events()[-1]['state'])
        self.assertTrue(self.events()[-1]['published'])

    def test_new_owner_before_publication_stops_without_entrypoint(self):
        calls = []
        def owner():
            calls.append(True)
            if len(calls) == 3:
                raise w.Rejected('ownership changed')
        with self.assertRaisesRegex(w.Rejected, 'ownership changed'):
            self.install(ownership_check=owner)
        self.assertFalse((self.target / 'SKILL.md').exists())

    def test_unexpected_file_just_before_publication_is_rejected(self):
        with self.assertRaisesRegex(w.Rejected, 'unexpected file'):
            self.install(before_publish=lambda t: (t / 'extra').write_bytes(b'unknown\n'))
        self.assertFalse((self.target / 'SKILL.md').exists())

    def test_late_uncoordinated_insertion_cannot_be_reported_as_success(self):
        native = w.publish_file_no_replace
        def race(stream, target):
            (target.parent / 'extra').write_bytes(b'unknown\n')
            return native(stream, target)
        with patch.object(w, 'publish_file_no_replace', side_effect=race):
            with self.assertRaisesRegex(w.Rejected, 'unexpected file'):
                self.install()
        self.assertEqual('failed-after-publication', self.events()[-1]['state'])
        self.assertTrue(self.events()[-1]['published'])

    def test_destination_directory_identity_is_pinned(self):
        def attack(target):
            with self.assertRaises(PermissionError):
                target.rename(self.root / 'substituted')
            with self.assertRaises(PermissionError):
                (target / 'scripts').rename(target / 'substituted')
        self.install(before_marker=attack)

    def test_bad_hash_and_oversized_source_do_not_create_target(self):
        self.expected['SKILL.md']['sha256'] = '0' * 64
        with self.assertRaisesRegex(w.Rejected, 'hash/size mismatch'):
            self.install()
        self.assertFalse(self.target.exists())
        self.write_source()
        (self.source / 'SKILL.md').write_bytes(self.data['SKILL.md'] + b'extra\n')
        with self.assertRaisesRegex(w.Rejected, 'hash/size mismatch'):
            self.install()
        self.assertFalse(self.target.exists())

    def test_unexpected_source_file_is_rejected(self):
        (self.source / 'extra').write_bytes(b'unknown\n')
        with self.assertRaisesRegex(w.Rejected, 'unexpected file'):
            self.install()
        self.assertFalse(self.target.exists())

    def test_source_set_change_at_checkpoint_is_rejected(self):
        with self.assertRaisesRegex(w.Rejected, 'unexpected file'):
            self.install(before_marker=lambda _: (self.source / 'extra').write_bytes(b'unknown\n'))
        self.assertFalse((self.target / 'SKILL.md').exists())

    def test_bad_frontmatter_is_rejected_before_any_target_write(self):
        self.data['SKILL.md'] = b'---\nname: different-skill\ndescription: Fixture\n---\n'
        self.write_source()
        with self.assertRaisesRegex(w.Rejected, 'frontmatter'):
            self.install()
        self.assertFalse(self.target.exists())

    def test_case_alias_and_nested_entrypoint_are_rejected(self):
        for rel in ('skill.md', 'nested/SKILL.md'):
            expected = dict(self.expected, **{rel: self.expected['SKILL.md']})
            with self.assertRaisesRegex(w.Rejected, 'case alias|nested discovery'):
                w.install(self.source, self.target, self.scratch, expected, 'owner', lambda: None)
        self.assertFalse(self.target.exists())

    def test_path_escapes_ads_and_reserved_names_are_rejected(self):
        for rel in ('../escape', '/escape', 'C:/escape', 'a\\escape', 'a/../escape',
                    'file:stream', 'CON', 'a/NUL.txt', 'trailing.', 'trailing ', 'control\nfile'):
            with self.subTest(rel=rel), self.assertRaises(w.Rejected):
                w.relative(rel)

    def test_scopes_cannot_overlap(self):
        with self.assertRaisesRegex(w.Rejected, 'overlap'):
            w.install(self.source, self.target, self.source / 'scratch', self.expected, 'owner', lambda: None)

    def test_cli_cannot_install_without_live_ownership_integration(self):
        args = [sys.executable, '-B', str(Path(w.__file__))]
        r = subprocess.run(args, capture_output=True, text=True, timeout=20)
        self.assertEqual(2, r.returncode)
        self.assertIn('no writes made', r.stderr)
        self.assertFalse(self.target.exists())
        self.assertEqual([], list(self.scratch.iterdir()))

    def test_cli_reports_unproven_guarantees_without_writes(self):
        r = subprocess.run([sys.executable, '-B', str(Path(w.__file__)), '--inspect-contract'],
                           capture_output=True, text=True, timeout=20)
        self.assertEqual(0, r.returncode)
        result = json.loads(r.stdout)
        self.assertEqual(0, result['writes'])
        self.assertFalse(result['live_ownership_integrated'])
        self.assertFalse(result['directory_membership_excluded'])
        self.assertFalse(self.target.exists())

    def test_insertion_after_last_scan_is_explicitly_outside_guarantee(self):
        original = w.opened
        def race(path, *args, **kwargs):
            if path == self.target / 'SKILL.md':
                (self.target / 'late-extra').write_bytes(b'uncoordinated\n')
            return original(path, *args, **kwargs)
        with patch.object(w, 'opened', side_effect=race):
            result = self.install()
        self.assertTrue((self.target / 'late-extra').exists())
        self.assertEqual('published-known-files-verified', result['state'])
        self.assertFalse(result['directory_membership_excluded'])

    def test_live_coordinator_reservation_drives_install_and_is_retained(self):
        record = self.root / 'coordinator.json'
        with w.CoordinatedOwner(record, self.target, 'synthetic-owner') as owner:
            result = self.install(ownership_check=owner.check)
            owner.check()
        self.assertEqual('published-known-files-verified', result['state'])
        data = json.loads(record.read_text(encoding='utf-8'))
        self.assertEqual('synthetic-owner', data['owner'])
        self.assertEqual(os.path.normcase(str(self.target)), data['target'])
        with self.assertRaisesRegex(w.Rejected, 'not held'):
            owner.check()

    def test_coordinator_blocks_competing_owner_independently_of_scratch(self):
        record = self.root / 'coordinator.json'
        other_scratch = self.root / 'other-scratch'
        other_scratch.mkdir()
        with w.CoordinatedOwner(record, self.target, 'first-owner') as first:
            with self.assertRaises(FileExistsError):
                with w.CoordinatedOwner(record, self.target, 'second-owner'):
                    self.fail('competing owner acquired the same coordinator record')
            first.check()
        self.assertEqual('first-owner', json.loads(record.read_text())['owner'])
        self.assertEqual([], list(other_scratch.iterdir()))

    def test_coordinator_record_bytes_and_identity_are_locked(self):
        record = self.root / 'coordinator.json'
        with w.CoordinatedOwner(record, self.target, 'synthetic-owner') as owner:
            with self.assertRaises(PermissionError):
                record.write_bytes(b'different owner\n')
            with self.assertRaises(PermissionError):
                record.rename(self.root / 'other-owner.json')
            owner.check()

    def test_coordinator_rejects_unbounded_owner_and_in_target_record(self):
        with self.assertRaisesRegex(w.Rejected, 'bounded coordinator'):
            w.CoordinatedOwner(self.root / 'coordinator.json', self.target, '')
        with self.assertRaisesRegex(w.Rejected, 'outside'):
            w.CoordinatedOwner(self.target / 'owner.json', self.target, 'owner')

    def test_native_junction_source_is_rejected(self):
        link = self.root / 'source-junction'
        self.junction(link, self.source)
        with self.assertRaisesRegex(w.Rejected, 'reparse'):
            w.install(link, self.target, self.scratch, self.expected, 'owner', lambda: None)

    def test_native_junction_destination_parent_is_rejected(self):
        link = self.root / 'target-junction'
        self.junction(link, self.parent)
        with self.assertRaisesRegex(w.Rejected, 'reparse'):
            w.install(self.source, link / 'synthetic-skill', self.scratch, self.expected, 'owner', lambda: None)

    def test_native_junction_nested_source_is_rejected(self):
        other = self.root / 'other'
        other.mkdir()
        (other / 'helper.py').write_bytes(self.data['scripts/helper.py'])
        link = self.source / 'nested-junction'
        self.junction(link, other)
        expected = dict(self.expected, **{'nested-junction/helper.py': self.expected['scripts/helper.py']})
        with self.assertRaisesRegex(w.Rejected, 'reparse'):
            w.install(self.source, self.target, self.scratch, expected, 'owner', lambda: None)


if __name__ == '__main__':
    unittest.main()
