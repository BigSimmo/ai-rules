"""Offline tests for scripts/memory_retire.py (fake HTTP, no network)."""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import memory_retire as mr  # noqa: E402

NOW = datetime(2026, 12, 19, 8, 0, tzinfo=timezone.utc)


def mem(i, text, day):
    return {'id': i, 'content': text, 'createdAt': f'2026-12-{day:02d}T00:00:00Z', 'containerTags': ['josh_preferences']}


class FakeHttp:
    def __init__(self, memories, fail_forget_ids=(), fail_list=False):
        self.memories = list(memories)
        self.calls = []
        self.fail_forget_ids = set(fail_forget_ids)
        self.fail_list = fail_list

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path.startswith('/ns/') and '/list/memories' in path and method == 'POST':
            if self.fail_list:
                return 500, {}
            return 200, {'memories': self.memories, 'pagination': {'totalPages': 1}}
        if method == mr.FORGET_METHOD and path.startswith('/ns/') and path.endswith('/memories'):
            mid = body['ids'][0]
            if mid in self.fail_forget_ids:
                return 503, {}
            self.memories = [m for m in self.memories if m['id'] != mid]
            return 200, {'count': 1, 'errors': [], 'matches': [{'id': mid, 'memory': ''}]}
        return 404, {}

    def writes(self):
        return [c for c in self.calls if c[0] != 'POST' or '/list/memories' not in c[1]]


SUP_MAP = [{
    'id': 'x',
    'stale_markers': ['deploys stay his'],
    'current_markers': ['agents can merge any pr'],
    'source': 'test 2026-12-19',
}]


class Base(unittest.TestCase):
    def setUp(self):
        self._rv = mr.ROUTES_VERIFIED
        mr.ROUTES_VERIFIED = True
        self.addCleanup(setattr, mr, 'ROUTES_VERIFIED', self._rv)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.plan = os.path.join(self.tmp.name, 'plan.json')
        self.log = os.path.join(self.tmp.name, 'log.jsonl')
        self.map = os.path.join(self.tmp.name, 'map.json')
        with open(self.map, 'w') as f:
            json.dump({'entries': SUP_MAP}, f)

    def run_cli(self, http, *args):
        argv = ['--map', self.map, '--log', self.log, *args]
        return mr.main(argv, http=http, now=NOW)

    def dry(self, http, *extra):
        return self.run_cli(http, '--out', self.plan, *extra)


class TestDuplicates(Base):
    def test_exact_dups_keep_newest_after_normalising(self):
        http = FakeHttp([
            mem('a', 'Prefer  plain Australian English!', 1),
            mem('b', 'prefer plain australian english', 5),
            mem('c', 'PREFER, plain Australian English.', 3),
            mem('d', 'something different', 2),
        ])
        self.assertEqual(self.dry(http), 0)
        plan = json.load(open(self.plan))
        ids = {s['id'] for s in plan['selections']}
        self.assertEqual(ids, {'a', 'c'})
        self.assertTrue(all(s['kept_id'] == 'b' and s['reason'] == 'exact_duplicate' for s in plan['selections']))

    def test_near_duplicates_not_selected(self):
        http = FakeHttp([mem('a', 'use tabs', 1), mem('b', 'use tabs always', 2)])
        self.dry(http)
        self.assertEqual(json.load(open(self.plan))['selections'], [])


class TestReplaced(Base):
    def test_replaced_only_with_newer_current(self):
        http = FakeHttp([
            mem('old', 'Deploys stay his.', 1),
            mem('new', 'Agents can merge any PR and deploy.', 5),
            mem('other', 'unrelated note', 2),
        ])
        self.dry(http)
        sel = json.load(open(self.plan))['selections']
        self.assertEqual([(s['id'], s['kept_id'], s['reason']) for s in sel], [('old', 'new', 'replaced_decision')])

    def test_stale_without_newer_current_kept(self):
        http = FakeHttp([mem('old', 'deploys stay his', 9), mem('new', 'agents can merge any pr', 2)])
        self.dry(http)
        self.assertEqual(json.load(open(self.plan))['selections'], [])

    def test_stale_without_any_current_kept(self):
        http = FakeHttp([mem('old', 'deploys stay his', 1)])
        self.dry(http)
        self.assertEqual(json.load(open(self.plan))['selections'], [])

    def test_memory_matching_both_never_selected(self):
        http = FakeHttp([
            mem('both', 'deploys stay his but agents can merge any pr', 1),
            mem('new', 'agents can merge any pr', 5),
        ])
        self.dry(http)
        self.assertEqual(json.load(open(self.plan))['selections'], [])

    def test_no_map_entries_selects_nothing(self):
        with open(self.map, 'w') as f:
            json.dump({'entries': []}, f)
        http = FakeHttp([mem('old', 'deploys stay his', 1), mem('new', 'agents can merge any pr', 5)])
        self.dry(http)
        self.assertEqual(json.load(open(self.plan))['selections'], [])


