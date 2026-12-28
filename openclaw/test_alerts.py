import copy
from contextlib import redirect_stdout
import io
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import alerts


class AlertsContract(unittest.TestCase):
    def setUp(self):
        tray = patch('alerts.collect_tray_node_mode', return_value=True)
        tray.start()
        self.addCleanup(tray.stop)
        self.report = {'checks': {'gateway_connection': True, 'phone_gateway': True,
                                  'local_execution': True, 'pc_exec_mode': True,
                                  'tray_node_mode_enabled': True, 'agent_browser_hidden': True},
                       'hosted': {'native_node': True, 'browser_node': False,
                                  'global_model_chain_ok': True, 'openai_auth_ok': True,
                                  'native_device_dispatch': None, 'pc_shell_prepare': True,
                                  'pc_browser_dispatch': True, 'pc_browser_route': True,
                                  'pc_expanded_commands': True,
                                  'supermemory_auto_capture': True, 'supermemory_auto_recall': True,
                                  'hosted_memory_ok': True, 'hosted_guard_ok': True, 'hosted_offsite_ok': True}}

    def test_openai_sign_in_expiry_is_reported(self):
        self.assertNotIn('openai_sign_in', alerts.assess(self.report))
        self.report['hosted']['openai_auth_ok'] = False
        self.assertEqual(alerts.assess(self.report)['openai_sign_in']['state'], 'failed')
        self.report['hosted']['openai_auth_ok'] = None
        self.assertEqual(alerts.assess(self.report)['openai_sign_in']['state'], 'unverified')

    def test_failure_and_missing_feature_evidence_are_separate(self):
        issues = alerts.assess(self.report)
        self.assertEqual(issues['browser_node']['state'], 'failed')
        self.assertNotIn('native_node', issues)
        self.assertNotIn('native_device_dispatch', issues)
        self.assertNotIn('supermemory_runtime', issues)
        self.assertNotIn('automatic_skill_application', issues)
        gaps = alerts.limitations(self.report)
        self.assertEqual(gaps['supermemory_runtime']['state'], 'unverified')
        self.assertEqual(gaps['automatic_skill_application']['state'], 'unverified')
        self.assertNotIn('gateway_connection', issues)
        self.assertNotIn('phone_gateway', issues)

    def test_status_explains_sdk_import_failure_without_claiming_an_outage(self):
        schedule = {'enabled': True, 'action_matches': True, 'repeat_matches': True,
                    'time_matches': True, 'future_run': True, 'last_result': 0}
        with patch('alerts.health.collect_gateway_connection', return_value=True), \
             patch('alerts.health.collect_phone_health', return_value=True), \
             patch('alerts.health.collect_pc_exec_mode', return_value=True), \
             patch('alerts.health.collect_agent_browser_hidden', return_value=True), \
             patch('alerts.collect_hosted', return_value={'collector_error': 'sdk_import_failed'}), \
             patch('alerts.collect_schedules', return_value={'schedule': schedule, 'alert_task': schedule}), \
             redirect_stdout(io.StringIO()) as output:
            self.assertEqual(alerts.main(['--status']), 1)
        result = json.loads(output.getvalue())
        self.assertEqual(result['automatic_scheduling'], 'on_demand')
        self.assertEqual(result['watchdog_scheduling'], 'enabled')
        self.assertNotIn('gateway_connection', result['issues'])
        self.assertNotIn('phone_gateway', result['issues'])
        self.assertEqual(result['issues']['hosted_gateway'], {
            'state': 'unverified', 'detail': 'Local OpenClaw gateway SDK could not load.'})
        self.assertIn('Local OpenClaw gateway SDK could not load.',
                      alerts.notification_body(result['issues'], []))

    def test_collect_hosted_reports_output_too_large_error(self):
        oversized = subprocess.CompletedProcess([], 0, stdout='{' + 'x' * 8200 + '}')
        with patch('alerts.subprocess.run', return_value=oversized):
            result = alerts.collect_hosted()
        self.assertEqual(result, {'collector_error': 'output_too_large'})
        self.report['hosted'] = result
        issues = alerts.assess(self.report)
        self.assertEqual(issues['hosted_gateway']['state'], 'unverified')
        self.assertEqual(issues['hosted_gateway']['detail'], alerts.OUTPUT_TOO_LARGE_DETAIL)
        self.assertIn(alerts.OUTPUT_TOO_LARGE_DETAIL, alerts.notification_body(issues, []))

    def test_global_model_drift_notifies_then_recovers_on_verified_config(self):
        self.report['hosted']['global_model_chain_ok'] = False
        sent = []
        def send(title, body):
            sent.append(body)
            return True
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / 'state.json'
            first = alerts.run(self.report, state, send, now=100)
            self.assertEqual(first['issues']['global_model_chain']['state'], 'failed')
            self.assertIn('Global model chain', sent[-1])
            self.report['hosted']['global_model_chain_ok'] = None
            self.assertEqual(alerts.run(self.report, state, send, now=101)['delivery'], 'quiet')
            self.report['hosted']['global_model_chain_ok'] = True
            self.assertIn('global_model_chain', alerts.run(self.report, state, send, now=102)['recovered'])
            self.assertIn('Recovered: Global model chain', sent[-1])

    def test_hosted_metadata_detects_breakage_without_certifying_automatic_behaviour(self):
        self.report['hosted'] = {'gateway_ok': True, 'supermemory_active': True,
                                 'supermemory_auto_capture': False, 'supermemory_auto_recall': False,
                                 'eligible_skills': 38, 'supermemory_recall_ok': True}
        self.report['schedule'] = {'enabled': True, 'action_matches': True}
        issues = alerts.assess(self.report)
        self.assertNotIn('supermemory_plugin', issues)
        self.assertNotIn('skills_catalogue', issues)
        self.assertEqual(alerts.limitations(self.report)['supermemory_runtime']['state'], 'unverified')
        self.report['hosted']['supermemory_active'] = False
        self.report['hosted']['supermemory_recall_ok'] = False
        self.report['hosted']['eligible_skills'] = 0
        issues = alerts.assess(self.report)
        self.assertEqual(issues['supermemory_plugin']['state'], 'failed')
        self.assertEqual(issues['supermemory_provider']['state'], 'failed')
        self.assertEqual(issues['skills_catalogue']['state'], 'failed')

    def test_repeat_is_quiet_and_recovery_needs_observed_success(self):
        issues = alerts.assess(self.report)
        first = alerts.plan(issues, {}, now=100)
        self.assertTrue(first['notify'])
        self.assertFalse(alerts.plan(issues, first['next_state'], now=101)['notify'])
        report = copy.deepcopy(self.report)
        report['hosted']['browser_node'] = True
        recovered = alerts.plan(alerts.assess(report), first['next_state'], now=102)
        self.assertIn('browser_node', recovered['recovered'])
        self.assertTrue(recovered['notify'])
        missing = copy.deepcopy(self.report)
        missing['hosted'].pop('browser_node')
        unknown = alerts.plan(alerts.assess(missing), first['next_state'], now=102)
        self.assertNotIn('browser_node', unknown['recovered'])

    def test_automatic_memory_settings_report_disabled_and_unverified_separately(self):
        self.report['hosted'] = {'gateway_ok': True, 'supermemory_active': True,
                                 'native_node': True, 'browser_node': True,
                                 'native_device_dispatch': None, 'pc_shell_prepare': True,
                                 'pc_browser_dispatch': True, 'pc_browser_route': True,
                                 'pc_expanded_commands': True,
                                 'supermemory_auto_capture': True, 'supermemory_auto_recall': True,
                                 'hosted_memory_ok': True, 'hosted_guard_ok': True, 'hosted_offsite_ok': True,
                                 'eligible_skills': 38, 'supermemory_recall_ok': True}
        self.report['hosted']['global_model_chain_ok'] = True
        self.report['hosted']['openai_auth_ok'] = True
        self.report['schedule'] = {'enabled': True, 'action_matches': True,
                                   'repeat_matches': True, 'time_matches': True, 'future_run': True, 'last_result': 0}
        self.report['alert_task'] = dict(self.report['schedule'])
        self.assertEqual(alerts.assess(self.report), {})
        for key in ('supermemory_auto_capture', 'supermemory_auto_recall'):
            with self.subTest(key=key):
                self.report['hosted'][key] = False
                issues = alerts.assess(self.report)
                self.assertEqual(set(issues), {key})
                self.assertEqual(issues[key]['state'], 'failed')
                first = alerts.plan(issues, {}, now=100)
                self.assertTrue(first['notify'])
                self.assertFalse(alerts.plan(issues, first['next_state'], now=101)['notify'])
                del self.report['hosted'][key]
                missing = alerts.assess(self.report)
                self.assertEqual(missing[key]['state'], 'unverified')
                interim = alerts.plan(missing, first['next_state'], now=102)
                self.assertNotIn(key, interim['recovered'])
                self.assertFalse(interim['notify'])
                for value in (None, 'false'):
                    self.report['hosted'][key] = value
                    self.assertEqual(alerts.assess(self.report)[key]['state'], 'unverified')
                self.report['hosted'][key] = True
                recovery = alerts.plan(alerts.assess(self.report), interim['next_state'], now=103)
                self.assertIn(key, recovery['recovered'])
                self.assertTrue(recovery['notify'])
        self.report['hosted']['supermemory_recall_ok'] = False
        self.assertEqual(alerts.assess(self.report)['supermemory_provider']['state'], 'failed')

    def test_supermemory_safety_alerts_and_recovery_stickiness(self):
        cases = [
            ('supermemory_legacy_config_key', 'supermemory_legacy_config_key', True, False),
            ('supermemory_guard', 'supermemory_guard_ok', False, True),
            ('supermemory_base_url_dead', 'supermemory_base_url_dead', False, True),
            ('supermemory_raw_auto_capture', 'supermemory_raw_auto_capture', True, False),
        ]
        for issue_key, field, bad_val, good_val in cases:
            with self.subTest(issue_key=issue_key):
                report = copy.deepcopy(self.report)
                report['hosted'][field] = bad_val
                issues = alerts.assess(report)
                self.assertEqual(issues[issue_key]['state'], 'failed')
                self.assertEqual(alerts.status_checks(report, issues)[issue_key], 'failed')
                self.assertIn(issues[issue_key]['detail'], alerts.notification_body(issues, []))
                first = alerts.plan(issues, {}, now=100, report=report)
                missing = copy.deepcopy(self.report)
                interim = alerts.plan(alerts.assess(missing), first['next_state'], now=101, report=missing)
                self.assertEqual(interim['recovered'], [])
                self.assertEqual(interim['next_state']['issues'][issue_key], 'failed')
                fixed = copy.deepcopy(self.report)
                fixed['hosted'][field] = good_val
                recovered = alerts.plan(alerts.assess(fixed), interim['next_state'], now=102, report=fixed)
                self.assertIn(issue_key, recovered['recovered'])
                self.assertEqual(alerts.status_checks(fixed)[issue_key], 'ok')

    def test_retiring_old_tray_checks_does_not_send_spurious_recovery_notice(self):
        old = {'issues': {'supermemory_runtime': 'unverified',
                          'native_node': 'failed', 'native_device_dispatch': 'failed'}, 'last_notice': 100}
        result = alerts.plan({}, old, now=101)
        self.assertFalse(result['notify'])
        self.assertEqual(result['recovered'], [])

    def test_local_execution_probe_is_alerted_again(self):
        self.assertNotIn('local_execution', alerts.RETIRED_CHECKS)
        for key in ('local_execution', 'pc_exec_mode'):
            with self.subTest(key=key):
                self.report['checks'][key] = False
                self.assertEqual(alerts.assess(self.report)[key]['state'], 'failed')
                self.report['checks'][key] = None
                self.assertEqual(alerts.assess(self.report)[key]['state'], 'unverified')
                self.report['checks'][key] = True
                self.assertNotIn(key, alerts.assess(self.report))
        result = alerts.plan({}, {'issues': {'local_execution': 'failed'}, 'last_notice': 100}, now=101)
        self.assertTrue(result['notify'])
        self.assertEqual(result['recovered'], ['local_execution'])

    def test_openai_usage_alerts_only_when_known_high(self):
        self.assertNotIn('openai_usage', alerts.assess(self.report))
        self.report['hosted']['openai_usage_ok'] = None
        self.assertNotIn('openai_usage', alerts.assess(self.report))
        self.report['hosted']['openai_usage_ok'] = False
        self.assertEqual(alerts.assess(self.report)['openai_usage']['state'], 'failed')

    def test_iphone_offline_is_never_an_alert(self):
        self.report['hosted'].update({'iphone_node': False, 'iphone_last_seen_hours': 30})
        self.assertFalse(any('iphone' in key for key in alerts.assess(self.report)))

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

    def test_send_notification_always_sends_telegram_regardless_of_toast_exit_code(self):
        with patch('alerts.send_toast', return_value=False) as toast, \
             patch('alerts.send_telegram_fallback', return_value=True) as tg:
            self.assertTrue(alerts.send_notification('OpenClaw health alert', 'body'))
            toast.assert_called_once()
            tg.assert_called_once()
        with patch('alerts.send_toast', return_value=True) as toast, \
             patch('alerts.send_telegram_fallback', return_value=True) as tg:
            self.assertTrue(alerts.send_notification('OpenClaw health alert', 'body'))
            toast.assert_called_once()
            tg.assert_called_once()
        with patch('alerts.send_toast', return_value=True) as toast, \
             patch('alerts.send_telegram_fallback', return_value=False) as tg:
            self.assertTrue(alerts.send_notification('OpenClaw health alert', 'body'))
            toast.assert_called_once()
            tg.assert_called_once()
        with patch('alerts.send_toast', return_value=False) as toast, \
             patch('alerts.send_telegram_fallback', return_value=False) as tg:
            self.assertFalse(alerts.send_notification('OpenClaw health alert', 'body'))
            toast.assert_called_once()
            tg.assert_called_once()

    def test_notification_body_includes_safe_static_detail(self):
        issues = {
            'openai_sign_in': {
                'state': 'failed',
                'detail': 'OpenClaw ChatGPT sign-in has failed or expires within 3 days; sign in again from the OpenClaw app.',
            },
            'hosted_disk': {
                'state': 'failed',
                'detail': 'OpenClaw cloud /data disk threshold breached (91% used, 2.1 GB free).',
            },
        }
        body = alerts.notification_body(issues, ['browser_node'])
        self.assertIn('expires within 3 days', body)
        self.assertIn('91% used, 2.1 GB free', body)
        self.assertIn('Recovered: Windows browser node', body)

    def test_real_delivery_contract_deduplicates_and_sends_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'state.json'
            sent = []
            def delivery(title, body):
                sent.append((title, body))
                return True
            self.assertEqual(alerts.run(self.report, path, delivery, now=100)['delivery'], 'acknowledged')
            self.assertEqual(alerts.run(self.report, path, delivery, now=101)['delivery'], 'quiet')
            self.report['hosted']['browser_node'] = True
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

    def test_oversized_cursor_timestamp_uses_corrupt_state_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'state.json'
            alerts.write_state(path, {'version': 1, 'issues': {}, 'last_notice': 10**309})
            sent = []
            def sender(title, body):
                sent.append(body)
                return True
            result = alerts.run(self.report, path, sender, now=100)
            self.assertEqual(result['issues']['alert_state']['state'], 'unverified')
            self.assertEqual(result['delivery'], 'acknowledged')
            self.assertEqual(len(sent), 1)
            recovered = json.loads(path.read_text())
            self.assertTrue(alerts.valid_state(recovered))
            self.assertEqual(recovered['last_notice'], 100)

    def test_unverified_recovery_persists_so_a_recurrence_alerts_immediately(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'state.json'
            alerts.write_state(path, {'version': 1, 'issues': {'pc_browser_dispatch': 'unverified'}, 'last_notice': 100})
            with patch.object(alerts, 'assess', side_effect=[{}, {'pc_browser_dispatch': {'state': 'unverified'}}]):
                sent = []
                def send(*args):
                    sent.append(args)
                    return True
                self.assertEqual(alerts.run({}, path, send, now=101)['delivery'], 'quiet')
                self.assertEqual(alerts.run({}, path, send, now=102)['delivery'], 'acknowledged')
                self.assertEqual(len(sent), 1)

    def test_notifying_command_reports_assessment_success_separately_from_incidents(self):
        with patch('alerts.health.collect_gateway_connection', return_value=True), \
             patch('alerts.health.collect_phone_health', return_value=True), \
             patch('alerts.health.collect_checks', side_effect=AssertionError('alerts use only the single hosted session')) as local_execution, \
             patch('alerts.health.collect_browser_node_health', side_effect=AssertionError('node health is folded into collect_hosted')) as separate_node, \
             patch('alerts.health.collect_pc_exec_mode', return_value=True), \
             patch('alerts.health.collect_agent_browser_hidden', return_value=True), \
             patch('alerts.collect_hosted', return_value={'local_execution': True}) as hosted, \
             patch('alerts.collect_schedules', return_value={'schedule': {}, 'alert_task': {}}) as schedules, \
             patch('alerts.run', return_value={'issues': {'example': {}}, 'delivery': 'quiet'}), \
             patch('builtins.print'):
            self.assertEqual(alerts.main([]), 0)
            self.assertEqual(alerts.main(['--status']), 1)
            local_execution.assert_not_called()
            separate_node.assert_not_called()
            self.assertEqual(hosted.call_count, 2)
            self.assertEqual(schedules.call_count, 2)

    def test_healthy_watchdog_does_not_certify_hosted_automatic_monitoring(self):
        report = {'schedule': {'enabled': True, 'action_matches': True,
                               'repeat_matches': True, 'time_matches': True,
                               'future_run': True, 'last_result': 0}}
        with tempfile.TemporaryDirectory() as tmp:
            result = alerts.run(report, Path(tmp) / 'state.json', lambda *a: True, now=100)
        self.assertEqual(result['automatic_scheduling'], 'on_demand')
        self.assertEqual(result['watchdog_scheduling'], 'enabled')
        self.assertEqual(result['scheduled_coverage'],
                         ['local_relay', 'desktop_after_gateway_task', 'tailscale_service'])
        self.assertEqual(result['hosted_integration_scheduling'], 'unverified')
        report['alert_task'] = dict(report['schedule'])
        with tempfile.TemporaryDirectory() as tmp:
            result = alerts.run(report, Path(tmp) / 'state.json', lambda *a: True, now=100)
        self.assertEqual(result['hosted_integration_scheduling'], 'enabled')

    def test_watchdog_and_daily_alert_task_classify_last_results(self):
        schedule = {'enabled': True, 'action_matches': True, 'repeat_matches': True,
                    'time_matches': True, 'future_run': True}
        cases = [(0, 'enabled'), (267009, 'enabled'), (267011, 'not_yet_run'),
                 (1, 'failed_last_run'), (2, 'failed_last_run'), (0x800710E0, 'failed_last_run'),
                 (False, 'unverified'), (0.0, 'unverified'), (267009.0, 'unverified'),
                 (267011.0, 'unverified'), ('0', 'unverified'), (None, 'unverified')]
        for result, expected in cases:
            with self.subTest(result=result):
                task = {**schedule, 'last_result': result}
                coverage = alerts.scheduling_coverage({'schedule': task, 'alert_task': task})
                self.assertEqual(coverage['watchdog_scheduling'], expected)
                self.assertEqual(coverage['hosted_integration_scheduling'], expected)

        task = {**schedule, 'future_run': False, 'last_result': 0}
        coverage = alerts.scheduling_coverage({'schedule': task, 'alert_task': task})
        self.assertEqual(coverage['watchdog_scheduling'], 'disabled_or_misconfigured')
        self.assertEqual(coverage['hosted_integration_scheduling'], 'disabled_or_misconfigured')

    def test_status_recovers_schedule_after_one_transient_read(self):
        raw = {'enabled': True, 'action_matches': True, 'repeat_matches': True,
               'time_matches': True, 'future_run': True, 'last_result': 0}
        healthy = subprocess.CompletedProcess([], 0, stdout=json.dumps({'schedule': raw, 'alert_task': raw}))
        hosted = {**self.report['hosted'], 'browser_node': True, 'gateway_ok': True,
                  'supermemory_active': True, 'supermemory_recall_ok': True, 'eligible_skills': 1,
                  'local_execution': True}
        cases = [subprocess.TimeoutExpired('powershell.exe', 15),
                 subprocess.CompletedProcess([], 1, stdout=''),
                 subprocess.CompletedProcess([], 0, stdout='{"schedule":{"enabled":true}}')]
        for first in cases:
            with self.subTest(first=first), \
                 patch('alerts.health.collect_gateway_connection', return_value=True), \
                 patch('alerts.health.collect_phone_health', return_value=True), \
                 patch('alerts.health.collect_pc_exec_mode', return_value=True), \
                 patch('alerts.health.collect_agent_browser_hidden', return_value=True), \
                 patch('alerts.collect_hosted', return_value=hosted), \
                 patch('alerts.subprocess.run', side_effect=[first, healthy]) as query, \
                 redirect_stdout(io.StringIO()) as output:
                self.assertEqual(alerts.main(['--status']), 0)
                self.assertEqual(json.loads(output.getvalue())['issues'], {})
                self.assertEqual(query.call_count, 2)

    def test_schedule_reports_unavailable_after_bounded_attempts(self):
        failed = subprocess.CompletedProcess([], 1, stdout='')
        with patch('alerts.subprocess.run', return_value=failed) as query:
            report = {'schedule': alerts.collect_schedule()}
        self.assertEqual(query.call_count, 2)
        self.assertEqual(alerts.scheduling(report), 'unverified')
        self.assertEqual(alerts.assess(report)['alert_schedule'], {
            'state': 'unverified', 'detail': 'Windows Task Scheduler query failed.'})

    def test_outage_checks_and_delivery_fit_the_scheduled_task_deadline(self):
        # Exercise normal main/run/notification flow without real waits, sends or cursor writes.
        installer = Path(__file__).with_name('install_alert_task.ps1').read_text(encoding='utf-8')
        limit = int(re.search(r'-ExecutionTimeLimit \(New-TimeSpan -Minutes (\d+)\)', installer)[1]) * 60
        elapsed = 0
        delivery_started = []

        def unavailable(*args, **kwargs):
            nonlocal elapsed
            elapsed += kwargs['timeout']
            raise subprocess.TimeoutExpired('synthetic-probe', kwargs['timeout'])

        def gateway():
            nonlocal elapsed
            elapsed += 5
            return False

        def failed_delivery(*args, **kwargs):
            nonlocal elapsed
            delivery_started.append(elapsed)
            elapsed += kwargs['timeout']
            return subprocess.CompletedProcess([], 1)

        phone = alerts.health.collect_phone_health
        hidden = alerts.health.collect_agent_browser_hidden
        toast = alerts.send_toast
        telegram = alerts.send_telegram_fallback
        with tempfile.TemporaryDirectory() as folder, \
             patch('alerts.STATE', Path(folder) / 'state.json'), \
             patch('alerts.health.collect_gateway_connection', side_effect=gateway), \
             patch('alerts.health.collect_phone_health', side_effect=lambda: phone(runner=unavailable)), \
             patch('alerts.health.collect_pc_exec_mode', return_value=True), \
             patch('alerts.health.collect_agent_browser_hidden', side_effect=lambda: hidden(runner=unavailable)), \
             patch('alerts.subprocess.run', side_effect=unavailable), \
             patch('alerts.send_toast', side_effect=lambda *args: toast(*args, runner=failed_delivery)), \
             patch('alerts.send_telegram_fallback', side_effect=lambda *args: telegram(*args, runner=failed_delivery)), \
             patch('alerts.Path.is_file', return_value=True), \
             patch('alerts.Path.read_text', return_value='synthetic-destination'), \
             patch('alerts.write_state', side_effect=AssertionError('failed sends must not advance the cursor')), \
             redirect_stdout(io.StringIO()) as output:
            self.assertEqual(alerts.main([]), 2)
        self.assertEqual(json.loads(output.getvalue())['delivery'], 'failed')
        self.assertEqual(len(delivery_started), 3)
        # 5 (gateway) + 120 (phone) + 60 (hidden) + 120 (hosted+node_health) + 90 (combined schedules) = 395s
        self.assertEqual(delivery_started[0], 395)
        self.assertEqual(elapsed, 505)
        self.assertLess(elapsed, limit, 'Windows must allow outage checks and all delivery fallbacks to finish')

    def test_workflows_status_timeouts_exceed_worst_case_children(self):
        import workflows
        seen = {}
        def fake_run(command, **kwargs):
            seen[Path(command[1]).name] = kwargs['timeout']
            return subprocess.CompletedProcess(command, 0, stdout='{"checks":{}}')
        with redirect_stdout(io.StringIO()):
            workflows.status(runner=fake_run)
        self.assertGreater(seen['health.py'], 200)
        self.assertGreater(seen['alerts.py'], 560)

    def test_integration_alerts_keep_joshs_daily_cadence(self):
        self.assertEqual(alerts.ALERT_TASK[3], 'P1D')
        installer = Path(__file__).with_name('install_alert_task.ps1').read_text(encoding='utf-8')
        self.assertIn("-At '09:00' -RepetitionInterval (New-TimeSpan -Days 1)", installer)
        self.assertIn('param([switch]$Update)', installer)
        self.assertIn('Export-ScheduledTask', installer)
        self.assertIn('PT12M', installer)
        self.assertIn('$wasDisabled', installer)
        self.assertIn('$extraSettings.Disable = $true', installer)
        self.assertIn('$actual.Settings.Enabled -ne (-not $wasDisabled)', installer)

    def test_retired_tray_node_never_fails_alerts_even_when_disconnected(self):
        self.report['hosted']['browser_node'] = True
        issues = alerts.assess(self.report)
        self.assertNotIn('native_node', issues)
        self.assertNotIn('native_device_dispatch', issues)

    def test_hosted_estate_and_optional_disk_checks(self):
        ok_sched = {'enabled': True, 'action_matches': True, 'repeat_matches': True,
                    'time_matches': True, 'future_run': True, 'last_result': 0}
        self.report['hosted'].update({'gateway_ok': True, 'browser_node': True,
                                      'supermemory_active': True, 'supermemory_recall_ok': True,
                                      'eligible_skills': 5})
        self.report['schedule'] = ok_sched
        self.report['alert_task'] = ok_sched
        self.assertEqual(alerts.assess(self.report), {})
        self.assertNotIn('hosted_disk', alerts.status_checks(self.report))

        self.report['hosted'].update({'hosted_disk_ok': True, 'hosted_disk_percent': 42, 'hosted_disk_avail_gb': 12.4})
        self.assertEqual(alerts.status_checks(self.report)['hosted_disk'], 'ok')

        self.report['hosted'].update({'hosted_disk_ok': False, 'hosted_disk_percent': 91, 'hosted_disk_avail_gb': 2.1,
                                      'hosted_memory_ok': False, 'hosted_guard_ok': False, 'hosted_offsite_ok': False})
        self.report['checks']['agent_browser_hidden'] = False
        issues = alerts.assess(self.report)
        for key in ('hosted_disk', 'hosted_memory', 'hosted_guard', 'hosted_offsite', 'agent_browser_hidden'):
            self.assertEqual(issues[key]['state'], 'failed')
        self.assertIn('91% used', issues['hosted_disk']['detail'])
        self.assertIn('2.1 GB free', issues['hosted_disk']['detail'])
        self.assertEqual(alerts.status_checks(self.report, issues)['hosted_disk'], 'failed')

        previous = {'version': 1, 'issues': {'hosted_disk': 'failed'}, 'last_notice': 100}
        # assess() still omits the optional check when telemetry is unavailable...
        missing = {'checks': {**self.report['checks'], 'agent_browser_hidden': True},
                   'hosted': {k: v for k, v in self.report['hosted'].items()
                              if k not in ('hosted_disk_ok', 'hosted_disk_percent', 'hosted_disk_avail_gb')},
                   'schedule': self.report['schedule'], 'alert_task': self.report['alert_task']}
        missing['hosted'].update({'hosted_memory_ok': True, 'hosted_guard_ok': True, 'hosted_offsite_ok': True})
        self.assertNotIn('hosted_disk', alerts.assess(missing))
        self.assertNotIn('hosted_disk', alerts.status_checks(missing))
        # ...but plan() must keep the confirmed incident open rather than report recovery.
        pending = alerts.plan(alerts.assess(missing), previous, now=101, report=missing)
        self.assertEqual(pending['recovered'], [])
        self.assertEqual(pending['next_state']['issues']['hosted_disk'], 'failed')
        healthy = {'checks': missing['checks'], 'hosted': {**missing['hosted'],
                   'hosted_disk_ok': True, 'hosted_disk_percent': 42, 'hosted_disk_avail_gb': 12.4},
                   'schedule': missing['schedule'], 'alert_task': missing['alert_task']}
        recovered = alerts.plan(alerts.assess(healthy), pending['next_state'], now=102, report=healthy)
        self.assertEqual(recovered['recovered'], ['hosted_disk'])


if __name__ == '__main__':
    unittest.main()
