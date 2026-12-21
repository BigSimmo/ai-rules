"""Josh, 19 Dec 2026 (guard strip follow-up): supermemory_hook.py mirrors the adapter on the core lines.

Core 3: looking up a patient record asks (headless hosts refuse it with the reason). Core 4: a mail rule that forwards asks,
WA Health is refused on every send route, drafts pass. Core 1/5/7: tools that run a command elsewhere get the hardstops.
Made-up data only. Run: python -B -m unittest -v test_guard_strip_r2_hook.py
"""
import importlib.util
import os
import pathlib
import unittest

HERE = pathlib.Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('smh_r2', HERE / 'hooks-src' / 'supermemory_hook.py')
smh = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(smh)


def decide(tool, args, wrapped=False):
    if wrapped:
        server, name = tool.split('__')[1], tool.split('__')[-1]
        payload = {'toolCall': {'name': 'call_mcp_tool', 'args': {'ServerName': server, 'ToolName': name, 'Arguments': args}}}
    else:
        payload = {'tool_name': tool, 'tool_input': args, 'hook_event_name': 'PreToolUse'}
    return smh.handle_pre_tool(payload)


def headless(res, tool=''):
    old = os.environ.get('HERMES_HEADLESS_NO_ASK')
    os.environ['HERMES_HEADLESS_NO_ASK'] = '1'
    try:
        return smh._finalize_pre_tool_decision(dict(res), 'antigravity', tool)[0]
    finally:
        if old is None:
            os.environ.pop('HERMES_HEADLESS_NO_ASK', None)
        else:
            os.environ['HERMES_HEADLESS_NO_ASK'] = old