class TestDryRunAndApply(Base):
    def setUp(self):
        super().setUp()
        self.data = [mem('a', 'dup note', 1), mem('b', 'dup note', 2), mem('k', 'keep me', 3)]

    def test_dry_run_default_zero_writes(self):
        http = FakeHttp(self.data)
        self.assertEqual(self.dry(http), 0)
        self.assertEqual(http.writes(), [])
        self.assertFalse(os.path.exists(self.log))
        self.assertEqual(json.load(open(self.plan))['namespace'], 'josh_preferences')

    def test_apply_requires_plan(self):
        http = FakeHttp(self.data)
        self.assertNotEqual(self.run_cli(http, '--apply'), 0)
        self.assertEqual(http.writes(), [])

    def test_apply_forgets_only_plan_ids_and_logs_hash_not_text(self):
        self.dry(FakeHttp(self.data))
        http = FakeHttp(self.data)
        self.assertEqual(self.run_cli(http, '--apply', '--plan', self.plan), 0)
        self.assertEqual([(c[0], c[1], c[2]) for c in http.writes()],
                         [('DELETE', '/ns/josh_preferences/memories', {'ids': ['a']})])
        lines = [json.loads(l) for l in open(self.log)]
        self.assertEqual(len(lines), 1)
        rec = lines[0]
        self.assertEqual({'id', 'namespace', 'reason', 'kept_id', 'timestamp', 'sha256'} <= set(rec), True)
        self.assertEqual(rec['sha256'], hashlib.sha256(b'dup note').hexdigest())
        self.assertNotIn('dup note', open(self.log).read())
        self.assertNotIn('content', rec)
        self.assertNotIn('text', rec)

    def test_apply_refuses_old_plan(self):
        self.dry(FakeHttp(self.data))
        plan = json.load(open(self.plan))
        plan['created_at'] = (NOW - timedelta(hours=25)).isoformat()
        json.dump(plan, open(self.plan, 'w'))
        http = FakeHttp(self.data)
        self.assertNotEqual(self.run_cli(http, '--apply', '--plan', self.plan), 0)
        self.assertEqual(http.writes(), [])

    def test_apply_refuses_namespace_mismatch(self):
        self.dry(FakeHttp(self.data))
        http = FakeHttp(self.data)
        self.assertNotEqual(self.run_cli(http, '--apply', '--plan', self.plan, '--namespace', 'other_ns'), 0)
        self.assertEqual(http.writes(), [])

    def test_apply_refuses_changed_text(self):
        self.dry(FakeHttp(self.data))
        changed = [mem('a', 'edited since the dry run', 1), mem('b', 'dup note', 2)]
        http = FakeHttp(changed)
        self.assertNotEqual(self.run_cli(http, '--apply', '--plan', self.plan), 0)
        self.assertEqual(http.writes(), [])

    def test_max_cap_dry_and_apply(self):
        many = [mem(f'd{i}', 'same', 1 + i % 20) for i in range(10)]
        self.dry(FakeHttp(many), '--max', '3')
        self.assertEqual(len(json.load(open(self.plan))['selections']), 3)
        self.dry(FakeHttp(many), '--max', '9')
        http = FakeHttp(many)
        self.assertNotEqual(self.run_cli(http, '--apply', '--plan', self.plan, '--max', '2'), 0)
        self.assertEqual(http.writes(), [])

    def test_fail_closed_on_forget_error(self):
        data = [mem('a', 'x y', 1), mem('b', 'x y', 2), mem('c', 'x y', 3)]
        self.dry(FakeHttp(data))
        http = FakeHttp(data, fail_forget_ids={'b'})
        self.assertNotEqual(self.run_cli(http, '--apply', '--plan', self.plan), 0)
        forgets = [c[1] for c in http.writes()]
        self.assertEqual(len(forgets), 2)  # stops at the first failure
        self.assertEqual(len(open(self.log).read().splitlines()), 1)

    def test_fail_closed_on_list_error(self):
        http = FakeHttp(self.data, fail_list=True)
        self.assertNotEqual(self.dry(http), 0)
        self.assertFalse(os.path.exists(self.plan))
        self.assertEqual(http.writes(), [])



