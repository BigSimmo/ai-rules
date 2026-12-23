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

    def test_hardline_switches_blocked_without_confirm_flag(self) -> None:
        for alias in ('wa-mail', 'outbound-secrets', 'mail_wa_health_draft_only', 'outbound_secret_filter'):
            rc, _, err = self._run(['off', alias, '--local-only'])
            self.assertEqual(rc, 2)
            self.assertIn('--confirm-hardline', err)
            self.assertFalse(self.path.exists())

        rc, _, _ = self._run(['off', 'outbound-secrets', '--confirm-hardline', '--local-only'])
        self.assertEqual(rc, 0)
        saved = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertFalse(saved['outbound_secret_filter'])

    def test_presets_josh_default_and_all_on(self) -> None:
        rc, _, _ = self._run(['preset', 'all-on', '--local-only'])
        self.assertEqual(rc, 0)
        saved = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertTrue(all(saved.values()))

        rc, _, _ = self._run(['preset', 'josh-default', '--local-only'])
        self.assertEqual(rc, 0)
        saved = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(saved, dict(filter_switches.DEFAULT_SWITCHES))

    def test_drift_detection(self) -> None:
        drifted = filter_switch.detect_drift([
            ('PC', 'OK', dict(filter_switches.DEFAULT_SWITCHES)),
            ('VM', 'OK', {**filter_switches.DEFAULT_SWITCHES, 'paperclip_privacy_filter': True}),
            ('Hermes', 'OFFLINE', None),
        ])
        self.assertEqual(drifted, ['paperclip_privacy_filter'])


if __name__ == '__main__':
    unittest.main()
