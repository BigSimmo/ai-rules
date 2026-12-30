"""Unit tests for unified filter switches (shared-safety/filter_switches.py & tools/filter-switch/filter_switch.py)."""
from __future__ import annotations

import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = pathlib.Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
sys.path.insert(0, str(REPO_ROOT / 'shared-safety'))
sys.path.insert(0, str(HERE))

import filter_switch  # noqa: E402
import filter_switches  # noqa: E402


SPEC_DEFAULTS = {
    'paperclip_privacy_filter': False,
    'paperclip_secret_filter': False,
    'paperclip_upload_scan': False,
    'memory_auto_capture': True,
    'memory_patient_filter': True,
    'documents_cloud_privacy_gate': True,
    'documents_unlabelled_strict': False,
    'documents_colab_filter': False,
    'mail_wa_health_draft_only': True,
    'outbound_secret_filter': True,
}


class FilterSwitchesReaderTests(unittest.TestCase):
    def setUp(self) -> None:
        filter_switches.clear_switches_cache()
        self.tmp = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self.tmp.name) / 'switches.json'

    def tearDown(self) -> None:
        filter_switches.clear_switches_cache()
        self.tmp.cleanup()

    def test_defaults_match_contract(self) -> None:
        self.assertEqual(dict(filter_switches.DEFAULT_SWITCHES), {
            'paperclip_privacy_filter': False,
            'paperclip_secret_filter': False,
            'paperclip_upload_scan': False,
            'memory_auto_capture': True,
            'memory_patient_filter': True,
            'documents_cloud_privacy_gate': True,
            'documents_unlabelled_strict': False,
            'documents_colab_filter': False,
            'mail_wa_health_draft_only': True,
            'outbound_secret_filter': True,
        })
        self.assertEqual(filter_switches.HARDLINE_SWITCHES, frozenset({
            'mail_wa_health_draft_only',
            'outbound_secret_filter',
        }))

    def test_missing_and_malformed_fall_back_safely(self) -> None:
        self.assertEqual(dict(filter_switches.read_switches(self.path)), dict(filter_switches.DEFAULT_SWITCHES))
        self.assertTrue(filter_switches.is_filter_enabled('memory_patient_filter', self.path))
        self.assertFalse(filter_switches.is_filter_enabled('paperclip_privacy_filter', self.path))

        self.path.write_text('{broken json', encoding='utf-8')
        self.assertEqual(dict(filter_switches.read_switches(self.path)), dict(filter_switches.DEFAULT_SWITCHES))

        self.path.write_text(json.dumps({'memory_patient_filter': 'nope', 'paperclip_privacy_filter': True}), encoding='utf-8')
        s = filter_switches.read_switches(self.path)
        self.assertTrue(s['memory_patient_filter'])
        self.assertTrue(s['paperclip_privacy_filter'])

    def test_hard_lines_always_read_true(self) -> None:
        self.path.write_text(json.dumps({'mail_wa_health_draft_only': False, 'outbound_secret_filter': False,
                                         'memory_patient_filter': False}), encoding='utf-8')
        s = filter_switches.read_switches(self.path)
        self.assertTrue(s['mail_wa_health_draft_only'])
        self.assertTrue(s['outbound_secret_filter'])
        self.assertFalse(s['memory_patient_filter'])
        for name in ('mail_wa_health_draft_only', 'outbound_secret_filter'):
            self.assertTrue(filter_switches.is_filter_enabled(name, self.path))
            self.assertTrue(filter_switches.is_filter_enabled(name, self.path, fallback=False))
        self.assertTrue(filter_switches.normalize_switches({'outbound_secret_filter': False})['outbound_secret_filter'])

    def test_hot_reload_without_restart(self) -> None:
        self.path.write_text(json.dumps({'paperclip_privacy_filter': False, 'memory_patient_filter': True}), encoding='utf-8')
        os.utime(self.path, (1_700_000_000, 1_700_000_000))
        self.assertFalse(filter_switches.is_filter_enabled('paperclip_privacy_filter', self.path))
        self.assertTrue(filter_switches.is_filter_enabled('memory_patient_filter', self.path))

        self.path.write_text(json.dumps({'paperclip_privacy_filter': True, 'memory_patient_filter': False}), encoding='utf-8')
        os.utime(self.path, (1_700_000_010, 1_700_000_010))
        self.assertTrue(filter_switches.is_filter_enabled('paperclip_privacy_filter', self.path))
        self.assertFalse(filter_switches.is_filter_enabled('memory_patient_filter', self.path))

        # UTF-8 BOM handled cleanly.
        self.path.write_bytes(b'\xef\xbb\xbf' + json.dumps({'documents_colab_filter': True}).encode('utf-8'))
        os.utime(self.path, (1_700_000_020, 1_700_000_020))
        self.assertTrue(filter_switches.is_filter_enabled('documents_colab_filter', self.path))


class FilterSwitchCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self.tmp.name) / 'switches.json'
        self.old_env = os.environ.get('JOSH_FILTER_SWITCHES_PATH')
        os.environ['JOSH_FILTER_SWITCHES_PATH'] = str(self.path)
        filter_switch.FS.clear_switches_cache()

    def tearDown(self) -> None:
        if self.old_env is None:
            os.environ.pop('JOSH_FILTER_SWITCHES_PATH', None)
        else:
            os.environ['JOSH_FILTER_SWITCHES_PATH'] = self.old_env
        filter_switch.FS.clear_switches_cache()
        self.tmp.cleanup()

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = filter_switch.main(argv)
        return rc, out.getvalue(), err.getvalue()

    def test_status_local_only_when_missing(self) -> None:
        rc, out, _ = self._run(['status', '--local-only'])
        self.assertEqual(rc, 0)
        self.assertIn('Paperclip privacy filter', out)
        self.assertIn('MISSING', out)

    def test_aliases_toggle_and_atomic_readback(self) -> None:
        rc, out, _ = self._run(['on', 'paperclip-all', '--local-only'])
        self.assertEqual(rc, 0)
        self.assertIn('UPDATED', out)
        saved = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertTrue(saved['paperclip_privacy_filter'])
        self.assertTrue(saved['paperclip_secret_filter'])
        self.assertTrue(saved['paperclip_upload_scan'])

        rc, _, _ = self._run(['preset', 'paperclip-off', '--local-only'])
        self.assertEqual(rc, 0)
        saved = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertFalse(saved['paperclip_privacy_filter'])
        self.assertFalse(saved['paperclip_secret_filter'])
        self.assertFalse(saved['paperclip_upload_scan'])
        self.assertTrue(saved['memory_auto_capture'])
        self.assertTrue(saved['outbound_secret_filter'])

    def test_hardline_switches_cannot_be_turned_off(self) -> None:
        for alias in ('wa-mail', 'outbound-secrets', 'mail_wa_health_draft_only', 'outbound_secret_filter'):
            for extra in ([], ['--confirm-hardline']):
                rc, _, err = self._run(['off', alias, '--local-only', *extra])
                self.assertEqual(rc, 2)
                self.assertIn('hard line', err)
                self.assertIn("only changes in code, with Josh's own words", err)
                self.assertFalse(self.path.exists())
        rc, _, err = self._run(['off', 'outbound-secrets', '--confirm-hardline', '--local-only'])
        self.assertIn('no longer unlocks anything', err)

    def test_turning_another_switch_off_keeps_hard_lines_on(self) -> None:
        self.path.write_text(json.dumps({'outbound_secret_filter': False, 'mail_wa_health_draft_only': False}), encoding='utf-8')
        rc, _, _ = self._run(['off', 'memory-filter', '--local-only'])
        self.assertEqual(rc, 0)
        saved = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertFalse(saved['memory_patient_filter'])
        self.assertTrue(saved['outbound_secret_filter'])
        self.assertTrue(saved['mail_wa_health_draft_only'])

    def test_status_shows_hard_lines_locked_on(self) -> None:
        self.path.write_text(json.dumps({'outbound_secret_filter': False}), encoding='utf-8')
        rc, out, _ = self._run(['status', '--local-only'])
        self.assertEqual(rc, 0)
        for label in ('WA Health mail draft-only', 'Outbound secret filter'):
            line = next(ln for ln in out.splitlines() if ln.startswith(label))
            self.assertIn('LOCKED', line)
            self.assertIn(' ON ', line + ' ')
            self.assertNotIn('OFF', line)
        rc, out, _ = self._run(['status', '--local-only', '--json'])
        payload = json.loads(out)
        self.assertEqual(payload['locked'], ['mail_wa_health_draft_only', 'outbound_secret_filter'])
        self.assertTrue(payload['hosts']['PC']['switches']['outbound_secret_filter'])

    def test_presets_josh_default_and_all_on(self) -> None:
        rc, _, _ = self._run(['preset', 'all-on', '--local-only'])
        self.assertEqual(rc, 0)
        saved = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertTrue(all(saved.values()))

        rc, _, _ = self._run(['preset', 'josh-default', '--local-only'])
        self.assertEqual(rc, 0)
        saved = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(saved, dict(filter_switches.DEFAULT_SWITCHES))
        # Exactly the shared filter switch spec (23 Dec 2026), written as a literal so a changed default fails here.
        self.assertEqual(saved, SPEC_DEFAULTS)
        self.assertEqual(list(saved), list(SPEC_DEFAULTS))

    def test_flags_before_the_command_are_kept(self) -> None:
        # A subparser default must not reset --local-only or --json given before the command: a local-only change
        # that silently synced to the cloud hosts would change live servers.
        parser = filter_switch.build_parser()
        for argv in (['--local-only', 'off', 'paperclip'], ['off', 'paperclip', '--local-only'],
                     ['--local-only', 'preset', 'josh-default'], ['--local-only', 'on', 'docs-colab'],
                     ['--local-only', 'status'], ['--local-only']):
            self.assertTrue(parser.parse_args(argv).local_only, argv)
        for argv in (['off', 'paperclip'], ['status'], []):
            self.assertFalse(parser.parse_args(argv).local_only, argv)
        self.assertTrue(parser.parse_args(['--json', 'status']).json)
        self.assertTrue(parser.parse_args(['status', '--json']).json)
        rc, out, _ = self._run(['--local-only', '--json', 'status'])
        self.assertEqual(rc, 0)
        self.assertEqual(list(json.loads(out)['hosts']), ['PC'])

    def test_drift_detection(self) -> None:
        drifted = filter_switch.detect_drift([
            ('PC', 'OK', dict(filter_switches.DEFAULT_SWITCHES)),
            ('VM', 'OK', {**filter_switches.DEFAULT_SWITCHES, 'paperclip_privacy_filter': True}),
            ('Hermes', 'OFFLINE', None),
        ])
        self.assertEqual(drifted, ['paperclip_privacy_filter'])

    def test_invalid_local_file_refused_unless_reset(self) -> None:
        self.path.write_text('{broken json', encoding='utf-8')
        rc, _, err = self._run(['on', 'paperclip', '--local-only'])
        self.assertEqual(rc, 1)
        self.assertIn('--reset', err)
        self.assertEqual(self.path.read_text(encoding='utf-8'), '{broken json')

        rc_preset, _, err_preset = self._run(['preset', 'josh-default', '--local-only'])
        self.assertEqual(rc_preset, 1)
        self.assertIn('--reset', err_preset)

        rc_ok, _, _ = self._run(['preset', 'josh-default', '--local-only', '--reset'])
        self.assertEqual(rc_ok, 0)
        self.assertEqual(json.loads(self.path.read_text(encoding='utf-8')), SPEC_DEFAULTS)

    def test_corrupt_hosts_json_warns_and_rollback_cmd_uses_prior_state(self) -> None:
        hosts_file = pathlib.Path(self.tmp.name) / 'hosts.json'
        hosts_file.write_text('{not json', encoding='utf-8')
        old_hosts = os.environ.get('JOSH_FILTERS_HOSTS_PATH')
        os.environ['JOSH_FILTERS_HOSTS_PATH'] = str(hosts_file)
        try:
            err = io.StringIO()
            with redirect_stderr(err):
                filter_switch.load_remote_hosts()
            self.assertIn('WARNING:', err.getvalue())
        finally:
            if old_hosts is None:
                os.environ.pop('JOSH_FILTERS_HOSTS_PATH', None)
            else:
                os.environ['JOSH_FILTERS_HOSTS_PATH'] = old_hosts

        rb = filter_switch._build_rollback_cmd(
            {**SPEC_DEFAULTS, 'memory_patient_filter': True, 'paperclip_privacy_filter': False},
            {**SPEC_DEFAULTS, 'memory_patient_filter': False, 'paperclip_privacy_filter': True},
        )
        self.assertIn('filters off paperclip', rb)
        self.assertIn('filters on memory-filter', rb)
        self.assertNotIn('--local-only', rb)

    def test_rollback_cmd_preserves_local_only_flag_and_omits_when_remote(self) -> None:
        from unittest import mock
        parser = filter_switch.build_parser()
        prev = {**SPEC_DEFAULTS, 'memory_patient_filter': True, 'paperclip_privacy_filter': False}
        upd = {**SPEC_DEFAULTS, 'memory_patient_filter': False, 'paperclip_privacy_filter': True}

        # local_only=True appends --local-only to every generated restore command and fallback preset.
        rb_local = filter_switch._build_rollback_cmd(prev, upd, local_only=True)
        parts = [p.strip() for p in rb_local.split('&&')]
        self.assertEqual(len(parts), 2)
        self.assertIn('filters off paperclip --local-only', parts)
        self.assertIn('filters on memory-filter --local-only', parts)
        for part in parts:
            argv = part.split()[1:]
            self.assertTrue(parser.parse_args(argv).local_only, part)

        rb_none_local = filter_switch._build_rollback_cmd(None, upd, local_only=True)
        self.assertEqual(rb_none_local, 'filters preset josh-default --local-only')
        self.assertTrue(parser.parse_args(rb_none_local.split()[1:]).local_only)

        rb_noop_local = filter_switch._build_rollback_cmd(prev, prev, local_only=True)
        self.assertEqual(rb_noop_local, 'filters status --local-only')
        self.assertTrue(parser.parse_args(rb_noop_local.split()[1:]).local_only)

        # local_only=False omits --local-only across all forms.
        rb_remote = filter_switch._build_rollback_cmd(prev, upd, local_only=False)
        self.assertNotIn('--local-only', rb_remote)
        self.assertEqual(filter_switch._build_rollback_cmd(None, upd, local_only=False), 'filters preset josh-default')
        self.assertEqual(filter_switch._build_rollback_cmd(prev, prev, local_only=False), 'filters status')

        # An optional protection that is already ON must survive the rollback of a change that did nothing.
        extra_on = {**SPEC_DEFAULTS, 'documents_colab_filter': True}
        self.assertNotIn('preset', filter_switch._build_rollback_cmd(extra_on, dict(extra_on)))

        # End-to-end: _apply_changes threads local_only into _build_rollback_cmd for toggles and presets.
        self.path.write_text(json.dumps(SPEC_DEFAULTS), encoding='utf-8')
        seen: list[tuple[bool, str]] = []
        orig_builder = filter_switch._build_rollback_cmd

        def spy_builder(p, u, local_only=False):
            cmd = orig_builder(p, u, local_only=local_only)
            seen.append((local_only, cmd))
            return cmd

        with mock.patch.object(filter_switch, '_build_rollback_cmd', side_effect=spy_builder):
            rc1, _, _ = self._run(['on', 'paperclip', '--local-only'])
            self.assertEqual(rc1, 0)
            rc2, _, _ = self._run(['preset', 'josh-default', '--local-only'])
            self.assertEqual(rc2, 0)
        self.assertEqual(seen, [
            (True, 'filters off paperclip --local-only'),
            (True, 'filters on paperclip --local-only'),
        ])

    def test_actor_flag_and_remote_mktemp(self) -> None:
        parser = filter_switch.build_parser()
        self.assertEqual(parser.parse_args(['--actor', 'codex', 'off', 'paperclip']).actor, 'codex')
        self.assertEqual(parser.parse_args(['off', 'paperclip', '--actor', 'hermes']).actor, 'hermes')
        self.assertTrue(filter_switch._default_ledger_script().name == 'estate_ledger.py')
        from unittest import mock
        captured = {}
        def fake_run(cmd, **_kw):
            captured['cmd'] = cmd[-1]
            return mock.Mock(returncode=0, stdout=json.dumps(SPEC_DEFAULTS), stderr='')
        with mock.patch.object(filter_switch.subprocess, 'run', fake_run):
            st, msg = filter_switch.sync_remote_state(
                {'host': 'vm', 'path': '/etc/paperclip/filter-switches.json'},
                SPEC_DEFAULTS,
            )
        self.assertEqual((st, msg), ('SYNCED', 'verified'))
        self.assertIn('mktemp ', captured['cmd'])
        self.assertNotIn('.tmp-filter-switch', captured['cmd'])


