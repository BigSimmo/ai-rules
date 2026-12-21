import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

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

    def prepare_upgrade(self, reference=False):
        if reference:
            self.add_reference()
        self.run_projection()
        outputs = [self.policy['output']] + [r['output'] for r in self.policy.get('references', [])]
        originals = {name: (self.root/name).read_bytes() for name in outputs}
        self.policy['approved_previous_outputs_sha256'] = {name:rules.sha(data) for name,data in originals.items()}
        self.raw = self.raw.replace(b'Preserve existing work', b'Preserve current work').replace(b'confirmed project scope', b'explicit project scope')
        self.policy['approved_public_sha256'] = rules.sha(b'1. Preserve current work.\n')
        if reference:
            self.policy['references'][0]['approved_sha256'] = rules.sha(b'Supermemory and Basic Memory require explicit project scope.\n')
        self.save()
        return originals

    def test_reviewed_old_output_upgrades_and_check_reports_pending(self):
        self.prepare_upgrade(True)
        with self.assertRaisesRegex(ValueError, 'upgrade pending'):
            self.run_projection(True)
        self.run_projection()
        self.run_projection(True)
        self.assertIn(b'current work', (self.root/self.policy['output']).read_bytes())

    def test_old_output_without_reviewed_hash_is_preserved(self):
        originals = self.prepare_upgrade()
        self.policy.pop('approved_previous_outputs_sha256')
        self.save()
        with self.assertRaisesRegex(ValueError, 'output drift'):
            self.run_projection()
        self.assertEqual((self.root/self.policy['output']).read_bytes(), originals[self.policy['output']])

    def test_concurrent_output_drift_during_staging_preserved(self):
        self.prepare_upgrade()
        original = rules.temporary_bytes
        def change_output(target, data):
            result = original(target, data)
            target.write_bytes(b'synthetic concurrent work')
            return result
        with patch.object(rules, 'temporary_bytes', change_output), self.assertRaisesRegex(ValueError, 'output changed'):
            self.run_projection()
        self.assertEqual((self.root/self.policy['output']).read_bytes(), b'synthetic concurrent work')

    def test_source_drift_during_staging_preserved(self):
        originals = self.prepare_upgrade()
        original = rules.temporary_bytes
        def change_source(target, data):
            result = original(target, data)
            (self.root/'global-rules.md').write_bytes(self.raw + b'<!-- changed -->')
            self.policy['status'] = 'unapproved'
            self.save()
            return result
        with patch.object(rules, 'temporary_bytes', change_source), self.assertRaisesRegex(ValueError, 'source changed'):
            self.run_projection()
        self.assertEqual((self.root/self.policy['output']).read_bytes(), originals[self.policy['output']])

    def test_second_replacement_failure_rolls_back_first(self):
        originals = self.prepare_upgrade(True)
        count = 0
        def fail_second(source, destination):
            nonlocal count
            count += 1
            if count == 2:
                raise OSError('synthetic second replacement failure')
            rules.os.replace(source, destination)
        with self.assertRaisesRegex(OSError, 'synthetic second'):
            rules.run(self.root, replace=fail_second)
        for name, data in originals.items():
            self.assertEqual((self.root/name).read_bytes(), data)
        self.assertEqual(list((self.root/'public').glob('.public-rules-*')), [])

    def test_unexpected_edit_is_not_approved_old_output(self):
        self.prepare_upgrade()
        target = self.root/self.policy['output']
        target.write_bytes(b'synthetic owner edit')
        with self.assertRaisesRegex(ValueError, 'output drift'):
            self.run_projection()
        self.assertEqual(target.read_bytes(), b'synthetic owner edit')

    def test_prior_hash_allowlist_cannot_escape_destinations(self):
        self.prepare_upgrade()
        self.policy['approved_previous_outputs_sha256']['../other.md'] = 'a'*64
        self.save()
        with self.assertRaisesRegex(ValueError, 'prior-output'):
            self.run_projection()

    def test_rollback_preserves_later_edit_and_retains_recovery(self):
        originals = self.prepare_upgrade(True)
        count = 0
        def fail_second_with_later_edit(source, destination):
            nonlocal count
            count += 1
            if count == 2:
                (self.root/self.policy['output']).write_bytes(b'synthetic later owner edit')
                raise OSError('synthetic failure')
            rules.os.replace(source, destination)
        with self.assertRaisesRegex(ValueError, 'rollback incomplete'):
            rules.run(self.root, replace=fail_second_with_later_edit)
        self.assertEqual((self.root/self.policy['output']).read_bytes(), b'synthetic later owner edit')
        recovery = list((self.root/'public').glob('.public-rules-*'))
        self.assertEqual(len(recovery), 1)
        self.assertEqual(recovery[0].read_bytes(), originals[self.policy['output']])