class GuardStripR2HookTests(unittest.TestCase):
    def setUp(self):
        self._strict = os.environ.pop('HARDSTOPS_STRICT', None)
        os.environ['SHARED_GUARD_NEEDS_JOSH_PATH'] = os.devnull

    def tearDown(self):
        if self._strict is not None:
            os.environ['HARDSTOPS_STRICT'] = self._strict
        os.environ.pop('SHARED_GUARD_NEEDS_JOSH_PATH', None)

    def test_patient_lookup_allowed_and_logged(self):
        import tempfile
        log = os.path.join(tempfile.mkdtemp(), 'guard.log')
        os.environ['SHARED_GUARD_LOG'] = log
        try:
            for tool in ('mcp__Josh_Personal_MCP__mail_patient_lookup', 'mcp__remote-devices__outlook-local__patient_lookup', 'mcp__outlook-local__patient_lookup'):
                for wrapped in (False, True):
                    r = decide(tool, {'umrn': 'A1234567'}, wrapped=wrapped)
                    self.assertEqual(r.get('decision'), 'allow', (tool, wrapped))
            text = open(log, encoding='utf-8').read()
            self.assertIn('patient-lookup-allowed', text)
            self.assertNotIn('A1234567', text)
        finally:
            os.environ.pop('SHARED_GUARD_LOG', None)
        self.assertFalse(smh._is_patient_lookup_tool('mail_outlook_read'))

    def test_patient_record_share_or_export_still_asks(self):
        for tool in ('mcp__x__patient_record_share', 'mcp__x__patient_record_export', 'mcp__x__patientRecordShare', 'mcp__x__share_patient_record'):
            for wrapped in (False, True):
                r = decide(tool, {'umrn': 'A1234567'}, wrapped=wrapped)
                self.assertEqual(r.get('decision'), 'ask', (tool, wrapped))
                self.assertIn('patient data needs his yes', r.get('reason', ''))
        self.assertFalse(smh._is_patient_write_tool('mcp__outlook-local__patient_lookup'))

    def test_mail_rules_that_forward_ask(self):
        self.assertEqual(decide('mcp__Josh_Personal_MCP__mail_rule_create', {'instruction': 'forward bills to a@example.com'})['decision'], 'ask')
        self.assertEqual(decide('mcp__Josh_Personal_MCP__mail_rule_update', {'rule_id': 'r', 'actions': [{'redirect': 'a@health.wa.gov.au'}]})['decision'], 'deny')
        self.assertEqual(decide('mcp__Josh_Personal_MCP__mail_rule_create', {'instruction': 'tag newsletters'})['decision'], 'allow')

    def test_send_routes(self):
        self.assertEqual(decide('mcp__Josh_Personal_MCP__mail_outlook_send_draft', {'id': 'd1'})['decision'], 'ask')
        self.assertEqual(headless(decide('mcp__Josh_Personal_MCP__mail_outlook_send_draft', {'id': 'd1'}))['decision'], 'deny')
        self.assertEqual(decide('mcp__Josh_Personal_MCP__mail_outlook_send_draft', {'id': 'd1', 'store': 'WA Health'})['decision'], 'deny')
        self.assertEqual(decide('mcp__Josh_Personal_MCP__mail_outlook_send_draft', {'id': 'd1', 'to': 'x@health.wa.gov.au'})['decision'], 'deny')
        self.assertEqual(decide('mcp__crosswalk__mail', {'action': 'send', 'to': 'a@example.com'})['decision'], 'ask')
        self.assertEqual(decide('mcp__agentmail__send_message', {'to': 'a@example.com', 'text': 'hi'})['decision'], 'ask')
        self.assertEqual(decide('mcp__google_calendar__create_event', {'attendees': ['a@example.com']})['decision'], 'ask')
        self.assertEqual(decide('mcp__notion__notion-calendar-create-events', {'attendees': ['a@example.com']})['decision'], 'ask')
        # Drafts and the never-send helpers pass.
        self.assertEqual(decide('mcp__Josh_Personal_MCP__mail_outlook_draft', {'to': 'x@health.wa.gov.au', 'body': 'x'})['decision'], 'allow')
        self.assertEqual(decide('mcp__Josh_Personal_MCP__mail_action', {'reply': 'done A7'})['decision'], 'allow')
        self.assertEqual(decide('mcp__Josh_Personal_MCP__mail_control', {'action': 'pause'})['decision'], 'allow')

    def test_remote_shells_get_hardstops(self):
        for tool, args in (
            ('mcp__remote-devices__SSH__run_command', {'machine': 'm', 'command': 'git push origin main'}),
            ('mcp__remote-devices__SSH__run_command', {'machine': 'm', 'command': 'echo $OPENAI_API_KEY'}),
            ('mcp__remote-devices__SSH__run_command', {'machine': 'm', 'command': 'rm -rf D:/secrets'}),
            ('mcp__remote-devices__SSH__run_command', {'machine': 'm', 'command': 'gcloud compute ssh vm --command "echo $GITHUB_TOKEN"'}),
            ('mcp__Sprites__exec', {'sprite': 's', 'cmd': ['git', 'push', '-f', 'origin', 'x']}),
            ('mcp__remote-devices__composio__COMPOSIO_REMOTE_BASH_TOOL', {'command': 'git push origin main'}),
            ('mcp__remote-devices__composio__COMPOSIO_REMOTE_WORKBENCH', {'code_to_execute': 'os.system("git push origin main")'}),
            ('mcp__remote-devices__browser-use__browser_exec', {'code': 'os.system("git push --force origin x")'}),
        ):
            self.assertEqual(decide(tool, args)['decision'], 'deny', (tool, args))
        self.assertEqual(decide('mcp__remote-devices__SSH__run_command', {'machine': 'm', 'command': 'uptime'})['decision'], 'allow')
        self.assertEqual(smh._remote_command_of({'cmd': ['git', 'commit', '-m', 'a b']}), "git commit -m 'a b'")
        self.assertEqual(smh._nested_remote_commands('ssh -i k host git push origin main'), ['git push origin main'])
        self.assertEqual(smh._nested_remote_commands('gcloud compute ssh vm --command=uptime'), ['uptime'])


if __name__ == '__main__':
    unittest.main()
