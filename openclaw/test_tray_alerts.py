import copy
import json
from pathlib import Path
import tempfile
import unittest

import alerts


class TrayAlerts(unittest.TestCase):
    def test_saved_setting_is_strict_and_handles_unavailable_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'settings.json'
            self.assertIsNone(alerts.collect_tray_node_mode(path))
            for value, expected in [(False, False), (True, True), ('false', None), (0, None), (None, None)]:
                path.write_text(json.dumps({'EnableNodeMode': value}), encoding='utf-8-sig')
                self.assertIs(alerts.collect_tray_node_mode(path), expected)
            for text in ('{', '[]', '{}'):
                path.write_text(text, encoding='utf-8')
                self.assertIsNone(alerts.collect_tray_node_mode(path))

    def test_tray_settings_path_uses_roaming_not_deleted_store_localcache(self):
        path_posix = alerts.TRAY_SETTINGS.as_posix()
        self.assertNotIn('LocalCache/Roaming/OpenClawTray', path_posix)
        self.assertTrue(path_posix.endswith('OpenClawTray/settings.json'))

    def test_disabled_or_mismatched_tray_mode_fails(self):
        for saved in (False, True, None):
            for connected in (False, True, None):
                with self.subTest(saved=saved, connected=connected):
                    report = {'checks': {'tray_node_mode_enabled': saved},
                              'hosted': {'native_node': connected}}
                    issue = alerts.assess(report).get('tray_node_mode')
                    if not isinstance(saved, bool) or not isinstance(connected, bool):
                        self.assertEqual(issue['state'], 'unverified')
                    elif saved is False:
                        self.assertEqual(issue['state'], 'failed')
                        if connected is True:
                            self.assertIn('connected as a node while Node Mode is disabled', issue['detail'])
                        else:
                            self.assertEqual(issue['detail'], 'Windows Tray Node Mode is disabled.')
                    elif connected is False:
                        self.assertEqual(issue['state'], 'failed')
                    else:
                        self.assertIsNone(issue)

    def test_mismatch_notifies_once_and_observed_parity_recovers(self):
        healthy = {'checks': {'tray_node_mode_enabled': True}, 'hosted': {'native_node': True}}
        disconnected = copy.deepcopy(healthy)
        disconnected['hosted']['native_node'] = False
        issues = {'tray_node_mode': alerts.assess(disconnected)['tray_node_mode']}
        self.assertEqual(issues['tray_node_mode']['state'], 'failed')
        first = alerts.plan(issues, {}, now=100)
        self.assertTrue(first['notify'])
        self.assertFalse(alerts.plan(issues, first['next_state'], now=101)['notify'])
        unknown = {'tray_node_mode': {'state': 'unverified'}}
        pending = alerts.plan(unknown, first['next_state'], now=102)
        self.assertEqual(pending['recovered'], [])
        self.assertEqual(pending['next_state']['issues']['tray_node_mode'], 'failed')
        self.assertNotIn('tray_node_mode', alerts.assess(healthy))
        restored = alerts.plan({}, pending['next_state'], now=103)
        self.assertEqual(restored['recovered'], ['tray_node_mode'])
        self.assertTrue(restored['notify'])


if __name__ == '__main__':
    unittest.main()
