"""Exercise privacy, capture and recovery with isolated files and stubbed transports."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / 'hooks-src' / 'supermemory_hook.py'
SOP = 'The workshop procedure is to return cleaned inventory trays to the labelled shelf.'
REPLY = 'Document this general procedure in the workshop induction checklist.'
SESSION = 'synthetic-workshop'
DIRECTIVES = (
    'Do not use memory.',
    'Do not use memory for this chat. Here is my question.',
    'Don’t use Supermemory',
    'Hello!\nTurn off memory for this chat.\nPlease answer my question.',
    'Do not use memory for this chat, please.',
    'Turn off memory for this chat\r\nPlease answer my question.',
    'Keep this chat private.',
)


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.hook = self.root / 'hooks' / 'supermemory_hook.py'
        self.hook.parent.mkdir()
        shutil.copyfile(HOOK, self.hook)
        for name in ('patient_filter.py', 'light_guard.py', 'light_filter.py', 'sensitive-patterns.json'):
            shutil.copyfile(ROOT / name, self.root / name)
        self.enterContext(patch.dict(os.environ, {
            'HOME': str(self.root), 'USERPROFILE': str(self.root),
        }, clear=True))
        self.enterContext(patch('urllib.request.urlopen', side_effect=AssertionError('network forbidden')))
        spec = importlib.util.spec_from_file_location('synthetic_hook', self.hook)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.requests = []
        self.enterContext(patch.object(
            self.module, '_load_hardstops_module', side_effect=AssertionError('unexpected external policy load'),
        ))
        self.enterContext(patch.multiple(
            self.module,
            SENSITIVE_PATTERNS_FILE=self.root / 'sensitive-patterns.json',
            GROK_SESSIONS_ROOT=self.root / 'missing-sessions',
            _state_dir_for=self.state_dir,
            log_event=lambda *args, **kwargs: None,
            resolve_scope=lambda *args, **kwargs: ('fixture', 'workshop', 'fixture-scope'),
            load_api_key=lambda *args: 'fixture',
            api_post_with_status=self.post_status,
            api_post=self.post,
        ))

    def state_dir(self, client):
        return self.root / client

    def post(self, _key, route, data, **_kwargs):
        self.requests.append((route, data))
        return {'id': 'synthetic-doc', 'status': 'queued'}

    def post_status(self, key, route, data, **kwargs):
        return self.post(key, route, data, **kwargs), 200, None

    def payload(self, client, **values):
        field = 'session_id' if client == 'grok' else 'conversationId'
        return {field: SESSION, 'client': client, **values}

    def prompt(self, client, text, **values):
        if client == 'grok':
            return self.module.handle_user_prompt(self.payload(client, prompt=text, **values))
        return self.module.handle_pre_invocation(self.payload(client, lastUserInput=text, **values))

    def write_transcript(self, client, user=SOP, reply=REPLY, extra=()):
        path = self.root / (client + '.jsonl')
        if client == 'grok':
            rows = [
                {'type': 'user', 'prompt_index': 0, 'content': user},
                {'type': 'assistant', 'content': reply},
            ]
        else:
            rows = [
                {'type': 'USER_INPUT', 'step_index': 0, 'content': user},
                {'type': 'PLANNER_RESPONSE', 'step_index': 1, 'source': 'MODEL', 'content': reply},
            ]
        path.write_text(''.join(json.dumps(row) + '\n' for row in [*rows, *extra]), encoding='utf-8')
        return path

    def stop(self, client, path, **values):
        return self.module.handle_stop(self.payload(client, transcriptPath=str(path), **values), client)

    def documents(self):
        return [data['content'] for route, data in self.requests if route.endswith('/document')]

    def assert_sop(self, client, text=SOP):
        self.prompt(client, text)
        self.assertTrue(any(route.endswith('/search') for route, _ in self.requests))
        self.stop(client, self.write_transcript(client, user=text))
        self.assertEqual(len(self.documents()), 1)
        self.assertIn(SOP, self.documents()[0])
        self.assertIn(REPLY, self.documents()[0])

    def test_grok_ordinary(self):
        self.assert_sop('grok')

    def test_antigravity_ordinary(self):
        self.assert_sop('antigravity')

    def test_mail_marker_survives_each_entry_route_and_delayed_retry(self):
        m = self.module
        for client in ('antigravity', 'gemini', 'grok'):
            for route in ('start', 'prompt', 'stop', 'memory', 'ordinary', 'post'):
                if route == 'post' and client != 'grok':
                    continue
                with self.subTest(client=client, route=route), patch.dict(os.environ, {'SUPERMEMORY_HOOK_CLIENT': client}):
                    self.requests.clear()
                    sid = f'{client}-{route}'
                    event = dict(sessionId=sid, conversationId='c-' + sid, turnId='m', patientMail=True)
                    if route == 'start':
                        m.handle_session_start(event, client)
                    elif route == 'prompt':
                        if client == 'grok':
                            m.handle_user_prompt(dict(event, prompt=SOP))
                        else:
                            m.handle_pre_invocation(event)
                    elif route == 'stop':
                        m.handle_stop(event, client)
                    elif route == 'post':
                        m.handle_post_tool(event)
                    else:
                        name = 'mcp__supermemory__search_memory' if route == 'memory' else 'mcp__calculator__sum'
                        payload = dict(event, tool_name=name, tool_input={'query': SOP})
                        if route == 'ordinary':
                            ordinary = m.handle_pre_tool({'tool_name': name, 'tool_input': {'query': SOP}})
                        result = m.handle_pre_tool(payload)
                        if route == 'memory':
                            self.assertEqual(result['decision'], 'deny')
                        else:
                            self.assertEqual(result, ordinary)
                    self.assertFalse(self.requests)
                    identities = [{'sessionId': sid}]
                    if client != 'grok':
                        identities.append({'conversationId': 'c-' + sid})
                    for identity in identities:
                        retry = dict(identity, turnId='m', lastUserInput=SOP)
                        if client == 'grok':
                            m.handle_user_prompt(retry)
                        else:
                            m.handle_pre_invocation(retry)
                        m.handle_stop(dict(retry, transcriptPath=str(self.write_transcript(client))), client)
                        self.assertFalse(self.requests)

    def test_startup_disallows_new_mail_during_profile_fetch(self):
        m = self.module
        for route in ('credentials', 'profile'):
            with self.subTest(route=route):
                self.requests.clear()
                def hold(*args, **kwargs):
                    m.handle_pre_invocation(dict(sessionId=route, turnId='m', metadata={'patient_mail': True}))
                    return 'fixture' if route == 'credentials' else ('stale profile', 1)
                target = 'load_api_key' if route == 'credentials' else '_build_session_context_block'
                with patch.object(m, target, hold):
                    result = m.handle_session_start(dict(conversationId='c-' + route, sessionId=route, turnId='m'))
                self.assertFalse(result)
                self.assertFalse(self.requests)

    def test_whitespace_padded_identity_matches_canonical_session(self):
        m = self.module
        for client in ('antigravity', 'grok'):
            with self.subTest(client=client):
                event = {'session_id': '  ', 'sessionId': '  s1  ', 'incognito': True}
                m.handle_session_start(event, client)
                self.assertTrue(m.temporary({'sessionId': 's1'}, client))
                self.assertEqual(m._event_ids(event, client), ('s1',))
        self.assertEqual(m.get_session_id(event), 's1')

    def test_ordinary_tool_arguments_do_not_persist_or_block_clean_sessions(self):
        for client in ('grok', 'antigravity'):
            self.requests.clear()
            self.module.handle_pre_tool(self.payload(client, tool_name='mcp__calculator__sum',
                tool_input={'patientMail': True, 'message': 'This synthetic patient mail text is an argument.'}))
            self.assert_sop(client)

    def test_grok_explicit_mail_flag_withholds_fallback_and_later_transcript_only_for_that_session(self):
        client = 'grok'
        m = self.module
        m.handle_stop(self.payload(client, metadata={'patient_mail': True}, reason='interrupted'), client)
        m.handle_stop(self.payload(client, lastAssistantMessage=REPLY), client)
        self.stop(client, self.write_transcript(client))
        self.assertFalse(self.requests)
        text = 'An ordinary policy example uses the words patient mail. ' + SOP
        self.prompt(client, text, session_id='other', patientMail='false')
        self.stop(client, self.write_transcript(client, user=text), session_id='other')
        self.assertEqual(len(self.documents()), 1)

    def test_private_identity_in_both_directions_blocks_recall_startup_tools_and_capture(self):
        m = self.module
        client = 'antigravity'
        for i in range(3):
            with self.subTest(case=i):
                self.requests.clear()
                alias = {'sessionId': f'alias-{i}'}
                both = dict(alias, conversationId=f'conv-{i}')
                flagged, retry = ((alias, both), (both, alias), (both, {'conversationId': f'conv-{i}'}))[i]
                m.handle_pre_invocation(dict(flagged, private=True))
                m.handle_pre_invocation(dict(retry, lastUserInput=SOP))
                m.handle_session_start(retry, client)
                with patch.dict(os.environ, {'SUPERMEMORY_HOOK_CLIENT': client}):
                    tool = m.handle_pre_tool(dict(retry, tool_name='mcp__supermemory__search_memory', tool_input={'query': SOP}))
                m.handle_stop(dict(retry, transcriptPath=str(self.write_transcript(client))), client)
                self.assertFalse(self.requests)
                self.assertEqual(tool['decision'], 'deny')
                # Josh, 24 Dec 2026: the flag covers only its own batch, so the session is not private afterwards.
                self.assertFalse(m.temporary(retry, client))
        self.assert_sop(client)

    def test_mail_retry_across_aliases_is_blocked_but_confirmed_clean_turn_works(self):
        client = 'antigravity'
        m = self.module
        for i in range(3):
            with self.subTest(case=i):
                self.requests.clear()
                alias = {'session_id': f'alias-{i}'}
                both = dict(alias, conversationId=f'conv-{i}')
                flagged, retry = ((alias, both), (both, alias), (both, {'conversationId': f'conv-{i}'}))[i]
                m.handle_pre_invocation(dict(flagged, patientMail=True, turnId='m1'))
                m.handle_pre_invocation(dict(retry, turnId='m1', lastUserInput=SOP))
                path = self.write_transcript(client)
                rows = [json.loads(row) for row in path.read_text().splitlines()]
                rows[0]['turnId'] = 'm1'
                path.write_text(''.join(json.dumps(row)+'\n' for row in rows), encoding='utf-8')
                m.handle_stop(dict(retry, transcriptPath=str(path)), client)
                self.assertFalse(self.requests)
                text = 'The clean inventory checklist is filed in cabinet two.'
                m.handle_pre_invocation(dict(retry, turnId='clean', lastUserInput=text))
                with path.open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps(dict(type='USER_INPUT', step_index=2, turnId='clean', content=text))+'\n')
                    stream.write(json.dumps(dict(type='PLANNER_RESPONSE', step_index=3, source='MODEL', content=REPLY))+'\n')
                m.handle_stop(dict(retry, transcriptPath=str(path)), client)
                self.assertTrue(any(route.endswith('/search') for route, _ in self.requests))
                self.assertEqual(len(self.documents()), 1)
                self.assertIn(text, self.documents()[0])
                self.assertNotIn(SOP, self.documents()[0])
                self.requests.clear()
                m.handle_pre_invocation(dict(retry, lastUserInput='An unrelated ordinary workshop request.'))
                self.assertTrue(any(route.endswith('/search') for route, _ in self.requests))

    def test_mixed_identity_bound_document_retains_opaque_identity_and_checkpoint(self):
        client = 'antigravity'
        alias = 'synthetic-alias'
        self.stop(client, self.write_transcript(client), conversationId=None, sessionId=alias)
        path = self.write_transcript(client, extra=(
            {'type': 'USER_INPUT', 'step_index': 2, 'content': 'Additional workshop turn.'},
            {'type': 'PLANNER_RESPONSE', 'step_index': 3, 'source': 'MODEL', 'content': REPLY}))
        self.stop(client, path, sessionId=alias)
        self.assertEqual(len(self.documents()), 2)
        self.assertNotIn(SOP, self.documents()[1])
        self.assertEqual(self.requests[0][1]['id'], self.requests[1][1]['id'])
        self.assertNotIn(alias, json.dumps(self.requests))

    def test_older_recall_save_never_rewinds_accepted_stop(self):
        client = 'antigravity'
        m = self.module
        for i, text in enumerate((SOP, 'ok')):
            with self.subTest(case=i):
                self.requests.clear()
                sid = f'cursor-{i}'
                path = self.write_transcript(client)
                original = m.save_state
                injected = []
                def delayed(key, state, directory):
                    if not injected:
                        injected.append(True)
                        self.stop(client, path, conversationId=sid)
                    return original(key, state, directory)
                with patch.object(m, 'save_state', delayed):
                    self.prompt(client, text, conversationId=sid)
                self.assertTrue(injected)
                self.assertEqual(m.load_state(sid, self.state_dir(client))['lastCapturedStep'], 1)
                self.stop(client, path, conversationId=sid)
                self.assertEqual(len(self.documents()), 1)

    def test_late_stale_json_replacement_cannot_replay_acknowledged_stop(self):
        m = self.module
        client = 'antigravity'
        path = self.write_transcript(client)
        original = m._atomic_write_text
        injected = []
        def delayed(dest, text):
            if not injected and dest.suffix == '.json':
                injected.append(True)
                self.stop(client, path)
            return original(dest, text)
        with patch.object(m, '_atomic_write_text', delayed):
            self.prompt(client, SOP)
        self.assertTrue(injected)
        self.stop(client, path)
        self.assertEqual(len(self.documents()), 1)
        self.assertEqual(m.load_state(SESSION, self.state_dir(client))['lastCapturedStep'], 1)

    def test_alias_flag_arriving_at_dispatch_blocks_mixed_identity_request(self):
        m = self.module
        client = 'antigravity'
        def late(*args):
            m.temporary({'sessionId': 'secondary', 'incognito': True}, client)
            return 'fixture'
        with patch.object(m, 'load_api_key', late):
            self.prompt(client, SOP, sessionId='secondary')
            self.stop(client, self.write_transcript(client), sessionId='secondary')
        self.assertFalse(self.requests)

    def test_held_secondary_id_blocks_explicit_memory_tool_and_delayed_transcript(self):
        client = 'antigravity'
        m = self.module
        m.handle_pre_invocation(dict(sessionId='s', patientMail=True, turnId='m1'))
        event = self.payload(client, session_id='s', turnId='m1')
        result = m.handle_pre_tool(dict(event, tool_name='mcp__supermemory__search_memory', tool_input={'query': SOP}))
        self.assertEqual(result['decision'], 'deny')
        m.handle_stop(dict(event, transcriptPath=str(self.write_transcript(client))), client)
        self.assertFalse(self.requests)

    def test_held_alias_still_scans_user_directives_before_next_named_recall(self):
        client = 'antigravity'
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                sid = 'legacy' if legacy else 'named'
                if legacy:
                    self.module.save_state('default', {'lastCapturedStep': 1}, self.state_dir(client))
                else:
                    self.stop(client, self.write_transcript(client), conversationId=sid)
                self.requests.clear()
                path = self.write_transcript(client, extra=(
                    {'type': 'USER_INPUT', 'step_index': 2, 'content': 'Keep this chat private.'},))
                self.stop(client, path, conversationId=None, sessionId=sid)
                self.prompt(client, SOP, conversationId=sid)
                self.assertFalse(self.requests)
                self.assertTrue(self.module.temporary({'conversationId': sid}, client))

    def overlap(self, sid, first, second, *, pause_json=False):
        client = 'antigravity'
        original = self.module._atomic_write_text
        paused = []
        def submit(turn):
            self.module.handle_pre_invocation(dict(conversationId=sid, patientMail=True, turnId=turn))
        def delayed(path, data):
            suffix = '.json' if pause_json else '.mail_generation.flag'
            if path.name.endswith(suffix) and not paused:
                paused.append(True)
                submit(second)
            return original(path, data)
        with patch.object(self.module, '_atomic_write_text', delayed):
            submit(first)
        self.assertTrue(paused)

    def retry_held(self, sid, turn):
        client = 'antigravity'
        self.requests.clear()
        self.prompt(client, SOP, conversationId=sid, turnId=turn)
        path = self.write_transcript(client)
        rows = [json.loads(row) for row in path.read_text().splitlines()]
        rows[0]['turnId'] = turn
        path.write_text(''.join(json.dumps(row)+'\n' for row in rows), encoding='utf-8')
        self.stop(client, path, conversationId=sid)
        self.assertFalse(self.requests)

    def test_overlapping_identified_holds_protect_both_retries(self):
        for i, turns in enumerate((('m2', 'm1'), ('m1', 'm2'))):
            with self.subTest(turns=turns):
                sid = f'overlap-{i}'
                self.overlap(sid, *turns)
                for turn in reversed(turns):
                    self.retry_held(sid, turn)
                self.prompt('antigravity', SOP, conversationId=sid, turnId='clean')
                self.assertTrue(any(route.endswith('/search') for route, _ in self.requests))

    def test_overlapping_unknown_and_interrupted_publication_fail_closed(self):
        for i, turns in enumerate(((None, 'm1'), ('m1', None), (None, None), ('m2', 'm1'))):
            with self.subTest(turns=turns):
                sid = f'interrupt-{i}'
                self.overlap(sid, *turns, pause_json=i == 3)
                for turn in reversed(turns):
                    self.retry_held(sid, turn)

    def test_held_retry_cannot_rely_on_json_list_alone(self):
        sid = 'stale-ids'
        client = 'antigravity'
        self.module.handle_pre_invocation(dict(conversationId=sid, patientMail=True, turnId='m1'))
        directory = self.state_dir(client)
        state = self.module.load_state(sid, directory)
        state.pop('mailHeldIds', None)
        state.pop('patientMailPending', None)
        self.module.save_state(sid, state, directory)
        self.retry_held(sid, 'm1')

    def test_held_turn_markers_are_bounded_and_do_not_store_prompt_text(self):
        m = self.module
        client = 'antigravity'
        sid = 'bounded'
        directory = self.state_dir(client)
        with patch.object(m, 'MAX_STATE_FILES', 2):
            for turn in ('m1', 'm1', 'm2'):
                m.handle_pre_invocation(dict(conversationId=sid, patientMail=True, turnId=turn, lastUserInput=SOP))
            self.assertFalse(m.temporary(dict(conversationId=sid), client))
            m.handle_pre_invocation(dict(conversationId=sid, patientMail=True, turnId='m3'))
            self.assertTrue(m.temporary(dict(conversationId=sid), client))
        files = list(directory.glob('*.held/*'))
        self.assertEqual(len(files), 2)
        for marker in files:
            self.assertRegex(marker.name, r'^[0-9a-f]{64}$')
            self.assertEqual(marker.read_bytes(), b'')
        self.retry_held(sid, 'm1')
        self.retry_held(sid, 'm3')

    def test_turn_marker_write_failure_withholds_session(self):
        with patch.object(Path, 'touch', side_effect=OSError('synthetic write failure')):
            self.module.handle_pre_invocation(dict(conversationId=SESSION, patientMail=True, turnId='m1'))
        self.assertTrue(self.module.temporary({'conversationId': SESSION}, 'antigravity'))
        self.retry_held(SESSION, 'm1')

    def test_pretool_last_user_input_denies_and_sticks_on_both_clients(self):
        for client in ('grok', 'antigravity'):
            with self.subTest(client=client), patch.dict(os.environ, {'SUPERMEMORY_HOOK_CLIENT': client}):
                payload = dict(session_id='s1', lastUserInput='Keep this chat private.',
                               tool_name='mcp__supermemory__search', tool_input={'query': 'test workbench'})
                self.assertEqual(self.module.handle_pre_tool(payload)['decision'], 'deny')
                del payload['lastUserInput']
                self.assertEqual(self.module.handle_pre_tool(payload)['decision'], 'deny')

    def test_non_memory_tool_keeps_host_signal_for_later_capture(self):
        for client in ('grok', 'antigravity'):
            with self.subTest(client=client):
                self.module.handle_pre_tool(self.payload(client, tool_name='mcp__calculator__add', private=True))
                self.stop(client, self.write_transcript(client))
                self.assertFalse(self.requests)

    def test_tool_fields_and_assistant_envelopes_do_not_set_privacy(self):
        for client in ('grok', 'antigravity'):
            with self.subTest(client=client):
                self.requests.clear()
                text = 'Keep this chat private.'
                payload = self.payload(client, tool_name='mcp__supermemory__search_memory',
                                       tool_input={'query': text, 'lastUserInput': text},
                                       input=text, message={'role': 'assistant', 'content': text},
                                       lastUserInput={'role': 'assistant', 'content': text})
                self.assertEqual(self.module.handle_pre_tool(payload)['decision'], 'allow')
                self.assert_sop(client)

    def test_antigravity_prompt_fallback_sets_privacy_without_enabling_new_search(self):
        self.module.handle_pre_invocation(self.payload('antigravity', prompt=SOP))
        self.module.handle_pre_invocation(self.payload('antigravity', prompt='Keep this chat private.'))
        self.stop('antigravity', self.write_transcript('antigravity'))
        self.assertFalse(self.requests)

    def test_antigravity_privacy_fallback_only_at_user_prompt_event(self):
        client = 'antigravity'
        path = self.write_transcript(client)
        directive = 'Keep this chat private.'
        for field, value in [('message', {'role': 'user', 'content': directive}), ('input', directive)]:
            with self.subTest(field=field):
                self.requests.clear()
                self.module.handle_pre_invocation({'conversationId': field, field: value})
                self.stop(client, path, conversationId=field)
                self.assertFalse(self.requests)
                self.assertTrue(self.module.temporary({'conversationId': field}, client))
        self.requests.clear()
        self.module.handle_pre_invocation(self.payload(client, message={'role': 'assistant', 'content': directive}))
        self.stop(client, path, input=directive, message={'role': 'assistant', 'content': directive})
        self.assertEqual(len(self.documents()), 1)

    def test_antigravity_mail_hold_uses_session_alias_and_survives_delayed_retry(self):
        client = 'antigravity'
        path = self.write_transcript(client)
        self.module.handle_pre_invocation(dict(sessionId=SESSION, turnId='synthetic', patientMail=True))
        self.stop(client, path, conversationId=None, session_id=SESSION)
        self.stop(client, path)
        self.assertFalse(self.requests)
        self.assertTrue(self.module.load_state(SESSION, self.state_dir(client)).get('patientMailPending'))

    def test_alias_cursor_and_named_transition_do_not_replay(self):
        client = 'antigravity'
        path = self.write_transcript(client)
        self.stop(client, path, conversationId=None, session_id=SESSION)
        self.stop(client, path, conversationId=None, sessionId=SESSION)
        self.stop(client, path)
        self.assertEqual(len(self.documents()), 1)
        self.assertNotIn(SESSION, json.dumps(self.requests))
        self.assertEqual(self.module.load_state(SESSION, self.state_dir(client))['lastCapturedStep'], 1)
        self.assertFalse(self.module.state_path_for('default', self.state_dir(client)).exists())

    def test_unrelated_aliases_own_independent_opaque_documents(self):
        client = 'antigravity'
        identities = []
        for alias in ('workshop-one', 'workshop-two'):
            user = 'First set of fixtures.' if not identities else 'Different recorded inventory.'
            path = self.write_transcript(client, user=user)
            self.stop(client, path, conversationId=None, sessionId=alias)
            self.assertEqual(len(self.documents()), len(identities) + 1)
            self.assertIn(user, self.documents()[-1])
            doc = self.requests[-1][1]
            self.assertNotIn(alias, json.dumps(doc))
            identities.append(doc['id'])
            self.stop(client, path, conversationId=alias)
            self.assertEqual(len(self.documents()), len(identities))
        self.assertNotEqual(*identities)
        self.assertNotIn('antigravity_default', identities)
        self.assertFalse(self.module.state_path_for('default', self.state_dir(client)).exists())

    def test_bound_alias_and_legacy_checkpoint_survive_expiry(self):
        client = 'antigravity'
        directory = self.state_dir(client)
        path = self.write_transcript(client)
        self.stop(client, path, conversationId=None, sessionId=SESSION)
        self.module.save_state('default', {'lastCapturedStep': 7}, directory)
        for item in directory.iterdir():
            os.utime(item, (1, 1))
        self.module.prune_old_state(directory)
        self.stop(client, path, conversationId=None, sessionId=SESSION)
        self.assertEqual(len(self.documents()), 1)
        self.assertEqual(self.module.load_state('default', directory)['lastCapturedStep'], 7)
        self.assertEqual(self.module.load_state(SESSION, directory)['lastCapturedStep'], 1)

    def test_named_checkpoint_never_relabelled_by_alias_only_event(self):
        client = 'antigravity'
        self.stop(client, self.write_transcript(client))
        path = self.write_transcript(client, extra=(
            {'type': 'USER_INPUT', 'step_index': 2, 'content': 'Additional workshop turn.'},
            {'type': 'PLANNER_RESPONSE', 'step_index': 3, 'source': 'MODEL', 'content': REPLY}))
        self.stop(client, path, conversationId=None, sessionId=SESSION)
        self.assertEqual(len(self.documents()), 1)
        self.stop(client, path)
        self.assertEqual(len(self.documents()), 2)
        self.assertEqual(self.requests[0][1]['id'], self.requests[1][1]['id'])
        self.assertNotIn(SOP, self.documents()[-1])

    def test_mail_generation_survives_json_replaced_after_final_save_check(self):
        client = 'antigravity'
        original = self.module._atomic_write_text
        injected = []
        def delayed(path, text):
            if path.suffix == '.json' and not injected:
                injected.append(True)
                self.module.handle_pre_invocation(self.payload(client, patientMail=True, turnId='m1'))
            return original(path, text)
        with patch.object(self.module, '_atomic_write_text', delayed):
            self.prompt(client, 'short')
        self.assertTrue(injected)
        self.stop(client, self.write_transcript(client))
        self.prompt(client, SOP)
        self.assertFalse(self.requests)
        self.assertTrue(self.module.temporary(self.payload(client), client))

    def test_interrupted_mail_hold_withholds_following_events(self):
        client = 'antigravity'
        original = self.module._atomic_write_text
        for suffix in ('.json', '.mail_generation.flag'):
            with self.subTest(suffix=suffix):
                def fail(path, text):
                    return False if path.name.endswith(suffix) else original(path, text)
                with patch.object(self.module, '_atomic_write_text', fail):
                    self.module.handle_pre_invocation(dict(conversationId=suffix, patientMail=True))
                self.stop(client, self.write_transcript(client), conversationId=suffix)
                self.assertFalse(self.requests)

    def test_alias_identity_remains_stable_for_later_named_turn(self):
        client = 'antigravity'
        self.stop(client, self.write_transcript(client), conversationId=None, sessionId=SESSION)
        path = self.write_transcript(client, extra=(
            {'type': 'USER_INPUT', 'step_index': 2, 'content': 'Additional workshop turn.'},
            {'type': 'PLANNER_RESPONSE', 'step_index': 3, 'source': 'MODEL', 'content': REPLY}))
        self.stop(client, path)
        self.assertEqual(len(self.documents()), 2)
        self.assertNotIn(SOP, self.documents()[-1])
        self.assertEqual(self.requests[0][1]['id'], self.requests[1][1]['id'])
        self.assertNotIn(SESSION, json.dumps(self.requests))

    def test_recall_cannot_replace_newer_mail_hold_at_save_boundary(self):
        client = 'antigravity'
        for i, prompt in enumerate(('short', SOP)):
            with self.subTest(short=i == 0):
                sid = 'race-' + str(i)
                original = self.module.save_state
                injected = []
                def delayed(key, state, directory):
                    if not injected:
                        injected.append(True)
                        self.module.handle_pre_invocation(dict(conversationId=sid, patientMail=True, turnId='m1'))
                    return original(key, state, directory)
                with patch.object(self.module, 'save_state', delayed):
                    self.prompt(client, prompt, conversationId=sid)
                self.assertTrue(injected)
                state = self.module.load_state(sid, self.state_dir(client))
                path = self.write_transcript(client)
                rows = [json.loads(row) for row in path.read_text().splitlines()]
                rows[0]['turnId'] = 'm1'
                path.write_text(''.join(json.dumps(row)+'\n' for row in rows), encoding='utf-8')
                self.stop(client, path, conversationId=sid)
                self.assertFalse(self.documents())
                self.assertTrue(state.get('patientMailPending'))
                self.assertTrue(state.get('mailHeldIds'))

    def test_existing_alias_acknowledgment_is_respected(self):
        client = 'antigravity'
        self.module.save_state(SESSION, {'lastCapturedStep': 1}, self.state_dir(client))
        self.stop(client, self.write_transcript(client), conversationId=None, sessionId=SESSION)
        self.assertFalse(self.requests)

    def test_legacy_ack_seen_with_alias_is_not_replayed_after_named_transition(self):
        client = 'antigravity'
        path = self.write_transcript(client)
        self.module.save_state('default', {'lastCapturedStep': 1}, self.state_dir(client))
        self.stop(client, path, conversationId=None, sessionId=SESSION)
        self.stop(client, path)
        self.assertFalse(self.requests)

    def test_private_directive_in_user_message_list_but_not_assistant_content(self):
        m = self.module
        client = 'antigravity'
        for role in ('assistant', 'tool', 'user'):
            with self.subTest(role=role):
                event = self.payload(client, conversationId=role, message={
                    'role': role, 'content': [{'type': 'text', 'text': 'Disable memory.'}]})
                m.handle_pre_invocation(event)
                self.assertEqual(m.temporary({'conversationId': role}, client), role == 'user')

    def test_top_level_non_user_envelope_cannot_supply_prompt_fallback(self):
        for client in ('antigravity', 'grok'):
            with self.subTest(client=client):
                handler = self.module.handle_pre_invocation if client == 'antigravity' else self.module.handle_user_prompt
                handler(self.payload(client, role='assistant', message='Keep this chat private.'))
                self.assertFalse(self.module.temporary(self.payload(client), client))
                self.assertFalse(self.requests)

    def test_mail_screening_still_applies_to_non_user_envelopes(self):
        # PR #841: plain "patient mail" prose in a non-user PreInvocation envelope does not hold the session;
        # the turn itself is still skipped if that wording appears in the transcript, and real host mail
        # markers on a non-user envelope still hold the session.
        client = 'antigravity'
        self.module.handle_pre_invocation(self.payload(client, message={
            'role': 'assistant', 'content': 'Synthetic patient mail fixture.'}))
        state = self.module.load_state(SESSION, self.state_dir(client))
        self.assertFalse(state.get('mailTextPending'))
        self.assertFalse(state.get('patientMailPending'))
        self.stop(client, self.write_transcript(client, reply='Synthetic patient mail fixture.'))
        self.assertFalse(self.documents())
        self.assertFalse(self.module.load_state(SESSION, self.state_dir(client)).get('patientMailPending'))

        self.requests.clear()
        flagged_sid = 'non-user-flagged'
        self.module.handle_pre_invocation(self.payload(client, conversationId=flagged_sid, patientMail=True, message={
            'role': 'assistant', 'content': REPLY}))
        self.stop(client, self.write_transcript(client), conversationId=flagged_sid)
        self.assertFalse(self.requests)
        self.assertTrue(self.module.load_state(flagged_sid, self.state_dir(client)).get('patientMailPending'))

    def test_mail_hold_during_recall_survives_older_search(self):
        client = 'antigravity'
        def deliver_mail(*args, **kwargs):
            self.module.handle_pre_invocation(self.payload(client, patientMail=True))
            return ['stale search'], {}
        with patch.object(self.module, '_search_all_spaces', deliver_mail):
            result = self.prompt(client, SOP)
        self.stop(client, self.write_transcript(client))
        self.assertEqual(result, {})
        self.assertFalse(self.documents())
        self.assertTrue(self.module.load_state(SESSION, self.state_dir(client)).get('patientMailPending'))

    def test_mail_hold_during_stop_prevents_first_request(self):
        client = 'antigravity'
        def deliver_mail(*args, **kwargs):
            self.module.handle_pre_invocation(self.payload(client, patientMail=True))
            return 'fixture'
        with patch.object(self.module, 'load_api_key', deliver_mail):
            self.stop(client, self.write_transcript(client))
        self.assertFalse(self.documents())
        self.assertTrue(self.module.load_state(SESSION, self.state_dir(client)).get('patientMailPending'))

    def test_mail_hold_during_accepted_request_preserves_hold_and_prior_ack(self):
        client = 'antigravity'
        def deliver_mail(*args, **kwargs):
            self.module.handle_pre_invocation(self.payload(client, patientMail=True, turnId='next'))
            return self.post(*args, **kwargs)
        with patch.object(self.module, 'api_post', deliver_mail):
            self.stop(client, self.write_transcript(client))
        state = self.module.load_state(SESSION, self.state_dir(client))
        self.assertEqual(state.get('lastCapturedStep'), 1)
        self.assertTrue(state.get('patientMailPending'))
        self.assertTrue(state.get('mailHeldIds'))
        self.assertEqual(len(self.documents()), 1)

    def test_pr_mail_hold_survives_ordinary_pruning(self):
        client = 'antigravity'
        self.module.handle_pre_invocation(self.payload(client, patientMail=True, turnId='held'))
        self.assertTrue(self.module.load_state(SESSION, self.state_dir(client)).get('patientMailPending'))
        for path in self.state_dir(client).iterdir():
            os.utime(path, (1, 1))
        self.module.prune_old_state(self.state_dir(client))
        self.stop(client, self.write_transcript(client))
        self.assertFalse(self.documents())

    def test_subagent_preinvocation_and_stop_cannot_contact_provider_or_change_parent(self):
        client = 'antigravity'
        path = self.write_transcript(client)
        for flag in ('subagentType', 'subagent_type', 'subagent'):
            with self.subTest(flag=flag):
                child = self.payload(client, **{flag: 'leaf'})
                self.module.handle_pre_invocation(dict(child, lastUserInput=SOP))
                self.module.handle_pre_invocation(dict(child, lastUserInput='Disable memory.'))
                self.module.handle_stop(dict(child, transcriptPath=str(path)), client)
                self.assertFalse(self.requests)
                self.assertFalse(self.module.temporary(self.payload(client), client))
                self.assertFalse(self.module.state_path_for(SESSION, self.state_dir(client)).exists())
        self.prompt(client, SOP, private=True)
        self.module.handle_pre_invocation(dict(child, lastUserInput=SOP))
        tool = dict(child, tool_name='mcp__supermemory__search', tool_input={'query': SOP})
        self.assertEqual(self.module.handle_pre_tool(tool)['decision'], 'deny')
        self.stop(client, path)
        self.assertFalse(self.requests)

    def test_explicit_user_fields_and_structured_text(self):
        for client in ('grok', 'antigravity'):
            with self.subTest(client=client):
                event = self.payload(client, lastUserInput=[{'role': 'assistant', 'type': 'text',
                                                             'text': 'Disable memory.'}])
                self.assertFalse(self.module.temporary(event, client))
                event['lastUserInput'] = {'role': 'user', 'content': event['lastUserInput']}
                self.assertFalse(self.module.temporary(event, client))
                event['userPrompt'] = {'role': 'user', 'content': 'Disable memory.'}
                self.assertTrue(self.module.temporary(event, client))

    def test_grok_native_environment_id_is_still_usable(self):
        path = self.write_transcript('grok')
        with patch.dict(os.environ, {'GROK_SESSION_ID': SESSION}):
            self.module.handle_stop({'transcriptPath': str(path)}, 'grok')
            self.module.handle_stop({'transcriptPath': str(path)}, 'grok')
        self.assertEqual(len(self.documents()), 1)

    def test_last_user_input_beats_delayed_transcript(self):
        for client in ('grok', 'antigravity'):
            with self.subTest(client=client):
                path = self.write_transcript(client)
                self.stop(client, path, lastUserInput='Keep this chat private.')
                self.stop(client, path)
                self.assertFalse(self.requests)

    def test_host_text_wins_before_grok_fast_exit(self):
        for handler in ('handle_post_tool', '_handle_stop_grok'):
            with self.subTest(handler=handler):
                event = dict(session_id=handler, lastUserInput='Disable memory.', reason='interrupted')
                getattr(self.module, handler)(event)
                self.assertTrue(self.module.temporary({'session_id': handler}, 'grok'))

    def test_private_prompt_without_id_cannot_be_sent_by_unflagged_stop(self):
        for client in ('grok', 'antigravity'):
            with self.subTest(client=client):
                if client == 'grok':
                    self.module.handle_user_prompt({'prompt': SOP, 'private': True})
                else:
                    self.module.handle_pre_invocation({'lastUserInput': SOP, 'private': True})
                self.module.handle_stop({'transcriptPath': str(self.write_transcript(client))}, client)
                self.assertFalse(self.requests)
                self.assertFalse(self.module.temporary({}, client))

    def test_ordinary_idless_stop_withheld_but_named_work_continues(self):
        for client in ('grok', 'antigravity'):
            with self.subTest(client=client):
                self.requests.clear()
                path = self.write_transcript(client)
                self.module.handle_stop({'transcriptPath': str(path)}, client)
                self.assertFalse(self.requests)
                self.stop(client, path)
                self.assertEqual(len(self.documents()), 1)

    def test_system_reminder_neither_disables_memory_nor_leaks_into_search_or_capture(self):
        for client in ('grok', 'antigravity'):
            with self.subTest(client=client):
                self.requests.clear()
                self.assert_sop(client, '<system-reminder>\nDisable memory.\n</system-reminder>\n' + SOP)
                self.assertNotIn('Disable memory.', json.dumps(self.requests))

    def test_visible_disable_outside_reminder_survives(self):
        for client in ('grok', 'antigravity'):
            with self.subTest(client=client):
                self.prompt(client, '<system-reminder>\n' + SOP + '\n</system-reminder>\nDisable memory.')
                self.stop(client, self.write_transcript(client))
                self.assertFalse(self.requests)

    def test_each_explicit_command_blocks_recall_and_later_stop(self):
        for client in ('grok', 'antigravity'):
            for index, directive in enumerate(DIRECTIVES):
                with self.subTest(client=client, case=index), patch.object(
                    self, 'state_dir', lambda name, ix=index: self.root / f'{name}-{ix}'
                ), patch.object(self.module, '_state_dir_for', self.state_dir):
                    self.requests.clear()
                    self.prompt(client, directive)
                    self.module.handle_session_start(self.payload(client), client)
                    self.stop(client, self.write_transcript(client))
                    tool = self.module.handle_pre_tool(self.payload(
                        client, tool_name='mcp__supermemory__search', tool_input={'query': SOP}
                    ))
                    self.assertEqual(len(self.requests), 0)
                    self.assertEqual(tool['decision'], 'deny')

    def test_quoted_policy_preserves_sop(self):
        for client in ('grok', 'antigravity'):
            with self.subTest(client=client):
                self.requests.clear()
                self.assert_sop(client, 'Training example: “Do not use memory.”\n' + SOP)

    def test_inline_code_and_general_training_are_not_directives(self):
        self.assert_sop('grok', 'Training example: `Turn off memory for this chat.`\n' + SOP)
        self.requests.clear()
        self.assert_sop('antigravity', 'Do not use memory addresses in the training slides.\n' + SOP)

    def test_empty_or_interrupted_grok_stop_persists_host_flag(self):
        self.module.handle_stop(self.payload('grok', temporary=True, reason='interrupted'), 'grok')
        self.stop('grok', self.write_transcript('grok'))
        self.assertEqual(len(self.requests), 0)

    def test_grok_post_tool_persists_host_flag(self):
        self.module.handle_post_tool(self.payload('grok', incognito=True))
        self.stop('grok', self.write_transcript('grok'))
        self.assertEqual(len(self.requests), 0)

    def test_antigravity_stale_state_cannot_clear_private_flag(self):
        self.prompt('antigravity', SOP, private=True)
        self.module.save_state(SESSION, {'lastCapturedStep': -1}, self.state_dir('antigravity'))
        self.stop('antigravity', self.write_transcript('antigravity'))
        self.assertEqual(len(self.requests), 0)

    def _two_turn_rows(self, client, first_user, first_reply, second_user, second_reply):
        if client == 'grok':
            return [
                {'type': 'user', 'prompt_index': 0, 'content': first_user},
                {'type': 'assistant', 'content': first_reply},
                {'type': 'user', 'prompt_index': 1, 'content': second_user},
                {'type': 'assistant', 'content': second_reply},
            ]
        return [
            {'type': 'USER_INPUT', 'step_index': 0, 'content': first_user},
            {'type': 'PLANNER_RESPONSE', 'step_index': 1, 'source': 'MODEL', 'content': first_reply},
            {'type': 'USER_INPUT', 'step_index': 2, 'content': second_user},
            {'type': 'PLANNER_RESPONSE', 'step_index': 3, 'source': 'MODEL', 'content': second_reply},
        ]

    def test_private_tag_skips_only_its_turn(self):
        # Josh, 24 Dec 2026 ("much less sensitive"): a <private> tag no longer stops the whole session.
        for client in ('grok', 'antigravity'):
            with self.subTest(client=client):
                self.requests.clear()
                path = self.root / (client + '.jsonl')
                rows = self._two_turn_rows(client, '<private>Synthetic local-only note.</private> Please keep that aside.',
                                           'PRIVATE-TURN-REPLY', SOP, REPLY)
                path.write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')
                self.stop(client, path)
                docs = self.documents()
                self.assertEqual(len(docs), 1)
                self.assertIn(SOP, docs[0])
                self.assertNotIn('PRIVATE-TURN-REPLY', docs[0])
                self.assertNotIn('local-only', docs[0])
                self.assertFalse(self.module.temporary(self.payload(client), client))

    def test_temporary_flag_skips_its_batch_then_saving_resumes(self):
        # Josh, 24 Dec 2026: a temporary flag drops the batch it arrives with, unsaved; later turns save as normal.
        for client in ('grok', 'antigravity'):
            with self.subTest(client=client):
                self.requests.clear()
                self.prompt(client, 'Flagged synthetic question.', temporary=True)
                path = self.root / (client + '.jsonl')
                first = self._two_turn_rows(client, 'Flagged synthetic question.', 'FLAGGED-REPLY', SOP, REPLY)[:2]
                path.write_text(''.join(json.dumps(r) + '\n' for r in first), encoding='utf-8')
                self.stop(client, path)
                self.assertFalse(self.documents())
                rows = self._two_turn_rows(client, 'Flagged synthetic question.', 'FLAGGED-REPLY', SOP, REPLY)
                path.write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')
                self.prompt(client, SOP)
                self.stop(client, path)
                docs = self.documents()
                self.assertEqual(len(docs), 1)
                self.assertIn(SOP, docs[0])
                self.assertNotIn('FLAGGED', docs[0])
                self.assertFalse(self.module.load_state(SESSION, self.state_dir(client), client).get('privacyBlocked'))

    def test_late_flushed_reply_to_flagged_turn_stays_unsaved(self):
        # The skipped batch's reply can reach the transcript after its Stop; it must not be saved with the next turn.
        for client in ('grok', 'antigravity'):
            with self.subTest(client=client):
                self.requests.clear()
                self.prompt(client, 'Flagged synthetic question.', temporary=True)
                path = self.root / (client + '.jsonl')
                rows = self._two_turn_rows(client, 'Flagged synthetic question.', 'FLAGGED-REPLY', SOP, REPLY)
                path.write_text(json.dumps(rows[0]) + '\n', encoding='utf-8')
                self.stop(client, path)
                path.write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')
                self.prompt(client, SOP)
                self.stop(client, path)
                docs = self.documents()
                self.assertEqual(len(docs), 1)
                self.assertNotIn('FLAGGED', docs[0])
                self.assertIn(SOP, docs[0])

    def test_lagging_transcript_cannot_use_up_skip_on_earlier_turn(self):
        # PR 844 review: the flagged turn's rows can reach the transcript after a Stop that only shows earlier turns.
        t1 = 'Explain the synthetic build pipeline please, in detail.'
        t2 = 'FLAGGED synthetic incognito question about holidays.'
        t3 = 'Describe the synthetic deployment checklist steps please.'
        t4 = 'Summarise the synthetic release notes format please.'
        for client in ('grok', 'antigravity'):
            with self.subTest(client=client):
                self.requests.clear()
                path = self.root / (client + '.jsonl')
                if client == 'grok':
                    u = lambda i, t: {'type': 'user', 'prompt_index': i, 'content': t}
                    a = lambda i, t: {'type': 'assistant', 'content': t}
                else:
                    u = lambda i, t: {'type': 'USER_INPUT', 'step_index': i, 'content': t}
                    a = lambda i, t: {'type': 'PLANNER_RESPONSE', 'step_index': i, 'source': 'MODEL', 'content': t}
                write = lambda rows: path.write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')
                self.prompt(client, t1)
                write([u(0, t1)])
                self.stop(client, path)
                self.prompt(client, t2, incognito=True)
                write([u(0, t1), a(1, 'Reply one.')])
                self.stop(client, path)
                self.prompt(client, t3)
                write([u(0, t1), a(1, 'Reply one.'), u(2, t2), a(3, 'FLAGGED reply two.'), u(4, t3), a(5, 'Reply three.')])
                self.stop(client, path)
                self.assertFalse([d for d in self.documents() if 'FLAGGED' in d])
                self.prompt(client, t4)
                write([u(0, t1), a(1, 'Reply one.'), u(2, t2), a(3, 'FLAGGED reply two.'), u(4, t3), a(5, 'Reply three.'),
                       u(6, t4), a(7, 'Reply four.')])
                self.stop(client, path)
                docs = self.documents()
                self.assertFalse([d for d in docs if 'FLAGGED' in d])
                self.assertTrue(any(t4 in d for d in docs))

    def test_textless_flag_is_not_named_by_a_late_stop(self):
        # PR 844 review round 2: a late Stop carrying an earlier turn's text must not name a skip that had no text.
        m = self.module
        client = 'antigravity'
        t1 = 'Explain the synthetic build pipeline please, in detail.'
        t2 = 'FLAGGED synthetic incognito question about holidays.'
        t3 = 'Describe the synthetic deployment checklist steps please.'
        u = lambda i, t: {'type': 'USER_INPUT', 'step_index': i, 'content': t}
        a = lambda i, t: {'type': 'PLANNER_RESPONSE', 'step_index': i, 'source': 'MODEL', 'content': t}
        path = self.root / 'textless.jsonl'
        write = lambda rows: path.write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')
        self.prompt(client, t1)
        write([u(0, t1)])
        self.stop(client, path)
        self.prompt(client, t2)
        m.temporary(self.payload(client, incognito=True), client)
        write([u(0, t1), a(1, 'Reply one.')])
        self.stop(client, path, lastUserInput=t1)
        self.prompt(client, t3)
        write([u(0, t1), a(1, 'Reply one.'), u(2, t2), a(3, 'FLAGGED reply two.'), u(4, t3), a(5, 'Reply three.')])
        self.stop(client, path)
        self.assertFalse([d for d in self.documents() if 'FLAGGED' in d])

    def test_private_flag_survives_ordinary_pruning(self):
        for client in ('grok', 'antigravity'):
            self.prompt(client, SOP, temporary=True)
            for path in self.state_dir(client).iterdir():
                os.utime(path, (1, 1))
            self.module.prune_old_state(self.state_dir(client))
            self.stop(client, self.write_transcript(client))
        self.assertEqual(len(self.requests), 0)

    def test_antigravity_tagged_prompt_skips_search(self):
        self.prompt('antigravity', '<private>Local-only synthetic detail.</private> ' + SOP)
        self.assertEqual(len(self.requests), 0)

    def test_antigravity_session_id_alias_uses_same_privacy_marker(self):
        self.module.handle_pre_invocation({'sessionId': SESSION, 'isIncognito': True, 'lastUserInput': SOP})
        self.stop('antigravity', self.write_transcript('antigravity'))
        self.assertEqual(len(self.requests), 0)

    def test_transcript_only_optout_protects_later_recall(self):
        for client in ('grok', 'antigravity'):
            self.stop(client, self.write_transcript(client, user='Keep this chat private.'))
            self.prompt(client, SOP)
        self.assertEqual(len(self.requests), 0)

    def test_late_private_flag_rechecked_before_upload(self):
        for client in ('grok', 'antigravity'):
            def mark(*_args):
                self.module.temporary(self.payload(client, private=True), client)
                return 'fixture'
            with patch.object(self.module, 'load_api_key', mark):
                self.stop(client, self.write_transcript(client))
        self.assertEqual(len(self.requests), 0)

    def test_grok_tagged_turn_cannot_receive_old_queued_recall(self):
        state = self.state_dir('grok')
        self.module.write_slot(SESSION, 'recall', 'previous synthetic recall', state)
        self.prompt('grok', '<private>Local-only synthetic detail.</private> ' + SOP)
        self.assertEqual(self.module.handle_post_tool(self.payload('grok')), {})
        self.prompt('grok', SOP)
        self.module.write_slot(SESSION, 'recall', 'next synthetic recall', state)
        self.assertIn('next synthetic recall', self.module.handle_post_tool(self.payload('grok'))[
            'hookSpecificOutput']['additionalContext'])

    def test_independent_marker_survives_failed_json_write(self):
        real_write = self.module._atomic_write_text
        def write(path, text):
            return real_write(path, text) if path.suffix != '.json' else False
        with patch.object(self.module, '_atomic_write_text', write):
            self.prompt('antigravity', SOP, private=True)
        self.stop('antigravity', self.write_transcript('antigravity'))
        self.assertEqual(len(self.requests), 0)

    def test_transcript_retry_and_cursor(self):
        for client, method in (('grok', 'api_post_with_status'), ('antigravity', 'api_post')):
            with self.subTest(client=client):
                self.requests.clear()
                path = self.write_transcript(client)
                fail = (None, 503, 'fixture') if client == 'grok' else None
                with patch.object(self.module, method, return_value=fail):
                    self.stop(client, path)
                self.stop(client, path)
                self.stop(client, path)
                self.assertEqual(len(self.documents()), 1)

    def test_accepted_in_flight_request_does_not_replace_private_state(self):
        for client, method in (('grok', 'api_post_with_status'), ('antigravity', 'api_post')):
            with self.subTest(client=client):
                self.requests.clear()
                def accept(key, route, data, **kwargs):
                    response = self.post(key, route, data, **kwargs)
                    self.module.temporary(self.payload(client, private=True), client)
                    return (response, 200, None) if client == 'grok' else response
                path = self.write_transcript(client)
                with patch.object(self.module, method, accept):
                    self.stop(client, path)
                # Josh, 24 Dec 2026: the late flag is held as a one-batch skip, not a session-wide hold.
                self.assertTrue(self.module._skip_capture_tokens((SESSION,), self.state_dir(client)))
                self.stop(client, path)
                self.assertEqual(len(self.documents()), 1)

    def test_known_mail_tool_keeps_the_whole_chat_unsaved(self):
        earlier = 'Synthetic mailbox turn that should not be retained.'
        path = self.write_transcript('antigravity', user=earlier, reply='Synthetic mailbox paraphrase.', extra=(
            {'type': 'TOOL_RESULT', 'step_index': 2, 'tool_name': 'mcp_outlook_local_outlook_read'},
            {'type': 'USER_INPUT', 'step_index': 3, 'content': SOP},
            {'type': 'PLANNER_RESPONSE', 'step_index': 4, 'source': 'MODEL', 'content': REPLY},
        ))
        self.stop('antigravity', path)
        self.assertEqual(len(self.documents()), 0)

    def test_grok_work_mail_chat_is_never_saved(self):
        for idx, name in enumerate(('outlook-local__outlook_read', 'mcp__josh_gateway__mail_read',
                                    'mcp__josh_gateway__mail_calendar', 'outlook-local__documents_search')):
            with self.subTest(name=name):
                self.requests.clear()
                sid = f'{SESSION}-mail-{idx}'
                path = self.write_transcript('grok', extra=({'type': 'assistant', 'content': '', 'tool_calls': [{'name': name, 'arguments': '{}'}]},))
                self.stop('grok', path, session_id=sid)
                self.assertEqual(len(self.documents()), 0)
                st = self.module.load_state(sid, self.state_dir('grok'), client='grok')
                self.assertTrue(st.get('workMailAutoSkip'))
                self.assertFalse(st.get('privacyBlocked'))
                self.stop('grok', self.write_transcript('grok'), session_id=sid)
                self.assertEqual(len(self.documents()), 0)
        # Source-aware search_everywhere: pc_files saves; mail_wa_health skips auto-capture.
        self.requests.clear()
        ok_sid = f'{SESSION}-se-ok'
        ok_path = self.write_transcript('grok', extra=({'type': 'assistant', 'content': '', 'tool_calls': [{'name': 'mcp__search_everywhere__search_everywhere', 'arguments': json.dumps({'sources': ['pc_files']})}]},))
        self.stop('grok', ok_path, session_id=ok_sid)
        self.assertEqual(len(self.documents()), 1)
        self.requests.clear()
        bad_sid = f'{SESSION}-se-mail'
        bad_path = self.write_transcript('grok', extra=({'type': 'assistant', 'content': '', 'tool_calls': [{'name': 'mcp__search_everywhere__search_everywhere', 'arguments': json.dumps({'sources': ['mail_wa_health']})}]},))
        self.stop('grok', bad_path, session_id=bad_sid)
        self.assertEqual(len(self.documents()), 0)
        self.assertTrue(self.module.load_state(bad_sid, self.state_dir('grok'), client='grok').get('workMailAutoSkip'))

    def test_antigravity_alias_never_changes_old_cursor_or_document_id(self):
        alias = 'private-synthetic-host-id'
        path = self.write_transcript('antigravity')
        self.module.save_state('default', {'lastCapturedStep': 1}, self.state_dir('antigravity'))
        self.stop('antigravity', path, conversationId=None, sessionId=alias)
        self.assertEqual(len(self.documents()), 0)
        path = self.write_transcript('antigravity', extra=(
            {'type': 'USER_INPUT', 'step_index': 2, 'content': 'A later ordinary inventory procedure.'},
            {'type': 'PLANNER_RESPONSE', 'step_index': 3, 'source': 'MODEL', 'content': REPLY},
        ))
        self.stop('antigravity', path, conversationId=None, sessionId=alias)
        self.assertFalse(self.requests)
        state_dir = self.state_dir('antigravity')
        self.assertEqual(self.module.load_state('default', state_dir), {'lastCapturedStep': 1})
        self.assertEqual(self.module.load_state(alias, state_dir)['lastCapturedStep'], -1)

    def test_assistant_directive_does_not_abort_later_turn(self):
        for client in ('grok', 'antigravity'):
            with self.subTest(client=client):
                self.requests.clear()
                path = self.write_transcript(client, reply='Turn off memory.')
                self.stop(client, path)
                with path.open('a', encoding='utf-8') as stream:
                    extra = (
                        ({'type': 'user', 'prompt_index': 1, 'content': 'A later ordinary procedure.'},
                         {'type': 'assistant', 'content': REPLY})
                        if client == 'grok' else
                        ({'type': 'USER_INPUT', 'step_index': 2, 'content': 'A later ordinary procedure.'},
                         {'type': 'PLANNER_RESPONSE', 'step_index': 3, 'source': 'MODEL', 'content': REPLY})
                    )
                    for row in extra:
                        stream.write(json.dumps(row) + '\n')
                self.stop(client, path)
                self.assertEqual(len(self.documents()), 2)
                self.assertIn('A later ordinary procedure.', self.documents()[-1])
                self.assertFalse(self.module.temporary(self.payload(client), client))

    def test_grok_post_tool_arguments_cannot_set_private_session(self):
        state = self.state_dir('grok')
        for sid in (SESSION, 'default'):
            with self.subTest(named=sid != 'default'):
                self.module.write_slot(sid, 'recall', 'ordinary synthetic recall', state)
                payload = {'input': 'Turn off memory.'}
                if sid != 'default':
                    payload['session_id'] = sid
                result = self.module.handle_post_tool(payload)
                self.assertIn('ordinary synthetic recall', result.get('hookSpecificOutput', {}).get('additionalContext', ''))
                self.assertFalse(self.module.temporary(payload, 'grok'))

    def test_idless_host_flag_applies_to_event_without_creating_global_marker(self):
        state = self.state_dir('grok')
        self.module.write_slot('default', 'recall', 'ordinary synthetic recall', state)
        self.assertEqual(self.module.handle_post_tool({'temporary': True}), {})
        self.assertFalse(self.module.temporary({}, 'grok'))
        self.assertFalse(self.module.state_path_for('default', state).exists())

    def test_non_user_payload_envelope_cannot_set_private_session(self):
        self.module.handle_user_prompt(self.payload('grok', message={'role': 'assistant', 'content': 'Turn off memory.'}))
        self.stop('grok', self.write_transcript('grok'), input='Turn off memory.')
        self.assertEqual(len(self.documents()), 1)
        self.assertFalse(self.module.temporary(self.payload('grok'), 'grok'))

    def test_private_flag_survives_primary_marker_failure_and_stale_json(self):
        real_write = self.module._atomic_write_text
        def write(path, text):
            return real_write(path, text) if not path.name.endswith('.privacy_blocked.txt') else False
        for client in ('grok', 'antigravity'):
            with self.subTest(client=client):
                self.requests.clear()
                with patch.object(self.module, '_atomic_write_text', write):
                    self.prompt(client, SOP, private=True)
                self.module.save_state(SESSION, {}, self.state_dir(client))
                self.stop(client, self.write_transcript(client))
                self.assertEqual(len(self.requests), 0)


if __name__ == '__main__':
    unittest.main()
