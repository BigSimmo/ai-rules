"""Offline tests for alignment-check.py: fake runner, temp folder, no installed files touched."""
import importlib.util, json, tempfile, unittest
from datetime import datetime, timedelta
from pathlib import Path
ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('alignment', ROOT / 'alignment-check.py'); al = importlib.util.module_from_spec(spec); spec.loader.exec_module(al)
NOW = datetime(2026, 11, 22, 3, 0, 0)
NL = chr(10)
FRESH_OK = json.dumps({'status': 'equal-with-explicit-loading-gaps', 'files': [], 'generation_checks': []})


def runner(sync_check=0, sync_out='', skills_check=0, skills_out='', fresh=(0, FRESH_OK)):
    calls = []
    def r(cmd):
        calls.append(cmd)
        joined = ' '.join(str(c) for c in cmd)
        if 'check-rules-freshness' in joined: return fresh
        if 'sync_delivery' in joined: return (skills_check, skills_out) if '--check' in joined else (0, '')
        if 'sync.sh' in joined: return (sync_check, sync_out) if '--check' in joined else (0, '')
        raise AssertionError(joined)
    r.calls = calls
    return r


class Alignment(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=ROOT / 'implementation' / 'sync-fixtures')) if (ROOT / 'implementation' / 'sync-fixtures').exists() else Path(tempfile.mkdtemp())

    def put(self, name, state='green', updated=NOW, line='ok'):
        (self.dir / 'areas').mkdir(parents=True, exist_ok=True)
        (self.dir / 'areas' / f'{name}.json').write_text(json.dumps({'state': state, 'line': line, 'updated_at': updated.isoformat(), 'source': 'test'}))

    def all_external(self):
        for n in al.EXTERNAL: self.put(n)

    def test_all_green(self):
        self.all_external()
        r = al.aggregate(self.dir, False, runner(), NOW)
        self.assertEqual(r['overall'], 'green'); self.assertEqual(len(r['areas']), 6)
        self.assertTrue((self.dir / 'alignment-latest.json').exists())
        self.assertEqual(len((self.dir / 'alignment-history.jsonl').read_text().splitlines()), 1)

    def test_missing_and_stale_and_malformed_external_areas_are_amber_not_silent(self):
        self.put('plugin_pins', updated=NOW - timedelta(hours=30))
        (self.dir / 'areas').mkdir(parents=True, exist_ok=True)
        (self.dir / 'areas' / 'hooks.json').write_text('not json')
        r = al.aggregate(self.dir, False, runner(), NOW)
        states = {a['area']: a['state'] for a in r['areas']}
        self.assertEqual((states['plugin_pins'], states['doc_links'], states['hooks']), ('amber', 'amber', 'amber'))
        self.assertEqual(r['overall'], 'amber')

    def test_external_red_wins_overall(self):
        self.all_external(); self.put('hooks', 'red', line='a hook is missing')
        r = al.aggregate(self.dir, False, runner(), NOW)
        self.assertEqual(r['overall'], 'red'); self.assertIn('hooks', r['headline'])

    def test_sync_drift_is_amber_report_only_and_regenerated_with_fix(self):
        self.all_external()
        diff = 'DIFFERS             C:/x/CLAUDE.md' + NL
        rep = al.aggregate(self.dir, False, runner(sync_check=1, sync_out=diff), NOW)
        self.assertEqual([a['state'] for a in rep['areas'] if a['area'] == 'rules_sync'], ['amber'])
        calls = []
        seq = iter([(1, diff), (0, ''), (0, ''), (0, '')])
        def r(cmd):
            joined = ' '.join(str(c) for c in cmd)
            calls.append(joined)
            if 'check-rules-freshness' in joined: return (0, FRESH_OK)
            if 'sync_delivery' in joined: return (0, '')
            return next(seq)
        fixed = al.aggregate(self.dir, True, r, NOW)
        self.assertEqual([a['state'] for a in fixed['areas'] if a['area'] == 'rules_sync'], ['green'])
        self.assertTrue(any('sync.sh' in c and '--check' not in c for c in calls))

    def test_sync_still_failing_after_fix_is_red(self):
        self.all_external()
        r = al.aggregate(self.dir, True, runner(sync_check=1, sync_out='DIFFERS x' + NL), NOW)
        self.assertEqual([a['state'] for a in r['areas'] if a['area'] == 'rules_sync'], ['red'])

    def test_skill_conflict_is_red_and_never_auto_fixed(self):
        self.all_external()
        rn = runner(skills_check=1, skills_out='SKILL CONFLICT   x: a differs' + NL)
        r = al.aggregate(self.dir, True, rn, NOW)
        self.assertEqual([a['state'] for a in r['areas'] if a['area'] == 'skills'], ['red'])
        self.assertFalse(any('sync_delivery' in ' '.join(map(str, c)) and '--check' not in c for c in rn.calls))

    def test_freshness_blocked_is_red_and_drift_is_amber(self):
        self.all_external()
        blocked = json.dumps({'status': 'blocked', 'blocker': 'ValueError', 'files': [], 'generation_checks': []})
        self.assertEqual([a['state'] for a in al.aggregate(self.dir, False, runner(fresh=(2, blocked)), NOW)['areas'] if a['area'] == 'rules_freshness'], ['red'])
        drift = json.dumps({'status': 'drift-owner-action-required', 'files': [{'path': 'a', 'matches_recorded_hash': False}], 'generation_checks': []})
        self.assertEqual([a['state'] for a in al.aggregate(self.dir, False, runner(fresh=(1, drift)), NOW)['areas'] if a['area'] == 'rules_freshness'], ['amber'])


if __name__ == '__main__':
    unittest.main()