class MaintenanceUpgradeTests(unittest.TestCase):
    def test_real_refresh_retains_repository_lineage_across_two_local_upgrades(self):
        import shutil
        from repository_rule_targets import collect_targets, BEGIN, END
        spec = importlib.util.spec_from_file_location('refresh', Path(__file__).with_name('refresh-manifest.py'))
        refresh = importlib.util.module_from_spec(spec); spec.loader.exec_module(refresh)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); (root/'public').mkdir()
            shutil.copyfile(Path(__file__).with_name('generate-public-rules.py'), root/'generate-public-rules.py')
            core = b'synthetic private core\n'; detail = b'synthetic private detail\n'
            public = b'synthetic pointer to ai-rules core.md\n'
            original, middle, latest = b'approved original context\n', b'approved middle context\n', b'approved latest context\n'
            def source(context):
                return b''.join(b'<!-- BEGIN:global-rules-'+name.encode()+b' -->\n'+body+b'<!-- END:global-rules-'+name.encode()+b' -->\n'
                                for name,body in [('core',core),('detail',detail),('public',public),('cloud',context)])
            (root/'core.md').write_bytes(core); (root/'working-rules.md').write_bytes(detail)
            (root/'public/shared-working-rules.md').write_bytes(public)
            (root/'public/shared-context-and-memory.md').write_bytes(original)
            manifest = {'source_master': {}, 'tracked_files': [], 'public_projection': {
                'schema_version': 1, 'status':'approved-local-only', 'output':'public/shared-working-rules.md',
                'approved_public_sha256':rules.sha(public),
                'reviewed_private_sections_sha256':{'core':rules.sha(core),'detail':rules.sha(detail)},
                'references':[{'section':'cloud','output':'public/shared-context-and-memory.md','approved_sha256':rules.sha(original)}]}}
            (root/'adapter-manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
            for context in [middle, latest]:
                (root/'global-rules.md').write_bytes(source(context))
                with patch.object(refresh,'ROOT',root), patch('sys.argv',['refresh-manifest.py','--write','--reviewed','synthetic review','--public-reviewed']), contextlib.redirect_stdout(io.StringIO()):
                    refresh.main()
                    rules.run(root)
            manifest=json.loads((root/'adapter-manifest.json').read_text(encoding='utf-8'))
            repo=root/'synthetic-repo'; (repo/'docs/agents').mkdir(parents=True)
            (repo/'AGENTS.md').write_bytes(BEGIN+b'\n'+public+END+b'\n')
            target=repo/'docs/agents/shared-context-and-memory.md'; target.write_bytes(original)
            manifest['repository_targets']=[{'path':str(repo),'required':True}]
            plans,_=collect_targets(manifest,public,latest,allowed=[repo])
            self.assertEqual(plans[1]['wanted'],latest)
            self.assertEqual(manifest['public_projection']['approved_repository_previous_outputs_sha256']['public/shared-context-and-memory.md'], [rules.sha(original),rules.sha(middle)])
            target.write_bytes(b'unknown owner edit\n')
            with self.assertRaisesRegex(ValueError,'unrecognized'):
                collect_targets(manifest,public,latest,allowed=[repo])

    def test_supported_refresh_binds_known_old_output_and_generator_upgrades(self):
        spec = importlib.util.spec_from_file_location('refresh', Path(__file__).with_name('refresh-manifest.py'))
        refresh = importlib.util.module_from_spec(spec); spec.loader.exec_module(refresh)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); (root/'public').mkdir()
            old = b'known old public bytes\n'; new = b'reviewed new public bytes\n'
            target = root/'public/shared-working-rules.md'; target.write_bytes(old)
            previous = refresh.reviewed_output_upgrades(root, {}, [('public/shared-working-rules.md', rules.sha(old), rules.sha(new))])
            self.assertEqual(previous, {'public/shared-working-rules.md': rules.sha(old)})
            raw = b''
            for name, body in [('core', b'synthetic core\n'), ('detail', b'synthetic detail\n'), ('public', new)]:
                raw += b'<!-- BEGIN:global-rules-' + name.encode() + b' -->\n' + body + b'<!-- END:global-rules-' + name.encode() + b' -->\n'
            policy = {'schema_version':1, 'status':'approved-local-only', 'output':'public/shared-working-rules.md',
                      'approved_public_sha256':rules.sha(new), 'approved_previous_outputs_sha256':previous,
                      'reviewed_private_sections_sha256':{name:rules.sha(rules.section(raw,name)) for name in ['core','detail']}}
            (root/'global-rules.md').write_bytes(raw)
            (root/'adapter-manifest.json').write_text(json.dumps({'public_projection':policy}))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(rules.run(root), 0)
            self.assertEqual(target.read_bytes(), new)
            # A subsequent version must bind the newer installed bytes, not the stale older hash.
            target.write_bytes(new)
            later = refresh.reviewed_output_upgrades(root, {'approved_previous_outputs_sha256':previous}, [('public/shared-working-rules.md', rules.sha(new), rules.sha(b'later'))])
            self.assertEqual(later['public/shared-working-rules.md'], rules.sha(new))
            target.write_bytes(b'unreviewed owner edit')
            with self.assertRaisesRegex(ValueError, 'unreviewed edits'):
                refresh.reviewed_output_upgrades(root, {}, [('public/shared-working-rules.md', rules.sha(new), rules.sha(b'later'))])

    def test_refresh_does_not_rewrite_missing_or_already_current_outputs(self):
        spec = importlib.util.spec_from_file_location('refresh', Path(__file__).with_name('refresh-manifest.py'))
        refresh = importlib.util.module_from_spec(spec); spec.loader.exec_module(refresh)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); (root/'public').mkdir()
            desired=[('public/shared-working-rules.md',rules.sha(b'old'),rules.sha(b'new'))]
            self.assertEqual(refresh.reviewed_output_upgrades(root,{},desired),{})
            (root/'public/shared-working-rules.md').write_bytes(b'new')
            self.assertEqual(refresh.reviewed_output_upgrades(root,{},desired),{})
            with self.assertRaisesRegex(ValueError,'Unexpected'):
                refresh.reviewed_output_upgrades(root,{},[('../outside',rules.sha(b'old'),rules.sha(b'new'))])


