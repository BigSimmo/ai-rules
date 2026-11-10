import copy
import tempfile
import unittest
from pathlib import Path

import alerts


class AlertsContract(unittest.TestCase):
    def setUp(self):
        self.report = {'checks': {'gateway_connection': True, 'browser_setting': True,
                                 'native_node': True, 'browser_node': False,
                                 'local_execution': True}}

    def test_failure_and_missing_feature_evidence_are_separate(self):
        issues = alerts.assess(self.report)
        self.assertEqual(issues['browser_node']['state'], 'failed')
        self.assertEqual(issues['supermemory_runtime']['state'], 'unverified')
        self.assertEqual(issues['automatic_skill_application']['state'], 'unverified')
        self.assertNotIn('gateway_connection', issues)

    def test_intentionally_disabled_optional_proxy_is_never_an_outage(self):
        self.report['checks'].pop('browser_setting')
        self.report['checks']['browser_node'] = True
        self.report['observations'] = {'native_browser_proxy_enabled': False}
        self.assertEqual(set(alerts.assess(self.report)),
                         {'supermemory_runtime', 'automatic_skill_application'})

    def test_repeat_is_quiet_and_recovery_needs_observed_success(self):
        issues = alerts.assess(self.report)
        first = alerts.plan(issues, {}, now=100)
        self.assertTrue(first['notify'])
        self.assertFalse(alerts.plan(issues, first['next_state'], now=101)['notify'])
        report = copy.deepcopy(self.report)
        report['checks']['browser_node'] = True
        recovered = alerts.plan(alerts.assess(report), first['next_state'], now=102)
        self.assertIn('browser_node', recovered['recovered'])
        self.assertTrue(recovered['notify'])
        missing = copy.deepcopy(self.report)
        missing['checks'].pop('browser_node')
        unknown = alerts.plan(alerts.assess(missing), first['next_state'], now=102)
        self.assertNotIn('browser_node', unknown['recovered'])

    def test_unresolved_issue_reminds_after_one_day(self):
        issues = alerts.assess(self.report)
        first = alerts.plan(issues, {}, now=100)
        self.assertTrue(alerts.plan(issues, first['next_state'], now=86500)['notify'])

    def test_failed_delivery_never_acknowledges_or_hides_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'state.json'
            sent = []
            def unavailable(title, body):
                sent.append(body)
                raise RuntimeError('private error never returned')
            result = alerts.run(self.report, path, unavailable, now=100)
            self.assertEqual(result['delivery'], 'failed')
            self.assertFalse(path.exists())
            self.assertNotIn('private error', str(result))
            result = alerts.run(self.report, path, unavailable, now=101)
            self.assertEqual(len(sent), 2)

    def test_real_delivery_contract_deduplicates_and_sends_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'state.json'
            sent = []
            def delivery(title, body):
                sent.append((title, body))
                return True
            self.assertEqual(alerts.run(self.report, path, delivery, now=100)['delivery'], 'acknowledged')
            self.assertEqual(alerts.run(self.report, path, delivery, now=101)['delivery'], 'quiet')
            self.report['checks']['browser_node'] = True
            self.assertEqual(alerts.run(self.report, path, delivery, now=102)['delivery'], 'acknowledged')
            self.assertEqual(len(sent), 2)
            self.assertIn('Recovered', sent[-1][1])

    def test_corrupt_state_is_visible_without_leaking_content(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'state.json'
            path.write_text('{private-broken-state')
            result = alerts.run(self.report, path, lambda *a: True, now=100)
            self.assertIn('alert_state', result['issues'])
            self.assertNotIn('private-broken-state', str(result))


if __name__ == '__main__':
    unittest.main()
