import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import workflows


class WorkflowContract(unittest.TestCase):
    def test_default_targets_joshs_inbox_even_for_an_isolated_caller(self):
        with patch('workflows.Path.home', return_value=Path('C:/DifferentUser')):
            cmd = workflows.build_command('ingest', 'design.txt')
        self.assertIn('C:/Users/joshs/Documents/OpenClaw/Engineering-Inbox',
                      [str(x).replace('\\', '/') for x in cmd])

    def test_document_arguments_stay_in_the_dedicated_inbox(self):
        name = 'design notes; echo DO_NOT_EXECUTE.txt'
        cmd = workflows.build_command('ingest', name, home=Path('C:/Example'), base=Path('C:/Tools'))
        self.assertEqual(cmd[0], sys.executable)
        self.assertEqual(cmd[-1], name)
        self.assertIn('C:/Example/Documents/OpenClaw/Engineering-Inbox', [str(x).replace('\\', '/') for x in cmd])
        self.assertIn('C:/Example/Documents/OpenClaw/Engineering-Converted', [str(x).replace('\\', '/') for x in cmd])
        self.assertNotIn('shell', cmd)

    def test_digest_uses_existing_metadata_collector(self):
        cmd = workflows.build_command('digest', home=Path('C:/Example'), base=Path('C:/Tools'))
        self.assertEqual(cmd, [sys.executable, str(Path('C:/Tools/digest.py'))])

    def test_health_is_wired_to_fixed_local_check(self):
        self.assertEqual(workflows.build_command('health', base=Path('C:/Tools')),
                         [sys.executable, str(Path('C:/Tools/health.py'))])
        with self.assertRaises(ValueError):
            workflows.build_command('health', 'arbitrary command')

    def test_alerts_routes_only_status_or_notification(self):
        self.assertEqual(workflows.build_command('alerts', '--status', base=Path('C:/Tools')),
                         [sys.executable, str(Path('C:/Tools/alerts.py')), '--status'])
        with self.assertRaises(ValueError):
            workflows.build_command('alerts', 'arbitrary command')

    def test_e2e_chat_routes_only_without_arguments(self):
        self.assertEqual(workflows.build_command('e2e-chat', base=Path('C:/Tools')),
                         ["C:/Users/joshs/Tools/OpenClaw/BrowserNode/runtime/node.exe",
                          str(Path('C:/Tools/hosted_health.mjs')), '--e2e-chat'])
        with self.assertRaises(ValueError):
            workflows.build_command('e2e-chat', 'extra')

    def test_brief_preserves_canonical_policy_and_reports_its_sources(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            core = '# Synthetic shared core\nAct on authorised tasks.\n'
            policy = '# Synthetic curated policy\nUse one writer.\n'
            (root / 'core.md').write_bytes(core.encode('utf-8'))
            (root / 'curated-supermemory-saving.md').write_bytes(policy.encode('utf-8'))
            actual = workflows.render_brief(root)
            self.assertIn(core.strip(), actual)
            self.assertIn(policy.strip(), actual)
            self.assertIn(hashlib.sha256(core.encode()).hexdigest(), actual)
            self.assertIn(hashlib.sha256(policy.encode()).hexdigest(), actual)
            self.assertIn('PC-TOOLS.md', actual)
            self.assertEqual(core, (root / 'core.md').read_text(encoding='utf-8'))

    def test_brief_preserves_mixed_source_newlines_and_byte_hashes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            core = b'# Synthetic core\r\nAct.\r\n'
            policy = b'# Synthetic policy\nOne writer.\n'
            (root / 'core.md').write_bytes(core)
            (root / 'curated-supermemory-saving.md').write_bytes(policy)
            actual = workflows.render_brief(root)
            self.assertIn(core.decode(), actual)
            self.assertIn(policy.decode(), actual)
            self.assertIn(hashlib.sha256(core).hexdigest(), actual)
            self.assertIn(hashlib.sha256(policy).hexdigest(), actual)


    def test_status_prints_one_line_per_check_and_worst_reading_wins(self):
        lines, ok = workflows.status_lines(
            {'checks': {'gateway_connection': True, 'local_execution': True}},
            {'checks': {'gateway_connection': 'ok', 'local_execution': 'failed', 'openai_usage': 'ok'},
             'observations': {'iphone_node': False, 'iphone_last_seen_hours': 3,
                              'openai_auth_days_left': 8, 'openai_usage_percent': 0}},
            {'local_execution': 'Local execution'})
        self.assertFalse(ok)
        self.assertIn('FAIL    Local execution', lines)
        self.assertIn('PASS    gateway_connection', lines)
        self.assertIn('NOTE    iPhone node is offline, last seen about 3 h ago (not alerted)', lines)
        self.assertEqual(lines[-1], '1 check(s) not passing')
        lines, ok = workflows.status_lines({'checks': {'a': True}}, {'checks': {'a': 'ok'}}, {})
        self.assertTrue(ok)
        self.assertEqual(lines[-1], 'ALL PASS')

    def test_status_rejects_successful_json_from_failed_child(self):
        import subprocess
        for code in (1, 17):
            with self.subTest(code=code):
                result = subprocess.CompletedProcess([], code, '{"checks":{"relay":true}}')
                report = workflows.run_json([], 1, lambda *a, **kw: result)
                lines, ok = workflows.status_lines(report, {"checks": {"relay": "ok"}}, {})
                self.assertFalse(ok)
                self.assertTrue(any(f"exited with status {code}" in line for line in lines))

    def test_status_fails_when_a_check_returns_nothing(self):
        lines, ok = workflows.status_lines({}, {'checks': {'a': 'ok'}}, {})
        self.assertFalse(ok)
        self.assertTrue(any('`health` check returned no result' in line for line in lines))
        self.assertEqual(workflows.run_json(['x'], 1, runner=lambda *a, **k: (_ for _ in ()).throw(OSError())), {})

    def test_pc_actions_commands_delegate_lazily(self):
        import types
        calls = []
        fake_pc = types.SimpleNamespace(
            status=lambda: calls.append(('status',)),
            notify=lambda title, msg: calls.append(('notify', title, msg)),
            record=lambda window, seconds: calls.append(('record', window, seconds)),
        )
        with patch.dict(sys.modules, {'pc_actions': fake_pc}):
            self.assertEqual(workflows.main(['pc-status']), 0)
            self.assertEqual(workflows.main(['pc-notify', '--title', 'T', '--message', 'M']), 0)
            self.assertEqual(workflows.main(['pc-record', '--window', 'App', '--seconds', '7']), 0)
        self.assertEqual(calls, [('status',), ('notify', 'T', 'M'), ('record', 'App', 7)])

    def test_pc_actions_unavailable_returns_workflow_error(self):
        with patch.dict(sys.modules, {'pc_actions': None}):
            self.assertEqual(workflows.main(['pc-status']), 2)

if __name__ == '__main__':
    unittest.main()