class TestReviewGuards(Base):
    def _plan(self, http):
        self.assertEqual(self.dry(http), 0)
        return json.load(open(self.plan))

    def test_apply_refused_until_routes_verified(self):
        http = FakeHttp([mem('a', 'same', 1), mem('b', 'same', 2)])
        self._plan(http)
        mr.ROUTES_VERIFIED = False
        self.assertNotEqual(self.run_cli(http, '--apply', '--plan', self.plan), 0)
        self.assertEqual(http.writes(), [])

    def test_hand_edited_plan_cannot_forget_other_notes(self):
        http = FakeHttp([mem('a', 'same', 1), mem('b', 'same', 2), mem('z', 'keep me', 3)])
        plan = self._plan(http)
        plan['selections'].append({'id': 'z', 'reason': 'exact_duplicate', 'kept_id': 'b',
                                   'rule': 'exact_duplicate', 'sha256': mr.sha256('keep me'), 'text': 'keep me'})
        json.dump(plan, open(self.plan, 'w'))
        self.assertNotEqual(self.run_cli(http, '--apply', '--plan', self.plan), 0)
        self.assertEqual(http.writes(), [])

    def test_kept_id_also_forgotten_refused(self):
        http = FakeHttp([mem('a', 'same', 1), mem('b', 'same', 2)])
        plan = self._plan(http)
        plan['selections'].append({'id': 'b', 'reason': 'exact_duplicate', 'kept_id': 'a',
                                   'rule': 'exact_duplicate', 'sha256': mr.sha256('same'), 'text': 'same'})
        json.dump(plan, open(self.plan, 'w'))
        self.assertNotEqual(self.run_cli(http, '--apply', '--plan', self.plan), 0)
        self.assertEqual(http.writes(), [])

    def test_items_from_other_namespace_refused(self):
        other = dict(mem('b', 'same', 2), containerTags=['hermes'])
        http = FakeHttp([mem('a', 'same', 1), other])
        self.assertNotEqual(self.dry(http), 0)
        # Memory-level items from the namespace-scoped route carry no tags; the namespace is in the path.
        untagged = {'id': 'c', 'memory': 'same', 'createdAt': '2026-12-03T00:00:00Z'}
        self.assertEqual(self.dry(FakeHttp([mem('a', 'same', 1), untagged])), 0)



class TestScopeAndCapEnforcedInCode(Base):
    def test_other_namespace_refused_dry_and_apply_with_no_calls(self):
        for ns in ('hermes', 'other_ns'):
            http = FakeHttp([mem('a', 'same', 1), mem('b', 'same', 2)])
            self.assertEqual(self.dry(http, '--namespace', ns), 2)
            self.assertEqual(self.run_cli(http, '--apply', '--plan', self.plan, '--namespace', ns), 2)
            self.assertEqual(http.calls, [])
            self.assertFalse(os.path.exists(self.plan))

    def test_namespace_must_be_url_safe(self):
        for ns in ('josh_preferences/../x', 'josh_preferences?x=1', 'josh preferences', '', 'josh_preferences\n'):
            http = FakeHttp([])
            self.assertEqual(self.dry(http, '--namespace', ns), 2)
            self.assertEqual(http.calls, [])
        with self.assertRaises(mr.RetireError):
            mr.fetch_memories(FakeHttp([]), 'a/b')

    def test_max_above_50_refused_and_50_allowed(self):
        http = FakeHttp([mem('a', 'same', 1), mem('b', 'same', 2)])
        self.assertEqual(self.dry(http, '--max', '51'), 2)
        self.assertEqual(self.run_cli(http, '--apply', '--plan', self.plan, '--max', '1000'), 2)
        self.assertEqual(http.calls, [])
        self.assertEqual(self.dry(http, '--max', '50'), 0)
        self.assertEqual(self.dry(FakeHttp([]), '--max', '0'), 2)

    def test_build_and_apply_enforce_independently_of_cli(self):
        with self.assertRaises(mr.RetireError):
            mr.build_plan('josh_preferences', [], [], 51, NOW)
        with self.assertRaises(mr.RetireError):
            mr.build_plan('hermes', [], [], 5, NOW)
        with self.assertRaises(mr.RetireError):
            mr.apply_plan(FakeHttp([]), {}, 'hermes', 5, self.log, NOW, [])

    def test_forget_id_goes_in_body_not_url(self):
        data = [mem('a', 'x y', 1), mem('b/../c?d', 'x y', 2), mem('c', 'x y', 3)]
        self.dry(FakeHttp(data))
        http = FakeHttp(data)
        seen = []
        orig = http.__call__
        def spy(method, path, body=None):
            if method == mr.FORGET_METHOD:
                seen.append((path, body))
            return orig(method, path, body)
        self.run_cli(spy, '--apply', '--plan', self.plan)
        self.assertTrue(seen)
        for p, b in seen:
            self.assertEqual(p, '/ns/josh_preferences/memories')
            self.assertEqual(list(b), ['ids'])
        self.assertIn(['b/../c?d'], [b['ids'] for _, b in seen])

    def test_forget_reported_error_stops(self):
        data = [mem('a', 'x y', 1), mem('b', 'x y', 2)]
        self.dry(FakeHttp(data))
        http = FakeHttp(data)
        orig = http.__call__
        def spy(method, path, body=None):
            if method == mr.FORGET_METHOD:
                return 200, {'count': 0, 'errors': [{'id': body['ids'][0], 'error': 'missing'}], 'matches': []}
            return orig(method, path, body)
        self.assertNotEqual(self.run_cli(spy, '--apply', '--plan', self.plan), 0)
        self.assertFalse(os.path.exists(self.log))


