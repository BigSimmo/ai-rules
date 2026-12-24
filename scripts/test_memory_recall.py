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

    def test_mixed_hit_never_counts_as_current(self):
        mixed = 'Agents may merge any PR; production stays his'
        status, reason = m.evaluate([mixed], CUR, STALE)
        self.assertEqual(status, 'FAIL')
        self.assertIn('both', reason)
        self.assertEqual(m.evaluate([mixed, 'merge any PR'], CUR, STALE)[0], 'PASS')
        self.assertEqual(m.evaluate(['production stays his', mixed], CUR, STALE)[0], 'FAIL')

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
            if os.path.exists(out):
                with open(out, encoding='utf-8') as f:
                    report = json.load(f)
            else:
                report = None
        return rc, report

    def test_missing_key_exit_2(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            rc, rep = self.run_main({}, mock.patch.object(m, '_load_stored_api_key', return_value=''))
        self.assertEqual(rc, 2)
        self.assertEqual(rep['status'], 'UNVERIFIED')

    def test_env_key_takes_precedence_over_credential_store(self):
        seen = []
        def fake_search(key, ns, qtext, k):
            seen.append(key)
            return ['merge any pr']
        with mock.patch.dict(os.environ, {m.KEY_ENV: 'env-key'}, clear=True):
            with mock.patch.object(m, '_load_stored_api_key', side_effect=AssertionError('should not be called')):
                self.run_main({}, mock.patch.object(m, 'search', fake_search))
        self.assertTrue(seen and all(k == 'env-key' for k in seen))

    def test_credential_store_fallback_used_when_env_missing(self):
        seen = []
        def fake_search(key, ns, qtext, k):
            seen.append(key)
            return ['merge any pr']
        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch.object(m, '_load_stored_api_key', return_value='cred-key'):
                rc, rep = self.run_main({}, mock.patch.object(m, 'search', fake_search))
        self.assertIn(rc, (0, 1))
        self.assertIn(rep['status'], ('PASS', 'FAIL'))
        self.assertTrue(seen and all(k == 'cred-key' for k in seen))

    def test_exit_codes_pass_fail(self):
        every = ['merge any pr deploy without asking never push directly to main review: approve backup paperclip todoist '
                 '24 hours clinical sign-off draft-only umrn/mrn next to a likely patient name never saved to supermemory '
                 'aud 60 morning brief high-risk two reviews at most owner-override only josh telegram approval routes are kept card tap '
                 'cloud-run agent agent ops own agents colab own cookies phonelink never delete '
                 'within a day 21:00 one-line notice crosswalk is retired josh adds agent api keys agent-backups']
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

    def test_no_current_marker_matches_stale_marker(self):
        qs = m.load_questions(m.DEFAULT_QUESTIONS)
        for item in qs:
            qid = item['id']
            cur = item['current_markers']
            stale = item.get('stale_markers', [])
            for stale_marker in stale:
                stale_low = stale_marker.lower()
                for cur_marker in cur:
                    with self.subTest(id=qid, current=cur_marker, stale=stale_marker):
                        self.assertNotIn(
                            cur_marker.lower(),
                            stale_low,
                            f'{qid}: current marker {cur_marker!r} is a substring of stale marker {stale_marker!r}',
                        )
                with self.subTest(id=qid, eval_stale=stale_marker):
                    status, _reason = m.evaluate([stale_marker], cur, stale)
                    self.assertNotEqual(
                        status,
                        'PASS',
                        f'{qid}: stale marker {stale_marker!r} alone must not PASS',
                    )


class FromFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.qs = [
            q(id='merge-deploy', question='Can agents merge?',
              current_markers=['merge any pr'], stale_markers=['production stays his']),
            q(id='main-push', question='Can agents push directly to main?',
              current_markers=['never push directly to main'], stale_markers=['may push to main']),
        ]
        self.q_file = self.write('questions.json', {'questions': self.qs})

    def write(self, name, obj):
        p = os.path.join(self.tmp.name, name)
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(obj, f)
        return p

    def run_cli(self, *extra, env=None):
        out = os.path.join(self.tmp.name, 'report.json')
        if os.path.exists(out):
            os.unlink(out)
        with mock.patch.dict(os.environ, env or {}, clear=True), \
             mock.patch('urllib.request.urlopen', side_effect=AssertionError('network called')):
            rc = m.main(['--questions', self.q_file, '--out', out, *extra])
        report = None
        if os.path.exists(out):
            with open(out, encoding='utf-8') as f:
                report = json.load(f)
        return rc, report

    def test_parity_between_api_and_from_file(self):
        api_payloads = {
            'Can agents merge?': {'results': [
                {'memory': 'Production stays his', 'isLatest': False},
                {'memory': 'Agents may merge any PR once reviewed'},
                {'content': 'Production stays his'},
            ]},
            'Can agents push directly to main?': {'results': [
                {'text': 'Never push directly to main; use a PR.'},
            ]},
        }
        def fake_urlopen(req, timeout=15):
            query = json.loads(req.data.decode('utf-8'))['query']
            return FakeResp(json.dumps(api_payloads[query]).encode('utf-8'))

        with mock.patch('urllib.request.urlopen', side_effect=fake_urlopen):
            api_rep = m.run(self.qs, 'josh_preferences', 3, 'fake-key')

        saved = self.write('saved.json', {
            'namespace': 'josh_preferences',
            'source': 'mcp',
            'results': {
                'merge-deploy': api_payloads['Can agents merge?'],
                'main-push': api_payloads['Can agents push directly to main?'],
            },
        })
        file_rep = m.run_from_file(self.qs, saved, 'josh_preferences', 3)
        self.assertEqual(api_rep, file_rep)
        self.assertEqual(file_rep['status'], 'PASS')

    def test_from_file_pass_no_key_no_network_and_formats(self):
        # Envelope with mapping: mixes raw dicts, isLatest=False, structuredContent, and plain strings
        env_map = self.write('env_map.json', {
            'namespace': 'josh_preferences',
            'results': {
                'merge-deploy': [
                    {'memory': 'Production stays his', 'isLatest': False},
                    {'chunk': 'Agents can merge any PR now'},
                ],
                'main-push': {
                    'structuredContent': {
                        'results': [{'content': 'Never push directly to main.'}]
                    }
                },
            },
        })
        rc, rep = self.run_cli('--from-file', env_map)
        self.assertEqual(rc, 0)
        self.assertEqual(rep['status'], 'PASS')
        self.assertEqual((rep['passed'], rep['failed'], rep['total']), (2, 0, 2))

        # Envelope with list of per-question objects
        env_list = self.write('env_list.json', {
            'namespace': 'josh_preferences',
            'results': [
                {'id': 'merge-deploy', 'hits': ['Agents can merge any PR']},
                {'id': 'main-push', 'memories': [{'memory': 'Never push directly to main'}]},
            ],
        })
        rc, rep = self.run_cli('--from-file', env_list)
        self.assertEqual(rc, 0)
        self.assertEqual(rep['status'], 'PASS')

        # Bare mapping and bare list
        bare_map = self.write('bare_map.json', {
            'merge-deploy': ['merge any PR'],
            'main-push': {'memories': [{'text': 'never push directly to main'}]},
        })
        self.assertEqual(self.run_cli('--from-file', bare_map)[0], 0)

        bare_list = self.write('bare_list.json', [
            {'id': 'merge-deploy', 'results': [{'memory': 'merge any PR'}]},
            {'id': 'main-push', 'hits': ['never push directly to main']},
        ])
        self.assertEqual(self.run_cli('--from-file', bare_list)[0], 0)

    def test_from_file_fail_stale_first_empty_hits_and_top_k(self):
        stale = self.write('stale.json', {
            'namespace': 'josh_preferences',
            'results': {
                'merge-deploy': ['Production stays his', 'Merge any PR'],
                'main-push': [],
            },
        })
        rc, rep = self.run_cli('--from-file', stale)
        self.assertEqual(rc, 1)
        self.assertEqual(rep['status'], 'FAIL')
        self.assertEqual((rep['passed'], rep['failed']), (0, 2))

        # Current hit at rank 3 passes at k=3, fails at k=2; isLatest=False does not consume a slot
        topk = self.write('topk.json', {
            'namespace': 'josh_preferences',
            'results': {
                'merge-deploy': [
                    {'memory': 'stale old', 'isLatest': False},
                    {'memory': 'neutral one'},
                    {'memory': 'neutral two'},
                    {'memory': 'Agents may merge any PR'},
                ],
                'main-push': ['Never push directly to main'],
            },
        })
        self.assertEqual(self.run_cli('--from-file', topk, '-k', '3')[0], 0)
        self.assertEqual(self.run_cli('--from-file', topk, '-k', '2')[0], 1)

    def test_from_file_full_shipped_questions(self):
        shipped = m.load_questions(m.DEFAULT_QUESTIONS)
        every = ' '.join(item['current_markers'][0] for item in shipped)
        saved = self.write('shipped.json', {
            'namespace': 'josh_preferences',
            'results': {item['id']: [{'memory': every}] for item in shipped},
        })
        out = os.path.join(self.tmp.name, 'shipped-report.json')
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch('urllib.request.urlopen', side_effect=AssertionError('network called')):
            rc = m.main(['--from-file', saved, '--out', out])
        self.assertEqual(rc, 0)
        with open(out, encoding='utf-8') as f:
            rep = json.load(f)
        self.assertEqual(rep['total'], len(shipped))
        self.assertEqual(rep['passed'], len(shipped))

    def test_from_file_fail_closed_guards(self):
        # Missing file and empty path
        rc, rep = self.run_cli('--from-file', os.path.join(self.tmp.name, 'nope.json'))
        self.assertEqual((rc, rep['status']), (2, 'UNVERIFIED'))
        rc, rep = self.run_cli('--from-file', '')
        self.assertEqual((rc, rep['status']), (2, 'UNVERIFIED'))

        # Bad JSON
        bad_json = os.path.join(self.tmp.name, 'bad.json')
        pathlib.Path(bad_json).write_text('{not json', encoding='utf-8')
        rc, rep = self.run_cli('--from-file', bad_json)
        self.assertEqual((rc, rep['status']), (2, 'UNVERIFIED'))

        # Namespace mismatches (envelope, entry, item containerTags)
        cases = [
            ('wrong_ns.json', {'namespace': 'hermes', 'results': {'merge-deploy': ['merge any PR'], 'main-push': ['never push directly to main']}}),
            ('item_ns.json', {'namespace': 'josh_preferences', 'results': {
                'merge-deploy': [{'memory': 'merge any PR', 'containerTags': ['hermes']}],
                'main-push': ['never push directly to main'],
            }}),
            ('empty_tags.json', {'namespace': 'josh_preferences', 'results': {
                'merge-deploy': [{'memory': 'merge any PR', 'containerTags': []}],
                'main-push': ['never push directly to main'],
            }}),
            ('missing_q.json', {'namespace': 'josh_preferences', 'results': {'merge-deploy': ['merge any PR']}}),
            ('dup_id.json', [
                {'id': 'merge-deploy', 'hits': ['merge any PR']},
                {'id': 'merge-deploy', 'hits': ['merge any PR']},
                {'id': 'main-push', 'hits': ['never push directly to main']},
            ]),
            ('saved_err.json', {'namespace': 'josh_preferences', 'results': {
                'merge-deploy': {'error': 'rate_limit'},
                'main-push': ['never push directly to main'],
            }}),
            ('mcp_is_error.json', {'namespace': 'josh_preferences', 'results': {
                'merge-deploy': {'isError': True, 'results': []},
                'main-push': ['never push directly to main'],
            }}),
            ('envelope_error.json', {'namespace': 'josh_preferences', 'error': 'timeout', 'results': {
                'merge-deploy': ['merge any PR'],
                'main-push': ['never push directly to main'],
            }}),
            ('envelope_is_error.json', {'namespace': 'josh_preferences', 'isError': True, 'results': {
                'merge-deploy': ['merge any PR'],
                'main-push': ['never push directly to main'],
            }}),
            ('response_container_tag.json', {
                'merge-deploy': {'containerTag': 'hermes', 'results': ['merge any PR']},
                'main-push': ['never push directly to main'],
            }),
            ('response_container_tags.json', {
                'merge-deploy': {'containerTags': ['hermes'], 'results': ['merge any PR']},
                'main-push': ['never push directly to main'],
            }),
            ('hit_is_error.json', {
                'merge-deploy': [{'isError': True, 'content': 'merge any PR'}],
                'main-push': ['never push directly to main'],
            }),
            ('hit_error.json', {
                'merge-deploy': [{'error': 'rate_limit', 'memory': 'merge any PR'}],
                'main-push': ['never push directly to main'],
            }),
            ('malformed_is_latest.json', {
                'merge-deploy': [{'memory': 'merge any PR', 'isLatest': 'false'}],
                'main-push': ['never push directly to main'],
            }),
            ('null_is_latest.json', {
                'merge-deploy': [{'memory': 'merge any PR', 'isLatest': None}],
                'main-push': ['never push directly to main'],
            }),
            ('malformed_is_error.json', {
                'merge-deploy': [{'memory': 'merge any PR', 'isError': 'false'}],
                'main-push': ['never push directly to main'],
            }),
            ('null_is_error.json', {
                'merge-deploy': [{'memory': 'merge any PR', 'isError': None}],
                'main-push': ['never push directly to main'],
            }),
            ('empty_error_obj.json', {
                'merge-deploy': [{'memory': 'merge any PR', 'error': {}}],
                'main-push': ['never push directly to main'],
            }),
            ('list_err.json', [
                {'id': 'merge-deploy', 'error': 'timeout', 'hits': []},
                {'id': 'main-push', 'hits': ['never push directly to main']},
            ]),
            ('missing_results_key.json', {'namespace': 'josh_preferences', 'resutls': {}}),
            ('bad_hit_shape.json', {'namespace': 'josh_preferences', 'results': {
                'merge-deploy': [{'id': 'doc1', 'title': 'Not a memory'}],
                'main-push': ['never push directly to main'],
            }}),
            ('bad_hit_type.json', {'namespace': 'josh_preferences', 'results': {
                'merge-deploy': [123],
                'main-push': ['never push directly to main'],
            }}),
            ('single_raw_response.json', {'results': [{'memory': 'merge any PR'}]}),
        ]
        for fname, payload in cases:
            with self.subTest(case=fname):
                rc, rep = self.run_cli('--from-file', self.write(fname, payload))
                self.assertEqual(rc, 2)
                self.assertEqual(rep['status'], 'UNVERIFIED')

        # Duplicate JSON key in raw object fails closed
        dup_raw = os.path.join(self.tmp.name, 'dup_raw.json')
        pathlib.Path(dup_raw).write_text(
            '{"merge-deploy": ["merge any PR"], "merge-deploy": ["merge any PR"], "main-push": ["never push directly to main"]}',
            encoding='utf-8',
        )
        rc, rep = self.run_cli('--from-file', dup_raw)
        self.assertEqual((rc, rep['status']), (2, 'UNVERIFIED'))

        # Missing question names the missing id
        rc, rep = self.run_cli('--from-file', os.path.join(self.tmp.name, 'missing_q.json'))
        self.assertIn('main-push', rep['reason'])

        # Invalid k
        valid = self.write('valid.json', {'merge-deploy': ['merge any PR'], 'main-push': ['never push directly to main']})
        self.assertEqual(self.run_cli('--from-file', valid, '-k', '0')[0], 2)


if __name__ == '__main__':
    unittest.main()
