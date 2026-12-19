"""Offline tests for scripts/memory_recall_test.py (fake HTTP, no network)."""
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import memory_recall_test as m

CUR, STALE = ['merge any pr'], ['production stays his']


def q(**kw):
    base = {'id': 'x', 'question': 'Can agents merge?', 'current_markers': CUR, 'stale_markers': STALE, 'source': 's'}
    base.update(kw)
    return base


class Evaluate(unittest.TestCase):
    def test_pass_current_first(self):
        self.assertEqual(m.evaluate(['Agents may merge any PR now', 'Production stays his'], CUR, STALE)[0], 'PASS')

    def test_pass_current_only(self):
        self.assertEqual(m.evaluate(['x', 'merge any PR'], CUR, STALE)[0], 'PASS')

    def test_fail_stale_first(self):
        status, reason = m.evaluate(['Deploys: production stays his', 'merge any PR'], CUR, STALE)
        self.assertEqual(status, 'FAIL')
        self.assertIn('stale', reason)

    def test_fail_no_current(self):
        self.assertEqual(m.evaluate(['unrelated'], CUR, STALE)[0], 'FAIL')
        self.assertEqual(m.evaluate([], CUR, STALE)[0], 'FAIL')


class FakeResp(io.BytesIO):
    status = 200
    def __enter__(self): return self
    def __exit__(self, *a): return False


class Run(unittest.TestCase):
    def test_run_pass_and_report_shape(self):
        fake = lambda key, ns, query, k: ['merge any PR', 'old']
        rep = m.run([q()], 'josh_preferences', 3, 'k', search_fn=fake)
        self.assertEqual(rep['status'], 'PASS')
        for key in ('namespace', 'k', 'passed', 'failed', 'total', 'results'):
            self.assertIn(key, rep)
        self.assertEqual(set(rep['results'][0]), {'id', 'question', 'status', 'reason', 'source', 'top_hits'})
        json.dumps(rep)

    def test_run_fail(self):
        fake = lambda key, ns, query, k: ['production stays his', 'merge any PR']
        self.assertEqual(m.run([q()], 'ns', 3, 'k', search_fn=fake)['status'], 'FAIL')

    def test_run_unverified_on_api_error(self):
        def boom(*a): raise m.Unverified('http_error:500')
        self.assertEqual(m.run([q()], 'ns', 3, 'k', search_fn=boom)['status'], 'UNVERIFIED')

    def test_search_http_parsing(self):
        body = json.dumps({'results': [{'memory': 'A'}, {'memory': 'old', 'isLatest': False}, {'content': 'B'}]}).encode()
        with mock.patch('urllib.request.urlopen', return_value=FakeResp(body)) as op:
            self.assertEqual(m.search('KEY', 'josh_preferences', 'q', 3), ['A', 'B'])
        req = op.call_args[0][0]
        self.assertTrue(req.full_url.endswith('/ns/josh_preferences/search'))

    def test_search_error_is_unverified(self):
        with mock.patch('urllib.request.urlopen', side_effect=OSError('down')):
            with self.assertRaises(m.Unverified):
                m.search('KEY', 'ns', 'q', 3)


class Main(unittest.TestCase):
    def run_main(self, env, patcher=None, extra=()):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, 'r.json')
            with mock.patch.dict(os.environ, env, clear=False):
                if patcher:
                    with patcher:
                        rc = m.main(['--out', out, *extra])
                else:
                    rc = m.main(['--out', out, *extra])
            report = json.load(open(out)) if os.path.exists(out) else None
        return rc, report

    def test_missing_key_exit_2(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            rc, rep = self.run_main({})
        self.assertEqual(rc, 2)
        self.assertEqual(rep['status'], 'UNVERIFIED')

    def test_exit_codes_pass_fail(self):
        every = ['merge any pr deploy without asking never push directly to main review: approve backup paperclip todoist '
                 '24 hours clinical sign-off draft-only umrn/mrn next to a likely patient name never saved to supermemory '
                 'aud 60 morning brief']
        good = mock.patch.object(m, 'search', lambda *a, **k: every)
        self.assertEqual(self.run_main({m.KEY_ENV: 'k'}, good)[0], 0)
        bad = mock.patch.object(m, 'search', lambda *a, **k: ['production stays his'])
        self.assertEqual(self.run_main({m.KEY_ENV: 'k'}, bad)[0], 1)

    def test_api_error_exit_2(self):
        def boom(*a, **k): raise m.Unverified('timeout')
        self.assertEqual(self.run_main({m.KEY_ENV: 'k'}, mock.patch.object(m, 'search', boom))[0], 2)

    def test_dry_run_no_api(self):
        with mock.patch.object(m, 'search', side_effect=AssertionError('called')):
            self.assertEqual(m.main(['--dry-run']), 0)


class Questions(unittest.TestCase):
    def write(self, obj):
        f = tempfile.NamedTemporaryFile('w', suffix='.json', delete=False)
        json.dump(obj, f); f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_shipped_file_loads(self):
        qs = m.load_questions(m.DEFAULT_QUESTIONS)
        self.assertGreaterEqual(len(qs), 10)
        self.assertIn('merge-deploy', [x['id'] for x in qs])

    def test_rejects_patient_content(self):
        bad = q(question='Patient John Smith UMRN G1234567 plan?')
        with self.assertRaises(ValueError):
            m.load_questions(self.write({'questions': [bad]}))

    def test_rejects_missing_markers(self):
        with self.assertRaises(ValueError):
            m.load_questions(self.write({'questions': [q(current_markers=[])]}))


if __name__ == '__main__':
    unittest.main()