class PatientFilterSwitchTests(unittest.TestCase):
    """The shared Python filter: the switch file can turn the name and number check off, never the secret check."""

    @classmethod
    def setUpClass(cls) -> None:
        import importlib.util
        spec = importlib.util.spec_from_file_location('ai_rules_patient_filter_switch_test', str(REPO_ROOT / 'patient_filter.py'))
        assert spec and spec.loader
        cls.pf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.pf)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self.tmp.name) / 'switches.json'
        self.old_env = os.environ.get('JOSH_FILTER_SWITCHES_PATH')
        os.environ['JOSH_FILTER_SWITCHES_PATH'] = str(self.path)
        filter_switches.clear_switches_cache()
        if self.pf._SWITCH_MOD is not None:
            self.pf._SWITCH_MOD.clear_switches_cache()

    def tearDown(self) -> None:
        if self.old_env is None:
            os.environ.pop('JOSH_FILTER_SWITCHES_PATH', None)
        else:
            os.environ['JOSH_FILTER_SWITCHES_PATH'] = self.old_env
        if self.pf._SWITCH_MOD is not None:
            self.pf._SWITCH_MOD.clear_switches_cache()
        self.tmp.cleanup()

    SECRET = 'key sk-' + 'A1b2C3d4E5f6G7h8I9j0K1l2M3'

    def test_secret_check_ignores_switch_file_and_switch_state(self) -> None:
        self.path.write_text(json.dumps({'outbound_secret_filter': False, 'memory_patient_filter': False}), encoding='utf-8')
        res = self.pf.check_patient_data(self.SECRET, tier='store_send', switch_name='memory_patient_filter')
        self.assertTrue(res['blocked'], res)
        res = self.pf.check_patient_data(self.SECRET, tier='store_send', switch_state=(False, False))
        self.assertTrue(res['blocked'], res)
        res = self.pf.check_object_patient_data({'a': self.SECRET}, tier='store_send', switch_state=(True, False))
        self.assertTrue(res['blocked'], res)
        # A card number is Josh's own detail: noticed, never blocked (30 Dec 2026).
        res = self.pf.check_patient_data('Card 4111 1111 1111 1111', tier='store_send', switch_state=(False, False))
        self.assertIn('card_number', res['notices'])
        self.assertFalse(res['blocked'])


if __name__ == '__main__':
    unittest.main()
