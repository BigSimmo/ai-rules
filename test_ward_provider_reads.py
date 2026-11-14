"""Inert admission tests: fake metadata and local temporary SQLite only."""
import copy
from contextlib import closing
import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import ward_provider_reads as guard

SUBJECT = '11111111-1111-4111-8111-111111111111'
ACTOR = '22222222-2222-4222-8222-222222222222'
NOW = dt.datetime(2026, 11, 5, 7, tzinfo=dt.timezone.utc)


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cwd = str(Path(self.temp.name).resolve())
        self.common = str((Path(self.cwd) / '.git').resolve())
        Path(self.common).mkdir()
        self.command = f'git -C "{self.cwd}" fetch origin'
        self.receipt = dict(schemaVersion=1, kind='operator-attestation', actorSessionId=ACTOR,
                            subjectSessionId=SUBJECT, approvalReference='Current human approval observed by operator',
                            issuedAt='2026-11-05T06:00:00Z', expiresAt='2026-11-05T10:00:00Z',
                            cwd=self.cwd, checkoutPath=self.cwd, commonGitDirectory=self.common,
                            originFetchUrls=['https://github.com/BigSimmo/Ward-Flow.git'],
                            originPushUrls=['https://github.com/BigSimmo/Ward-Flow.git'],
                            allowedCommands=[self.command],
                            spending=dict(newBillableRunsApproved=False, maxAdditionalSpendUsd=0))
        self.payload = dict(session_id=SUBJECT, cwd=self.cwd, tool_name='exec_command',
                            tool_input=dict(cmd=self.command, workdir=self.cwd))

    def native(self, session, cwd):
        if session != SUBJECT or guard.canonical(cwd) != guard.canonical(self.cwd):
            raise ValueError('native mismatch')

    def inspect(self, checkout):
        if guard.canonical(checkout) != guard.canonical(self.cwd):
            raise ValueError('checkout mismatch')
        return guard.canonical(self.cwd), guard.canonical(self.common), self.receipt['originFetchUrls'], self.receipt['originPushUrls']

    def allowed(self, payload=None, receipt=None, **kwargs):
        return guard.decide(self.payload if payload is None else payload,
                            approvals=[self.receipt if receipt is None else receipt], native=self.native,
                            inspect=self.inspect, now=NOW, environment=kwargs.pop('environment', {}), **kwargs)

    def test_exact_fetch_and_dry_run_only(self):
        self.assertTrue(self.allowed())
        dry = copy.deepcopy(self.receipt)
        dry['allowedCommands'] = [self.command.replace('fetch origin', 'fetch --dry-run origin')]
        payload = copy.deepcopy(self.payload)
        payload['tool_input']['cmd'] = dry['allowedCommands'][0]
        self.assertTrue(self.allowed(payload, dry))
        for suffix in ['; git push', ' --all', ' main', ' --upload-pack=evil', '\n', ' && echo ok']:
            with self.subTest(suffix=suffix):
                payload['tool_input']['cmd'] = self.command + suffix
                self.assertFalse(self.allowed(payload))
        for verb in ['pull', 'clone', 'push', 'ls-remote', 'submodule update']:
            payload['tool_input']['cmd'] = self.command.replace('fetch', verb)
            self.assertFalse(self.allowed(payload))

    def test_session_tool_and_workdir_required(self):
        for field in ['session_id', 'cwd', 'tool_name']:
            payload = copy.deepcopy(self.payload)
            del payload[field]
            self.assertFalse(self.allowed(payload))
        for change in [dict(thread_id=ACTOR), dict(session_id=ACTOR), dict(tool_name='Bash')]:
            self.assertFalse(self.allowed({**self.payload, **change}))
        payload = copy.deepcopy(self.payload)
        del payload['tool_input']['workdir']
        self.assertFalse(self.allowed(payload))
        payload = copy.deepcopy(self.payload)
        payload['tool_input']['command'] = self.command
        self.assertFalse(self.allowed(payload))
        self.assertFalse(self.allowed(environment={'CODEX_THREAD_ID': ACTOR}))
        self.assertTrue(self.allowed(environment={'CODEX_THREAD_ID': SUBJECT}))

    def test_environment_cannot_grant_or_redirect(self):
        for key in ['GIT_DIR', 'GIT_CONFIG_COUNT', 'GIT_EXEC_PATH', 'GIT_SSH_COMMAND', 'GH_REPO']:
            self.assertFalse(self.allowed(environment={key: 'value'}), key)
        self.assertFalse(guard.decide(self.payload, approvals=[], environment={'WARD_ALLOW_READ': '1'}))
        self.assertTrue(self.allowed(environment={'GIT_LFS_PATH': 'installed-lfs', 'GIT_PAGER': 'cat'}))

    def test_windows_native_bash_compatibility_envelope(self):
        payload = {**self.payload, 'tool_name': 'Bash', 'hook_event_name': 'PreToolUse',
                   'turn_id': ACTOR, 'tool_input': {'command': self.command}}
        self.assertTrue(self.allowed(payload, platform='win32'))
        self.assertFalse(self.allowed(payload, platform='linux'))
        for field in ['turn_id', 'hook_event_name']:
            malformed = copy.deepcopy(payload)
            del malformed[field]
            self.assertFalse(self.allowed(malformed, platform='win32'))
        for field, value in [('turn_id', 'fake'), ('hook_event_name', 'SessionStart')]:
            self.assertFalse(self.allowed({**payload, field: value}, platform='win32'))
        for data in [{'command': self.command, 'workdir': self.cwd},
                     {'command': self.command, 'cmd': self.command},
                     {'command': self.command.replace(self.cwd, self.common)}]:
            self.assertFalse(self.allowed({**payload, 'tool_input': data}, platform='win32'))

    def test_resolved_alias_is_rejected(self):
        alias = Path(self.cwd) / 'alias'
        try:
            alias.symlink_to(self.common, target_is_directory=True)
        except OSError:
            self.skipTest('OS did not permit inert temporary symlink')
        with self.assertRaises(ValueError):
            guard.canonical(str(alias))

    @unittest.skipUnless(os.name == 'nt', 'Windows extended DOS path')
    def test_windows_extended_dos_prefix_is_equivalent(self):
        self.assertEqual(guard.canonical(self.cwd), guard.canonical('\\\\?\\' + self.cwd))
        for value in ['\\\\?\\UNC\\server\\share', '\\\\.\\C:', '\\\\server\\share']:
            with self.assertRaises(ValueError):
                guard.canonical(value)

    def test_bad_receipts_fail_closed(self):
        for key, value in [('expiresAt', '2026-11-05T07:00:00Z'), ('expiresAt', '2026-11-05T11:00:01Z'),
                           ('issuedAt', '2026-11-05T08:00:00Z'), ('schemaVersion', True),
                           ('kind', 'native-authenticated'), ('actorSessionId', 'fake'),
                           ('originFetchUrls', ['https://github.com/BigSimmo/PsychSift.git']),
                           ('spending', dict(newBillableRunsApproved=True, maxAdditionalSpendUsd=0)),
                           ('allowedCommands', [self.command + ' main'])]:
            receipt = copy.deepcopy(self.receipt)
            receipt[key] = value
            self.assertFalse(self.allowed(receipt=receipt), key)
        receipt = copy.deepcopy(self.receipt)
        receipt['unknown'] = True
        self.assertFalse(self.allowed(receipt=receipt))
        self.assertFalse(guard.decide(self.payload, approvals=[self.receipt, self.receipt],
                                     native=self.native, inspect=self.inspect, now=NOW, environment={}))

    def test_duplicate_or_oversize_json_rejected(self):
        for raw in ['{"session_id":"a","session_id":"b"}', ' ' * (guard.MAX_BYTES + 1)]:
            with self.assertRaises(ValueError):
                guard.decode(raw)

    def test_native_metadata_rejects_child_and_wrong_cwd(self):
        database = Path(self.cwd) / 'metadata.sqlite'
        with closing(sqlite3.connect(database)) as db, db:
            db.executescript('CREATE TABLE threads(id TEXT,cwd TEXT,source TEXT,thread_source TEXT);'
                             'CREATE TABLE thread_spawn_edges(child_thread_id TEXT,parent_thread_id TEXT);')
            db.execute('INSERT INTO threads VALUES (?,?,?,?)', (SUBJECT, self.cwd, 'cli', 'user'))
        guard.native_primary(SUBJECT, self.cwd, database)
        with closing(sqlite3.connect(database)) as db, db:
            db.execute('INSERT INTO thread_spawn_edges VALUES (?,?)', (SUBJECT, ACTOR))
        with self.assertRaises(ValueError):
            guard.native_primary(SUBJECT, self.cwd, database)
        with closing(sqlite3.connect(database)) as db, db:
            db.execute('DELETE FROM thread_spawn_edges')
            db.execute('UPDATE threads SET source=?', (json.dumps({'subagent': 'worker'}),))
        with self.assertRaises(ValueError):
            guard.native_primary(SUBJECT, self.cwd, database)

    def test_transport_configuration_is_rechecked(self):
        base = 'remote.origin.fetch\n+refs/heads/*:refs/remotes/origin/*\x00'
        def run_for(config):
            def run(argv, **kwargs):
                args = argv[3:]
                if args == ['rev-parse', '--show-toplevel']:
                    output = self.cwd
                elif args == ['rev-parse', '--path-format=absolute', '--git-common-dir']:
                    output = self.common
                elif args[:2] == ['remote', 'get-url']:
                    output = 'https://github.com/BigSimmo/Ward-Flow.git'
                elif args == ['config', '--null', '--list']:
                    output = config
                else:
                    raise AssertionError(args)
                return subprocess.CompletedProcess(argv, 0, output)
            return run
        with patch.dict(os.environ, {}, clear=True), patch.object(guard.subprocess, 'run', side_effect=run_for(base)):
            self.assertEqual(guard.repository(self.cwd)[0], guard.canonical(self.cwd))
        installed_ca = 'C:/Program Files/Git/mingw64/etc/ssl/certs/ca-bundle.crt'
        if Path(installed_ca).is_file():
            with patch.dict(os.environ, {}, clear=True), patch.object(guard.subprocess, 'run', side_effect=run_for(base + 'http.sslcainfo\n' + installed_ca + '\x00')):
                self.assertEqual(guard.repository(self.cwd)[0], guard.canonical(self.cwd))
        for key in ['url.https://example.invalid/.insteadof', 'core.sshcommand', 'remote.origin.uploadpack',
                    'remote.origin.proxy', 'http.proxy', 'protocol.ext.allow', 'submodule.recurse',
                    'extensions.worktreeconfig', 'fetch.recursesubmodules']:
            with self.subTest(key=key), patch.dict(os.environ, {}, clear=True), patch.object(guard.subprocess, 'run', side_effect=run_for(base + key + '\nvalue\x00')):
                with self.assertRaises(ValueError):
                    guard.repository(self.cwd)
        for entry in ['http.sslcainfo\nother.crt\x00', 'http.https://github.com/.sslcainfo\n' + installed_ca + '\x00']:
            with patch.dict(os.environ, {}, clear=True), patch.object(guard.subprocess, 'run', side_effect=run_for(base + entry)):
                with self.assertRaises(ValueError):
                    guard.repository(self.cwd)
        with patch.dict(os.environ, {}, clear=True), patch.object(guard.subprocess, 'run', side_effect=run_for('remote.origin.fetch\n+refs/*:refs/*\x00')):
            with self.assertRaises(ValueError):
                guard.repository(self.cwd)

    def test_registration_atomic_store_and_owned_lock(self):
        store = Path(self.cwd) / 'hooks' / 'ward-provider-read-approvals.json'
        receipt = {**self.receipt, 'schemaVersion': 2}
        with patch.object(guard, 'STORE', store), patch.object(guard, 'validate', return_value=receipt), patch.object(guard, 'review_approval'), patch.object(guard, 'actor_native_cwd', return_value=self.cwd), patch.dict(os.environ, {'CODEX_THREAD_ID': ACTOR}, clear=True):
            guard.register(receipt)
            self.assertEqual(guard.load_json(store)['approvals'], [receipt])
            guard.register(receipt)
            self.assertEqual(len(guard.load_json(store)['approvals']), 1)
            lock = store.with_suffix('.lock')
            lock.write_text('peer lock', encoding='utf-8')
            with self.assertRaises(FileExistsError):
                guard.register(receipt)
            self.assertEqual(lock.read_text(encoding='utf-8'), 'peer lock')

    def test_new_legacy_registration_is_refused_without_store_write(self):
        with patch.object(guard, 'validate', return_value=self.receipt), patch.object(guard, 'update_store') as write:
            with self.assertRaises(ValueError):
                guard.register(self.receipt)
            write.assert_not_called()

    def test_revoke_preserves_peer_and_requires_native_actor(self):
        store = Path(self.cwd) / 'hooks' / 'ward-provider-read-approvals.json'
        peer = {**self.receipt, 'subjectSessionId': ACTOR}
        store.parent.mkdir()
        store.write_text(json.dumps({'schemaVersion': 1, 'approvals': [self.receipt, peer]}), encoding='utf-8')
        with patch.object(guard, 'STORE', store), patch.object(guard, 'actor_native_cwd', return_value=self.cwd), patch.dict(os.environ, {'CODEX_THREAD_ID': ACTOR}, clear=True):
            with self.assertRaises(ValueError):
                guard.revoke(SUBJECT, SUBJECT)
            guard.revoke(SUBJECT)
            self.assertEqual(guard.load_json(store)['approvals'], [peer])
        with patch.object(guard, 'STORE', store), patch.object(guard, 'actor_native_cwd', side_effect=ValueError('child')), patch.dict(os.environ, {'CODEX_THREAD_ID': ACTOR}, clear=True):
            with self.assertRaises(ValueError):
                guard.revoke(ACTOR)
            self.assertEqual(guard.load_json(store)['approvals'], [peer])


if __name__ == '__main__':
    unittest.main()
