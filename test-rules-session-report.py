"""Offline tests for scripts/rules-session-report.sh: local http.server stub, fake curl wrapper that logs argv."""
import http.server
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SH = ROOT / 'scripts' / 'rules-session-report.sh'
MANIFEST = ROOT / 'scripts' / 'cloud-rules-manifest.py'
TOKEN = 'tok-SECRET-0123456789abcdef'
COMMIT = 'a' * 40
REQUESTS = []


class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get('Content-Length', 0))
        raw = self.rfile.read(n)
        REQUESTS.append({'path': self.path, 'auth': self.headers.get('Authorization'),
                         'ctype': self.headers.get('Content-Type'), 'body': raw})
        if self.headers.get('Authorization') != f'Bearer {TOKEN}':
            self.send_response(401); self.end_headers(); return
        self.send_response(200); self.send_header('Content-Type', 'application/json'); self.end_headers()
        self.wfile.write(b'{"ok":true,"agent":"ai-rules"}')

    def log_message(self, *a):
        pass


class SessionReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        REQUESTS.clear()
        self.tmp = Path(tempfile.mkdtemp())
        self.state = self.tmp / 'state'; self.state.mkdir()
        self.loaded = self.tmp / 'loaded'
        for rel in ('core.md', 'hard-lines.md', 'working-rules.md'):
            (self.loaded / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.loaded / rel).write_text(f'text of {rel}\n')
        (self.loaded / 'public').mkdir(exist_ok=True)
        for rel in ('curated-supermemory-saving.md', 'clinical-rag-agent-keys.md', 'core-facts.md',
                    'public/shared-working-rules.md', 'public/shared-context-and-memory.md'):
            (self.loaded / rel).write_text(f'text of {rel}\n')
        (self.loaded / 'scripts').mkdir()
        shutil.copy(MANIFEST, self.loaded / 'scripts' / 'cloud-rules-manifest.py')  # installed with the rules
        self.write_receipt()
        self.tokfile = self.tmp / 'token'; self.tokfile.write_text(TOKEN + '\n')
        self.url = f'http://127.0.0.1:{self.server.server_port}/api/checkin'
        self.argv_log = self.tmp / 'curl-argv.log'
        self.bin = self.tmp / 'bin'; self.bin.mkdir()
        real = shutil.which('curl')
        wrapper = self.bin / 'curl'
        wrapper.write_text(f'#!/bin/bash\nprintf \'%s\\n\' "$@" >> "{self.argv_log}"\nexec "{real}" "$@"\n')
        wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_receipt(self, **over):
        r = {'schema': 1, 'host': 'testhost', 'status': 'installed', 'commit': COMMIT,
             'manifest_sha256': 'f' * 64, 'checked_utc': '2026-12-19T00:00:00Z', 'hold': False}
        r.update(over)
        (self.state / 'receipt.json').write_text(json.dumps(r))

    def run_sh(self, *args, **extra):
        env = dict(os.environ, PATH=f'{self.bin}:{os.environ["PATH"]}',
                   RULES_REPORT_URL=self.url, RULES_REPORT_TOKEN_FILE=str(self.tokfile),
                   RULES_REPORT_HOST='test-host', RULES_REPORT_ALLOW_HTTP='1',
                   CLOUD_RULES_STATE=str(self.state), RULES_LOADED_DIR=str(self.loaded))
        env.update(extra)
        return subprocess.run(['bash', str(SH), *args], capture_output=True, text=True, env=env, timeout=30)

    def test_posts_exact_body_and_header(self):
        r = self.run_sh()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(REQUESTS), 1)
        q = REQUESTS[0]
        self.assertEqual(q['path'], '/api/checkin')
        self.assertEqual(q['auth'], f'Bearer {TOKEN}')
        self.assertEqual(q['ctype'], 'application/json')
        body = json.loads(q['body'])
        want = subprocess.run(['python3', str(MANIFEST), '--root', str(self.loaded), '--hash'],
                              capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(set(body), {'agent', 'kind', 'host', 'source', 'manifest_sha256', 'commit',
                                     'reported_utc', 'status', 'hold'})
        self.assertEqual(body['manifest_sha256'], want)
        self.assertNotEqual(want, 'f' * 64)  # the loaded dir's hash, not the receipt's
        self.assertEqual((body['agent'], body['kind'], body['source']), ('ai-rules', 'source', 'session'))
        self.assertEqual((body['host'], body['commit'], body['status'], body['hold']), ('test-host', COMMIT, 'installed', False))
        self.assertRegex(body['reported_utc'], r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')

    def test_hold_and_status_come_from_receipt(self):
        self.write_receipt(status='undone', hold=True)
        self.assertEqual(self.run_sh().returncode, 0)
        body = json.loads(REQUESTS[0]['body'])
        self.assertEqual((body['status'], body['hold']), ('undone', True))

    def test_wrong_token_gives_exit_1(self):
        self.tokfile.write_text('wrong-token\n')
        r = self.run_sh()
        self.assertEqual(r.returncode, 1)
        self.assertEqual(len(REQUESTS), 1)
        self.assertNotIn('wrong-token', r.stdout + r.stderr)

    def test_bad_token_characters_make_no_request(self):
        for bad in ('ab"cd', 'ab\\cd', 'ab\rcd', 'ab\ncd'):
            with self.subTest(bad=bad):
                self.tokfile.write_bytes(bad.encode())
                r = self.run_sh()
                self.assertEqual(r.returncode, 1)
                self.assertEqual(REQUESTS, [])
                self.assertFalse(self.argv_log.exists())

    def test_empty_token_makes_no_request(self):
        self.tokfile.write_text('\n')
        self.assertEqual(self.run_sh().returncode, 1)
        self.assertEqual(REQUESTS, [])

    def test_missing_receipt_exit_2(self):
        (self.state / 'receipt.json').unlink()
        r = self.run_sh()
        self.assertEqual(r.returncode, 2)
        self.assertIn('receipt', r.stderr)
        self.assertEqual(REQUESTS, [])

    def test_unreadable_receipt_exit_2(self):
        (self.state / 'receipt.json').write_text('not json')
        self.assertEqual(self.run_sh().returncode, 2)
        self.assertEqual(REQUESTS, [])

    def test_bad_host_and_missing_inputs_make_no_request(self):
        self.assertEqual(self.run_sh(RULES_REPORT_HOST='Bad_Host').returncode, 1)
        self.assertEqual(self.run_sh(RULES_REPORT_URL='').returncode, 1)
        self.assertEqual(self.run_sh(RULES_REPORT_TOKEN_FILE=str(self.tmp / 'nope')).returncode, 1)
        self.assertEqual(REQUESTS, [])

    def test_flag_without_value_exits_1_not_hang(self):
        for flag in ('--url', '--token-file', '--host', '--state', '--dir'):
            with self.subTest(flag=flag):
                self.assertEqual(self.run_sh(flag).returncode, 1)
        self.assertEqual(REQUESTS, [])

    def test_host_matches_hub_rule(self):
        for bad in ('-x', 'a' * 65):
            with self.subTest(bad=bad):
                self.assertEqual(self.run_sh(RULES_REPORT_HOST=bad).returncode, 1)
        self.assertEqual(REQUESTS, [])
        self.assertEqual(self.run_sh(RULES_REPORT_HOST='a' * 64).returncode, 0)

    def test_every_pull_status_is_reported_in_hub_shape(self):
        hub_statuses = {'installed', 'unchanged', 'refused', 'fetch-failed', 'held', 'undone',
                        'rolled-back', 'waiting-canary'}
        for st in sorted(hub_statuses):
            with self.subTest(status=st):
                REQUESTS.clear()
                self.write_receipt(status=st, hold=(st == 'held'))
                self.assertEqual(self.run_sh().returncode, 0)
                body = json.loads(REQUESTS[0]['body'])
                self.assertIn(body['status'], hub_statuses)
                self.assertRegex(body['host'], r'^[a-z0-9][a-z0-9._-]{0,63}$')
                self.assertRegex(body['manifest_sha256'], r'^[0-9a-f]{64}$')
                self.assertRegex(body['commit'], r'^[0-9a-f]{40}$')
                self.assertIsInstance(body['hold'], bool)

    def test_receipt_without_commit_exit_2(self):
        self.write_receipt(status='fetch-failed', commit='')
        self.assertEqual(self.run_sh().returncode, 2)
        self.assertEqual(REQUESTS, [])

    def test_http_refused_without_allow_flag(self):
        r = self.run_sh(RULES_REPORT_ALLOW_HTTP='')
        self.assertEqual(r.returncode, 1)
        self.assertEqual(REQUESTS, [])

    def test_manifest_matches_script_for_loaded_dir(self):
        (self.loaded / 'core.md').write_text('changed\n')
        self.assertEqual(self.run_sh().returncode, 0)
        want = subprocess.run(['python3', str(MANIFEST), '--root', str(self.loaded), '--hash'],
                              capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(json.loads(REQUESTS[0]['body'])['manifest_sha256'], want)

    def test_token_never_in_output_or_argv(self):
        for tok_ok in (True, False):
            self.tokfile.write_text((TOKEN if tok_ok else TOKEN + 'x') + '\n')
            r = self.run_sh()
            self.assertNotIn(TOKEN, r.stdout + r.stderr)
        self.assertTrue(self.argv_log.exists(), 'curl wrapper was not used')
        self.assertNotIn(TOKEN, self.argv_log.read_text())
        self.assertIn('-K', self.argv_log.read_text().split())

    def test_hashes_with_the_manifest_tool_installed_with_the_rules(self):
        # a stale neighbouring checkout must not decide the hash: the loaded dir's own copy does
        (self.loaded / 'scripts' / 'cloud-rules-manifest.py').write_text('print("' + 'e' * 64 + '")\n')
        self.assertEqual(self.run_sh().returncode, 0)
        self.assertEqual(json.loads(REQUESTS[0]['body'])['manifest_sha256'], 'e' * 64)

    def test_manifest_tool_that_prints_no_hash_sends_nothing(self):
        (self.loaded / 'scripts' / 'cloud-rules-manifest.py').write_text('print("not a hash")\n')
        self.assertEqual(self.run_sh().returncode, 1)
        self.assertEqual(REQUESTS, [])

    def test_session_start_time_is_sent_when_given(self):
        self.assertEqual(self.run_sh(RULES_SESSION_STARTED_UTC='2026-12-20T05:00:00Z').returncode, 0)
        self.assertEqual(json.loads(REQUESTS[0]['body'])['session_started_utc'], '2026-12-20T05:00:00Z')
        REQUESTS.clear()
        self.assertEqual(self.run_sh('--session-started', '2026-12-20T06:00:00Z').returncode, 0)
        self.assertEqual(json.loads(REQUESTS[0]['body'])['session_started_utc'], '2026-12-20T06:00:00Z')
        REQUESTS.clear()
        self.assertEqual(self.run_sh(RULES_SESSION_STARTED_UTC='20 Dec 05:00').returncode, 1)
        self.assertEqual(REQUESTS, [])


    # ---------------------------------------------------------------- JOSA-1331 (a): session-start hook mode
    def hook_conf(self, **kv):
        conf = self.tmp / 'report.conf'
        lines = {'RULES_REPORT_URL': self.url, 'RULES_REPORT_TOKEN_FILE': str(self.tokfile), 'RULES_REPORT_HOST': 'test-host'}
        lines.update(kv)
        conf.write_text(''.join(f'{k}={v}\n' for k, v in lines.items())); return conf

    def run_hook(self, conf, **extra):
        env = dict(os.environ, PATH=f'{self.bin}:{os.environ["PATH"]}', RULES_REPORT_ALLOW_HTTP='1', RULES_REPORT_CONF=str(conf),
                   CLOUD_RULES_STATE=str(self.state), RULES_LOADED_DIR=str(self.loaded))
        for k in ('RULES_REPORT_URL', 'RULES_REPORT_TOKEN_FILE', 'RULES_REPORT_HOST'):
            env.pop(k, None)
        env.update(extra)
        return subprocess.run(['bash', str(SH), '--hook'], capture_output=True, text=True, env=env, timeout=60)

    def test_hook_reads_the_conf_and_sends_a_session_start_time(self):
        r = self.run_hook(self.hook_conf()); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(REQUESTS), 1)
        body = json.loads(REQUESTS[0]['body'])
        self.assertEqual(body['source'], 'session'); self.assertEqual(body['host'], 'test-host')
        self.assertRegex(body['session_started_utc'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
        self.assertNotIn(TOKEN, r.stderr + r.stdout); self.assertNotIn(TOKEN, self.argv_log.read_text())

    def test_hook_never_fails_the_session(self):
        for label, kw in (('no receipt', {'CLOUD_RULES_STATE': str(self.tmp / 'nostate')}),
                          ('no conf', {'RULES_REPORT_CONF': str(self.tmp / 'missing.conf')})):
            r = self.run_hook(self.hook_conf(), **kw)
            self.assertEqual(r.returncode, 0, (label, r.stderr)); self.assertIn('session continues', r.stderr, label)
        bad = self.tmp / 'badtok'; bad.write_text('bad"token')
        r = self.run_hook(self.hook_conf(RULES_REPORT_TOKEN_FILE=str(bad))); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(REQUESTS, [])  # nothing was sent in any failing case
        self.assertNotIn('bad"token', r.stderr)

    def test_hook_does_not_leak_a_hub_rejection_token(self):
        wrong = self.tmp / 'wrongtok'; wrong.write_text('tok-wrong-synthetic\n')
        r = self.run_hook(self.hook_conf(RULES_REPORT_TOKEN_FILE=str(wrong)))
        self.assertEqual(r.returncode, 0, r.stderr); self.assertNotIn('tok-wrong-synthetic', r.stderr + r.stdout)


    # ---------------------------------------------------------------- PR 706 review follow-ups
    def test_hook_exports_only_the_settings_it_needs_from_the_conf(self):
        envlog = self.tmp / 'curl-env.log'; real = shutil.which('curl')
        (self.bin / 'curl').write_text(f'#!/bin/bash\necho "stray=${{STRAY_SYNTHETIC_TOKEN:-unset}} url=${{RULES_REPORT_URL:-unset}}" >> "{envlog}"\n'
                                       f'printf \'%s\\n\' "$@" >> "{self.argv_log}"\nexec "{real}" "$@"\n')
        conf = self.hook_conf(STRAY_SYNTHETIC_TOKEN='stray-synthetic-value', CLOUD_RULES_STATE=str(self.state),
                              RULES_LOADED_DIR=str(self.loaded))
        r = self.run_hook(conf, CLOUD_RULES_STATE=str(self.tmp / 'not-this-one'), RULES_LOADED_DIR=str(self.tmp / 'nor-this'))
        self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(len(REQUESTS), 1, r.stderr)  # conf paths reached the run
        logged = envlog.read_text()
        self.assertIn('stray=unset', logged); self.assertNotIn('stray-synthetic-value', logged)
        self.assertIn(f'url={self.url}', logged)  # the needed settings are still exported
        self.assertNotIn('stray-synthetic-value', r.stderr + r.stdout)

    def test_group_or_world_readable_token_file_warns_without_the_value(self):
        self.tokfile.chmod(0o644)
        r = self.run_sh(); self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(len(REQUESTS), 1)
        self.assertIn('group- or world-readable', r.stderr); self.assertIn('644', r.stderr)
        self.assertNotIn(TOKEN, r.stderr + r.stdout)
        self.tokfile.chmod(0o600); REQUESTS.clear()
        r = self.run_sh(); self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(len(REQUESTS), 1)
        self.assertNotIn('group- or world-readable', r.stderr)

if __name__ == '__main__':
    unittest.main()
