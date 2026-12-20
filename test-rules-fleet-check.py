"""Tests for scripts/rules-fleet-check.py (pass/fail gate on session-reported rule fingerprints)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCRIPT = ROOT / 'scripts' / 'rules-fleet-check.py'
SHA = 'a' * 64
OLD = 'b' * 64
NOW = '2026-12-19T12:00:00Z'
HOSTS = 'h1,h2'


def rep(host, **kw):
    r = {'host': host, 'source': 'session', 'manifest_sha256': SHA, 'commit': 'c1',
         'reported_utc': '2026-12-19T11:30:00Z', 'status': 'unchanged', 'hold': False}
    r.update(kw)
    return r


def run(reports, changed='2026-12-19T06:00:00Z', hosts=HOSTS, *extra, expected=SHA, now=NOW, err=False):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / 'r.json'
        f.write_text(json.dumps(reports))
        p = subprocess.run([sys.executable, '-B', str(SCRIPT), '--reports', str(f), '--expected-manifest', expected,
                            '--changed-utc', changed, '--hosts', hosts, '--now', now, *extra],
                           capture_output=True, text=True)
    return (p.returncode, p.stdout, p.stderr) if err else (p.returncode, p.stdout)


class FleetCheck(unittest.TestCase):
    def test_all_pass(self):
        rc, out = run([rep('h1'), rep('h2')])
        self.assertEqual(rc, 0, out)
        self.assertIn('PASS h1', out)
        self.assertIn('[PROOF] rules-fleet-check: 2/2 hosts on manifest ' + SHA[:12], out)

    def test_file_source_fails(self):
        rc, out = run([rep('h1'), rep('h2', source='file')])
        self.assertEqual(rc, 1)
        self.assertIn('FAIL h2', out)
        self.assertIn('RESULT: FAIL', out)

    def test_held_fails(self):
        rc, out = run([rep('h1', hold=True), rep('h2')])
        self.assertEqual(rc, 1)
        self.assertIn('FAIL h1', out)

    def test_bad_status_fails(self):
        rc, out = run([rep('h1', status='refused'), rep('h2')])
        self.assertEqual(rc, 1)

    def test_mismatch_within_lag_pending(self):
        rc, out = run([rep('h1'), rep('h2', manifest_sha256=OLD)], changed='2026-12-19T11:00:00Z')
        self.assertEqual(rc, 3, out)
        self.assertIn('PENDING h2', out)
        self.assertIn('RESULT: PENDING', out)

    def test_mismatch_after_lag_fails(self):
        rc, out = run([rep('h1'), rep('h2', manifest_sha256=OLD)])
        self.assertEqual(rc, 1)
        self.assertIn('FAIL h2', out)

    def test_missing_host_fails(self):
        rc, out = run([rep('h1')])
        self.assertEqual(rc, 1)
        self.assertIn('FAIL h2 no report', out)

    def test_stale_report_fails(self):
        rc, out = run([rep('h1'), rep('h2', reported_utc='2026-12-19T08:00:00Z')])
        self.assertEqual(rc, 1)
        self.assertIn('FAIL h2', out)

    def test_newest_report_wins(self):
        old_bad = rep('h2', manifest_sha256=OLD, reported_utc='2026-12-19T09:00:00Z')
        rc, out = run([old_bad, rep('h1'), rep('h2')])
        self.assertEqual(rc, 0, out)
        old_good = rep('h2', reported_utc='2026-12-19T10:00:00Z')
        new_bad = rep('h2', hold=True, reported_utc='2026-12-19T11:45:00Z')
        rc, _ = run([old_good, new_bad, rep('h1')])
        self.assertEqual(rc, 1)

    def test_stale_report_within_lag_window_is_pending(self):
        rc, out = run([rep('h1'), rep('h2', reported_utc='2026-12-19T08:00:00Z', manifest_sha256=OLD)], changed='2026-12-19T11:00:00Z')
        self.assertEqual(rc, 3, out); self.assertIn('PENDING h2', out)
        rc, out = run([rep('h1'), rep('h2', reported_utc='2026-12-19T08:00:00Z')], changed='2026-12-19T11:00:00Z')
        self.assertEqual(rc, 3, out)

    def test_waiting_canary_within_window_is_pending_otherwise_fails(self):
        waiting = rep('h2', status='waiting-canary', manifest_sha256=OLD)
        rc, out = run([rep('h1'), waiting], changed='2026-12-19T11:00:00Z')
        self.assertEqual(rc, 3, out); self.assertIn('PENDING h2', out)
        rc, out = run([rep('h1'), waiting])  # changed 6h ago: past the window
        self.assertEqual(rc, 1, out); self.assertIn('FAIL h2', out)
        for bad in (dict(status='waiting-canary-overdue'), dict(status='rolled-back'), dict(hold=True, status='waiting-canary')):
            rc, out = run([rep('h1'), rep('h2', **bad)], changed='2026-12-19T11:00:00Z')
            self.assertEqual(rc, 1, (bad, out))

    def test_naive_changed_utc_is_rejected(self):
        for bad in ('2026-12-19T11:00:00', '2026-12-19 11:00'):
            rc, out = run([rep('h1'), rep('h2')], changed=bad)
            self.assertEqual(rc, 2, bad)
        rc, _ = run([rep('h1'), rep('h2')], changed='2026-12-19T19:00:00+08:00'); self.assertEqual(rc, 0)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'r.json'; f.write_text('[]')
            p = subprocess.run([sys.executable, '-B', str(SCRIPT), '--reports', str(f), '--expected-manifest', SHA,
                                '--changed-utc', '2026-12-19T06:00:00Z', '--hosts', 'h1', '--now', '2026-12-19T12:00:00'],
                               capture_output=True, text=True)
        self.assertEqual(p.returncode, 2); self.assertIn('no Z or UTC offset', p.stderr)

    def test_naive_report_time_is_not_trusted(self):
        rc, out = run([rep('h1'), rep('h2', reported_utc='2026-12-19T11:30:00')])
        self.assertEqual(rc, 1, out); self.assertIn('FAIL h2 no report', out)

    def test_json_output(self):
        rc, out = run([rep('h1'), rep('h2')], '2026-12-19T06:00:00Z', HOSTS, '--json')
        data = json.loads(out)
        self.assertEqual(rc, 0)
        self.assertEqual(data['result'], 'PASS')
        self.assertEqual(len(data['hosts']), 2)

    # #685 extras on top of #684: a report dated in the future is ignored; --expected-manifest is validated
    def test_future_report_is_invalid_not_fresh(self):
        future = rep('h2', hold=True, reported_utc='2026-12-20T12:00:00Z')
        rc, out = run([rep('h1'), rep('h2'), future])
        self.assertEqual(rc, 0, out)  # the future report neither counts nor hides the real newest one
        rc, out = run([rep('h1'), rep('h2', reported_utc='2026-12-20T12:00:00Z')])
        self.assertEqual(rc, 1, out)
        self.assertIn('FAIL h2 no report', out)

    def test_expected_manifest_must_be_64_hex(self):
        for bad in ('abc', 'A' * 64, 'g' * 64, 'a' * 65):
            with self.subTest(bad=bad):
                rc, out, err = run([rep('h1'), rep('h2')], expected=bad, err=True)
                self.assertEqual(rc, 2, out)
                self.assertIn('expected-manifest', err)
        for bad in ('0', '-1'):
            rc, out, err = run([rep('h1'), rep('h2')], '2026-12-19T06:00:00Z', HOSTS, '--max-lag-hours', bad, err=True)
            self.assertEqual(rc, 2, out); self.assertIn('max-lag-hours', err)


if __name__ == '__main__':
    unittest.main()
