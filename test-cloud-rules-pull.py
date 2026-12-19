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

    def run_sh(self, *args, **extra):
        extra = dict({'CLOUD_RULES_CANARY_ALLOW_HTTP': '1'}, **extra)
        env = dict(os.environ, **extra, CLOUD_RULES_CONF='/nonexistent', CLOUD_RULES_REPO=REPO, CLOUD_RULES_REMOTE=str(self.work),
                   CLOUD_RULES_API=f'http://127.0.0.1:{self.server.server_port}', CLOUD_RULES_STATE=str(self.state),
                   CLOUD_RULES_TARGET_DIR=str(self.target), CLOUD_RULES_HOST='testhost')
        return subprocess.run(['bash', str(SH), *args], capture_output=True, text=True, env=env)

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
        env_run = lambda: subprocess.run(['bash', str(SH)], capture_output=True, text=True, env=dict(
            os.environ, CANARY=str(canary), CLOUD_RULES_CONF='/nonexistent', CLOUD_RULES_REPO=REPO,
            CLOUD_RULES_REMOTE=str(self.work), CLOUD_RULES_API=f'http://127.0.0.1:{self.server.server_port}',
            CLOUD_RULES_STATE=str(self.state), CLOUD_RULES_TARGET_DIR=str(self.target), CLOUD_RULES_HOST='testhost'))
        self.assertEqual(env_run().returncode, 1); self.assertFalse(canary.exists())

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
        r = self.run_sh(CLOUD_RULES_RING='canary')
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
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.target / 'core.md').read_text(), 'rule text for core.md v1\n')
        self.assertEqual(self.receipt()['status'], 'waiting-canary')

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
            self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(self.receipt()['status'], 'waiting-canary', repr(bad))
            self.assertEqual(CANARY_STUB['hits'], 0, repr(bad)); self.assertFalse((self.target / 'core.md').exists())
        r = self.run_sh(**self.ring_env(CLOUD_RULES_CANARY_TOKEN_FILE=str(self.tmp / 'missing')))
        self.assertEqual(self.receipt()['status'], 'waiting-canary'); self.assertEqual(CANARY_STUB['hits'], 0)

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
        self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(self.receipt()['status'], 'waiting-canary')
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


if __name__ == '__main__':
    unittest.main()
