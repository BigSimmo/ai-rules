import copy
import datetime as dt
import json
from pathlib import Path
from unittest import mock
import unittest

import ward_provider_reads as gate
from approval_provenance import digest, verify
import test_approval_provenance as provenance_tests
S, T = provenance_tests.S, provenance_tests.T

NOW = dt.datetime(2026, 11, 5, 0, 10, tzinfo=dt.timezone.utc)

class BindingTests(provenance_tests.ProvenanceTests):
    # Reuse actual synthetic SQLite + rollout fixture, not an asserted human flag.
    def setUp(self):
        super().setUp()
        self.receipt = {
            'schemaVersion': 2, 'kind': 'operator-attestation',
            'actorSessionId': S, 'subjectSessionId': S,
            'approvalReference': self.ref,
            'issuedAt': '2026-11-05T00:00:00Z', 'expiresAt': '2026-11-05T01:00:00Z',
            'cwd': str(self.root), 'checkoutPath': str(self.root),
            'commonGitDirectory': str(self.root),
            'originFetchUrls': ['https://github.com/BigSimmo/Ward-Flow'],
            'originPushUrls': ['https://github.com/BigSimmo/Ward-Flow'],
            'allowedCommands': ['exact synthetic command'],
            'spending': {'newBillableRunsApproved': False, 'maxAdditionalSpendUsd': 0}}
        self.bind_text()

    def bind_text(self, text=None):
        text = gate.approval_text(self.receipt) if text is None else text
        self.events[1]['payload']['content'][0]['text'] = text
        self.ref['textSha256'] = digest(text)
        self.write()

    def review(self):
        return gate.review_approval(self.receipt, now=NOW,
            verify=lambda ref: verify(ref, database=self.db, session_root=self.root))

    def test_exact_scope(self):
        self.assertEqual(self.review().turn_id, T)

    def test_every_scope_field_bound(self):
        for field, value in [('actorSessionId', T), ('subjectSessionId', T),
            ('checkoutPath', 'other'), ('commonGitDirectory', 'other'),
            ('cwd', 'other'), ('originFetchUrls', ['other']), ('originPushUrls', ['other']),
            ('allowedCommands', ['different command']),
            ('spending', {'newBillableRunsApproved': True, 'maxAdditionalSpendUsd': 10}),
            ('expiresAt', '2026-11-05T02:00:00Z'), ('issuedAt', '2026-11-05T00:01:00Z')]:
            with self.subTest(field=field):
                original = copy.deepcopy(self.receipt)
                self.receipt[field] = value
                with self.assertRaises(ValueError): self.review()
                self.receipt = original

    def test_generic_old_human_text_cannot_authorize(self):
        self.bind_text('Yes, go ahead with the fix and PR.')
        with self.assertRaises(ValueError): self.review()

    def test_old_exact_scope_approval_denied(self):
        self.events[1]['timestamp'] = '2026-11-04T23:59:59Z'
        self.write()
        with self.assertRaises(ValueError): self.review()

    def test_after_twenty_minute_approval_window_denied(self):
        self.events[1]['timestamp'] = '2026-11-05T00:21:00Z'
        self.write()
        with self.assertRaises(ValueError): self.review()

    def test_expired_receipt_denied(self):
        with self.assertRaises(ValueError):
            gate.review_approval(self.receipt, now=NOW+dt.timedelta(hours=2),
                verify=lambda ref: verify(ref, database=self.db, session_root=self.root))

    def test_legacy_registration_denied_without_write(self):
        self.receipt['schemaVersion'] = 1
        with mock.patch.object(gate, 'validate'), mock.patch.object(gate, 'update_store') as write:
            with self.assertRaises(ValueError): gate.register(self.receipt)
            write.assert_not_called()

    def test_changed_reference_registration_does_not_write(self):
        self.ref['textSha256'] = '0' * 64
        with mock.patch.object(gate, 'validate'), mock.patch.object(gate, 'verify_native_approval',
                side_effect=lambda ref: verify(ref, database=self.db, session_root=self.root)), mock.patch.object(gate, 'update_store') as write:
            with self.assertRaises(ValueError): gate.register(self.receipt)
            write.assert_not_called()

    def test_valid_registration_calls_evidence_before_store(self):
        current = dt.datetime.now(dt.timezone.utc)
        self.receipt['issuedAt'] = (current-dt.timedelta(minutes=1)).isoformat().replace('+00:00', 'Z')
        self.receipt['expiresAt'] = (current+dt.timedelta(hours=1)).isoformat().replace('+00:00', 'Z')
        self.events[1]['timestamp'] = current.isoformat().replace('+00:00', 'Z')
        self.bind_text()
        calls = []
        def evidence(ref):
            result = verify(ref, database=self.db, session_root=self.root)
            calls.append('native-evidence')
            return result
        with mock.patch.object(gate, 'validate'), mock.patch.object(gate, 'actor_native_cwd'), mock.patch.dict(gate.os.environ, {'CODEX_THREAD_ID': S}), mock.patch.object(gate, 'verify_native_approval', side_effect=evidence), mock.patch.object(gate, 'update_store', side_effect=lambda *a, **k: calls.append('store')):
            gate.register(self.receipt)
        self.assertEqual(calls, ['native-evidence', 'store'])

    def test_revocation_blocks_replay_and_preserves_other_entries(self):
        store = self.root / 'store.json'
        legacy = {'schemaVersion': 1, 'subjectSessionId': T, 'opaque': 'preserved'}
        future = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)
        self.receipt['expiresAt'] = future.isoformat().replace('+00:00', 'Z')
        store.write_text(json.dumps({'schemaVersion': 1, 'approvals': [legacy, self.receipt]}))
        with mock.patch.object(gate, 'STORE', store):
            gate.update_store(lambda rows: [r for r in rows if r['subjectSessionId'] != S], revoke_subject=S)
            data = json.loads(store.read_text())
            self.assertEqual(data['approvals'], [legacy])
            self.assertEqual(set(data), {'schemaVersion', 'approvals'})
            self.assertIn(gate.scope_digest(self.receipt), gate.revocations())
            before = store.read_bytes()
            with self.assertRaises(ValueError):
                gate.update_store(lambda rows: rows + [self.receipt], reject_scope=gate.scope_digest(self.receipt))
            self.assertEqual(store.read_bytes(), before)
            self.assertFalse(store.with_suffix('.lock').exists())

    def future_store(self):
        store = self.root / 'store.json'
        expires = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)
        self.receipt['expiresAt'] = expires.isoformat().replace('+00:00', 'Z')
        store.write_text(json.dumps({'schemaVersion': 1, 'approvals': [self.receipt]}))
        return store

    def test_sidecar_failure_prevents_grant_removal(self):
        store = self.future_store()
        before = store.read_bytes()
        with mock.patch.object(gate, 'STORE', store), mock.patch.object(gate, 'atomic_json', side_effect=OSError('sidecar unavailable')):
            with self.assertRaises(OSError):
                gate.update_store(lambda rows: [], revoke_subject=S)
        self.assertEqual(store.read_bytes(), before)
        self.assertFalse(store.with_suffix('.lock').exists())

    def test_crash_after_tombstone_before_grant_removal_denies(self):
        store = self.future_store()
        before = store.read_bytes()
        real_write = gate.atomic_json
        written = []
        def crash(path, value):
            written.append(path)
            if path == store:
                raise OSError('simulated interruption')
            real_write(path, value)
        with mock.patch.object(gate, 'STORE', store):
            with mock.patch.object(gate, 'atomic_json', side_effect=crash):
                with self.assertRaises(OSError):
                    gate.update_store(lambda rows: [], revoke_subject=S)
            self.assertEqual(written, [gate.revocation_path(), store])
            self.assertEqual(store.read_bytes(), before)
            self.assertIn(gate.scope_digest(self.receipt), gate.revocations())
            payload = {'session_id': S, 'cwd': str(self.root), 'tool_name': 'exec_command',
                       'tool_input': {'cmd': 'exact synthetic command', 'workdir': str(self.root)}}
            with mock.patch.object(gate, 'validate', return_value=self.receipt), mock.patch.object(gate, 'review_approval') as evidence:
                self.assertFalse(gate.decide(payload, native=lambda *a: None, environment={}))
                evidence.assert_not_called()
            with self.assertRaises(ValueError):
                gate.update_store(lambda rows: rows, reject_scope=gate.scope_digest(self.receipt))

    def test_malformed_sidecar_fails_without_grant_write(self):
        store = self.future_store()
        before = store.read_bytes()
        with mock.patch.object(gate, 'STORE', store):
            gate.revocation_path().write_text('{"schemaVersion":1,"revokedScopes":{"bad":"bad"}}')
            with self.assertRaises(ValueError):
                gate.update_store(lambda rows: [])
        self.assertEqual(store.read_bytes(), before)

    def test_only_expired_sidecar_entries_are_purged(self):
        store = self.future_store()
        with mock.patch.object(gate, 'STORE', store):
            live = self.receipt['expiresAt']
            gate.revocation_path().write_text(json.dumps({'schemaVersion': 1, 'revokedScopes': {
                '1'*64: '2000-01-01T00:00:00Z', '2'*64: live}}))
            gate.update_store(lambda rows: rows)
            self.assertEqual(gate.revocations(), {'2'*64: live})
            self.assertEqual(set(json.loads(store.read_text())), {'schemaVersion', 'approvals'})

if __name__ == '__main__': unittest.main()
