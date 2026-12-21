"""Synthetic isolated fixtures only; never sync actual repositories."""
import contextlib
import io
import json
import hashlib
from pathlib import Path
import tempfile
import unittest
from repository_rule_targets import run, BEGIN, END, PROJECT_BEGIN, PROJECT_END, POINTER_MAX_BYTES


class RepositoryRulesTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.repo = self.root/'synthetic-repo'
        self.repo.mkdir()
        (self.repo/'docs/agents').mkdir(parents=True)
        (self.root/'public').mkdir()
        self.core = b'# Shared working rules\n\nSee ai-rules core.md for shared rules.\n'
        self.memory = b'synthetic context guidance\n'
        self.agents = b'owner prefix\n'+BEGIN+b'\n'+self.core+END+b'\nowner suffix\n'
        (self.root/'public/shared-working-rules.md').write_bytes(self.core)
        (self.root/'public/shared-context-and-memory.md').write_bytes(self.memory)
        (self.repo/'AGENTS.md').write_bytes(self.agents)
        (self.repo/'docs/agents/shared-context-and-memory.md').write_bytes(self.memory)
        self.manifest = {'repository_targets':[{'path':str(self.repo),'required':True}]}
        self.save()

    def save(self):
        (self.root/'adapter-manifest.json').write_text(json.dumps(self.manifest))

    def check(self, check=True):
        with contextlib.redirect_stdout(io.StringIO()):
            return run(self.root, check, allowed=[self.repo])

    def test_equal(self):
        self.assertEqual(self.check(), 0)

    def test_missing_each_required_file(self):
        for target in [self.repo/'AGENTS.md', self.repo/'docs/agents/shared-context-and-memory.md']:
            data=target.read_bytes()
            target.unlink()
            with self.assertRaisesRegex(ValueError,'required target'):
                self.check()
            target.write_bytes(data)

    def test_invalid_marker_shapes_preserve_file(self):
        target=self.repo/'AGENTS.md'
        for data in [b'owner prose', BEGIN+b'\nbody\n', END+b'\nbody\n'+BEGIN, self.agents+BEGIN,
                     BEGIN+b'\n'+END+b'\n']:
            target.write_bytes(data)
            for check in (True,False):
                with self.assertRaisesRegex(ValueError,'markers|empty'):
                    self.check(check)
            self.assertEqual(target.read_bytes(),data)

    def test_declared_optional_absent_is_explicit(self):
        missing=self.root/'uninstalled'
        self.manifest['repository_targets']=[{'path':str(missing),'required':False}]
        self.save()
        output=io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(run(self.root,True,allowed=[missing]),0)
        self.assertIn('OPTIONAL ABSENT',output.getvalue())
        self.manifest['repository_targets'][0]['required']=True
        self.save()
        with self.assertRaisesRegex(ValueError,'required repository'):
            run(self.root,True,allowed=[missing])

    def test_missing_or_duplicate_declarations_fail(self):
        for entries in [[], self.manifest['repository_targets']*2]:
            self.manifest['repository_targets']=entries
            self.save()
            with self.assertRaisesRegex(ValueError,'declared|duplicate'):
                self.check()

    def test_update_preserves_owner_content(self):
        target=self.repo/'AGENTS.md'
        target.write_bytes(self.agents.replace(self.core,b'old rules\n'))
        self.assertEqual(self.check(),1)
        self.assertEqual(self.check(False),0)
        self.assertEqual(target.read_bytes(),self.agents)
        self.assertEqual(self.check(),0)

    def test_missing_second_target_prevents_first_update(self):
        target=self.repo/'AGENTS.md'
        old=self.agents.replace(self.core,b'old rules\n')
        target.write_bytes(old)
        (self.repo/'docs/agents/shared-context-and-memory.md').unlink()
        with self.assertRaisesRegex(ValueError,'required target'):
            self.check(False)
        self.assertEqual(target.read_bytes(),old)

    def test_project_addendum_is_preserved(self):
        target=self.repo/'docs/agents/shared-context-and-memory.md'
        addendum=PROJECT_BEGIN+b'\nProject-owned offline guidance.\n'+PROJECT_END+b'\n'
        target.write_bytes(self.memory+addendum)
        self.assertEqual(self.check(),0)
        self.assertEqual(self.check(False),0)
        self.assertEqual(target.read_bytes(),self.memory+addendum)

    def test_project_addendum_survives_reviewed_prefix_upgrade(self):
        target=self.repo/'docs/agents/shared-context-and-memory.md'
        addendum=PROJECT_BEGIN+b'\nProject-owned offline guidance.\n'+PROJECT_END+b'\n'
        old=b'older synthetic context\n'
        target.write_bytes(old+addendum)
        self.manifest['public_projection']={'approved_previous_outputs_sha256':{'public/shared-context-and-memory.md':hashlib.sha256(old).hexdigest()}}
        self.save()
        self.assertEqual(self.check(),1)
        self.assertEqual(self.check(False),0)
        self.assertEqual(target.read_bytes(),self.memory+addendum)

    def test_unrecognized_memory_edits_and_bad_addenda_preserved(self):
        target=self.repo/'docs/agents/shared-context-and-memory.md'
        for data in [self.memory+b'unmarked tail', b'unknown shared content\n',
                     self.memory+PROJECT_BEGIN+b'\nbody\n',
                     self.memory+PROJECT_END+b'\nbody\n'+PROJECT_BEGIN,
                     self.memory+PROJECT_BEGIN+b'\n'+PROJECT_END,
                     self.memory+PROJECT_BEGIN+b'\nbody\n'+PROJECT_END+b'\nextra tail']:
            target.write_bytes(data)
            with self.assertRaisesRegex(ValueError,'edits|markers|empty|tail'):
                self.check(False)
            self.assertEqual(target.read_bytes(),data)

    def test_multiple_reviewed_deployed_versions_and_unknown_edit(self):
        target = self.repo/'docs/agents/shared-context-and-memory.md'
        older, prior = b'older approved deployment\n', b'prior approved deployment\n'
        self.manifest['public_projection'] = {
            'approved_previous_outputs_sha256': {'public/shared-context-and-memory.md': hashlib.sha256(prior).hexdigest()},
            'approved_repository_previous_outputs_sha256': {'public/shared-context-and-memory.md': [hashlib.sha256(older).hexdigest()]},
        }
        self.save()
        addendum = PROJECT_BEGIN+b'\nOwned local instructions.\n'+PROJECT_END+b'\n'
        for old in [older, prior]:
            target.write_bytes(old+addendum)
            self.assertEqual(self.check(), 1)
            self.assertEqual(self.check(False), 0)
            self.assertEqual(target.read_bytes(), self.memory+addendum)
        target.write_bytes(b'unknown owner edit\n'+addendum)
        with self.assertRaisesRegex(ValueError, 'unrecognized'):
            self.check(False)
        self.assertEqual(target.read_bytes(), b'unknown owner edit\n'+addendum)

    def test_invalid_repository_lineage_fails_closed(self):
        for invalid in [[], {'../escape': []}, {'public/shared-context-and-memory.md': 'not-a-list'},
                        {'public/shared-context-and-memory.md': ['not-a-hash']}]:
            self.manifest['public_projection'] = {'approved_repository_previous_outputs_sha256': invalid}
            self.save()
            with self.assertRaisesRegex(ValueError, 'prior-output'):
                self.check(False)

    def test_replaces_legacy_full_copy_with_short_pointer_preserving_markers(self):
        target = self.repo / 'AGENTS.md'
        legacy = b'# Shared working rules\n\n' + (b'1. Legacy copied rule text.\n' * 120)
        target.write_bytes(b'owner prefix\n' + BEGIN + b'\n' + legacy + END + b'\nowner suffix\n')
        self.assertEqual(self.check(True), 1)
        self.assertEqual(self.check(False), 0)
        self.assertEqual(target.read_bytes(), self.agents)
        self.assertEqual(self.check(True), 0)

    def test_rejects_full_copy_or_non_pointer_source(self):
        target = self.repo / 'AGENTS.md'
        before = target.read_bytes()
        for bad, pattern in [
            (b'# Shared working rules\n\nSee ai-rules core.md.\n' + (b'x' * POINTER_MAX_BYTES), 'short pointer'),
            (b'synthetic rules without target reference\n', 'point to ai-rules core.md'),
        ]:
            (self.root / 'public/shared-working-rules.md').write_bytes(bad)
            for check in (True, False):
                with self.assertRaisesRegex(ValueError, pattern):
                    self.check(check)
            self.assertEqual(target.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
