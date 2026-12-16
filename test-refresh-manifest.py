"""Offline regression cases for scoped manifest sign-off; synthetic files only."""
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('refresh_manifest', Path(__file__).with_name('refresh-manifest.py'))
refresh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(refresh)


class ScopedRefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sha = lambda value: hashlib.sha256(value).hexdigest()
        self.sections = {name: (name + ' fixture').encode() for name in ('core', 'detail', 'public', 'cloud')}
        self.pub = types.SimpleNamespace(sha=self.sha, section=lambda raw, name: self.sections[name])
        for name in ('global-rules.md', 'core.md', 'working-rules.md', 'selected.txt', 'other.txt'):
            (self.root / name).write_text('current synthetic ' + name, encoding='utf-8')
        self.original = {
            'source_master': {'sha256': 'old-master', 'core_sha256': 'old-core', 'detail_sha256': 'old-detail'},
            'tracked_files': [{'path': str(self.root / name), 'sha256': 'unreviewed-' + name}
                              for name in ('selected.txt', 'other.txt')],
            'public_projection': {
                'reviewed_private_sections_sha256': {name: self.sha(self.sections[name]) for name in ('core', 'detail')},
                'output': 'public/shared-working-rules.md',
                'approved_public_sha256': self.sha(self.sections['public'] + b'\n'),
                'references': [{'output': 'public/shared-context-and-memory.md',
                                'approved_sha256': self.sha(self.sections['cloud'] + b'\n')}],
            },
        }
        self.manifest = self.root / 'adapter-manifest.json'
        self.manifest.write_text(json.dumps(self.original), encoding='utf-8')

    def run_refresh(self, *args):
        with patch.object(refresh, 'ROOT', self.root), patch.object(refresh, 'load_public_module', return_value=self.pub), \
                patch.object(sys, 'argv', ['refresh-manifest.py', *args]), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            refresh.main()
        return json.loads(self.manifest.read_text(encoding='utf-8'))

    def test_windows_checkout_row_is_owned_by_relative_selector(self):
        fixture = json.loads(self.manifest.read_text(encoding='utf-8'))
        fixture['tracked_files'][0]['path'] = r'C:\Users\joshs\ai-rules\selected.txt'
        self.manifest.write_text(json.dumps(fixture), encoding='utf-8')
        result = self.run_refresh('--write', '--reviewed', 'synthetic scoped file', '--path', 'selected.txt')
        self.assertEqual(result['tracked_files'][0]['sha256'], self.sha((self.root / 'selected.txt').read_bytes()))
        self.assertEqual(result['tracked_files'][1], fixture['tracked_files'][1])

    def test_scoped_write_preserves_other_dirty_row_and_source_identity(self):
        result = self.run_refresh('--write', '--reviewed', 'synthetic owned file', '--path', 'selected.txt')
        self.assertEqual(result['tracked_files'][0]['sha256'], self.sha((self.root / 'selected.txt').read_bytes()))
        self.assertEqual(result['tracked_files'][1], self.original['tracked_files'][1])
        self.assertEqual(result['source_master'], self.original['source_master'])
        self.assertNotIn(b'\r\n', self.manifest.read_bytes(), 'sign-off must retain repository LF line endings')

    def test_master_selection_does_not_adopt_generated_or_unselected_rows(self):
        result = self.run_refresh('--write', '--reviewed', 'synthetic master', '--path', 'global-rules.md',
                                  '--private-change-reviewed')
        self.assertEqual(result['source_master']['sha256'], self.sha((self.root / 'global-rules.md').read_bytes()))
        self.assertEqual(result['source_master']['core_sha256'], 'old-core')
        self.assertEqual(result['source_master']['detail_sha256'], 'old-detail')
        self.assertEqual(result['tracked_files'], self.original['tracked_files'])

    def test_unknown_selector_refuses_before_manifest_write(self):
        before = self.manifest.read_bytes()
        with self.assertRaises(SystemExit) as caught:
            self.run_refresh('--write', '--reviewed', 'synthetic', '--path', 'undeclared.txt')
        self.assertEqual(caught.exception.code, 2)
        self.assertEqual(self.manifest.read_bytes(), before)

    def test_section_review_requires_owned_master(self):
        before = self.manifest.read_bytes()
        for flag in ('--private-change-reviewed', '--public-reviewed'):
            with self.assertRaises(SystemExit):
                self.run_refresh('--write', '--reviewed', 'synthetic', '--path', 'selected.txt', flag)
            self.assertEqual(self.manifest.read_bytes(), before)

    def test_absolute_selector_matches_exact_file(self):
        result = self.run_refresh('--write', '--reviewed', 'synthetic', '--path', str(self.root / 'selected.txt'))
        self.assertNotEqual(result['tracked_files'][0], self.original['tracked_files'][0])
        self.assertEqual(result['tracked_files'][1], self.original['tracked_files'][1])

    def test_scoped_dry_run_does_not_write(self):
        before = self.manifest.read_bytes()
        self.run_refresh('--path', 'selected.txt')
        self.assertEqual(self.manifest.read_bytes(), before)

    def test_relative_declared_row_uses_rules_root_not_process_directory(self):
        self.original['tracked_files'][0]['path'] = 'selected.txt'
        self.manifest.write_text(json.dumps(self.original), encoding='utf-8')
        result = self.run_refresh('--write', '--reviewed', 'synthetic relative row', '--path', 'selected.txt')
        self.assertEqual(result['tracked_files'][0]['sha256'], self.sha((self.root / 'selected.txt').read_bytes()))
        self.assertEqual(result['tracked_files'][1], self.original['tracked_files'][1])


if __name__ == '__main__':
    unittest.main()
