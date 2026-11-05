import importlib.util
import json
import pathlib
import subprocess
import tempfile
import types
import unittest

spec=importlib.util.spec_from_file_location('diagnose', pathlib.Path(__file__).with_name('diagnose-agent-config.py'))
module=importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class DiagnosticTests(unittest.TestCase):
    def test_profile_and_transport_negative_controls_and_redaction(self):
        with tempfile.TemporaryDirectory() as folder:
            path=pathlib.Path(folder)/'config.toml'
            path.write_text('model="synthetic"\n[mcp_servers.fixture]\ncommand="https://example.invalid/?key=SENTINEL"\n[mcp_servers.fixture.env]\nSECRET="SENTINEL"\n')
            result=module.inspect_config(path,'everyday')
            self.assertEqual([row['id'] for row in result['findings']],['profile-missing','url-used-as-command'])
            self.assertNotIn('SENTINEL',json.dumps(result))
            self.assertFalse(result['native_model_and_effort_observed'])

    def test_supported_profile_does_not_mutate_base(self):
        with tempfile.TemporaryDirectory() as folder:
            path=pathlib.Path(folder)/'config.toml'
            path.write_text('model_reasoning_effort="high"\n[mcp_servers.fixture]\nurl="https://example.invalid"\n')
            path.with_name('everyday.config.toml').write_text('model_reasoning_effort="medium"\n')
            result=module.inspect_config(path,'everyday')
            self.assertEqual(result['findings'],[])
            self.assertEqual(result['requested_base']['model_reasoning_effort'],{'present':True,'type':'string','source':'base'})
            self.assertEqual(result['selected_user_settings']['model_reasoning_effort'],{'present':True,'type':'string','source':'sidecar'})
            self.assertEqual(result['selected_user_settings']['model']['source'],None)

    def test_legacy_table_conflict_cannot_be_called_supported_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            path=pathlib.Path(folder)/'config.toml'
            path.write_text('[profiles.everyday]\nmodel_reasoning_effort="medium"\n')
            path.with_name('everyday.config.toml').write_text('model_reasoning_effort="medium"\n')
            self.assertEqual(module.inspect_config(path,'everyday')['findings'][0]['id'],'legacy-profile-conflict')

    def test_metadata_versions_stay_bound_to_executable(self):
        def fake(args,**kw):
            return types.SimpleNamespace(stdout='codex-cli 1.0' if args[0]=='A' else 'codex-cli 2.0',returncode=0)
        rows=module.binary_versions(['A','B','A'],run=fake)
        self.assertEqual([x['version'] for x in rows],['codex-cli 1.0','codex-cli 2.0'])

    def test_probe_failure_never_prints_raw_error_or_arbitrary_stdout(self):
        def fail(*args,**kw): raise OSError('SENTINEL')
        self.assertNotIn('SENTINEL',json.dumps(module.binary_versions(['A'],run=fail)))
        def noise(*args,**kw):return types.SimpleNamespace(stdout='SENTINEL',returncode=0)
        self.assertIsNone(module.binary_versions(['A'],run=noise)[0]['version'])

    def test_all_dynamic_names_and_values_remain_private(self):
        sentinel='PRIVATE_SENTINEL'
        with tempfile.TemporaryDirectory() as folder:
            path=pathlib.Path(folder)/'config.toml'
            path.write_text('\n'.join([
                *(key+'="'+sentinel+'"' for key in module.SETTING_KEYS),
                '[profiles.'+sentinel+']', 'model="'+sentinel+'"',
                '[mcp_servers.'+sentinel+']', 'command="https://'+sentinel+'"',
                'url="'+sentinel+'"', 'enabled="'+sentinel+'"',
                'enabled_tools=["'+sentinel+'"]', 'env="'+sentinel+'"',
                '[plugins.'+sentinel+']', 'enabled=true',
                '[projects.'+sentinel+']', 'trust_level="'+sentinel+'"',
                '[hooks.state.'+sentinel+']', 'value="'+sentinel+'"']))
            path.with_name(sentinel+'.config.toml').write_text(
                '\n'.join(key+'=["'+sentinel+'"]' for key in module.SETTING_KEYS))
            result=module.inspect_config(path,sentinel)
            self.assertNotIn(sentinel,json.dumps(result))
            self.assertEqual(result['legacy_profile_count'],1)
            self.assertEqual(result['enabled_plugin_count'],1)
            self.assertEqual(result['connectors'][0]['declared_tools']['count'],1)
            self.assertEqual(result['selected_user_settings']['model']['type'],'array')
            self.assertEqual(result['selected_user_settings']['model']['source'],'sidecar')

    def test_malformed_setting_types_never_echo_nested_values(self):
        with tempfile.TemporaryDirectory() as folder:
            path=pathlib.Path(folder)/'config.toml'
            for value in ['["PRIVATE_SENTINEL"]','{PRIVATE_SENTINEL="PRIVATE_SENTINEL"}',
                          '1987-07-05T17:45:00Z','true','7','1.5']:
                path.write_text('\n'.join(key+'='+value for key in module.SETTING_KEYS))
                result=module.inspect_config(path)
                self.assertNotIn('PRIVATE_SENTINEL',json.dumps(result))
                self.assertTrue(result['requested_base']['model']['present'])

    def test_invalid_section_shapes_fail_closed_without_content(self):
        with tempfile.TemporaryDirectory() as folder:
            path=pathlib.Path(folder)/'config.toml'
            for content in ['profiles="PRIVATE_SENTINEL"',
                            'mcp_servers="PRIVATE_SENTINEL"',
                            'plugins="PRIVATE_SENTINEL"',
                            'projects="PRIVATE_SENTINEL"',
                            'hooks="PRIVATE_SENTINEL"',
                            '[hooks]\nstate="PRIVATE_SENTINEL"',
                            '[mcp_servers]\nPRIVATE_SENTINEL="PRIVATE_SENTINEL"',
                            '[plugins]\nPRIVATE_SENTINEL="PRIVATE_SENTINEL"',
                            '[profiles]\nPRIVATE_SENTINEL="PRIVATE_SENTINEL"']:
                path.write_text(content)
                with self.assertRaises(ValueError) as caught:
                    module.inspect_config(path)
                self.assertNotIn('PRIVATE_SENTINEL',str(caught.exception))
                completed=subprocess.run([__import__('sys').executable,'-B',str(module.__file__),
                                          '--config',str(path)],capture_output=True,text=True)
                self.assertEqual(completed.returncode,2)
                self.assertNotIn('PRIVATE_SENTINEL',completed.stdout+completed.stderr)
                self.assertEqual(json.loads(completed.stdout)['state'],'blocked')

    def test_version_prefix_cannot_smuggle_arbitrary_text(self):
        alpha=lambda *args,**kwargs: types.SimpleNamespace(stdout='codex-cli 0.166.0-alpha.6',returncode=0)
        self.assertEqual(module.binary_versions(['A'],run=alpha)[0]['version'],'codex-cli 0.166.0-alpha.6')
        for stdout in ['codex-cli PRIVATE_SENTINEL','codex-cli 1.2 PRIVATE_SENTINEL',
                       'codex-cli 1.2\nPRIVATE_SENTINEL','codex-cli 1.2-private']:
            def fake(*args,**kwargs):
                return types.SimpleNamespace(stdout=stdout,returncode=0)
            result=module.binary_versions(['A'],run=fake)
            self.assertIsNone(result[0]['version'])
            self.assertNotIn('PRIVATE_SENTINEL',json.dumps(result))


if __name__=='__main__':unittest.main()
