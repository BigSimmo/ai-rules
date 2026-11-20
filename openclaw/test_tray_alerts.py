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

    def test_disabled_disconnected_only_is_healthy(self):
        for saved in (False, True, None):
            for connected in (False, True, None):
                with self.subTest(saved=saved, connected=connected):
                    report = {'checks': {'tray_node_mode_enabled': saved},
                              'hosted': {'native_node': connected}}
                    issue = alerts.assess(report).get('tray_node_mode')
                    if saved is True or connected is True:
                        self.assertEqual(issue['state'], 'failed')
                    elif saved is False and connected is False:
                        self.assertIsNone(issue)
                    else:
                        self.assertEqual(issue['state'], 'unverified')

    def test_reconnect_notifies_once_and_observed_disable_recovers(self):
        healthy = {'checks': {'tray_node_mode_enabled': False}, 'hosted': {'native_node': False}}
        reconnected = copy.deepcopy(healthy)
        reconnected['hosted']['native_node'] = True
        issues = {'tray_node_mode': alerts.assess(reconnected)['tray_node_mode']}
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
