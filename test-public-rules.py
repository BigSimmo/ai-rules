import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('public_rules', Path(__file__).with_name('generate-public-rules.py'))
rules = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rules)


class PublicRulesTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.raw = b'private preface\n<!-- BEGIN:global-rules-core -->\nprivate core\n<!-- END:global-rules-core -->\n<!-- BEGIN:global-rules-detail -->\nprivate detail\n<!-- END:global-rules-detail -->\n<!-- BEGIN:global-rules-public -->\n1. Preserve existing work.\n<!-- END:global-rules-public -->\n'
        self.policy = {'schema_version': 1, 'status': 'approved-local-only', 'output': 'public/shared-working-rules.md', 'approved_public_sha256': rules.sha(b'1. Preserve existing work.\n'), 'reviewed_private_sections_sha256': {name: rules.sha(rules.section(self.raw, name)) for name in ('core', 'detail')}}
        self.save()

    def save(self):
        (self.root / 'global-rules.md').write_bytes(self.raw)
        (self.root / 'adapter-manifest.json').write_text(json.dumps({'public_projection': self.policy}), encoding='utf-8')

    def run_projection(self, check=False):
        with contextlib.redirect_stdout(io.StringIO()):
            return rules.run(self.root, check)

    def test_deterministic_and_private_files_unchanged(self):
        originals = {p.name: p.read_bytes() for p in self.root.iterdir()}
        self.run_projection()
        self.assertEqual((self.root / self.policy['output']).read_bytes(), b'1. Preserve existing work.\n')
        self.run_projection(True)
        for name, data in originals.items():
            self.assertEqual((self.root / name).read_bytes(), data)

    def test_check_missing_has_no_writes(self):
        with self.assertRaisesRegex(ValueError, 'missing'):
            self.run_projection(True)
        self.assertFalse((self.root / 'public').exists())

    def test_output_drift_preserved(self):
        self.run_projection()
        output = self.root / self.policy['output']
        output.write_bytes(b'concurrent work')
        for check in (True, False):
            with self.assertRaisesRegex(ValueError, 'output drift'):
                self.run_projection(check)
        self.assertEqual(output.read_bytes(), b'concurrent work')

    def test_private_source_drift(self):
        self.raw = self.raw.replace(b'private core', b'changed core')
        self.save()
        with self.assertRaisesRegex(ValueError, 'core source drift'):
            self.run_projection()

    def test_unreviewed_public_text_rejected(self):
        self.raw = self.raw.replace(b'Preserve existing work', b'Discard existing work')
        self.save()
        with self.assertRaisesRegex(ValueError, 'approved projection'):
            self.run_projection()

    def test_prohibited_patterns_even_with_matching_hash(self):
        for private in ('Josh', 'person@example.com', 'C:/Users/private', 'https://app.notion.com/private', '.codex/memory', 'ghp_abcdefghijklmnop', '01234567-1234-1234-1234-123456789abc'):
            with self.subTest(private=private):
                body = private.encode() + b'\n'
                poisoned = self.raw.replace(b'1. Preserve existing work.\n', body)
                policy = dict(self.policy, approved_public_sha256=rules.sha(body))
                with self.assertRaisesRegex(ValueError, 'prohibited'):
                    rules.public_bytes(poisoned, policy)

    def test_invalid_markers(self):
        reversed_markers = self.raw.replace(b'<!-- BEGIN:global-rules-public -->', b'__BEGIN__').replace(b'<!-- END:global-rules-public -->', b'<!-- BEGIN:global-rules-public -->').replace(b'__BEGIN__', b'<!-- END:global-rules-public -->')
        for raw in (self.raw.replace(b'<!-- END:global-rules-public -->', b''), self.raw + b'<!-- BEGIN:global-rules-public -->\n', reversed_markers):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, 'markers'):
                rules.public_bytes(raw, self.policy)

    def test_empty_section(self):
        with self.assertRaisesRegex(ValueError, 'empty'):
            rules.public_bytes(self.raw.replace(b'1. Preserve existing work.\n', b''), self.policy)

    def test_crlf_normalization_for_public_output(self):
        raw = self.raw.replace(b'1. Preserve existing work.\n', b'1. Preserve existing work.\r\n')
        self.assertEqual(rules.public_bytes(raw, self.policy), b'1. Preserve existing work.\n')

    def test_destination_escape_rejected(self):
        self.policy['output'] = '../outside.md'
        self.save()
        with self.assertRaisesRegex(ValueError, 'destination'):
            self.run_projection()

    def add_reference(self):
        body=b'Supermemory and Basic Memory require confirmed project scope.\n'
        self.raw+=b'<!-- BEGIN:global-rules-cloud -->\n'+body+b'<!-- END:global-rules-cloud -->\n'
        self.policy['references']=[{'section':'cloud','output':'public/shared-context-and-memory.md','approved_sha256':rules.sha(body)}]
        self.save()
        return body

    def test_named_memory_products_are_public_but_private_paths_are_not(self):
        body=self.add_reference()
        self.run_projection()
        self.assertEqual((self.root/'public/shared-context-and-memory.md').read_bytes(),body)
        self.run_projection(True)

    def test_reference_drift_prevents_creating_core(self):
        self.add_reference()
        destination=self.root/'public/shared-context-and-memory.md'
        destination.parent.mkdir()
        destination.write_bytes(b'concurrent owner work')
        with self.assertRaisesRegex(ValueError,'output drift'):
            self.run_projection()
        self.assertFalse((self.root/self.policy['output']).exists())
        self.assertEqual(destination.read_bytes(),b'concurrent owner work')

    def test_reference_escape_rejected(self):
        self.add_reference()
        self.policy['references'][0]['output']='../escape.md'
        self.save()
        with self.assertRaisesRegex(ValueError,'reference destination'):
            self.run_projection()
        self.assertFalse((self.root/'public').exists())

    def test_unapproved_reference_rejected_before_core_write(self):
        self.add_reference()
        self.raw=self.raw.replace(b'confirmed project scope',b'account default scope')
        self.save()
        with self.assertRaisesRegex(ValueError,'approved projection'):
            self.run_projection()
        self.assertFalse((self.root/'public').exists())


if __name__ == '__main__':
    unittest.main()