class TestMemoryLevelList(Base):
    def test_live_fetch_uses_memories_route_and_normalises_shapes(self):
        items = [{'id': 'a', 'memory': 'same note', 'createdAt': '2026-12-01T00:00:00Z'},
                 {'id': 'b', 'memory': 'Same note.', 'system': {'createdAt': '2026-12-02T00:00:00Z'}}]
        http = FakeHttp(items)
        self.assertEqual(self.dry(http), 0)
        method, path, _ = http.calls[0]
        self.assertEqual((method, path.split('?')[0]), ('POST', '/ns/josh_preferences/list/memories'))
        self.assertEqual([s['id'] for s in json.load(open(self.plan))['selections']], ['a'])
        got = mr.normalise_page({'items': items}, 'josh_preferences')
        self.assertEqual([m['id'] for m in got], ['a', 'b'])
        self.assertEqual(got[1]['text'], 'Same note.')

    def test_document_shaped_payload_refused_clearly(self):
        docs = {'documents': [{'id': 'd1', 'title': 'Notes', 'summary': 's', 'system': {'createdAt': '2026-12-01T00:00:00Z'}}],
                'pagination': {'totalPages': 1}}
        with self.assertRaisesRegex(mr.RetireError, 'documents, not memory-level'):
            mr.normalise_page(docs, 'josh_preferences')
        with self.assertRaisesRegex(mr.RetireError, 'document-shaped'):
            mr.normalise_page({'memories': docs['documents']}, 'josh_preferences')
        http = FakeHttp([])
        http.__class__ = type('DocHttp', (FakeHttp,), {'__call__': lambda self, m, p, b=None: (200, docs)})
        self.assertNotEqual(self.dry(http), 0)
        self.assertFalse(os.path.exists(self.plan))

    def test_routes_still_unverified_by_default(self):
        self.assertIs(self._rv, False)


class TestFromFile(Base):
    def _export(self, items, ns='josh_preferences'):
        p = os.path.join(self.tmp.name, 'export.json')
        json.dump({'namespace': ns, 'memories': items}, open(p, 'w'))
        return p

    def test_dry_run_from_mcp_style_export_makes_no_calls(self):
        p = self._export([{'id': 'a', 'memory': 'same note', 'createdAt': '2026-12-01T00:00:00Z'},
                          {'id': 'b', 'memory': 'Same note.', 'createdAt': '2026-12-02T00:00:00Z'}])
        http = FakeHttp([])
        self.assertEqual(self.dry(http, '--from-file', p), 0)
        self.assertEqual(http.calls, [])
        plan = json.load(open(self.plan))
        self.assertEqual([(s['id'], s['kept_id']) for s in plan['selections']], [('a', 'b')])

    def test_export_guards(self):
        http = FakeHttp([])
        self.assertNotEqual(self.dry(http, '--from-file', self._export([{'id': 'a', 'memory': 'x', 'createdAt': '2026-12-01T00:00:00Z'}], ns='hermes')), 0)
        self.assertNotEqual(self.dry(http, '--from-file', self._export([{'id': 'a', 'createdAt': '2026-12-01T00:00:00Z'}])), 0)

    def test_from_file_never_applies_even_with_valid_plan(self):
        live = FakeHttp([mem('a', 'same', 1), mem('b', 'same', 2)])
        self.assertEqual(self.dry(live), 0)
        live.calls.clear()
        p = self._export([{'id': 'a', 'memory': 'same', 'createdAt': '2026-12-01T00:00:00Z'}])
        self.assertNotEqual(self.run_cli(live, '--apply', '--plan', self.plan, '--from-file', p), 0)
        self.assertEqual(live.calls, [])

    def test_real_stale_wording_selected(self):
        import memory_retire as m2
        entries = m2.load_map(m2.DEFAULT_MAP)
        mems = [{'id': 'old', 'text': 'Deploys/guard changes/production stays his.', 'created': mr.parse_time('2026-12-10T00:00:00Z')},
                {'id': 'new', 'text': 'Agents can merge any PR and deploy without asking Josh.', 'created': mr.parse_time('2026-12-20T00:00:00Z')}]
        self.assertEqual([(s['id'], s['kept_id']) for s in mr.select(mems, entries)], [('old', 'new')])


if __name__ == '__main__':
    unittest.main()
