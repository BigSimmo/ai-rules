"""Offline synthetic regressions for the Antigravity Stop transcript contract."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HOOK = Path(__file__).resolve().parents[1] / 'hooks-src' / 'supermemory_hook.py'
spec = importlib.util.spec_from_file_location('sm_hook', HOOK)
assert spec is not None and spec.loader is not None
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)


class Capture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tp = self.tmp / 'transcript.jsonl'
        self.state_dir = self.tmp / 'state'
        self.next_step = 0
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch.object(hook, '_state_dir_for', return_value=self.state_dir))
        self.enterContext(patch.object(hook, 'log_event', return_value=None))
        self.enterContext(patch.object(hook, 'load_api_key', return_value='offline-placeholder'))
        self.api = self.enterContext(patch.object(hook, 'api_post', return_value={'id': 'offline', 'status': 'queued'}))
        self.search = self.enterContext(patch.object(hook, '_search_all_spaces', return_value=([], {})))

    def row(self, kind, content='', **fields):
        with self.tp.open('a', encoding='utf-8') as f:
            f.write(json.dumps(dict(type=kind, step_index=self.next_step, content=content, **fields)) + '\n')
        self.next_step += 1

    def model(self, text, **fields):
        self.row('PLANNER_RESPONSE', text, source='MODEL', **fields)

    def stop(self, **fields):
        return hook.handle_stop(dict(conversationId='sandbox', transcriptPath=str(self.tp), **fields), 'gemini')

    def state(self):
        return hook.load_state('sandbox', self.state_dir)

    def clean_turn(self, **fields):
        self.row('USER_INPUT', 'Explain the prism build fixture', **fields)
        self.model('CLEAN-PRISM fixture result')

    def assert_only_clean_turn(self):
        self.api.assert_called_once()
        content = self.api.call_args.args[2]['content']
        self.assertEqual(content.split('\n', 1)[1], '[user]\nExplain the prism build fixture\n\n[assistant]\nCLEAN-PRISM fixture result')

    def assert_never_saved(self):
        """Nothing is sent now, on a later turn, or when a later event names no mail."""
        self.api.assert_not_called()
        self.clean_turn()
        self.stop()
        self.api.assert_not_called()

    def test_online_mail_tools_skip_auto_capture_without_marking_session_private(self):
        for number, name in enumerate(('mail_search', 'mcp__josh_gateway__mail_read', 'mail_thread',
                                       'outlook_read', 'patient_lookup')):
            with self.subTest(name=name):
                self.api.reset_mock()
                self.tp = self.tmp / f'chat-{number}.jsonl'
                self.next_step = 0
                cid = f'chat-{number}'
                self.clean_turn()
                self.model('WORKING', toolCall={'name': name})
                self.clean_turn()
                hook.handle_stop(dict(conversationId=cid, transcriptPath=str(self.tp)), 'gemini')
                self.api.assert_not_called()
                st = hook.load_state(cid, self.state_dir)
                self.assertTrue(st.get('workMailAutoSkip'))
                self.assertFalse(st.get('privacyBlocked'))
                self.assertFalse((self.state_dir / f'{cid}.privacy_blocked.txt').exists())
                # Explicit /remember MCP calls still work behind the shared content filter.
                allow = hook.handle_pre_tool({
                    'conversationId': cid,
                    'tool_name': 'call_mcp_tool',
                    'tool_input': {'ServerName': 'supermemory', 'ToolName': 'add_memory', 'Arguments': {'content': 'Clean architecture note.'}},
                })
                self.assertEqual(allow.get('decision'), 'allow')
                deny = hook.handle_pre_tool({
                    'conversationId': cid,
                    'tool_name': 'call_mcp_tool',
                    'tool_input': {'ServerName': 'supermemory', 'ToolName': 'add_memory', 'Arguments': {'content': 'Patient: Jane Citizen, UMRN A1234567'}},
                })
                self.assertEqual(deny.get('decision'), 'deny')

    def test_search_everywhere_is_source_and_result_aware(self):
        # Explicit non-mail sources allow capture and never mark private.
        self.clean_turn()
        self.model('WORKING', toolCall={'name': 'call_mcp_tool', 'args': {
            'ServerName': 'search-everywhere', 'ToolName': 'search_everywhere',
            'Arguments': {'query': 'switchboard', 'sources': ['pc_files', 'drive']},
        }})
        self.stop()
        self.assert_only_clean_turn()
        self.assertFalse(self.state().get('privacyBlocked'))
        self.assertFalse(self.state().get('workMailAutoSkip'))

        # Omitted sources with non-mail results (and zero-count mail status) allow capture.
        self.api.reset_mock()
        self.tp = self.tmp / 'se-nonmail-result.jsonl'
        self.next_step = 0
        self.clean_turn()
        self.model('WORKING', toolCall={'name': 'mcp__search-everywhere__search_everywhere', 'args': {'query': 'switchboard'}})
        self.row('TOOL_RESULT', json.dumps({
            'results': [{'source': 'pc_files', 'title': 'plan.md'}],
            'statuses': [{'source': 'mail_wa_health', 'count': 0}],
        }))
        hook.handle_stop(dict(conversationId='se-nonmail', transcriptPath=str(self.tp)), 'gemini')
        self.api.assert_called_once()

        # Explicit mail_wa_health source skips auto-capture without setting privacyBlocked.
        self.api.reset_mock()
        self.tp = self.tmp / 'se-wamail-source.jsonl'
        self.next_step = 0
        self.clean_turn()
        self.model('WORKING', toolCall={'name': 'call_mcp_tool', 'args': {
            'ServerName': 'search-everywhere', 'ToolName': 'search',
            'Arguments': json.dumps({'query': 'roster', 'sources': ['mail_wa_health']}),
        }})
        hook.handle_stop(dict(conversationId='se-wamail', transcriptPath=str(self.tp)), 'gemini')
        self.api.assert_not_called()
        st = hook.load_state('se-wamail', self.state_dir)
        self.assertTrue(st.get('workMailAutoSkip'))
        self.assertFalse(st.get('privacyBlocked'))

        # Omitted sources whose result contains mail_archive skips auto-capture.
        self.api.reset_mock()
        self.tp = self.tmp / 'se-wamail-result.jsonl'
        self.next_step = 0
        self.clean_turn()
        self.model('WORKING', toolCall={'name': 'search_everywhere', 'args': {'query': 'roster'}})
        self.row('TOOL_RESULT', json.dumps({'results': [{'source': 'mail_archive', 'title': 'old mail'}]}))
        hook.handle_stop(dict(conversationId='se-archive', transcriptPath=str(self.tp)), 'gemini')
        self.api.assert_not_called()
        self.assertTrue(hook.load_state('se-archive', self.state_dir).get('workMailAutoSkip'))

        # Prefixed Antigravity tool output with escaped quotes: WA Health result holds; zero-hit status allows.
        self.api.reset_mock()
        self.tp = self.tmp / 'se-prefixed-mail.jsonl'
        self.next_step = 0
        self.clean_turn()
        self.model('WORKING', toolCall={'name': 'search_everywhere', 'args': {'query': 'roster'}})
        self.row('TOOL_RESULT', 'Created At: 2026-12-24\nDuration: 14s\n' + json.dumps({'results': [{'source': 'mail_wa_health', 'title': 'inbox'}]}))
        hook.handle_stop(dict(conversationId='se-prefixed-mail', transcriptPath=str(self.tp)), 'gemini')
        self.api.assert_not_called()
        self.assertTrue(hook.load_state('se-prefixed-mail', self.state_dir).get('workMailAutoSkip'))

        self.api.reset_mock()
        self.tp = self.tmp / 'se-prefixed-nomail.jsonl'
        self.next_step = 0
        self.clean_turn()
        self.model('WORKING', toolCall={'name': 'search_everywhere', 'args': {'query': 'plan'}})
        self.row('TOOL_RESULT', 'Created At: 2026-12-24\nDuration: 2s\n' + json.dumps({
            'results': [{'source': 'notion', 'title': 'Plan'}],
            'sources': {'mail_wa_health': {'status': 'ok', 'count': 0}},
        }))
        hook.handle_stop(dict(conversationId='se-prefixed-nomail', transcriptPath=str(self.tp)), 'gemini')
        self.api.assert_called_once()

        # Parallel tool batch: 6 unrelated tool results before the mail_wa_health result still skip auto-capture.
        self.api.reset_mock()
        self.tp = self.tmp / 'se-batch-mail.jsonl'
        self.next_step = 0
        self.clean_turn()
        self.model('WORKING', toolCall={'name': 'search_everywhere', 'args': {'query': 'roster'}})
        for i in range(6):
            self.row('TOOL_RESULT', f'unrelated tool output {i}')
        self.row('TOOL_RESULT', 'Duration: 14s\n' + json.dumps({'results': [{'source': 'mail_wa_health', 'title': 'late result'}]}))
        hook.handle_stop(dict(conversationId='se-batch-mail', transcriptPath=str(self.tp)), 'gemini')
        self.api.assert_not_called()
        self.assertTrue(hook.load_state('se-batch-mail', self.state_dir).get('workMailAutoSkip'))

    def test_outlook_and_mail_metadata_tools_allow_capture(self):
        for number, call in enumerate((
            {'name': 'outlook_stores'},
            {'name': 'outlook_folders'},
            {'name': 'outlook_shifts'},
            {'name': 'outlook_tasks'},
            {'name': 'mail_notifications'},
            {'name': 'mail_rule_list'},
            {'name': 'call_mcp_tool', 'args': {'ServerName': 'outlook-local', 'ToolName': 'outlook_tasks'}},
        )):
            with self.subTest(call=call):
                self.api.reset_mock()
                self.tp = self.tmp / f'meta-{number}.jsonl'
                self.next_step = 0
                self.clean_turn()
                self.model('WORKING', toolCall=call)
                hook.handle_stop(dict(conversationId=f'meta-{number}', transcriptPath=str(self.tp)), 'gemini')
                self.api.assert_called_once()

    def test_work_calendar_and_letters_tools_skip_auto_capture_only(self):
        # Josh, 26 Dec 2026: "Yes, close the gaps, keep the rest".
        for number, call in enumerate((
            {'name': 'outlook_calendar'},
            {'name': 'outlook_event'},
            {'name': 'mail_calendar'},
            {'name': 'mcp__outlook-local__documents_search'},
            {'name': 'call_mcp_tool', 'args': {'ServerName': 'outlook-local', 'ToolName': 'outlook_calendar'}},
            {'name': 'call_mcp_tool', 'args': {'ServerName': 'outlook-local', 'ToolName': 'documents_search'}},
            {'name': 'run_batch', 'args': {'tools': [{'tool_slug': 'documents_search'}]}},
            {'name': 'search_everywhere', 'args': {'query': 'x', 'sources': ['calendar_wa_health']}},
        )):
            with self.subTest(call=call):
                self.api.reset_mock()
                self.tp = self.tmp / f'calendar-{number}.jsonl'
                self.next_step = 0
                cid = f'calendar-{number}'
                self.clean_turn()
                self.model('WORKING', toolCall=call)
                self.clean_turn()
                hook.handle_stop(dict(conversationId=cid, transcriptPath=str(self.tp)), 'gemini')
                self.api.assert_not_called()
                st = hook.load_state(cid, self.state_dir)
                self.assertTrue(st.get('workMailAutoSkip'))
                self.assertFalse(st.get('privacyBlocked'))
                self.assertEqual(hook.handle_pre_tool({
                    'conversationId': cid,
                    'tool_name': 'call_mcp_tool',
                    'tool_input': {'ServerName': 'supermemory', 'ToolName': 'add_memory', 'Arguments': {'content': 'Clean architecture note.'}},
                }).get('decision'), 'allow')

    def test_talking_about_the_calendar_is_not_using_it(self):
        self.row('USER_INPUT', 'Why is outlook_calendar slow, and documents_search?')
        self.model('The documents_search index was stale.')
        self.stop()
        self.api.assert_called_once()
        with self.tp.open('a', encoding='utf-8') as f:
            f.write('{"type": "PLANNER_RESPONSE", "content": "The documents_search ind')
        self.stop()
        self.assertFalse(self.state().get('workMailAutoSkip'))

    def test_a_damaged_line_naming_the_calendar_tool_holds_the_chat(self):
        self.clean_turn()
        with self.tp.open('a', encoding='utf-8') as f:
            f.write('{"type": "PLANNER_RESPONSE", "toolCall": {"name": "outlook_calendar", "ar')
        self.stop()
        self.api.assert_not_called()

    CHILD = '11111111-2222-4333-8444-555555555555'

    def chat_folder(self, chat_id):
        logs = self.tmp / 'brain' / chat_id / '.system_generated' / 'logs'
        logs.mkdir(parents=True)
        self.tp, self.next_step = logs / 'transcript.jsonl', 0

    def parent_with_helper(self, helper_tool=None):
        self.chat_folder(self.CHILD)
        self.clean_turn()
        if helper_tool:
            self.model('WORKING', tool_calls=[{'name': helper_tool}])
        self.chat_folder('parent')
        self.clean_turn()
        self.model('', tool_calls=[{'name': 'invoke_subagent', 'args': {'Prompt': 'Synthetic job'}}])
        self.row('GENERIC', f'Created helper {self.CHILD}')
        self.clean_turn()
        self.stop()

    def test_helper_that_used_mail_keeps_the_parent_unsaved(self):
        self.parent_with_helper('mail_read')
        self.assert_never_saved()

    def test_ordinary_helper_leaves_the_parent_saving(self):
        self.parent_with_helper('view_file')
        self.api.assert_called_once()
        self.assertIn('CLEAN-PRISM fixture result', self.api.call_args.args[2]['content'])

    def test_helper_without_a_record_holds_the_chat_until_it_is_found(self):
        self.clean_turn()
        self.model('', tool_calls=[{'name': 'invoke_subagent'}])
        self.row('GENERIC', f'Created helper {self.CHILD}')
        self.stop()
        self.api.assert_not_called()
        self.assertFalse(self.state().get('workMailAutoSkip'))

    def test_a_late_helper_record_lets_the_chat_be_saved(self):
        self.chat_folder('parent')
        self.clean_turn()
        self.model('', tool_calls=[{'name': 'invoke_subagent'}])
        self.row('GENERIC', f'Created helper {self.CHILD}')
        self.stop()
        self.api.assert_not_called()
        parent = self.tp
        self.chat_folder(self.CHILD)
        self.clean_turn()
        self.tp = parent
        self.stop()
        self.assert_only_clean_turn()

    def test_one_call_that_starts_two_helpers_needs_both_records(self):
        self.chat_folder(self.CHILD)
        self.clean_turn()
        self.clean_turn()
        self.chat_folder('parent')
        self.clean_turn()
        self.model('', tool_calls=[{'name': 'invoke_subagent', 'args': {'Subagents': [{'Role': 'a'}, {'Role': 'b'}]}}])
        self.row('GENERIC', f'Created helper {self.CHILD}')
        self.stop()
        self.api.assert_not_called()

    def test_helper_named_only_in_the_full_record_is_checked(self):
        self.chat_folder(self.CHILD)
        self.model('WORKING', tool_calls=[{'name': 'mail_read'}])
        self.chat_folder('parent')
        self.clean_turn()
        self.model('', toolCall={'name': 'invoke_subagent'})
        self.row('GENERIC', 'Created', truncated_fields=['content'])
        self.tp.with_name('transcript_full.jsonl').write_text(json.dumps({
            'step_index': 3, 'type': 'GENERIC', 'content': f'Created helper {self.CHILD}'}) + '\n', encoding='utf-8')
        self.clean_turn()
        self.stop()
        self.assert_never_saved()

    def test_damaged_or_empty_helper_record_holds_the_parent(self):
        child = self.CHILD[:-1] + '0'
        self.chat_folder(child)
        self.tp.write_text('{"step_index": 9, "tool_calls": [{"name": "mail_read', encoding='utf-8')
        self.chat_folder('parent-mail')
        self.clean_turn()
        self.model('', tool_calls=[{'name': 'invoke_subagent'}])
        self.row('GENERIC', f'Created helper {child}')
        self.stop()
        self.api.assert_not_called()

        for number, damage in enumerate(('{"step_index": 9, "tool_calls": [{"name": "read_fi', '')):
            with self.subTest(damage=damage):
                self.api.reset_mock()
                child = self.CHILD[:-1] + str(number + 1)
                self.chat_folder(child)
                self.tp.write_text(damage, encoding='utf-8')
                self.chat_folder(f'parent-{number}')
                self.clean_turn()
                self.model('', tool_calls=[{'name': 'invoke_subagent'}])
                self.row('GENERIC', f'Created helper {child}')
                hook.handle_stop(dict(conversationId=f'parent-{number}', transcriptPath=str(self.tp)), 'gemini')
                self.api.assert_not_called()

    def test_cut_short_nonmail_tool_arguments_allow_capture(self):
        for field in ('args', 'arguments', 'tool_input', 'toolInput', 'metadata'):
            with self.subTest(field=field):
                self.api.reset_mock()
                self.tp = self.tmp / f'{field}.jsonl'
                self.next_step = 0
                self.model('WORKING', name='call_mcp_tool', truncated_fields=[field])
                self.clean_turn()
                hook.handle_stop(dict(conversationId=field, transcriptPath=str(self.tp)), 'gemini')
                self.api.assert_called_once()

    def test_cut_short_list_written_as_text_allows_ordinary_capture(self):
        self.model('WORKING', truncated_fields='tool_calls')
        self.clean_turn()
        self.stop()
        self.assert_only_clean_turn()

    def test_cut_short_tool_call_is_read_from_the_full_record(self):
        self.model('WORKING', truncated_fields=['tool_calls'])
        full = self.tp.with_name('transcript_full.jsonl')
        for name, saved in (('mail_read', 0), ('view_file', 1)):
            with self.subTest(name=name):
                full.write_text(json.dumps({'step_index': 0, 'tool_calls': [{'name': name}]}) + '\n', encoding='utf-8')
                self.clean_turn()
                hook.handle_stop(dict(conversationId=name, transcriptPath=str(self.tp)), 'gemini')
                self.assertEqual(self.api.call_count, saved)

    def test_subagent_stop_never_captures_or_advances_parent(self):
        self.clean_turn()
        for flag in ('subagentType', 'subagent_type', 'subagent'):
            with self.subTest(flag=flag):
                self.stop(**{flag: 'synthetic-leaf'})
                self.api.assert_not_called()
        self.stop(subagent=False)
        self.assert_only_clean_turn()

    def test_string_tool_keeps_the_whole_chat_unsaved(self):
        self.row('USER_INPUT', 'Synthetic request')
        self.model('WORKING', toolCall='mcp__josh_mail__mail_outlook_read')
        self.model('NOT-FOR-CAPTURE')
        self.clean_turn()
        self.stop()
        self.assert_never_saved()

    def test_older_unread_turn_does_not_consume_pending_event(self):
        self.row('USER_INPUT', 'Older unrelated request')
        self.model('Older reply')
        hook.handle_pre_invocation({'conversationId': 'sandbox', 'patientMail': True,
                                    'lastUserInput': 'Delayed synthetic request'})
        self.stop()
        self.row('USER_INPUT', 'Delayed synthetic request')
        self.model('NOT-FOR-CAPTURE')
        self.stop()
        self.api.assert_not_called()
        hook.handle_pre_invocation({'conversationId': 'sandbox', 'lastUserInput': 'Explain the prism build fixture',
                                    'turnId': 'next-clean'})
        self.clean_turn(turnId='next-clean')
        self.stop()
        self.assert_only_clean_turn()
        self.assertNotIn('patientMailPending', self.state())

    def test_repeated_clean_prompt_cannot_release_earlier_mail_turn(self):
        self.clean_turn()
        hook.handle_pre_invocation({'conversationId': 'sandbox', 'patientMail': True})
        self.row('USER_INPUT', 'Delayed synthetic request')
        self.model('NOT-FOR-CAPTURE')
        hook.handle_pre_invocation({'conversationId': 'sandbox', 'lastUserInput': 'Explain the prism build fixture',
                                    'turnId': 'next-clean'})
        self.clean_turn(turnId='next-clean')
        self.stop()
        self.assert_only_clean_turn()

    def test_same_text_delayed_private_turn_cannot_impersonate_clean_turn(self):
        prompt = 'Explain the prism build fixture'
        hook.handle_pre_invocation({'conversationId': 'sandbox', 'patientMail': True,
                                    'lastUserInput': prompt, 'turnId': 'private-one'})
        hook.handle_pre_invocation({'conversationId': 'sandbox', 'lastUserInput': prompt,
                                    'turnId': 'clean-two'})
        self.row('USER_INPUT', prompt, turnId='private-one')
        self.model('NOT-FOR-CAPTURE')
        self.stop()
        self.api.assert_not_called()
        self.row('USER_INPUT', prompt, turnId='clean-two')
        self.model('CLEAN-PRISM fixture result')
        self.stop()
        self.assert_only_clean_turn()

    def test_missing_identity_cannot_release_on_text_alone(self):
        hook.handle_pre_invocation({'conversationId': 'sandbox', 'patientMail': True})
        hook.handle_pre_invocation({'conversationId': 'sandbox', 'lastUserInput': 'Explain the prism build fixture'})
        self.clean_turn()
        self.stop()
        self.api.assert_not_called()
        self.assertTrue(self.state()['patientMailPending'])

    def test_unflagged_retry_of_same_turn_does_not_release_it(self):
        event = {'conversationId': 'sandbox', 'turnId': 'retry-one',
                 'lastUserInput': 'Explain the prism build fixture'}
        hook.handle_pre_invocation(dict(event, patientMail=True))
        hook.handle_pre_invocation(event)
        self.clean_turn(turnId='retry-one')
        self.stop()
        self.api.assert_not_called()
        self.search.assert_not_called()

    def test_held_id_stays_excluded_after_clean_turn(self):
        event = {'conversationId': 'sandbox', 'turnId': 'private-one',
                 'lastUserInput': 'Synthetic delayed request'}
        hook.handle_pre_invocation(dict(event, patientMail=True))
        self.row('USER_INPUT', event['lastUserInput'], turnId='private-one')
        self.model('NOT-FOR-CAPTURE')
        self.stop()
        hook.handle_pre_invocation({'conversationId': 'sandbox', 'turnId': 'clean-two',
                                    'lastUserInput': 'Explain the prism build fixture'})
        self.clean_turn(turnId='clean-two')
        self.stop()
        self.assert_only_clean_turn()
        self.api.reset_mock()
        self.search.reset_mock()
        hook.handle_pre_invocation(event)
        self.row('USER_INPUT', event['lastUserInput'], turnId='private-one')
        self.model('NOT-FOR-CAPTURE-RETRY')
        self.stop()
        self.api.assert_not_called()
        self.search.assert_not_called()
        self.clean_turn(turnId='clean-three')
        self.stop()
        self.assert_only_clean_turn()

    def test_private_tool_row_blocks_entire_transcript(self):
        self.row('USER_INPUT', 'Synthetic request')
        self.model('<private>synthetic only</private>', toolCall={'name': 'calculator'})
        self.model('ORDINARY')
        self.stop()
        self.api.assert_not_called()

    def test_generic_name_cannot_mask_sensitive_tool_alias(self):
        self.row('USER_INPUT', 'Synthetic request')
        self.row('TOOL_RESULT', name='wrapper', tool_name='outlook_read')
        self.model('ORDINARY')
        self.clean_turn()
        self.stop()
        self.assert_never_saved()

    def test_named_mail_tool_keeps_the_whole_chat_unsaved(self):
        self.row('USER_INPUT', 'Synthetic tool request')
        self.model('NOT-FOR-CAPTURE', tool_calls=[{'function': {'name': 'mcp__josh_mail__mail_outlook_read'}}])
        self.model('UNMARKED-RESPONSE')
        self.clean_turn()
        self.stop()
        self.assert_never_saved()

    def test_native_mcp_tool_call_wrapper_keeps_the_whole_chat_unsaved(self):
        self.row('USER_INPUT', 'Summarize the synthetic fixture')
        self.model('WORKING', toolCall={'name': 'call_mcp_tool', 'args': {
            'ServerName': 'josh-mail', 'ToolName': 'mail_outlook_read',
        }})
        self.model('UNMARKED-RESPONSE')
        self.clean_turn()
        self.stop()
        self.assert_never_saved()

    def test_recovered_full_tool_result_can_quarantine_turn(self):
        self.row('USER_INPUT', 'Summarize the synthetic fixture')
        self.model('BUFFERED-FINAL')
        self.row('TOOL_RESULT', 'Preview only', truncated_fields=['content'])
        self.tp.with_name('transcript_full.jsonl').write_text(
            json.dumps({'step_index': 2, 'content': 'Synthetic patient email fixture'}) + '\n',
            encoding='utf-8',
        )
        self.clean_turn()
        self.stop()
        self.assert_only_clean_turn()

    def test_clean_prompt_still_uses_recall(self):
        hook.handle_pre_invocation({'conversationId': 'sandbox', 'lastUserInput': 'Explain the prism build fixture'})
        self.search.assert_called_once()

    def test_unrelated_tool_stays_eligible(self):
        self.row('USER_INPUT', 'Explain the prism build fixture')
        self.model('WORKING', tool_calls=[{'function': {'name': 'fake_calculator'}}])
        self.model('CLEAN-PRISM fixture result')
        self.stop()
        self.assert_only_clean_turn()

    def test_late_marker_drops_buffer_but_not_adjacent_turn(self):
        self.row('USER_INPUT', 'Summarize the synthetic fixture')
        self.model('BEFORE-MARKER', tool_calls=[{}])
        self.row('TOOL_RESULT', {'classification': 'patient email'})
        self.model('AFTER-MARKER')
        self.clean_turn()
        self.stop()
        self.assert_only_clean_turn()

    def test_cross_stop_buffer_and_flag_then_recover(self):
        self.row('USER_INPUT', 'Summarize the synthetic fixture')
        self.model('BUFFERED-CHUNK', tool_calls=[{}])
        self.stop()
        self.api.assert_not_called()
        self.row('TOOL_RESULT', 'FLAGGED-FIXTURE', patient_mail=True)
        self.stop()
        self.api.assert_not_called()
        self.assertTrue(self.state()['lastTurnExcluded'])
        self.model('UNMARKED-TAIL')
        self.stop()
        self.api.assert_not_called()
        self.clean_turn()
        self.stop()
        self.stop()
        self.assert_only_clean_turn()
        self.assertFalse(self.state()['lastTurnExcluded'])

    def test_stop_flag_suppresses_buffer_and_tail(self):
        self.row('USER_INPUT', 'Summarize the synthetic fixture')
        self.model('UNMARKED-FIXTURE')
        self.stop(patientMail=True)
        self.api.assert_not_called()
        self.assertTrue(self.state()['lastTurnExcluded'])
        self.model('UNMARKED-TAIL')
        hook.handle_pre_invocation({'conversationId': 'sandbox', 'lastUserInput': 'Explain the prism build fixture',
                                    'turnId': 'next-clean'})
        self.clean_turn(turnId='next-clean')
        self.stop()
        self.assert_only_clean_turn()
        self.assertNotIn('patientMailPending', self.state())

    def test_visible_mail_text_does_not_disable_later_idless_work(self):
        # PR #841: plain "patient mail" wording no longer locks the session or skips PreInvocation recall;
        # that turn alone is still excluded from automatic capture on Stop.
        prompt = 'Summarize the patient mail fixture'
        event = {'conversationId': 'sandbox', 'lastUserInput': prompt}
        hook.handle_pre_invocation(event)
        self.search.assert_called_once()
        self.row('USER_INPUT', prompt)
        self.model('NOT-FOR-CAPTURE')
        self.stop(lastUserInput=prompt)
        self.api.assert_not_called()
        self.assertNotIn('patientMailPending', self.state())
        self.assertNotIn('mailTextPending', self.state())
        self.assertFalse(self.state().get('privacyBlocked'))
        self.search.reset_mock()
        hook.handle_pre_invocation({'conversationId': 'sandbox',
                                    'lastUserInput': 'Explain the prism build fixture'})
        self.search.assert_called_once()
        self.clean_turn()
        self.stop()
        self.assert_only_clean_turn()

    def test_delayed_text_resumes_after_visible_boundary(self):
        # PR #841: plain "patient email" wording in PreInvocation does not hold unrelated turns;
        # when that turn itself appears in the transcript, only that turn is excluded from auto-capture.
        prompt = 'Summarize patient email fixture'
        hook.handle_pre_invocation({'conversationId': 'sandbox', 'lastUserInput': prompt})
        self.stop()
        self.row('USER_INPUT', 'Earlier unread row')
        self.model('UNRELATED')
        self.stop()
        self.api.assert_called_once()
        self.assertNotIn('mailTextPending', self.state())
        self.api.reset_mock()
        self.row('USER_INPUT', prompt)
        self.model('NOT-FOR-CAPTURE')
        self.clean_turn()
        self.stop()
        self.assert_only_clean_turn()

    def test_visible_text_does_not_cancel_an_opaque_flag(self):
        hook.handle_pre_invocation({'conversationId': 'sandbox', 'patientMail': True})
        prompt = 'Summarize patient email fixture'
        hook.handle_pre_invocation({'conversationId': 'sandbox', 'lastUserInput': prompt})
        self.row('USER_INPUT', prompt)
        self.model('NOT-FOR-CAPTURE')
        self.clean_turn()
        self.stop()
        self.assertTrue(self.state()['patientMailPending'])
        self.api.assert_not_called()

    def test_patient_mail_prompt_allows_recall_while_host_markers_skip_recall(self):
        # PR #841: plain prompt wording allows recall without holding the session;
        # real host mail flags and mail metadata markers still skip recall and set patientMailPending.
        hook.handle_pre_invocation({'conversationId': 'sandbox', 'lastUserInput': 'Summarize the patient mail fixture'})
        self.search.assert_called_once()
        self.assertNotIn('patientMailPending', self.state())
        self.assertNotIn('mailTextPending', self.state())

        for cid, extra in (
            ('sandbox-flagged', {'patientMail': True}),
            ('sandbox-meta', {'metadata': {'classification': 'patient-mail'}}),
        ):
            with self.subTest(cid=cid):
                self.search.reset_mock()
                hook.handle_pre_invocation({'conversationId': cid, 'lastUserInput': 'Explain the prism build fixture', **extra})
                self.search.assert_not_called()
                self.assertTrue(hook.load_state(cid, self.state_dir).get('patientMailPending'))

    def test_pre_invocation_flag_survives_missing_transcript(self):
        hook.handle_pre_invocation({'session_id': 'sandbox', 'metadata': {'patientMail': True}})
        self.assertTrue(self.state().get('patientMailPending'))
        self.stop()
        self.assertTrue(self.state().get('patientMailPending'))
        self.model('ORPHAN-BEFORE-USER')
        self.stop()
        self.assertTrue(self.state().get('patientMailPending'))
        self.api.assert_not_called()
        self.row('USER_INPUT', 'Summarize the synthetic fixture')
        self.model('UNMARKED-OUTPUT')
        self.stop()
        self.api.assert_not_called()
        self.assertTrue(self.state()['lastTurnExcluded'])
        self.assertTrue(self.state().get('patientMailPending'))
        hook.handle_pre_invocation({'conversationId': 'sandbox', 'lastUserInput': 'Explain the prism build fixture',
                                    'turnId': 'next-clean'})
        self.clean_turn(turnId='next-clean')
        self.stop()
        self.assert_only_clean_turn()
        self.assertNotIn('patientMailPending', self.state())

    def test_missing_full_text_withholds_turn(self):
        self.row('USER_INPUT', 'Summarize the synthetic fixture')
        self.row('TOOL_RESULT', 'Preview only', truncated_fields=['content'])
        self.model('UNMARKED-OUTPUT')
        self.clean_turn()
        self.stop()
        self.assert_only_clean_turn()

    def test_tool_marker_after_final_row_before_stop_withholds_turn(self):
        self.row('USER_INPUT', 'Summarize the synthetic fixture')
        self.model('BUFFERED-FINAL')
        self.row('TOOL_RESULT', 'Generic fixture result', metadata={'classification': 'patient-mail'})
        self.stop()
        self.api.assert_not_called()
        self.assertTrue(self.state()['lastTurnExcluded'])

    def test_false_marker_does_not_block_clean_turn(self):
        self.clean_turn()
        self.stop(patientMail=False)
        self.assert_only_clean_turn()

    def test_private_flag_skips_only_its_batch(self):
        # Josh, 24 Dec 2026: an incognito flag drops the batch it arrives with, unsaved, then ordinary saving resumes.
        # A flag with no prompt text names the next prompt, so the batch through that turn is dropped too.
        prompt = {'conversationId': 'sandbox', 'lastUserInput': 'Explain the prism build fixture'}
        self.clean_turn()
        self.stop(incognito=True)
        hook.handle_pre_invocation(prompt)
        self.clean_turn()
        self.stop()
        self.api.assert_not_called()
        self.assertFalse(self.state().get('privacyBlocked'))
        hook.handle_pre_invocation(prompt)
        self.clean_turn()
        self.stop()
        self.assert_only_clean_turn()

    def test_unfinished_clean_turn_waits_without_losing_prompt(self):
        self.row('USER_INPUT', 'Explain the prism build fixture')
        self.stop()
        self.api.assert_not_called()
        self.model('CLEAN-PRISM fixture result')
        self.stop()
        self.assert_only_clean_turn()

    def test_late_assistant_marker_purges_user_text(self):
        self.row('USER_INPUT', 'Summarize the synthetic fixture')
        self.model('This is patient email fixture output')
        self.stop()
        self.api.assert_not_called()
        self.assertTrue(self.state()['lastTurnExcluded'])

    def test_empty_user_row_cannot_release_quarantine(self):
        self.row('USER_INPUT', 'Summarize the patient mail fixture')
        self.model('NO-CAPTURE')
        self.stop()
        self.row('USER_INPUT')
        self.model('ORPHAN-SUFFIX')
        self.stop()
        self.api.assert_not_called()
        self.assertTrue(self.state()['lastTurnExcluded'])


class CrossPlatformPaths(unittest.TestCase):
    @unittest.skipIf(os.name == 'nt', 'POSIX CWD regression test')
    def test_posix_defaults_resolve_under_home_without_stray_cwd_dir(self):
        import subprocess
        with tempfile.TemporaryDirectory() as home_tmp, tempfile.TemporaryDirectory() as cwd_tmp:
            env = {k: v for k, v in os.environ.items() if k not in (
                'ANTIGRAVITY_CONFIG_DIR', 'GROK_CONFIG_DIR', 'GROK_SESSIONS_ROOT',
            )}
            env['HOME'] = home_tmp
            script = (
                "import importlib.util, json, pathlib\n"
                f"spec = importlib.util.spec_from_file_location('sm_posix', {str(HOOK)!r})\n"
                "m = importlib.util.module_from_spec(spec)\n"
                "spec.loader.exec_module(m)\n"
                "m.log_event('Stop', 'sid', {'k': 1}, status='work_mail_mail')\n"
                "m._state_dir_for('antigravity').mkdir(parents=True, exist_ok=True)\n"
                "print(json.dumps({\n"
                "  'agy': str(m.ANTIGRAVITY_CONFIG_DIR),\n"
                "  'grok': str(m.GROK_CONFIG_DIR),\n"
                "  'claude': str(m.CLAUDE_CREDENTIALS_FILE),\n"
                "  'sessions': str(m.GROK_SESSIONS_ROOT),\n"
                "  'runtime': m.RUNTIME_DIR,\n"
                "  'patterns': str(m.SENSITIVE_PATTERNS_FILE),\n"
                "}))\n"
            )
            proc = subprocess.run(
                [sys.executable, '-B', '-c', script],
                cwd=cwd_tmp,
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            paths = json.loads(proc.stdout)
            expected = {
                'agy': str(Path(home_tmp) / '.gemini' / 'config' / 'supermemory'),
                'grok': str(Path(home_tmp) / '.grok' / 'supermemory'),
                'claude': str(Path(home_tmp) / '.supermemory-claude' / 'credentials.json'),
                'sessions': str(Path(home_tmp) / '.grok' / 'sessions'),
                'runtime': str(Path(home_tmp) / 'LocalNotes' / 'BasicMemory' / 'curated-supermemory' / 'runtime'),
                'patterns': str(Path(home_tmp) / 'ai-rules' / 'sensitive-patterns.json'),
            }
            self.assertEqual(paths, expected)
            self.assertEqual(list(Path(cwd_tmp).iterdir()), [])
            self.assertTrue((Path(home_tmp) / '.grok' / 'supermemory' / 'hook-events.jsonl').is_file())
            self.assertTrue((Path(home_tmp) / '.gemini' / 'config' / 'supermemory' / 'state').is_dir())

    def test_windows_defaults_preserved_and_env_overrides_respected(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(os, 'name', 'nt'):
            self.assertEqual(
                str(hook._user_path(r'C:\Users\joshs\.grok\supermemory', '.grok', 'supermemory', env_var='GROK_CONFIG_DIR')),
                r'C:\Users\joshs\.grok\supermemory',
            )
        with tempfile.TemporaryDirectory() as tmp:
            override = str(Path(tmp) / 'custom-grok')
            with patch.dict(os.environ, {'GROK_CONFIG_DIR': override}, clear=True):
                self.assertEqual(
                    str(hook._user_path(r'C:\Users\joshs\.grok\supermemory', '.grok', 'supermemory', env_var='GROK_CONFIG_DIR')),
                    override,
                )


if __name__ == '__main__':
    unittest.main()