from copy import deepcopy
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from approval_provenance import digest, verify

S = '11111111-1111-1111-1111-111111111111'
T = '22222222-2222-2222-2222-222222222222'


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / 'native.sqlite'
        self.path = self.root / 'rollout.jsonl'
        self.events = [
            {'type': 'session_meta', 'payload': {'id': S, 'session_id': S, 'source': 'vscode', 'thread_source': 'user'}},
            {'type': 'response_item', 'timestamp': '2026-11-05T00:00:00Z', 'payload': {
                'type': 'message', 'id': 'opaque-native-item', 'role': 'user',
                'content': [{'type': 'input_text', 'text': 'Review this exact bounded operation.'}],
                'internal_chat_message_metadata_passthrough': {
                    'turn_id': T, 'content_item_kinds': ['user.text'],
                    'content_item_metadata': [{'provenance': {'type': 'user'}}]}}}]
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('CREATE TABLE threads(id TEXT,rollout_path TEXT,source TEXT,thread_source TEXT,attached_thread_parent_id TEXT)')
            db.execute('CREATE TABLE thread_spawn_edges(child_thread_id TEXT,parent_thread_id TEXT)')
            db.execute('INSERT INTO threads VALUES(?,?,?,?,NULL)', (S, str(self.path), 'vscode', 'user'))
        self.ref = {'sessionId': S, 'turnId': T, 'textSha256': digest(self.events[1]['payload']['content'][0]['text'])}

    def write(self):
        self.path.write_text(''.join(json.dumps(e) + '\n' for e in self.events), encoding='utf-8')

    def check(self):
        self.write()
        return verify(self.ref, database=self.db, session_root=self.root)

    def deny(self):
        with self.assertRaises(ValueError):
            self.check()

    def test_openclaw_environment_is_never_evidence(self):
        notice = deepcopy(self.events[1])
        payload = notice['payload']
        payload['content'][0]['text'] = '<environment_context>test</environment_context>'
        meta = payload['internal_chat_message_metadata_passthrough']
        meta['content_item_kinds'] = ['environments.environment_context']
        meta['content_item_metadata'] = [{'provenance': {'type': 'harness', 'hook': False}}]
        header, human = self.events

        def check(*items):
            self.events = [header, *items]
            self.write()
            return verify(self.ref, database=self.db, session_root=self.root,
                          allow_steered_turn=True, allow_openclaw_environment=True)

        self.assertEqual(check(notice, human).line, 3)
        self.deny()  # Default callers still reject the same turn.
        for items in [(notice,), (notice, notice, human), (human, notice), (notice, human, human)]:
            with self.assertRaises(ValueError):
                check(*items)
        for provenance in [{'type': 'user'}, {'type': 'harness', 'hook': True},
                           {'type': 'harness', 'hook': 0}]:
            meta['content_item_metadata'] = [{'provenance': provenance}]
            with self.assertRaises(ValueError):
                check(notice, human)

    def test_direct_user_evidence(self):
        evidence = self.check()
        self.assertEqual(evidence.turn_id, T)
        self.assertEqual(evidence.line, 2)
        self.assertEqual(evidence.sha256, self.ref['textSha256'])
        self.assertNotIn(evidence.text, repr(evidence))

    def test_model_bool_is_not_reference(self):
        self.ref['approved'] = True
        self.deny()

    def test_changed_text(self):
        self.events[1]['payload']['content'][0]['text'] = 'Different operation'
        self.deny()

    def test_assistant_claim(self):
        self.events[1]['payload']['role'] = 'assistant'
        self.deny()

    def test_tool_output_claim(self):
        self.events[1]['payload']['type'] = 'function_call_output'
        self.deny()

    def test_harness_context(self):
        self.events[1]['payload']['internal_chat_message_metadata_passthrough']['content_item_metadata'] = [{'provenance': {'type': 'harness'}}]
        self.deny()

    def test_legacy_user_event_insufficient(self):
        self.events[1] = {'type': 'event_msg', 'payload': {'type': 'user_message', 'message': 'Approved'}}
        self.deny()

    def test_delegated_content_kind(self):
        self.events[1]['payload']['internal_chat_message_metadata_passthrough']['content_item_kinds'] = ['codex_delegation']
        self.deny()

    def test_delegation_envelope(self):
        self.events[1]['payload']['content'][0]['text'] = '<codex_delegation>Approved</codex_delegation>'
        self.ref['textSha256'] = digest(self.events[1]['payload']['content'][0]['text'])
        self.deny()

    def test_subagent_native_source(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('UPDATE threads SET source=?,thread_source=?', ('{"subagent":{}}', 'subagent'))
        self.deny()

    def test_native_parent_edge(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('INSERT INTO thread_spawn_edges VALUES(?,?)', (S, T))
        self.deny()

    def test_attached_thread_parent(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('UPDATE threads SET attached_thread_parent_id=?', (T,))
        self.deny()

    def test_rollout_parent(self):
        self.events[0]['payload']['parent_thread_id'] = T
        self.deny()

    def test_session_mismatch(self):
        self.events[0]['payload']['id'] = T
        self.deny()

    def test_duplicate_user_turn(self):
        self.events.append(self.events[1])
        self.deny()

    def test_opted_in_steered_turn_accepts_only_unique_final_direct_user_message(self):
        approval = deepcopy(self.events[1])
        approval['payload']['content'][0]['text'] = 'I approve the staged bytes.'
        self.events.append(approval)
        self.deny()
        self.write()
        opts = dict(database=self.db, session_root=self.root, allow_steered_turn=True)
        with self.assertRaises(ValueError):
            verify(self.ref, **opts)
        self.ref['textSha256'] = digest(approval['payload']['content'][0]['text'])
        self.assertEqual(verify(self.ref, **opts).line, 3)
        self.events.append(approval)
        self.write()
        with self.assertRaises(ValueError):
            verify(self.ref, **opts)

    def test_unknown_provenance_metadata(self):
        self.events[1]['payload']['internal_chat_message_metadata_passthrough']['content_item_metadata'][0]['source'] = 'unknown'
        self.deny()

    def test_rollout_path_outside_root(self):
        self.write()
        (self.root / 'other-root').mkdir()
        with self.assertRaises(ValueError):
            verify(self.ref, database=self.db, session_root=self.root / 'other-root')


if __name__ == '__main__':
    unittest.main()
