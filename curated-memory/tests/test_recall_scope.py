import datetime as dt
import hashlib
import json
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from contextlib import contextmanager, closing

@contextmanager
def database(path):
    with closing(sqlite3.connect(path)) as db:
        with db:
            yield db

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'runtime'))
import memory_ops
import lifecycle
import server

SESSION = '11111111-1111-1111-1111-111111111111'

class RecallScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.cwd = self.root / 'work'; self.cwd.mkdir()
        self.dbpath = self.root / 'native.sqlite'
        with database(self.dbpath) as db:
            db.executescript('CREATE TABLE threads(id,cwd,project_id,source,thread_source); CREATE TABLE thread_spawn_edges(parent_thread_id,child_thread_id); CREATE TABLE project_roots(project_id,path);')
            db.execute('INSERT INTO threads VALUES(?,?,?,?,?)', (SESSION, str(self.cwd), None, 'desktop', 'user'))
        self.patch = patch.object(lifecycle, 'NATIVE_CODEX_STATE', self.dbpath)
        self.patch.start(); self.addCleanup(self.patch.stop)
        self.identity = dict(client='codex', session_id=SESSION, cwd=str(self.cwd))

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.cwd), *args], check=True, capture_output=True)

    def project(self, name='Ward-Flow'):
        self.git('init'); self.git('config', 'remote.origin.url', 'https://github.com/BigSimmo/' + name + '.git')

    def test_preferences_do_not_require_native_identity(self):
        with patch.object(lifecycle, 'admit_namespace', side_effect=AssertionError('must not inspect identity')):
            memory_ops.admit_recall_scope('josh_preferences')

    def test_no_caller_blocks_all_nonpreferences_before_policy_or_provider(self):
        with patch.object(memory_ops, 'STATE', self.root / 'missing-state'), patch.object(memory_ops, 'ApiBackend', side_effect=AssertionError('provider reached')):
            for space in sorted(memory_ops.guard.SCOPES - {'josh_preferences'}):
                with self.subTest(space=space), self.assertRaisesRegex(PermissionError, 'native_recall_caller_unverified'):
                    memory_ops.dispatch('recall_context', dict(namespace=space, query='setup'))

    def test_stock_stdio_ignores_forged_request_metadata(self):
        with self.assertRaisesRegex(PermissionError, 'native_recall_caller_unverified'):
            server.dispatch('tools/call', dict(name='recall_context', arguments=dict(namespace='wardflow_design', query='setup'), _meta=self.identity))

    def test_model_identity_arguments_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Undeclared'):
            memory_ops.dispatch('recall_context', dict(namespace='wardflow_design', query='setup', trusted_native_context=self.identity))

    def test_native_primary_and_offline_ward_origin_allow_only_ward(self):
        self.project()
        memory_ops.admit_recall_scope('wardflow_design', self.identity)
        for space in ('psychsift_engineering', 'codex_continuity'):
            with self.subTest(space=space), self.assertRaises(ValueError):
                memory_ops.admit_recall_scope(space, self.identity)

    def test_secondary_native_thread_rejected(self):
        self.project()
        with database(self.dbpath) as db:
            db.execute('INSERT INTO thread_spawn_edges VALUES(?,?)', ('parent', SESSION))
        with self.assertRaisesRegex(ValueError, 'native_primary_or_cwd_mismatch'):
            memory_ops.admit_recall_scope('wardflow_design', self.identity)

    def test_wrong_cwd_rejected(self):
        self.project()
        other = self.root / 'other'; other.mkdir()
        with self.assertRaisesRegex(ValueError, 'native_primary_or_cwd_mismatch'):
            memory_ops.admit_recall_scope('wardflow_design', dict(self.identity, cwd=str(other)))

    def test_unknown_repository_is_not_projectless(self):
        self.project('Unknown')
        for space in ('wardflow_design', 'codex_continuity'):
            with self.subTest(space=space), self.assertRaises(ValueError):
                memory_ops.admit_recall_scope(space, self.identity)

    def test_verified_projectless_admission_preserved_and_revocation_rejected(self):
        working = lifecycle.repository_identity(str(self.cwd))
        now = dt.datetime.now(dt.timezone.utc)
        record = dict(client='codex', primary=True, root_session_hash=hashlib.sha256(SESSION.encode()).hexdigest(), cwd=str(self.cwd), purpose='confirmed_projectless', source_root=None, source_common_git=None, working_repository=working, valid_from=(now-dt.timedelta(minutes=1)).isoformat(), valid_until=(now+dt.timedelta(hours=1)).isoformat(), confirmation_reference='synthetic-test-owner-confirmation', revoked=False)
        with patch.object(lifecycle, '_load_scope_config', return_value=dict(admissions=[record])):
            memory_ops.admit_recall_scope('codex_continuity', self.identity)
            record['revoked'] = True
            with self.assertRaisesRegex(ValueError, 'changed_or_revoked'):
                memory_ops.admit_recall_scope('codex_continuity', self.identity)

    def test_unsupported_client_and_extra_identity_fields_fail_closed(self):
        for identity in (dict(self.identity, client='claude'), dict(self.identity, primary=True), {}):
            with self.subTest(identity=identity), self.assertRaises(PermissionError):
                memory_ops.admit_recall_scope('wardflow_design', identity)

    def test_native_host_internal_recall_contract_is_preserved(self):
        # Hermes host prefetch uses this internal function, not model dispatch.
        # Stop at policy loading: reaching it proves no new direct-call gate.
        with patch.object(memory_ops, 'STATE', self.root / 'missing-state'):
            with self.assertRaises(FileNotFoundError):
                memory_ops.context('wardflow_design', 'setup')

    def test_status_remains_identity_independent(self):
        with patch.object(memory_ops, 'status', return_value={'state': 'synthetic-status'}):
            self.assertEqual(memory_ops.dispatch('memory_status', {})['structuredContent']['state'], 'synthetic-status')

if __name__ == '__main__':
    unittest.main()
