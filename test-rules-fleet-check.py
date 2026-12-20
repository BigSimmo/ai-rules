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

    def test_json_output(self):
        rc, out = run([rep('h1'), rep('h2')], '2026-12-19T06:00:00Z', HOSTS, '--json')
        data = json.loads(out)
        self.assertEqual(rc, 0)
        self.assertEqual(data['result'], 'PASS')
        self.assertEqual(len(data['hosts']), 2)

    # changed 10:00Z, now 10:30Z: a normal rollout in progress is PENDING, not FAIL
    def test_stale_report_within_lag_window_pending(self):
        rc, out = run([rep('h1', reported_utc='2026-12-19T11:50:00Z'), rep('h2', reported_utc='2026-12-19T09:00:00Z')],
                      changed='2026-12-19T11:30:00Z')
        self.assertEqual(rc, 3, out)
        self.assertIn('PENDING h2', out)

    def test_waiting_canary_within_window_pending_after_window_fails(self):
        waiting = rep('h2', status='waiting-canary', manifest_sha256=OLD)
        rc, out = run([rep('h1'), waiting], changed='2026-12-19T11:00:00Z')
        self.assertEqual(rc, 3, out)
        self.assertIn('PENDING h2 waiting for the canary', out)
        rc, out = run([rep('h1'), waiting], changed='2026-12-19T06:00:00Z')
        self.assertEqual(rc, 1, out)
        self.assertIn('FAIL h2 still waiting for the canary', out)

    def test_hold_and_bad_status_fail_even_within_window(self):
        rc, out = run([rep('h1', hold=True), rep('h2', status='rolled-back')], changed='2026-12-19T11:50:00Z')
        self.assertEqual(rc, 1, out)
        self.assertIn('FAIL h1', out)
        self.assertIn('FAIL h2', out)

    def test_naive_timestamps_rejected(self):
        for kw in ({'changed': '2026-12-19T06:00:00'}, {'now': '2026-12-19T12:00:00'}):
            with self.subTest(**kw):
                rc, out, err = run([rep('h1'), rep('h2')], err=True, **kw)
                self.assertEqual(rc, 2, out)
                self.assertIn('time zone', err)
        rc, out = run([rep('h1'), rep('h2')], changed='2026-12-19T14:00:00+08:00')  # offsets are fine
        self.assertEqual(rc, 0, out)

    def test_naive_report_time_is_invalid(self):
        rc, out = run([rep('h1'), rep('h2', reported_utc='2026-12-19T11:30:00')])
        self.assertEqual(rc, 1, out)
        self.assertIn('FAIL h2 no report', out)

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


if __name__ == '__main__':
    unittest.main()
