import unittest

import health


class HealthContract(unittest.TestCase):
    def test_local_credentials_cannot_follow_a_redirect(self):
        with self.assertRaises(ValueError):
            health.LocalOnlyRedirects().redirect_request(None, None, 302, '', {}, 'https://example.invalid')

    def api(self, name, arguments=None):
        if name == 'app.status':
            return {'connectionStatus': 'Connected', 'nodeConnected': True}
        if name == 'app.settings.get':
            return True
        if name == 'app.nodes':
            return [
                {'NodeId': health.NATIVE_NODE, 'IsOnline': True, 'Capabilities': ['system', 'browser']},
                {'NodeId': health.BROWSER_NODE, 'IsOnline': True, 'Capabilities': ['browser']},
            ]
        if name == 'system.run':
            self.assertEqual(arguments['command'][-1], 'echo OPENCLAW_HEALTH_OK')
            return {'exitCode': 0, 'stdout': 'OPENCLAW_HEALTH_OK\r\n', 'timedOut': False, 'success': True}
        raise AssertionError(name)

    def test_real_execution_is_required_even_when_every_status_is_green(self):
        def broken(name, arguments=None):
            if name == 'system.run':
                return {'exitCode': 1, 'stdout': '', 'timedOut': False, 'success': False}
            return self.api(name, arguments)
        result = health.collect_checks(broken)
        self.assertFalse(result['ok'])
        self.assertFalse(result['checks']['local_execution'])

    def test_offline_expected_browser_node_cannot_be_replaced_by_another_node(self):
        def wrong_node(name, arguments=None):
            value = self.api(name, arguments)
            if name == 'app.nodes':
                value[1]['NodeId'] = 'different-node'
            return value
        result = health.collect_checks(wrong_node)
        self.assertFalse(result['ok'])
        self.assertFalse(result['checks']['browser_node'])

    def test_unavailable_api_returns_only_fixed_failure_categories(self):
        def unavailable(*args):
            raise RuntimeError('synthetic private detail must not be returned')
        result = health.collect_checks(unavailable)
        self.assertFalse(result['ok'])
        self.assertNotIn('synthetic private detail', str(result))

    def test_success_is_explicit_about_browser_action_boundary(self):
        result = health.collect_checks(self.api)
        self.assertTrue(result['ok'])
        self.assertEqual(result['browser_action'], 'not_exercised')

    def test_disabled_optional_desktop_proxy_does_not_fail_a_healthy_helper(self):
        def disabled(name, arguments=None):
            return False if name == 'app.settings.get' else self.api(name, arguments)
        result = health.collect_checks(disabled)
        self.assertTrue(result['ok'])
        self.assertIs(result['observations']['native_browser_proxy_enabled'], False)
        self.assertNotIn('browser_setting', result['checks'])

    def test_optional_proxy_read_failure_is_reported_as_unknown(self):
        def unreadable(name, arguments=None):
            if name == 'app.settings.get':
                raise RuntimeError('unavailable')
            return self.api(name, arguments)
        result = health.collect_checks(unreadable)
        self.assertTrue(result['ok'])
        self.assertIsNone(result['observations']['native_browser_proxy_enabled'])


if __name__ == '__main__':
    unittest.main()
