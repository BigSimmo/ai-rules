import io
import json
import subprocess
import unittest
from unittest.mock import patch

import health


class FakeResponse(io.BytesIO):
    def __init__(self, status, body):
        super().__init__(body)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeOpener:
    def __init__(self, status, body):
        self.status = status
        self.body = body

    def open(self, request, timeout=None):
        return FakeResponse(self.status, self.body)


class HealthContract(unittest.TestCase):
    def test_local_credentials_cannot_follow_a_redirect(self):
        with self.assertRaises(ValueError):
            health.LocalOnlyRedirects().redirect_request(None, None, 302, '', {}, 'https://example.invalid')

    def test_relay_health_requires_exact_marker(self):
        self.assertTrue(health.collect_gateway_connection(FakeOpener(200, health.RELAY_MARKER)))
        self.assertFalse(health.collect_gateway_connection(FakeOpener(200, b'wrong-marker\n')))
        self.assertFalse(health.collect_gateway_connection(FakeOpener(503, health.RELAY_MARKER)))

    def test_phone_health_requires_all_four_checks_true(self):
        good = subprocess.CompletedProcess([], 0, stdout=json.dumps({
            'local': True, 'private_route': True, 'tailnet_http': True, 'tailnet_ws': True}))
        degraded = subprocess.CompletedProcess([], 0, stdout=json.dumps({
            'local': True, 'private_route': True, 'tailnet_http': True, 'tailnet_ws': False}))
        self.assertTrue(health.collect_phone_health(lambda *a, **kw: good))
        self.assertFalse(health.collect_phone_health(lambda *a, **kw: degraded))
        self.assertFalse(health.collect_phone_health(lambda *a, **kw: subprocess.CompletedProcess([], 1, stdout='')))

    def test_browser_node_health_parses_bounded_json(self):
        ok = subprocess.CompletedProcess([], 0, stdout=json.dumps({'browser_node': True, 'local_execution': True}))
        no_exec = subprocess.CompletedProcess([], 0, stdout=json.dumps({'browser_node': True, 'local_execution': False}))
        self.assertEqual(health.collect_browser_node_health(runner=lambda *a, **kw: ok), (True, True))
        self.assertEqual(health.collect_browser_node_health(runner=lambda *a, **kw: no_exec), (False, False))
        no_exec.returncode = 1
        self.assertEqual(health.collect_browser_node_health(runner=lambda *a, **kw: no_exec), (True, False))
        no_exec.returncode = 2
        self.assertEqual(health.collect_browser_node_health(runner=lambda *a, **kw: no_exec), (False, False))
        disconnected = subprocess.CompletedProcess([], 0, stdout=json.dumps({'browser_node': False, 'local_execution': True}))
        self.assertEqual(health.collect_browser_node_health(runner=lambda *a, **kw: disconnected), (False, False))
        ok.returncode = 1
        self.assertEqual(health.collect_browser_node_health(runner=lambda *a, **kw: ok), (False, False))
        self.assertEqual(health.collect_browser_node_health(runner=lambda *a, **kw: subprocess.CompletedProcess([], 1, stdout='')), (False, False))

    def test_real_execution_is_required_even_when_relay_and_phone_are_green(self):
        result = health.collect_checks(relay_fn=lambda: True, phone_fn=lambda: True, node_fn=lambda: (True, False))
        self.assertFalse(result['ok'])
        self.assertFalse(result['checks']['local_execution'])
        self.assertFalse(result['observations']['native_dispatch_checked'])

    def test_unavailable_check_never_leaks_exception_details(self):
        def broken():
            raise RuntimeError('synthetic private detail must not be returned')
        with patch('health.build_opener', side_effect=broken):
            self.assertFalse(health.collect_gateway_connection())
        self.assertFalse(health.collect_phone_health(lambda *a, **kw: broken()))
        self.assertEqual(health.collect_browser_node_health(runner=lambda *a, **kw: broken()), (False, False))

    def test_failed_invocation_does_not_claim_execution(self):
        for node in ((False, False), (True, False)):
            result = health.collect_checks(lambda: False, lambda: False, lambda: node)
            self.assertEqual(result['cloud_originated_request'], 'not_exercised')
            self.assertEqual(result['pc_originated_gateway_round_trip'], 'unverified')

    def test_success_is_explicit_about_browser_action_boundary(self):
        result = health.collect_checks(relay_fn=lambda: True, phone_fn=lambda: True, node_fn=lambda: (True, True))
        self.assertTrue(result['ok'])
        self.assertEqual(result['browser_action'], 'not_exercised')
        self.assertEqual(result['cloud_originated_request'], 'not_exercised')
        self.assertEqual(result['pc_originated_gateway_round_trip'], 'exercised_via_node_invoke')


    def test_pc_exec_mode_reads_only_the_mode_field(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'openclaw.json'
            for body, expected in (('{"tools":{"exec":{"mode":"full"}},"token":"x"}', True),
                                   ('{"tools":{"exec":{"mode":"ask"}}}', False),
                                   ('{"tools":{}}', None), ('not json', None), ('{"tools":{"exec":{"mode":3}}}', None)):
                with self.subTest(body=body):
                    path.write_text(body, encoding='utf-8')
                    self.assertIs(health.collect_pc_exec_mode(path), expected)
            self.assertIsNone(health.collect_pc_exec_mode(Path(folder) / 'missing.json'))

    def test_native_node_matches_live_tray_identity(self):
        self.assertEqual(health.NATIVE_NODE, 'f1deb025c0f1b66aa3a1c25601e932919c7da8381df1b7cd8255c97d1f432269')

    def test_agent_browser_hidden_checks_process_and_config(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            cfg = Path(folder) / 'openclaw.json'
            cfg.write_text('{"browser":{"headless":true,"profiles":{"openclaw":{"headless":true}}}}', encoding='utf-8')
            hidden_proc = subprocess.CompletedProcess([], 0, stdout='{"count":1,"visible":0}')
            visible_proc = subprocess.CompletedProcess([], 0, stdout='{"count":1,"visible":1}')
            self.assertIs(health.collect_agent_browser_hidden(lambda *a, **kw: hidden_proc, cfg), True)
            self.assertIs(health.collect_agent_browser_hidden(lambda *a, **kw: visible_proc, cfg), False)
            cfg.write_text('{"browser":{"headless":false}}', encoding='utf-8')
            self.assertIs(health.collect_agent_browser_hidden(lambda *a, **kw: hidden_proc, cfg), False)
            failed_proc = subprocess.CompletedProcess([], 1, stdout='')
            self.assertIsNone(health.collect_agent_browser_hidden(lambda *a, **kw: failed_proc, cfg))
            self.assertIn("$ErrorActionPreference='Stop'", Path(health.__file__).read_text(encoding='utf-8'))

if __name__ == '__main__':
    unittest.main()
