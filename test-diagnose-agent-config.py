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
            self.assertEqual(result['requested_base']['model_reasoning_effort'],'high')
            self.assertEqual(result['selected_user_values']['model_reasoning_effort'],'medium')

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


if __name__=='__main__':unittest.main()