class MaintenanceEvidenceTests(unittest.TestCase):
    def test_source_refresh_preserves_dated_loading_evidence(self):
        import copy
        import shutil
        spec = importlib.util.spec_from_file_location('refresh', Path(__file__).with_name('refresh-manifest.py'))
        refresh = importlib.util.module_from_spec(spec); spec.loader.exec_module(refresh)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copyfile(Path(__file__).with_name('generate-public-rules.py'), root/'generate-public-rules.py')
            sections = dict(core=b'current synthetic core\n', detail=b'current synthetic detail\n',
                            public=b'public fixture\n', cloud=b'context fixture\n')
            (root/'global-rules.md').write_bytes(b''.join(
                b'<!-- BEGIN:global-rules-'+key.encode()+b' -->\n'+value+
                b'<!-- END:global-rules-'+key.encode()+b' -->\n' for key,value in sections.items()))
            (root/'core.md').write_bytes(sections['core']); (root/'working-rules.md').write_bytes(sections['detail'])
            entry = root/'synthetic-entry.md'; entry.write_bytes(b'changed current entry\n')
            historical = 'a'*64
            manifest = {'source_master': {}, 'tracked_files': [{'path':str(entry),'sha256':historical}],
                'adapters': [{'client':'synthetic client','id':'synthetic-client','managed_block_marker':'josh-rules-core',
                              'shared_block_sha256':historical,'last_verified':'2000-01-01T00:00:00Z'}],
                'project_entry_points': [{'project':'synthetic','path':str(entry),'sha256':historical,
                                         'loading_proof':'Historical fixture loading observation','status':'historical'}],
                'public_projection': {'schema_version':1,'status':'approved-local-only',
                    'output':'public/shared-working-rules.md','approved_public_sha256':rules.sha(sections['public']),
                    'reviewed_private_sections_sha256':{key:rules.sha(sections[key]) for key in ['core','detail']},
                    'references':[{'section':'cloud','output':'public/shared-context-and-memory.md',
                                   'approved_sha256':rules.sha(sections['cloud'])}]}}
            before = copy.deepcopy(manifest)
            path = root/'adapter-manifest.json'; path.write_text(json.dumps(manifest))
            with patch.object(refresh,'ROOT',root), patch('sys.argv',['refresh-manifest.py','--write','--reviewed','synthetic source registration']), contextlib.redirect_stdout(io.StringIO()):
                refresh.main()
            after = json.loads(path.read_text())
            self.assertEqual(after['source_master']['core_sha256'],rules.sha(sections['core']))
            self.assertEqual(after['tracked_files'][0]['sha256'],rules.sha(entry.read_bytes()))
            self.assertEqual(after['project_entry_points'],before['project_entry_points'])
            self.assertEqual(after['adapters'],before['adapters'])


if __name__ == '__main__':
    unittest.main()
