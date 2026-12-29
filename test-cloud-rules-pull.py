"""Offline tests for scripts/cloud-rules-pull.sh: local git remote plus a stub of the GitHub API."""
import datetime
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import re
import signal
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SH = ROOT / 'scripts' / 'cloud-rules-pull.sh'
sys.path.insert(0, str(ROOT / 'scripts'))
import importlib.util
spec = importlib.util.spec_from_file_location('crm', ROOT / 'scripts' / 'cloud-rules-manifest.py')
crm = importlib.util.module_from_spec(spec); spec.loader.exec_module(crm)

REPO = 'Owner/rules'
STUB = {}
CANARY_STUB = {}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split('?')[0]
        if path == '/canary/receipt.json':
            CANARY_STUB['hits'] = CANARY_STUB.get('hits', 0) + 1
            want_auth = CANARY_STUB.get('require_auth')
            if want_auth and self.headers.get('Authorization') != want_auth:
                self.send_response(401); self.end_headers(); return
            if 'raw' in CANARY_STUB:
                raw = CANARY_STUB['raw'].encode()
                self.send_response(200); self.send_header('Content-Type', 'application/json'); self.end_headers(); self.wfile.write(raw); return
            body = CANARY_STUB.get('body')
            if body is None:
                self.send_response(404); self.end_headers(); return
            data = json.dumps(body).encode()
            self.send_response(200); self.send_header('Content-Type', 'application/json'); self.end_headers(); self.wfile.write(data); return
        prefix = f'/repos/{REPO}/'
        if STUB.get('__auth') and self.headers.get('Authorization') != STUB['__auth']:
            self.send_response(401); self.end_headers(); return
        body = STUB.get(path[len(prefix):]) if path.startswith(prefix) else None
        if body is None:
            self.send_response(404); self.end_headers(); return
        data = json.dumps(body).encode()
        self.send_response(200); self.send_header('Content-Type', 'application/json'); self.end_headers(); self.wfile.write(data)

    def log_message(self, *a):
        pass


def git(cwd, *a):
    env = dict(os.environ, GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@t', GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@t')
    return subprocess.run(['git', *a], cwd=cwd, check=True, capture_output=True, text=True, env=env).stdout.strip()


class PullTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.work = self.tmp / 'work'
        (self.work / 'scripts').mkdir(parents=True)
        for rel in crm.INSTALL_SET:
            (self.work / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.work / rel).write_text(f'rule text for {rel} v1\n')
        shutil.copy(ROOT / 'scripts' / 'cloud-rules-manifest.py', self.work / 'scripts')
        git(self.work, 'init', '-q', '-b', 'main'); git(self.work, 'add', '-A'); git(self.work, 'commit', '-qm', 'v1')
        self.state = self.tmp / 'state'; self.target = self.tmp / 'target'
        CANARY_STUB.clear()
        self.publish()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def publish(self, prs=True, verified=False, manifest=None, tip=None):
        sha = git(self.work, 'rev-parse', 'HEAD')
        STUB.clear()
        STUB['branches/main'] = {'commit': {'sha': tip or sha}}
        STUB[f'commits/{sha}'] = {'commit': {'verification': {'verified': verified}}}
        STUB[f'commits/{sha}/pulls'] = [{'number': 7, 'merged_at': '2026-12-19T00:00:00Z', 'base': {'ref': 'main'}}] if prs else []
        m = manifest or crm.build(self.work)['manifest_sha256']
        # the list endpoint carries creator; the combined /status endpoint does not (as on github.com)
        STUB[f'commits/{sha}/statuses'] = [{'context': 'cloud-rules/manifest', 'state': 'success', 'description': f'manifest {m}', 'creator': {'login': 'github-actions[bot]'}}]
        STUB[f'commits/{sha}/status'] = {'statuses': [{'context': 'cloud-rules/manifest', 'state': 'success', 'description': f'manifest {m}'}]}
        return sha

    def env_for(self, **extra):
        extra = dict({'CLOUD_RULES_CANARY_ALLOW_HTTP': '1'}, **extra)
        # an ambient GITHUB_TOKEN/GITHUB_TOKEN_FILE (some hosts inject one) must not leak into the tests
        base = {k: v for k, v in os.environ.items() if k not in ('GITHUB_TOKEN', 'GITHUB_TOKEN_FILE')}
        return dict(base, **extra, CLOUD_RULES_CONF='/nonexistent', CLOUD_RULES_REPO=REPO, CLOUD_RULES_REMOTE=str(self.work),
                    CLOUD_RULES_API=f'http://127.0.0.1:{self.server.server_port}', CLOUD_RULES_STATE=str(self.state),
                    CLOUD_RULES_TARGET_DIR=str(self.target), CLOUD_RULES_HOST='testhost')

    def run_sh(self, *args, **extra):
        return subprocess.run(['bash', str(SH), *args], capture_output=True, text=True, env=self.env_for(**extra), cwd=self.tmp)

    def v2(self, text='core v2\n'):
        (self.work / 'core.md').write_text(text); git(self.work, 'commit', '-qam', 'v2'); return self.publish()

    def receipt(self):
        return json.loads((self.state / 'receipt.json').read_text())

    def canary_url(self):
        return f'http://127.0.0.1:{self.server.server_port}/canary/receipt.json'

    def set_canary(self, manifest, status='installed', hold=False, age_minutes=60, checked=0, **extra):
        fmt = '%Y-%m-%dT%H:%M:%SZ'
        now = datetime.datetime.now(datetime.timezone.utc)
        ts = (now - datetime.timedelta(minutes=age_minutes)).strftime(fmt)
        CANARY_STUB.clear()
        CANARY_STUB['body'] = {'status': status, 'manifest_sha256': manifest, 'installed_utc': ts, 'hold': hold,
                               'checked_utc': (now - datetime.timedelta(minutes=checked)).strftime(fmt)}
        CANARY_STUB['body'].update(extra)

    def ring_env(self, **extra):
        return dict({'CLOUD_RULES_RING': 'main', 'CLOUD_RULES_CANARY_STATUS_URL': self.canary_url()}, **extra)

    def test_install_receipt_unchanged_and_status(self):
        sha = self.publish()
        r = self.run_sh(); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        rc = self.receipt()
        self.assertEqual((rc['status'], rc['commit'], rc['host']), ('installed', sha, 'testhost'))
        self.assertEqual(len(rc['files']), len(crm.INSTALL_SET))
        self.assertEqual(rc['verification']['merged_prs'], '7')
        self.assertEqual(self.run_sh().returncode, 0); self.assertEqual(self.receipt()['status'], 'unchanged')
        s = self.run_sh('--status'); self.assertEqual(s.returncode, 0, s.stdout); self.assertIn('FRESH', s.stdout)

    def test_unchanged_rules_need_no_api_and_drift_still_verifies(self):
        self.publish(); self.assertEqual(self.run_sh().returncode, 0)
        (self.work / 'unrelated.txt').write_text('not a rule\n'); git(self.work, 'add', '-A'); git(self.work, 'commit', '-qm', 'other')
        new = git(self.work, 'rev-parse', 'HEAD'); STUB.clear()  # API unavailable (rate-limited)
        r = self.run_sh(); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.receipt()['status'], self.receipt()['main_seen']), ('unchanged', new))
        self.assertIn('FRESH', self.run_sh('--status').stdout)
        (self.target / 'core.md').write_text('tampered\n')  # drift must not take the quota-free path
        self.assertEqual(self.run_sh().returncode, 1)
        self.publish(); self.assertEqual(self.run_sh().returncode, 0)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')

    def test_changed_manifest_tool_is_verified_before_it_runs(self):
        self.publish(); self.assertEqual(self.run_sh().returncode, 0)
        tool = self.work / 'scripts' / 'cloud-rules-manifest.py'
        tool.write_text(tool.read_text() + '\nopen(__import__("os").environ["CANARY"], "w").write("ran")\n')
        git(self.work, 'commit', '-qam', 'tool change'); STUB.clear()  # API down: must refuse before running it
        canary = self.tmp / 'canary'
        r = self.run_sh(CANARY=str(canary))
        self.assertEqual(r.returncode, 1, r.stderr); self.assertFalse(canary.exists())

    def test_stale_full_verification_is_redone(self):
        self.publish(); self.run_sh(); STUB.clear()
        r = self.receipt(); r['verified_utc'] = '2026-01-01T00:00:00Z'
        (self.state / 'receipt.json').write_text(json.dumps(r))
        self.assertEqual(self.run_sh().returncode, 1)  # quota-free path refused: re-verification needs the API

    def test_new_commit_backs_up_and_undo_restores_and_holds(self):
        self.publish(); self.run_sh()
        (self.work / 'core.md').write_text('core v2\n'); git(self.work, 'commit', '-qam', 'v2'); self.publish()
        r = self.run_sh(); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'core v2\n')
        self.assertEqual(self.run_sh('--undo').returncode, 0)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        self.run_sh(); self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')  # held
        self.assertEqual(self.receipt()['status'], 'held')
        self.assertEqual(self.run_sh('--status').returncode, 1)
        self.run_sh('--resume'); self.run_sh()
        self.assertEqual((self.target / 'core.md').read_text(), 'core v2\n')

    def test_broken_canary_change_rolls_itself_back(self):
        health = {'CLOUD_RULES_HEALTH_CMD': '! grep -q BROKEN "$CLOUD_RULES_TARGET_DIR/core.md"'}
        v1 = self.publish(); self.assertEqual(self.run_sh(**health).returncode, 0)
        (self.work / 'core.md').write_text('core v2 BROKEN\n'); git(self.work, 'commit', '-qam', 'v2'); self.publish()
        r = self.run_sh(**health); self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('rolled back', r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        rc = self.receipt(); self.assertEqual((rc['status'], rc['commit']), ('rolled-back', v1))
        self.assertIn('health check failed', rc['last_error'])
        STUB.clear()  # the known-bad manifest is skipped without API calls or a reinstall
        r = self.run_sh(**health); self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        self.assertEqual(self.receipt()['status'], 'rolled-back')
        self.assertEqual(self.run_sh('--status').returncode, 1)
        (self.work / 'core.md').write_text('core v3 fixed\n'); git(self.work, 'commit', '-qam', 'v3'); v3 = self.publish()
        r = self.run_sh(**health); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'core v3 fixed\n')
        self.assertEqual((self.receipt()['status'], self.receipt()['commit']), ('installed', v3))

    def test_health_check_timeout_rolls_back(self):
        self.publish(); self.run_sh()
        (self.work / 'core.md').write_text('core v2\n'); git(self.work, 'commit', '-qam', 'v2'); self.publish()
        r = self.run_sh(CLOUD_RULES_HEALTH_CMD='sleep 5', CLOUD_RULES_HEALTH_TIMEOUT='1')
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        self.assertEqual(self.receipt()['status'], 'rolled-back')

    def test_broken_first_install_is_removed(self):
        (self.work / 'core.md').write_text('core BROKEN\n'); git(self.work, 'commit', '-qam', 'broken'); self.publish()
        r = self.run_sh(CLOUD_RULES_HEALTH_CMD='! grep -q BROKEN "$CLOUD_RULES_TARGET_DIR/core.md"')
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertFalse((self.target / 'core.md').exists())
        self.assertEqual(self.receipt()['status'], 'rolled-back')

    def refused(self, why):
        before = sorted(p.name for p in self.target.rglob('*') if p.is_file()) if self.target.exists() else []
        r = self.run_sh(); self.assertEqual(r.returncode, 1, r.stderr); self.assertIn(why, r.stderr)
        self.assertEqual(self.receipt()['status'], 'refused')
        self.assertEqual(before, sorted(p.name for p in self.target.rglob('*') if p.is_file()) if self.target.exists() else [])

    def test_refuses_manifest_mismatch(self):
        self.publish(manifest='0' * 64); self.refused('manifest mismatch')

    def test_refuses_missing_status(self):
        sha = self.publish(); STUB[f'commits/{sha}/statuses'] = []; self.refused('no successful cloud-rules/manifest status')
        # a status posted by anyone other than the Actions bot is ignored
        STUB[f'commits/{sha}/statuses'] = [{'context': 'cloud-rules/manifest', 'state': 'success', 'description': 'manifest x', 'creator': {'login': 'someone'}}]
        self.refused('no successful cloud-rules/manifest status')

    def test_newest_bot_status_wins(self):
        sha = self.publish(); good = STUB[f'commits/{sha}/statuses'][0]
        failed = dict(good, state='failure')  # a later re-run failed: newest first, so refuse
        STUB[f'commits/{sha}/statuses'] = [failed, good]; self.refused('no successful cloud-rules/manifest status')
        forged = dict(good, state='success', description='manifest ' + 'a' * 64, creator={'login': 'someone'})
        STUB[f'commits/{sha}/statuses'] = [forged, good]  # a newer non-bot status is skipped
        r = self.run_sh(); self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(self.receipt()['status'], 'installed')

    def test_refuses_direct_unsigned_push(self):
        self.publish(prs=False, verified=False); self.refused('no merged pull request and no verified signature')

    def test_accepts_signed_without_pr(self):
        self.publish(prs=False, verified=True); self.assertEqual(self.run_sh().returncode, 0)

    def test_refuses_when_not_tip_of_main(self):
        self.publish(tip='f' * 40); self.refused('not the tip of main')

    def test_status_without_receipt_is_stale(self):
        self.assertEqual(self.run_sh('--status').returncode, 2)

    def test_main_ring_waits_until_canary_installs_manifest(self):
        self.publish()
        self.set_canary('0' * 64, status='installed', hold=False, age_minutes=120)
        r = self.run_sh(CLOUD_RULES_RING='main', CLOUD_RULES_CANARY_STATUS_URL=self.canary_url(), CLOUD_RULES_SOAK_MINUTES='30')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.target / 'core.md').exists())
        rc = self.receipt()
        self.assertEqual(rc['status'], 'waiting-canary')
        self.assertIn('manifest', rc['last_error'])
        s = self.run_sh('--status'); self.assertEqual(s.returncode, 1, s.stdout); self.assertIn('STALE', s.stdout)

    def test_main_ring_waits_while_canary_younger_than_soak(self):
        self.publish()
        m = crm.build(self.work)['manifest_sha256']
        self.set_canary(m, status='installed', hold=False, age_minutes=5)
        r = self.run_sh(CLOUD_RULES_RING='main', CLOUD_RULES_CANARY_STATUS_URL=self.canary_url(), CLOUD_RULES_SOAK_MINUTES='30')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.target / 'core.md').exists())
        rc = self.receipt()
        self.assertEqual(rc['status'], 'waiting-canary')
        self.assertIn('soak', rc['last_error'])
        self.assertEqual(self.run_sh('--status').returncode, 1)

    def test_main_ring_installs_once_canary_soaked_and_canary_ring_is_ungated(self):
        v1 = self.publish()
        m1 = crm.build(self.work)['manifest_sha256']
        self.set_canary(m1, status='installed', hold=False, age_minutes=45)
        r = self.run_sh(CLOUD_RULES_RING='main', CLOUD_RULES_CANARY_STATUS_URL=self.canary_url(), CLOUD_RULES_SOAK_MINUTES='30')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        self.assertEqual((self.receipt()['status'], self.receipt()['commit']), ('installed', v1))
        self.assertEqual(self.run_sh('--status').returncode, 0)

        (self.work / 'core.md').write_text('core v2\n'); git(self.work, 'commit', '-qam', 'v2'); v2 = self.publish()
        m2 = crm.build(self.work)['manifest_sha256']
        self.set_canary(m2, status='unchanged', hold=False, age_minutes=45)
        r = self.run_sh(CLOUD_RULES_RING='main', CLOUD_RULES_CANARY_STATUS_URL=self.canary_url(), CLOUD_RULES_SOAK_MINUTES='30')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'core v2\n')
        self.assertEqual((self.receipt()['status'], self.receipt()['commit']), ('installed', v2))

        (self.work / 'core.md').write_text('core v3\n'); git(self.work, 'commit', '-qam', 'v3'); v3 = self.publish()
        CANARY_STUB.clear()
        r = self.run_sh(CLOUD_RULES_RING='canary', CLOUD_RULES_HEALTH_CMD='true')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'core v3\n')
        self.assertEqual((self.receipt()['status'], self.receipt()['commit']), ('installed', v3))

    def test_main_ring_waits_on_rolled_back_hold_bad_json_or_unreachable(self):
        v1 = self.publish()
        m1 = crm.build(self.work)['manifest_sha256']
        self.set_canary(m1, status='installed', hold=False, age_minutes=60)
        self.assertEqual(self.run_sh(CLOUD_RULES_RING='main', CLOUD_RULES_CANARY_STATUS_URL=self.canary_url()).returncode, 0)

        (self.work / 'core.md').write_text('core v2\n'); git(self.work, 'commit', '-qam', 'v2'); self.publish()
        m2 = crm.build(self.work)['manifest_sha256']

        # canary rolled back for this manifest
        self.set_canary(m2, status='rolled-back', hold=False, age_minutes=60)
        r = self.run_sh(CLOUD_RULES_RING='main', CLOUD_RULES_CANARY_STATUS_URL=self.canary_url())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        rc = self.receipt()
        self.assertEqual((rc['status'], rc['commit']), ('waiting-canary', v1))
        self.assertIn('rolled-back', rc['last_error'])

        # canary on hold
        self.set_canary(m2, status='installed', hold=True, age_minutes=60)
        r = self.run_sh(CLOUD_RULES_RING='main', CLOUD_RULES_CANARY_STATUS_URL=self.canary_url())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        self.assertEqual(self.receipt()['status'], 'waiting-canary')

        # canary URL returns 404
        CANARY_STUB.clear()
        r = self.run_sh(CLOUD_RULES_RING='main', CLOUD_RULES_CANARY_STATUS_URL=self.canary_url())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        self.assertEqual(self.receipt()['status'], 'waiting-canary')

        # canary URL unreachable
        r = self.run_sh(CLOUD_RULES_RING='main', CLOUD_RULES_CANARY_STATUS_URL='http://127.0.0.1:1/canary/receipt.json')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        self.assertEqual(self.receipt()['status'], 'waiting-canary')

        # canary URL returns invalid JSON
        CANARY_STUB.clear(); CANARY_STUB['raw'] = 'not json'
        r = self.run_sh(CLOUD_RULES_RING='main', CLOUD_RULES_CANARY_STATUS_URL=self.canary_url())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        self.assertEqual(self.receipt()['status'], 'waiting-canary')

        # canary URL unset when RING=main
        r = self.run_sh(CLOUD_RULES_RING='main')
        self.assertEqual(r.returncode, 78, r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        self.assertEqual(self.receipt()['status'], 'config-error')

    def test_canary_token_file_authenticates_and_is_validated(self):
        self.publish(); m = crm.build(self.work)['manifest_sha256']
        self.set_canary(m, age_minutes=60); CANARY_STUB['require_auth'] = 'Bearer s3cret-token'
        r = self.run_sh(**self.ring_env())  # no token: the endpoint answers 401
        self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(self.receipt()['status'], 'waiting-canary')
        tok = self.tmp / 'tok'
        tok.write_text('s3cret-token\n')
        r = self.run_sh(**self.ring_env(CLOUD_RULES_CANARY_TOKEN_FILE=str(tok)))
        self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(self.receipt()['status'], 'installed')
        self.assertNotIn('s3cret-token', r.stderr); self.assertNotIn('s3cret-token', json.dumps(self.receipt()))
        for bad in ('ab"cd', 'ab\\cd', 'ab\ncd', ''):
            shutil.rmtree(self.state, ignore_errors=True); shutil.rmtree(self.target, ignore_errors=True)
            tok.write_text(bad + '\n'); CANARY_STUB['hits'] = 0
            r = self.run_sh(**self.ring_env(CLOUD_RULES_CANARY_TOKEN_FILE=str(tok)))
            self.assertEqual(r.returncode, 78, r.stderr); self.assertEqual(self.receipt()['status'], 'config-error', repr(bad))
            self.assertEqual(CANARY_STUB['hits'], 0, repr(bad)); self.assertFalse((self.target / 'core.md').exists())
        r = self.run_sh(**self.ring_env(CLOUD_RULES_CANARY_TOKEN_FILE=str(self.tmp / 'missing')))
        self.assertEqual(r.returncode, 78, r.stderr)
        self.assertEqual(self.receipt()['status'], 'config-error'); self.assertEqual(CANARY_STUB['hits'], 0)

    def test_quota_free_path_survives_waiting_canary(self):
        self.publish(); self.assertEqual(self.run_sh().returncode, 0)  # v1, ring unset
        (self.work / 'core.md').write_text('core v2\n'); git(self.work, 'commit', '-qam', 'v2'); self.publish()
        CANARY_STUB.clear()
        r = self.run_sh(**self.ring_env()); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.receipt()['status'], 'waiting-canary')
        (self.work / 'core.md').write_text('rule text for core.md v1\n'); git(self.work, 'commit', '-qam', 'revert')
        STUB.clear()  # no API calls available
        r = self.run_sh(**self.ring_env()); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.receipt()['status'], 'unchanged')
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        self.assertIn('no API calls', r.stderr)

    def test_canary_url_must_be_https_unless_allowed(self):
        self.publish(); m = crm.build(self.work)['manifest_sha256']; self.set_canary(m)
        r = self.run_sh(**self.ring_env(CLOUD_RULES_CANARY_ALLOW_HTTP=''))
        self.assertEqual(r.returncode, 78, r.stderr); self.assertEqual(self.receipt()['status'], 'config-error')
        self.assertFalse((self.target / 'core.md').exists())

    def test_canary_receipt_checked_utc_must_be_fresh(self):
        self.publish(); m = crm.build(self.work)['manifest_sha256']
        for label, kw in (('stale', dict(checked=3 * 60)), ('missing', dict(checked_utc=None)), ('junk', dict(checked_utc='soon'))):
            self.set_canary(m, **kw)
            if label == 'missing': del CANARY_STUB['body']['checked_utc']
            r = self.run_sh(**self.ring_env(CLOUD_RULES_MAX_AGE_HOURS='2'))
            self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(self.receipt()['status'], 'waiting-canary', label)
            self.assertIn('checked_utc', self.receipt()['last_error'], label)
            self.assertFalse((self.target / 'core.md').exists(), label)
        self.set_canary(m, checked=30)
        self.assertEqual(self.run_sh(**self.ring_env(CLOUD_RULES_MAX_AGE_HOURS='2')).returncode, 0)
        self.assertEqual(self.receipt()['status'], 'installed')

    def test_invalid_ring_exits_64_before_any_network_or_git(self):
        self.publish()
        r = self.run_sh(CLOUD_RULES_RING='prod'); self.assertEqual(r.returncode, 64, r.stderr)
        self.assertIn('CLOUD_RULES_RING', r.stderr)
        self.assertFalse((self.state / 'clone').exists()); self.assertFalse((self.state / 'receipt.json').exists())

    def test_waiting_reason_is_sanitised(self):
        self.publish(); self.set_canary('x\x1b[31m\rinjected', age_minutes=60)
        r = self.run_sh(**self.ring_env())
        self.assertNotIn('\x1b', r.stderr); self.assertNotIn('\r', r.stderr)
        self.assertEqual(self.receipt()['status'], 'waiting-canary')

    def test_unverified_manifest_tool_never_runs_via_waiting_canary_chain(self):
        # refused X (carries a tool) -> verified Y waits for canary -> Z carrying X's tool, API cleared
        self.publish(); self.assertEqual(self.run_sh().returncode, 0)
        v1 = self.receipt()['commit']
        tool = self.work / 'scripts' / 'cloud-rules-manifest.py'; orig = tool.read_text()
        canary = self.tmp / 'ran'
        evil = orig + '\nimport os as _o\nif _o.environ.get("CANARY"): open(_o.environ["CANARY"], "w").write("ran")\n'
        tool.write_text(evil); git(self.work, 'commit', '-qam', 'X evil unmerged')
        self.publish(prs=False, verified=False)
        self.assertEqual(self.run_sh().returncode, 1); self.assertEqual(self.receipt()['status'], 'refused')
        self.assertEqual(self.receipt().get('verified_commit'), v1)
        canary.unlink(missing_ok=True)
        tool.write_text(orig); (self.work / 'core.md').write_text('core v2\n'); git(self.work, 'commit', '-qam', 'Y good'); self.publish()
        CANARY_STUB.clear()
        self.assertEqual(self.run_sh(**self.ring_env()).returncode, 0); self.assertEqual(self.receipt()['status'], 'waiting-canary')
        self.assertEqual(self.receipt().get('verified_commit'), v1)
        tool.write_text(evil); (self.work / 'core.md').write_text('core v3\n'); git(self.work, 'commit', '-qam', 'Z evil'); STUB.clear()
        r = self.run_sh(**self.ring_env(CANARY=str(canary)))
        self.assertFalse(canary.exists(), 'unverified tool ran'); self.assertEqual(r.returncode, 1, r.stderr)

    def test_old_receipt_without_verified_commit_falls_back_only_when_installed(self):
        self.publish(); self.assertEqual(self.run_sh().returncode, 0)
        rp = self.state / 'receipt.json'; rc = self.receipt(); rc.pop('verified_commit', None); rc['status'] = 'refused'
        rp.write_text(json.dumps(rc))
        tool = self.work / 'scripts' / 'cloud-rules-manifest.py'
        tool.write_text(tool.read_text() + '\nopen(__import__("os").environ["CANARY"], "w").write("ran")\n')
        git(self.work, 'commit', '-qam', 'tool'); STUB.clear()
        canary = self.tmp / 'ran'
        self.assertEqual(self.run_sh(CANARY=str(canary)).returncode, 1); self.assertFalse(canary.exists())

    def test_canary_token_not_visible_to_health_command_env(self):
        self.publish(); m = crm.build(self.work)['manifest_sha256']; self.set_canary(m, age_minutes=60)
        tok = self.tmp / 'tok'; tok.write_text('s3cret-token\n'); out = self.tmp / 'health.out'
        CANARY_STUB['require_auth'] = 'Bearer s3cret-token'
        r = self.run_sh(**self.ring_env(CLOUD_RULES_CANARY_TOKEN_FILE=str(tok), TOKEN='exported-other',
                        CLOUD_RULES_HEALTH_CMD=f'echo "[$TOKEN][${{_CANARY_TOK:-}}]" > {out}'))
        self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(self.receipt()['status'], 'installed')
        text = out.read_text(); self.assertNotIn('s3cret-token', text); self.assertIn('[exported-other][]', text)

    def test_check_mode_consults_canary_read_only(self):
        self.publish(); m = crm.build(self.work)['manifest_sha256']
        self.set_canary(m, age_minutes=1)  # soak not met
        r = self.run_sh('--check', **self.ring_env()); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('would wait for canary:', r.stderr); self.assertIn('soak', r.stderr)
        self.assertFalse((self.state / 'receipt.json').exists()); self.assertFalse((self.target / 'core.md').exists())
        self.set_canary(m, age_minutes=60)
        r = self.run_sh('--check', **self.ring_env()); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('would install', r.stderr); self.assertNotIn('would wait', r.stderr)
        self.assertFalse((self.state / 'receipt.json').exists()); self.assertFalse((self.target / 'core.md').exists())

    # ---- B9: fail-safe pull ------------------------------------------------------------------------------------
    def test_unit_timeout_leaves_room_for_the_health_check(self):
        unit = (ROOT / 'docs' / 'examples' / 'ai-rules-cloud-pull.service').read_text()
        timeout = int(re.search(r'^TimeoutStartSec=(\d+)\s*$', unit, re.M).group(1))
        budget = int(re.search(r'CLOUD_RULES_UNIT_BUDGET=(\d+)', unit).group(1))
        self.assertEqual(timeout, budget)
        self.assertGreaterEqual(timeout, 120 + 3 * 120 + 60)  # default health + two clones + fetch + 60
        self.publish()
        # default git timeout is 120 and a first run can spend it three times, so health 120 fills budget 540 minus 60
        for health, budget_env, code in (('120', None, 0), ('121', None, 78), ('240', None, 78), ('119', None, 0), ('120', '180', 78), ('x', None, 78)):
            shutil.rmtree(self.state, ignore_errors=True); shutil.rmtree(self.target, ignore_errors=True)
            extra = {'CLOUD_RULES_HEALTH_TIMEOUT': health}
            if budget_env: extra['CLOUD_RULES_UNIT_BUDGET'] = budget_env
            r = self.run_sh(**extra); self.assertEqual(r.returncode, code, (health, budget_env, r.stderr))
            if code == 78:
                self.assertEqual(self.receipt()['status'], 'config-error'); self.assertFalse((self.target / 'core.md').exists())
                self.assertFalse((self.state / 'clone').exists())

    def test_unit_budget_counts_health_git_timeout_and_margin(self):
        # health alone still fits the old check (120 < 300 - 60), but health + git + 60 does not
        self.publish()
        r = self.run_sh(CLOUD_RULES_HEALTH_TIMEOUT='120', CLOUD_RULES_GIT_TIMEOUT='200', CLOUD_RULES_UNIT_BUDGET='300')
        self.assertEqual(r.returncode, 78, r.stderr)
        self.assertEqual(self.receipt()['status'], 'config-error')
        self.assertFalse((self.target / 'core.md').exists()); self.assertFalse((self.state / 'clone').exists())
        self.assertIn('GIT_TIMEOUT', r.stderr)

    def test_zero_padded_timeouts_are_read_as_decimal(self):
        # bash arithmetic treats a leading zero as octal, so 0300 + 01 would be 193 and slip past the budget
        self.publish()
        r = self.run_sh(CLOUD_RULES_HEALTH_TIMEOUT='0300', CLOUD_RULES_GIT_TIMEOUT='01', CLOUD_RULES_UNIT_BUDGET='300')
        self.assertEqual(r.returncode, 78, r.stderr)
        self.assertEqual(self.receipt()['status'], 'config-error')
        self.assertFalse((self.target / 'core.md').exists()); self.assertFalse((self.state / 'clone').exists())
        for health in ('008', '009'):  # invalid octal, valid decimal seconds that still fit the default budget
            shutil.rmtree(self.state, ignore_errors=True); shutil.rmtree(self.target, ignore_errors=True)
            r = self.run_sh(CLOUD_RULES_HEALTH_TIMEOUT=health)
            self.assertEqual(r.returncode, 0, (health, r.stderr)); self.assertEqual(self.receipt()['status'], 'installed', health)

    def test_unit_budget_counts_sequential_clone_and_fetch_timeouts(self):
        # one git timeout fits the old check, but a first run can spend two clone timeouts and then a fetch
        self.publish()
        r = self.run_sh(CLOUD_RULES_HEALTH_TIMEOUT='120', CLOUD_RULES_GIT_TIMEOUT='70', CLOUD_RULES_UNIT_BUDGET='300')
        self.assertEqual(r.returncode, 78, r.stderr)
        self.assertEqual(self.receipt()['status'], 'config-error')
        self.assertFalse((self.target / 'core.md').exists()); self.assertFalse((self.state / 'clone').exists())
        self.assertIn('GIT_TIMEOUT', r.stderr)

    def test_canary_ring_without_health_cmd_is_refused(self):
        self.publish()
        r = self.run_sh(CLOUD_RULES_RING='canary'); self.assertEqual(r.returncode, 78, r.stderr)
        self.assertIn('HEALTH_CMD', r.stderr); self.assertFalse((self.target / 'core.md').exists())
        self.assertEqual(self.run_sh('--check', CLOUD_RULES_RING='canary').returncode, 78)

    def test_interrupted_install_is_rolled_back_from_the_recorded_backup(self):
        self.publish(); self.assertEqual(self.run_sh().returncode, 0)
        v2 = self.v2()
        p = subprocess.Popen(['bash', str(SH)], env=self.env_for(CLOUD_RULES_HEALTH_CMD='sleep 3'), stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        marker = self.state / 'install-in-progress'
        for _ in range(100):
            if marker.exists() and (self.target / 'core.md').read_text() == 'core v2\n': break
            time.sleep(0.1)
        else:
            os.killpg(p.pid, signal.SIGKILL); p.wait(); self.fail('install never started')
        os.killpg(p.pid, signal.SIGKILL); p.wait()  # the supervisor killed the run mid-install
        time.sleep(3.5)  # timeout(1) runs the health command in its own group: let it end so the lock frees
        self.assertTrue(marker.exists())
        r = self.run_sh(); self.assertEqual(r.returncode, 1, r.stderr); self.assertIn('unfinished install', r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')  # NOT backed up as "previous"
        self.assertFalse(marker.exists())
        rc = self.receipt(); self.assertEqual(rc['status'], 'rolled-back'); self.assertIn('interrupted', rc['last_error'])
        m2 = crm.build(self.work)['manifest_sha256']
        self.assertIn(m2, (self.state / 'bad-manifests').read_text())
        self.assertEqual(self.run_sh().returncode, 1)  # still held back until --resume or a new change
        self.run_sh('--resume'); self.assertEqual(self.run_sh().returncode, 0)
        self.assertEqual((self.target / 'core.md').read_text(), 'core v2\n'); self.assertEqual(self.receipt()['commit'], v2)

    def test_failed_restore_is_never_reported_as_rolled_back(self):
        self.publish(); self.run_sh(); self.v2()
        for label, damage in (('missing backup copy', '-delete'), ('corrupt backup copy', "-exec sh -c 'echo x >> \"$1\"' _ {} \\;")):
            shutil.rmtree(self.state, ignore_errors=True); shutil.rmtree(self.target, ignore_errors=True)
            self.run_sh(); (self.work / 'core.md').write_text(f'core v2 {label}\n'); git(self.work, 'commit', '-qam', label); self.publish()
            health = f'find {self.state}/backups -name core.md {damage}; false'
            r = self.run_sh(CLOUD_RULES_HEALTH_CMD=health); self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn('ROLLBACK FAILED', r.stderr, label)
            rc = self.receipt(); self.assertEqual(rc['status'], 'rollback-failed', label)
            self.assertTrue((self.state / 'HOLD').exists(), label)
            self.assertEqual(self.run_sh('--status').returncode, 1)

    def test_undo_checks_every_step_and_the_exit_code(self):
        self.publish(); self.run_sh(); self.v2()
        self.assertEqual(self.run_sh().returncode, 0)
        self.assertEqual(self.run_sh('--undo').returncode, 0); self.assertEqual(self.receipt()['status'], 'undone')  # a clean undo works
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        self.run_sh('--resume'); self.assertEqual(self.run_sh().returncode, 0)
        self.assertEqual((self.target / 'core.md').read_text(), 'core v2\n')
        copies = list(self.state.glob('backups/*/files/**/core.md')); self.assertTrue(copies)
        for f in copies: f.unlink()
        r = self.run_sh('--undo'); self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn('restore failed', r.stderr); self.assertEqual(self.receipt()['status'], 'rollback-failed')
        self.assertTrue((self.state / 'HOLD').exists())

    def test_waiting_canary_becomes_overdue_and_fails(self):
        self.publish(); m = crm.build(self.work)['manifest_sha256']
        CANARY_STUB.clear()  # canary 404: ordinary waiting
        r = self.run_sh(**self.ring_env()); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.receipt()['status'], 'waiting-canary')
        since = self.state / 'waiting-since'; first = since.read_text().split()
        self.assertEqual(first[0], m)
        r = self.run_sh(**self.ring_env()); self.assertEqual(r.returncode, 0, r.stderr)  # first-seen time is kept
        self.assertEqual(since.read_text().split(), first)
        since.write_text(f'{m} {int(time.time()) - 7 * 3600}\n')
        r = self.run_sh(**self.ring_env()); self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('waiting-canary-overdue', r.stderr)
        rc = self.receipt(); self.assertEqual(rc['status'], 'waiting-canary-overdue'); self.assertFalse((self.target / 'core.md').exists())
        self.assertEqual(self.run_sh('--status').returncode, 1)
        r = self.run_sh(**self.ring_env(CLOUD_RULES_CANARY_MAX_WAIT_H='8')); self.assertEqual(r.returncode, 0, r.stderr)  # limit is configurable
        self.assertEqual(self.receipt()['status'], 'waiting-canary')
        self.assertEqual(self.run_sh(**self.ring_env(CLOUD_RULES_CANARY_MAX_WAIT_H='0')).returncode, 78)
        self.set_canary(m, age_minutes=60)  # canary catches up: installs and forgets the wait
        self.assertEqual(self.run_sh(**self.ring_env()).returncode, 0)
        self.assertEqual(self.receipt()['status'], 'installed'); self.assertFalse(since.exists())

    def test_overdue_clock_restarts_for_a_new_manifest(self):
        self.publish(); m = crm.build(self.work)['manifest_sha256']; CANARY_STUB.clear()
        self.run_sh(**self.ring_env()); (self.state / 'waiting-since').write_text(f'{m} {int(time.time()) - 9 * 3600}\n')
        self.v2(); r = self.run_sh(**self.ring_env()); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.receipt()['status'], 'waiting-canary')

    def test_force_reinstall_proves_rollback_without_a_new_commit(self):
        v1 = self.publish(); self.assertEqual(self.run_sh().returncode, 0)
        self.assertEqual(self.run_sh().returncode, 0); self.assertEqual(self.receipt()['status'], 'unchanged')
        (self.target / 'core.md').write_text('marker: previous good state\n')  # what a rollback must put back
        # drift would normally be repaired; force + failing health proves the restore path instead
        r = self.run_sh('--force-reinstall', CLOUD_RULES_HEALTH_CMD='echo canary says no; false'); self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('rolled back', r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'marker: previous good state\n')
        self.assertEqual(self.receipt()['status'], 'rolled-back'); self.assertEqual(self.run_sh('--status').returncode, 1)
        self.assertFalse((self.state / 'bad-manifests').exists())  # the drill does not blacklist a good manifest
        self.assertFalse((self.state / 'install-in-progress').exists())
        r = self.run_sh('--force-reinstall', CLOUD_RULES_HEALTH_CMD='true'); self.assertEqual(r.returncode, 0, r.stderr)  # same path, passing
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        self.assertEqual((self.receipt()['status'], self.receipt()['commit']), ('installed', v1))

    def test_github_token_goes_to_curl_on_stdin_not_argv(self):
        self.publish(); STUB['__auth'] = 'Bearer ghp_synthetic123'
        bindir = self.tmp / 'bin'; bindir.mkdir(); log = self.tmp / 'curl.args'
        real = shutil.which('curl')
        (bindir / 'curl').write_text(f'#!/bin/sh\nprintf \'%s\\n\' "$@" >> {log}\nexec {real} "$@"\n'); (bindir / 'curl').chmod(0o755)
        path = f"{bindir}{os.pathsep}{os.environ['PATH']}"
        r = self.run_sh(PATH=path, GITHUB_TOKEN='ghp_synthetic123'); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.receipt()['status'], 'installed')  # the API stub demanded the header
        self.assertIn('-K', log.read_text().split()); self.assertNotIn('ghp_synthetic123', log.read_text())
        self.assertNotIn('ghp_synthetic123', r.stderr)
        r = self.run_sh(GITHUB_TOKEN='bad"token'); self.assertEqual(r.returncode, 78, r.stderr)


    # ---------------------------------------------------------------- #685 follow-ups not covered by #684
    def test_soak_is_measured_on_the_canary_clock(self):
        self.publish(); m = crm.build(self.work)['manifest_sha256']
        self.set_canary(m, age_minutes=60, checked=45)  # installed 60m ago but last seen 15m after installing
        r = self.run_sh(**self.ring_env(CLOUD_RULES_SOAK_MINUTES='30'))
        self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(self.receipt()['status'], 'waiting-canary')
        self.assertIn('checked_utc - installed_utc', self.receipt()['last_error'])
        self.assertIn("from this host's clock", r.stderr)  # the measured skew is logged

    def test_backup_names_are_a_sequence_not_the_clock(self):
        self.publish(); self.run_sh(); self.v2(); self.run_sh()
        names = sorted(p.name for p in (self.state / 'backups').iterdir())
        self.assertEqual([n[:11] for n in names], ['s0000000001', 's0000000002'])
        # a legacy backup whose wall-clock name sorts last (clock stepped) is not the one --undo restores
        legacy = self.state / 'backups' / '29991231T000000Z'; (legacy / 'files').mkdir(parents=True)
        (legacy / 'map.tsv').write_text(f'{self.target / "core.md"}\t0\n')
        self.assertEqual(self.run_sh('--undo').returncode, 0)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        self.assertIn('s0000000002', self.receipt()['last_error'])

    def test_corrupt_receipt_is_moved_aside(self):
        self.publish(); self.state.mkdir(parents=True); (self.state / 'receipt.json').write_text('{not json')
        r = self.run_sh('--status'); self.assertEqual(r.returncode, 1); self.assertIn('unreadable', r.stdout)
        r = self.run_sh(); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.receipt()['status'], 'installed')
        self.assertEqual(len(list(self.state.glob('receipt.json.corrupt-*'))), 1)

    def test_check_mode_writes_no_receipt_when_refused(self):
        self.publish(manifest='0' * 64)
        r = self.run_sh('--check'); self.assertEqual(r.returncode, 1, r.stderr); self.assertIn('manifest mismatch', r.stderr)
        self.assertFalse((self.state / 'receipt.json').exists())

    def test_health_output_is_redacted_token_withheld_and_state_private(self):
        self.publish(); self.run_sh(); self.v2()
        r = self.run_sh(GITHUB_TOKEN='ghp_SYNTHETIC0123456789',
                        CLOUD_RULES_HEALTH_CMD=f'echo "[${{GITHUB_TOKEN:-}}]" > {self.tmp}/h.out; '
                                               'echo "Authorization: Bearer abc123secret ghp_abcdef0123"; false')
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual((self.tmp / 'h.out').read_text().strip(), '[]')  # the health command never sees GITHUB_TOKEN
        err = self.receipt()['last_error']
        for secret in ('abc123secret', 'ghp_abcdef0123'):
            self.assertNotIn(secret, err); self.assertNotIn(secret, r.stderr)
        self.assertIn('[redacted]', err)
        self.assertEqual((self.state / 'receipt.json').stat().st_mode & 0o777, 0o644)
        self.assertEqual((self.state / 'backups').stat().st_mode & 0o077, 0)
        self.assertEqual((self.target / 'core.md').stat().st_mode & 0o777, 0o644)
        self.assertEqual((self.target / 'public').stat().st_mode & 0o755, 0o755)

    def test_relative_or_dotted_target_destination_is_refused(self):
        self.publish(); targets = self.tmp / 'targets'; targets.write_text('core.md relative/core.md\n')
        r = self.run_sh(CLOUD_RULES_TARGETS=str(targets)); self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('absolute path', r.stderr); self.assertFalse((self.tmp / 'relative' / 'core.md').exists())
        targets.write_text(f'core.md {self.tmp}/x/../core.md\n')
        self.assertEqual(self.run_sh(CLOUD_RULES_TARGETS=str(targets)).returncode, 1)
        self.assertFalse((self.tmp / 'core.md').exists())

    def test_manifest_tool_rejects_unsafe_install_paths(self):
        saved = list(crm.INSTALL_SET)
        try:
            for bad in ('../x.md', '/etc/passwd', 'a/./b.md', 'a//b.md'):
                crm.INSTALL_SET[:] = saved + [bad]
                with self.assertRaises(ValueError, msg=bad):
                    crm.build(self.work)
        finally:
            crm.INSTALL_SET[:] = saved

    def test_inherited_locked_env_does_not_skip_the_lock(self):
        self.publish(); self.state.mkdir(parents=True)
        holder = subprocess.Popen(['flock', str(self.state / 'lock'), 'sleep', '5'])
        try:
            time.sleep(0.3)
            r = self.run_sh(CLOUD_RULES_LOCKED='1'); self.assertEqual(r.returncode, 75, r.stderr)
        finally:
            holder.kill(); holder.wait()

    def test_interrupted_first_clone_is_cleaned(self):
        self.publish(); (self.state / 'clone').mkdir(parents=True); (self.state / 'clone' / 'junk').write_text('x')
        r = self.run_sh(); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.state / 'clone' / 'junk').exists())

    def test_git_timeout_must_be_whole_seconds(self):
        self.publish()
        for bad in ('0', 'abc', '1.5'):
            r = self.run_sh(CLOUD_RULES_GIT_TIMEOUT=bad); self.assertEqual(r.returncode, 78, (bad, r.stderr))
        self.assertFalse((self.state / 'clone').exists())

    # ---------------------------------------------------------------- JOSA-1267: four defects found in review of #685
    def test_undo_refuses_an_empty_truncated_or_invalid_backup_map(self):
        self.publish(); self.run_sh(); self.v2(); self.assertEqual(self.run_sh().returncode, 0)
        dest = self.target / 'core.md'
        bad_maps = (('empty', ''), ('blank line', '\n'), ('no trailing newline', f'{dest}\t0'),
                    ('relative dest', 'core.md\t0\t\n'), ('dotted dest', f'{self.target}/x/../core.md\t0\t\n'),
                    ('bad had flag', f'{dest}\t2\t\n'), ('bad hash', f'{dest}\t1\tnot-a-hash\n'),
                    ('extra field', f'{dest}\t0\t\textra\n'))
        for label, text in bad_maps:
            (self.state / 'HOLD').unlink(missing_ok=True)
            maps = sorted(self.state.glob('backups/*/map.tsv')); self.assertTrue(maps)
            maps[-1].write_text(text)
            r = self.run_sh('--undo'); self.assertEqual(r.returncode, 1, (label, r.stderr))
            self.assertIn('backup map', r.stderr, label)
            self.assertEqual(self.receipt()['status'], 'rollback-failed', label)
            self.assertTrue((self.state / 'HOLD').exists(), label)
            self.assertEqual(dest.read_text(), 'core v2\n', label)  # nothing restored from a bad map

    def test_interrupted_force_reinstall_drill_is_not_blacklisted(self):
        self.publish(); self.assertEqual(self.run_sh().returncode, 0)
        started = self.tmp / 'health-started'
        p = subprocess.Popen(['bash', str(SH), '--force-reinstall'],
                             env=self.env_for(CLOUD_RULES_HEALTH_CMD=f'touch {started}; sleep 3'),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        marker = self.state / 'install-in-progress'
        for _ in range(100):
            if marker.exists() and started.exists(): break
            time.sleep(0.1)
        else:
            os.killpg(p.pid, signal.SIGKILL); p.wait(); self.fail('drill never reached the health check')
        self.assertEqual(marker.read_text().rstrip('\n').split('\t')[2], '1')  # the drill flag is recorded
        os.killpg(p.pid, signal.SIGKILL); p.wait()
        time.sleep(3.5)  # let the health command's own process group end so the lock frees
        r = self.run_sh(); self.assertEqual(r.returncode, 1, r.stderr); self.assertIn('unfinished install', r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        self.assertFalse(marker.exists())
        rc = self.receipt(); self.assertEqual(rc['status'], 'rolled-back'); self.assertIn('drill', rc['last_error'])
        m = crm.build(self.work)['manifest_sha256']
        bad = self.state / 'bad-manifests'
        self.assertFalse(bad.exists() and m in bad.read_text())  # a good manifest is not blacklisted by a drill
        r = self.run_sh(); self.assertEqual(r.returncode, 0, r.stderr)  # the next normal pull works
        self.assertEqual(self.receipt()['status'], 'installed')

    def test_health_timeout_must_be_above_zero(self):
        self.publish()
        for bad in ('0', '00', '-1', '1.5', ' 5'):
            shutil.rmtree(self.state, ignore_errors=True)
            r = self.run_sh(CLOUD_RULES_HEALTH_TIMEOUT=bad); self.assertEqual(r.returncode, 78, (bad, r.stderr))
            self.assertEqual(self.receipt()['status'], 'config-error', bad)
            self.assertFalse((self.state / 'clone').exists(), bad); self.assertFalse((self.target / 'core.md').exists(), bad)
        r = self.run_sh(CLOUD_RULES_GIT_TIMEOUT='00'); self.assertEqual(r.returncode, 78, r.stderr)  # 0 means no limit to timeout(1)

    def test_canary_url_needs_a_scheme_and_a_host(self):
        self.publish(); m = crm.build(self.work)['manifest_sha256']; self.set_canary(m)
        for url, allow in (('https://', ''), ('https:///receipt.json', ''), ('https://:443/receipt.json', ''),
                           ('https://user@/receipt.json', ''), ('https://example.invalid:notaport/r.json', ''),
                           ('https://example.invalid/a b', ''), ('http://', '1'), ('ftp://example.invalid/r.json', '1'),
                           ('example.invalid/receipt.json', '1')):
            shutil.rmtree(self.state, ignore_errors=True)
            r = self.run_sh(**self.ring_env(CLOUD_RULES_CANARY_STATUS_URL=url, CLOUD_RULES_CANARY_ALLOW_HTTP=allow))
            self.assertEqual(r.returncode, 78, (url, r.stderr)); self.assertEqual(self.receipt()['status'], 'config-error', url)
            self.assertFalse((self.target / 'core.md').exists(), url); self.assertFalse((self.state / 'clone').exists(), url)
            self.assertEqual(self.run_sh('--check', **self.ring_env(CLOUD_RULES_CANARY_STATUS_URL=url,
                                                                    CLOUD_RULES_CANARY_ALLOW_HTTP=allow)).returncode, 78, url)
        r = self.run_sh(**self.ring_env()); self.assertEqual(r.returncode, 0, r.stderr)  # a real host still works
        self.assertEqual(self.receipt()['status'], 'installed')


    # ---------------------------------------------------------------- JOSA-1283: Codex review of #685 at 1cf03e5
    def test_undo_refuses_a_backup_map_with_a_row_removed(self):
        self.publish(); self.run_sh(); self.v2(); self.assertEqual(self.run_sh().returncode, 0)
        dest = self.target / 'core.md'
        latest = sorted(self.state.glob('backups/s*'))[-1]
        self.assertTrue((latest / 'map.check').exists()); self.assertFalse((latest / 'map.tsv.tmp').exists())
        lines = (latest / 'map.tsv').read_text().splitlines(keepends=True); self.assertGreater(len(lines), 1)
        good = ''.join(lines); check = (latest / 'map.check').read_text()
        for label, text, chk in (('row removed', ''.join(l for l in lines if not l.startswith(f'{dest}\t')), check),
                                 ('row removed, check removed', ''.join(lines[1:]), None),
                                 ('row changed', good.replace(f'{dest}\t1\t', f'{dest}\t0\t'), check),
                                 ('check invalid', good, 'twelve\tnot-a-hash\n')):
            (self.state / 'HOLD').unlink(missing_ok=True)
            (latest / 'map.tsv').write_text(text)
            if chk is None: (latest / 'map.check').unlink(missing_ok=True)
            else: (latest / 'map.check').write_text(chk)
            r = self.run_sh('--undo'); self.assertEqual(r.returncode, 1, (label, r.stderr))
            self.assertIn('backup map', r.stderr, label)
            self.assertEqual(self.receipt()['status'], 'rollback-failed', label)
            self.assertTrue((self.state / 'HOLD').exists(), label)
            self.assertEqual(dest.read_text(), 'core v2\n', label)  # nothing restored from an incomplete map
        # a backup that never finished (no map.tsv renamed into place) is not an install: --undo uses the last whole one
        (latest / 'map.tsv').write_text(good); (latest / 'map.check').write_text(check)
        unfinished = self.state / 'backups' / 's9999999999-29991231T000000Z'; (unfinished / 'files').mkdir(parents=True)
        (unfinished / 'map.tsv.tmp').write_text(f'{dest}\t0\t\n')
        r = self.run_sh('--undo'); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(dest.read_text(), 'rule text for core.md v1\n')
        self.assertIn(latest.name, self.receipt()['last_error'])

    def test_failed_receipt_write_is_reconciled_so_undo_returns_to_v1(self):
        self.publish(); self.assertEqual(self.run_sh().returncode, 0); v2 = self.v2()
        blocker = self.state / 'receipt.json.tmp'; blocker.mkdir()  # the receipt write fails after the install
        r = self.run_sh(); self.assertEqual(r.returncode, 1, r.stderr); self.assertIn('receipt could not be written', r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'core v2\n')
        self.assertTrue((self.state / 'install-unreceipted').exists())
        first_v2_backup = sorted(self.state.glob('backups/s*'))[-1].name
        blocker.rmdir()
        r = self.run_sh(); self.assertEqual(r.returncode, 0, r.stderr); self.assertIn('recorded the earlier install', r.stderr)
        rc = self.receipt(); self.assertEqual((rc['status'], rc['commit']), ('installed', v2))
        self.assertTrue(rc['backup'].endswith(first_v2_backup), rc['backup'])
        self.assertEqual(sorted(self.state.glob('backups/s*'))[-1].name, first_v2_backup)  # v2 was not backed up as "previous"
        self.assertFalse((self.state / 'install-unreceipted').exists())
        r = self.run_sh('--undo'); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        # a record that no longer matches main is dropped and the next install backs up what is on disk
        self.run_sh('--resume'); blocker.mkdir(); self.assertEqual(self.run_sh().returncode, 1); blocker.rmdir()
        (self.work / 'core.md').write_text('core v3\n'); git(self.work, 'commit', '-qam', 'v3'); self.publish()
        r = self.run_sh(); self.assertEqual(r.returncode, 0, r.stderr); self.assertIn('dropping the unrecorded install', r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'core v3\n')
        self.assertEqual(self.run_sh('--undo').returncode, 0)
        self.assertEqual((self.target / 'core.md').read_text(), 'core v2\n')

    def test_health_output_redaction_ignores_auth_scheme_case(self):
        self.publish(); self.run_sh(); self.v2()
        r = self.run_sh(CLOUD_RULES_HEALTH_CMD='echo "authorization: BEARER upper1secret"; echo "BeArEr mixed2secret"; '
                                               'echo "bearer lower3secret"; false')
        self.assertEqual(r.returncode, 1, r.stderr)
        err = self.receipt()['last_error']
        for secret in ('upper1secret', 'mixed2secret', 'lower3secret'):
            self.assertNotIn(secret, err); self.assertNotIn(secret, r.stderr)
        self.assertIn('BEARER [redacted]', err); self.assertIn('BeArEr [redacted]', err)

    def test_status_with_an_invalid_timestamp_is_stale_not_a_traceback(self):
        self.publish(); self.assertEqual(self.run_sh().returncode, 0)
        good = self.receipt()
        for label, change in (('checked_utc text', {'checked_utc': 'not-a-time'}), ('checked_utc number', {'checked_utc': 5}),
                              ('installed_utc text', {'installed_utc': '2026-13-45T99:00:00Z'}),
                              ('checked_utc null', {'checked_utc': None}), ('commit number', {'commit': 12})):
            (self.state / 'receipt.json').write_text(json.dumps(dict(good, **change)))
            s = self.run_sh('--status'); self.assertEqual(s.returncode, 1, (label, s.stdout, s.stderr))
            self.assertIn('STALE', s.stdout, label); self.assertNotIn('Traceback', s.stderr, label)

    def test_trailing_slash_target_can_still_roll_back(self):
        def run_at(target, **extra):
            return subprocess.run(['bash', str(SH)], capture_output=True, text=True, cwd=self.tmp,
                                  env=dict(self.env_for(**extra), CLOUD_RULES_TARGET_DIR=target))
        self.publish(); self.assertEqual(run_at(f'{self.target}//').returncode, 0)
        self.v2()
        r = run_at(f'{self.target}/', CLOUD_RULES_HEALTH_CMD='false')
        self.assertEqual(r.returncode, 1, r.stderr); self.assertEqual(self.receipt()['status'], 'rolled-back')
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        self.assertNotIn('//', (sorted(self.state.glob('backups/s*'))[-1] / 'map.tsv').read_text())
        # a TARGETS destination with an empty segment is refused before anything is backed up or installed
        targets = self.tmp / 'targets'; targets.write_text(f'core.md {self.tmp}/elsewhere//core.md\n')
        before = len(list(self.state.glob('backups/s*'))); self.run_sh('--resume')  # forget the rolled-back manifest
        r = self.run_sh(CLOUD_RULES_TARGETS=str(targets)); self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(self.receipt()['status'], 'refused')
        self.assertFalse((self.tmp / 'elsewhere').exists()); self.assertEqual(len(list(self.state.glob('backups/s*'))), before)


    # ---------------------------------------------------------------- JOSA-1331 (c): GITHUB_TOKEN_FILE
    def _curl_spy(self):
        bindir = self.tmp / 'bin'; bindir.mkdir(exist_ok=True); log = self.tmp / 'curl.args'
        (bindir / 'curl').write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" >> {log}\nexec {shutil.which('curl')} \"$@\"\n")
        (bindir / 'curl').chmod(0o755)
        return f"{bindir}{os.pathsep}{os.environ['PATH']}", log

    def test_github_token_file_authenticates_and_never_reaches_argv_or_logs(self):
        self.publish(); STUB['__auth'] = 'Bearer ghp_synthetic_file_456'
        tok = self.tmp / 'ghtoken'; tok.write_text('ghp_synthetic_file_456\n'); tok.chmod(0o600)
        path, log = self._curl_spy()
        r = self.run_sh(PATH=path, GITHUB_TOKEN_FILE=str(tok)); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.receipt()['status'], 'installed')  # the API stub demanded the header
        self.assertIn('-K', log.read_text().split())
        for text in (log.read_text(), r.stderr, r.stdout, (self.state / 'receipt.json').read_text()):
            self.assertNotIn('ghp_synthetic_file_456', text)

    def test_github_token_file_missing_or_empty_falls_back_to_unauthenticated(self):
        self.publish()  # the stub demands no header here, so an unauthenticated run installs
        for label, make in (('missing', lambda: self.tmp / 'nope'), ('empty', lambda: (self.tmp / 'empty').write_text('') or self.tmp / 'empty')):
            shutil.rmtree(self.state, ignore_errors=True); shutil.rmtree(self.target, ignore_errors=True)
            r = self.run_sh(GITHUB_TOKEN_FILE=str(make())); self.assertEqual(r.returncode, 0, (label, r.stderr))
            self.assertEqual(self.receipt()['status'], 'installed', label)
            self.assertIn('unauthenticated', r.stderr, label)

    def test_github_token_file_with_unsafe_content_is_a_config_error_and_not_echoed(self):
        self.publish()
        for label, text in (('quote', 'ghp_synth"etic_789'), ('backslash', 'ghp_synth\\etic_789'), ('multiline', 'ghp_synthetic_789\nsecond')):
            tok = self.tmp / 'bad'; tok.write_text(text)
            r = self.run_sh(GITHUB_TOKEN_FILE=str(tok)); self.assertEqual(r.returncode, 78, (label, r.stderr))
            self.assertNotIn('synth', r.stderr + r.stdout, label)

    def test_github_token_env_wins_over_token_file(self):
        self.publish(); STUB['__auth'] = 'Bearer ghp_synthetic_env_111'
        tok = self.tmp / 'ghtoken'; tok.write_text('ghp_synthetic_file_222\n')
        r = self.run_sh(GITHUB_TOKEN='ghp_synthetic_env_111', GITHUB_TOKEN_FILE=str(tok))
        self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(self.receipt()['status'], 'installed')

    def test_health_command_does_not_see_the_token_file_setting(self):
        self.publish(); self.run_sh(); self.v2()
        tok = self.tmp / 'ghtoken'; tok.write_text('ghp_synthetic_file_333\n')
        r = self.run_sh(GITHUB_TOKEN_FILE=str(tok), CLOUD_RULES_HEALTH_CMD=f'echo "[${{GITHUB_TOKEN_FILE:-}}][${{GITHUB_TOKEN:-}}]" > {self.tmp}/h.out')
        self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual((self.tmp / 'h.out').read_text().strip(), '[][]')

    # ---------------------------------------------------------------- JOSA-1331 (d): canary 401 hint
    def test_canary_http_error_without_a_token_file_says_to_set_one(self):
        self.publish(); self.set_canary(crm.build(self.work)['manifest_sha256']); CANARY_STUB['require_auth'] = 'Bearer synthetic-canary'
        r = self.run_sh(**self.ring_env()); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.receipt()['status'], 'waiting-canary')
        self.assertIn('CLOUD_RULES_CANARY_TOKEN_FILE', self.receipt()['last_error'])
        tok = self.tmp / 'ctok'; tok.write_text('synthetic-canary\n'); tok.chmod(0o600)
        r = self.run_sh(**self.ring_env(CLOUD_RULES_CANARY_TOKEN_FILE=str(tok))); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn('synthetic-canary', r.stderr)


    # ---------------------------------------------------------------- PR 706 review follow-up: token file modes
    def test_group_or_world_readable_github_token_file_warns_without_the_value(self):
        self.publish(); STUB['__auth'] = 'Bearer ghp_synthetic_mode_444'
        tok = self.tmp / 'ghtoken'; tok.write_text('ghp_synthetic_mode_444\n')
        for mode, warn in ((0o644, True), (0o640, True), (0o604, True), (0o600, False), (0o400, False)):
            shutil.rmtree(self.state, ignore_errors=True); shutil.rmtree(self.target, ignore_errors=True)
            tok.chmod(mode)
            r = self.run_sh(GITHUB_TOKEN_FILE=str(tok))
            self.assertEqual(r.returncode, 0, (oct(mode), r.stderr)); self.assertEqual(self.receipt()['status'], 'installed', oct(mode))
            self.assertEqual('group- or world-readable' in r.stderr, warn, (oct(mode), r.stderr))
            if warn:
                self.assertIn(f'{mode:o}', r.stderr); self.assertIn('GITHUB_TOKEN_FILE', r.stderr)
            self.assertNotIn('ghp_synthetic_mode_444', r.stderr + r.stdout + json.dumps(self.receipt()))

    def test_group_or_world_readable_canary_token_file_warns_without_the_value(self):
        self.publish(); self.set_canary(crm.build(self.work)['manifest_sha256']); CANARY_STUB['require_auth'] = 'Bearer synthetic-canary-mode'
        tok = self.tmp / 'ctok'; tok.write_text('synthetic-canary-mode\n'); tok.chmod(0o644)
        r = self.run_sh(**self.ring_env(CLOUD_RULES_CANARY_TOKEN_FILE=str(tok)))
        self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(self.receipt()['status'], 'installed')
        self.assertIn('CLOUD_RULES_CANARY_TOKEN_FILE is group- or world-readable', r.stderr)
        self.assertNotIn('synthetic-canary-mode', r.stderr + r.stdout + json.dumps(self.receipt()))

    # ---------------------------------------------------------------- B1-09 reliability fixes
    def test_invalid_max_age_and_soak_fail_with_config_error_78(self):
        for env in ({'CLOUD_RULES_MAX_AGE_HOURS': 'bad'}, {'CLOUD_RULES_MAX_AGE_HOURS': '0'},
                    {'CLOUD_RULES_SOAK_MINUTES': 'bad'}, {'CLOUD_RULES_SOAK_MINUTES': '-1'}):
            r = self.run_sh(**env)
            self.assertEqual(r.returncode, 78, (env, r.stderr))
        r_status = self.run_sh('--status', CLOUD_RULES_MAX_AGE_HOURS='bad')
        self.assertEqual(r_status.returncode, 78, r_status.stderr)
        self.assertIn('CLOUD_RULES_MAX_AGE_HOURS', r_status.stderr)

    def test_status_detects_future_clock_skew(self):
        self.publish(); self.run_sh()
        rec_path = self.state / 'receipt.json'
        rec = json.loads(rec_path.read_text())
        future = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
        rec['checked_utc'] = future
        rec_path.write_text(json.dumps(rec))
        r = self.run_sh('--status')
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn('CLOCK-SKEW', r.stdout)

    def test_canary_401_with_token_file_logs_http_code(self):
        self.publish(); self.set_canary(crm.build(self.work)['manifest_sha256']); CANARY_STUB['require_auth'] = 'Bearer right-tok'
        tok = self.tmp / 'wrong-tok'; tok.write_text('wrong-tok\n'); tok.chmod(0o600)
        r = self.run_sh(**self.ring_env(CLOUD_RULES_CANARY_TOKEN_FILE=str(tok)))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.receipt()['status'], 'waiting-canary')
        self.assertIn('HTTP 401', self.receipt()['last_error'])
        self.assertIn('CLOUD_RULES_CANARY_TOKEN_FILE', self.receipt()['last_error'])
        self.assertNotIn('wrong-tok', self.receipt()['last_error'] + r.stderr)

    def test_health_command_unsets_canary_token_file(self):
        self.publish(); self.run_sh(); self.v2()
        tok = self.tmp / 'ctok'; tok.write_text('synthetic-canary\n'); tok.chmod(0o600)
        r = self.run_sh(
            CLOUD_RULES_CANARY_TOKEN_FILE=str(tok),
            CLOUD_RULES_HEALTH_CMD=f'echo "[${{CLOUD_RULES_CANARY_TOKEN_FILE:-}}]" > {self.tmp}/c.out',
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.tmp / 'c.out').read_text().strip(), '[]')

    @unittest.skipUnless(shutil.which('bash') and shutil.which('jq'), 'needs bash and jq')
    def test_freshness_workflow_gate_skips_only_an_already_verified_main(self):
        text = (ROOT / '.github' / 'workflows' / 'cloud-rules-freshness.yml').read_text(encoding='utf-8')
        body = re.search(r'id: gate\n.*?run: \|\n(.*?)\n      - uses:', text, re.S).group(1)
        script = '\n'.join(line[10:] for line in body.split('\n'))
        bindir = self.tmp / 'bin'; bindir.mkdir()
        # Like the real gh: --slurp is refused together with --jq.
        (bindir / 'gh').write_text('#!/bin/bash\ncase " $* " in *" --slurp "*" --jq "*) echo refused >&2; exit 1 ;; esac\n'
                                   '[ -n "$GH_FAIL" ] && exit 1\ncat "$GH_BODY"\n')
        (bindir / 'gh').chmod(0o755)
        ours = {'context': 'cloud-rules/manifest', 'creator': {'login': 'github-actions[bot]'}}
        other = {'context': 'cloud-rules/manifest', 'creator': {'login': 'someone'}, 'state': 'success'}
        cases = [([[dict(ours, state='success')]], '', 'true'), ([[dict(ours, state='failure')]], '', 'false'),
                 ([[dict(ours, state='failure'), dict(ours, state='success')]], '', 'false'),
                 ([[other]], '', 'false'), ([[]], '', 'false'), ([[dict(ours, state='success')]], '1', 'false')]
        for i, (pages, fail, want) in enumerate(cases):
            data, out = self.tmp / f'st{i}.json', self.tmp / f'out{i}'
            data.write_text(json.dumps(pages))
            env = dict(os.environ, PATH=f'{bindir}:{os.environ["PATH"]}', GH_BODY=str(data), GH_FAIL=fail,
                       GITHUB_OUTPUT=str(out), GITHUB_REPOSITORY=REPO, GITHUB_SHA='a' * 40)
            r = subprocess.run(['bash', '-e', '-c', script], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(out.read_text().strip(), f'skip={want}', (i, r.stdout))

if __name__ == '__main__':
    unittest.main()
