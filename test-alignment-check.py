"""Offline tests for alignment-check.py: fake runner, temp folder, no installed files touched."""
import importlib.util, json, sys, shutil, subprocess, tempfile, unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('alignment', ROOT / 'alignment-check.py'); al = importlib.util.module_from_spec(spec); spec.loader.exec_module(al)
NOW = datetime(2026, 11, 22, 3, 0, 0)
NL = chr(10)
FRESH_OK = json.dumps({'status': 'equal-with-explicit-loading-gaps', 'files': [], 'generation_checks': []})


def runner(sync_check=0, sync_out='', skills_check=0, skills_out='', fresh=(0, FRESH_OK), cloud=(0, 'same     Hermes Cloud and OpenClaw Cloud'), watch=(0, 'green every shared rules part equals its source')):
    calls = []
    def r(cmd):
        calls.append(cmd)
        joined = ' '.join(str(c) for c in cmd)
        if 'check-rules-freshness' in joined: return fresh
        if 'sync-cloud-rules' in joined: return cloud
        if joined.endswith(('rules-watch.py', 'rules-watch.py --check')): return watch
        if joined.endswith('rules-batch.py status'): return (0, '0 proposal(s) waiting for the next weekly batch')
        if joined.startswith('gh pr list'): return (0, '[]')
        if 'sync_delivery' in joined: return (skills_check, skills_out) if '--check' in joined else (0, '')
        if 'sync.sh' in joined: return (sync_check, sync_out) if '--check' in joined else (0, '')
        raise AssertionError(joined)
    r.calls = calls
    return r


class Alignment(unittest.TestCase):
    def setUp(self):
        checkout_lag = patch.object(al, 'check_repo_lag', return_value=0)
        checkout_lag.start()
        self.addCleanup(checkout_lag.stop)
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.estate = self.dir / 'estate-copy-state.json'; self.notion = self.dir / 'notion-state.json'
        self.estate.write_text(json.dumps({'result': 'pushed', 'line': 'pushed', 'checked_at': NOW.isoformat()}))
        self.notion.write_text(json.dumps({'generated_at': NOW.isoformat()}))
        self._saved = (al.ESTATE_COPY_STATE, al.NOTION_STATE)
        al.ESTATE_COPY_STATE, al.NOTION_STATE = self.estate, self.notion
        self.addCleanup(lambda: setattr(al, 'ESTATE_COPY_STATE', self._saved[0]) or setattr(al, 'NOTION_STATE', self._saved[1]))

    def area_of(self, r, name):
        return [a for a in r['areas'] if a['area'] == name][0]

    def test_estate_copy_green_when_both_fresh_amber_when_old_blocked_or_missing(self):
        self.assertEqual(self.area_of(al.aggregate(self.dir, runner=runner(), now=NOW), 'estate_copy')['state'], 'green')
        self.estate.write_text(json.dumps({'result': 'blocked', 'line': 'secret scan found something', 'checked_at': NOW.isoformat()}))
        a = self.area_of(al.aggregate(self.dir, runner=runner(), now=NOW), 'estate_copy')
        self.assertEqual(a['state'], 'amber'); self.assertIn('secret scan', a['line'])
        self.estate.unlink(); self.notion.write_text(json.dumps({'generated_at': '2026-11-19T03:00:00'}))
        a = self.area_of(al.aggregate(self.dir, runner=runner(), now=NOW), 'estate_copy')
        self.assertIn('no push recorded', a['line']); self.assertIn('Notion settings page 72 h old', a['line'])

    def test_estate_copy_retired_github_is_green_when_notion_fresh_and_amber_when_notion_stale(self):
        self.estate.write_text(json.dumps({'result': 'retired', 'line': 'BigSimmo/agent-estate retired', 'checked_at': (NOW - timedelta(days=7)).isoformat() + '+08:00'}))
        a = self.area_of(al.aggregate(self.dir, runner=runner(), now=NOW), 'estate_copy')
        self.assertEqual(a['state'], 'green'); self.assertIn('intentionally retired', a['line'])
        self.notion.write_text(json.dumps({'generated_at': (NOW - timedelta(hours=30)).isoformat()}))
        a2 = self.area_of(al.aggregate(self.dir, runner=runner(), now=NOW), 'estate_copy')
        self.assertEqual(a2['state'], 'amber'); self.assertIn('Notion settings page 30 h old', a2['line'])

    def test_rules_watch_states(self):
        r = al.aggregate(self.dir, runner=runner(watch=(1, 'EDITED           .codex/AGENTS.md (josh-rules-core)')), now=NOW)
        self.assertEqual(self.area_of(r, 'rules_watch')['state'], 'amber')
        r = al.aggregate(self.dir, fix=True, runner=runner(watch=(1, 'AMBER 1 agent edit(s) to the shared rules saved as proposals and restored: .codex/AGENTS.md')), now=NOW)
        self.assertIn('saved as proposals', self.area_of(r, 'rules_watch')['line'])
        r = al.aggregate(self.dir, runner=runner(watch=(2, 'RED   1 shared rules part(s) edited; restore FAILED for 1: x')), now=NOW)
        self.assertEqual(self.area_of(r, 'rules_watch')['state'], 'red')

    def test_rules_sync_with_only_skill_conflicts_says_so(self):
        out = 'same x' + chr(10) + 'SKILL CONFLICT   remember: .codex/skills/remember/SKILL.md differs'
        r = al.aggregate(self.dir, runner=runner(sync_check=1, sync_out=out), now=NOW)
        rs = [a for a in r['areas'] if a['area'] == 'rules_sync'][0]
        self.assertEqual(rs['state'], 'amber')
        self.assertIn('only skill copies differ', rs['line'])

    def test_skill_line_plus_blocked_repository_rules_is_not_called_equal(self):
        out = 'SKILL CONFLICT   remember: x' + chr(10) + 'REPOSITORY RULES BLOCKED: y'
        r = al.aggregate(self.dir, runner=runner(sync_check=1, sync_out=out), now=NOW)
        rs = [a for a in r['areas'] if a['area'] == 'rules_sync'][0]
        self.assertNotIn('rules copies equal', rs['line'])

    def test_unknown_cloud_rules_reading_is_amber_and_does_not_advise_sending(self):
        r = al.aggregate(self.dir, runner=runner(cloud=(3, 'UNKNOWN  Hermes Cloud rules copy: the last status snapshot is 9 h old')), now=NOW)
        cr = self.area_of(r, 'cloud_rules')
        self.assertEqual(cr['state'], 'amber'); self.assertIn('UNKNOWN', cr['line']); self.assertNotIn('-Send', cr['line'])

    def test_stale_cloud_rules_copy_is_amber_with_the_fix(self):
        r = al.aggregate(self.dir, runner=runner(cloud=(1, 'DIFFERS  cloud copy confirmed at X is older than core.md')), now=NOW)
        cr = [a for a in r['areas'] if a['area'] == 'cloud_rules'][0]
        self.assertEqual(cr['state'], 'amber')
        self.assertIn('-Send', cr['line'])

    def test_repo_lag_warns_and_suppresses_fix(self):
        self.all_external()
        r_calls = runner(sync_check=1, sync_out='DIFFERS x')
        r = al.aggregate(self.dir, fix=True, runner=r_calls, now=NOW, lag_fn=lambda: 5)
        rl = self.area_of(r, 'repo_lag')
        self.assertEqual(rl['state'], 'amber')
        self.assertIn('STALE_CHECKOUT', rl['line'])
        self.assertIn('5 commit(s)', rl['line'])
        self.assertFalse(any('sync.sh' in ' '.join(map(str, c)) and '--check' not in c for c in r_calls.calls))

    def test_unavailable_repo_lag_suppresses_fix(self):
        self.all_external()
        r_calls = runner(sync_check=1, sync_out='DIFFERS x', skills_check=1, skills_out='SKILL DIFFERS x')
        r = al.aggregate(self.dir, fix=True, runner=r_calls, now=NOW, lag_fn=lambda: None)
        self.assertEqual(self.area_of(r, 'repo_lag')['state'], 'amber')
        for script in ('sync.sh', 'sync_delivery.py', 'rules-watch.py'):
            with self.subTest(script=script):
                calls = [c for c in r_calls.calls if Path(c[1]).name == script]
                self.assertEqual(len(calls), 1)
                self.assertIn('--check', calls[0])

    def put(self, name, state='green', updated=NOW, line='ok'):
        (self.dir / 'areas').mkdir(parents=True, exist_ok=True)
        (self.dir / 'areas' / f'{name}.json').write_text(json.dumps({'state': state, 'line': line, 'updated_at': updated.isoformat(), 'source': 'test'}))

    def all_external(self):
        for n in al.EXTERNAL: self.put(n)

    def test_all_green(self):
        self.all_external()
        r = al.aggregate(self.dir, False, runner(), NOW)
        self.assertEqual(r['overall'], 'green'); self.assertEqual(len(r['areas']), 12)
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

    def test_a_crashing_check_becomes_red_and_the_result_file_is_still_written(self):
        self.all_external()
        def boom(cmd):
            if 'sync.sh' in ' '.join(map(str, cmd)): raise subprocess.TimeoutExpired(cmd, 1)
            return runner()(cmd)
        r = al.aggregate(self.dir, False, boom, NOW)
        states = {a['area']: a for a in r['areas']}
        self.assertEqual(states['rules_sync']['state'], 'red'); self.assertIn('TimeoutExpired', states['rules_sync']['line'])
        self.assertTrue((self.dir / 'alignment-latest.json').exists())

    def test_slow_scan_ages_reports_at_read_time_and_rejects_real_future(self):
        finished = NOW + timedelta(minutes=9)
        class Clock(datetime):
            instant = NOW
            @classmethod
            def now(cls, tz=None):
                return cls.instant if tz is None else cls.instant.astimezone(tz)
        fake = runner()
        def slow(cmd):
            Clock.instant = finished
            return fake(cmd)
        self.put('doc_links', updated=finished - timedelta(seconds=2))
        self.put('hooks', updated=finished + timedelta(minutes=6))
        self.put('plugin_pins', updated=NOW - timedelta(hours=25, minutes=58))
        with patch.object(al, 'datetime', Clock):
            result = al.aggregate(self.dir, runner=slow)
        self.assertEqual(self.area_of(result, 'doc_links')['state'], 'green')
        self.assertIn('future', self.area_of(result, 'hooks')['line'])
        self.assertIn('older', self.area_of(result, 'plugin_pins')['line'])
        self.assertEqual(result['checked_at'], finished.isoformat())

    def test_odd_area_files_are_amber_not_crashes(self):
        for n in al.EXTERNAL: self.put(n)
        (self.dir / 'areas' / 'hooks.json').write_text('[]')
        self.put('doc_links', updated=NOW + timedelta(hours=3))
        (self.dir / 'areas' / 'plugin_pins.json').write_text(json.dumps({'state': 'green', 'line': 'x', 'updated_at': '2026-11-22T03:00:00+08:00'}))
        r = al.aggregate(self.dir, False, runner(), datetime(2026, 11, 22, 3, 0, 0))
        st = {a['area']: a['state'] for a in r['areas']}
        self.assertEqual((st['hooks'], st['doc_links']), ('amber', 'amber'))
        self.assertIn(st['plugin_pins'], ('green', 'amber'))

    def test_freshness_json_that_is_not_an_object_is_red(self):
        self.all_external()
        r = al.aggregate(self.dir, False, runner(fresh=(0, '[]')), NOW)
        self.assertEqual([a['state'] for a in r['areas'] if a['area'] == 'rules_freshness'], ['red'])

    def test_a_skill_conflict_does_not_also_make_rules_sync_red(self):
        self.all_external()
        rn = runner(sync_check=1, sync_out='DIFFERS   C:/h/.claude/skills/x/SKILL.md' + NL, skills_check=1, skills_out='SKILL CONFLICT   x: a differs' + NL)
        r = al.aggregate(self.dir, True, rn, NOW)
        st = {a['area']: a['state'] for a in r['areas']}
        self.assertEqual((st['skills'], st['rules_sync']), ('red', 'amber'))
        rn2 = runner(sync_check=1, sync_out='DIFFERS   C:/h/.claude/CLAUDE.md' + NL + 'DIFFERS   C:/h/.claude/skills/x/SKILL.md' + NL, skills_check=1, skills_out='SKILL CONFLICT   x: a differs' + NL)
        r2 = al.aggregate(self.dir, True, rn2, NOW)
        st2 = {a['area']: a['state'] for a in r2['areas']}
        self.assertEqual((st2['skills'], st2['rules_sync']), ('red', 'red'))

    def test_failing_sync_with_no_differs_lines_stays_red(self):
        self.all_external()
        r = al.aggregate(self.dir, True, runner(sync_check=1, sync_out='bash: command not found' + NL), NOW)
        self.assertEqual([x['state'] for x in r['areas'] if x['area'] == 'rules_sync'], ['red'])

    def test_post_regeneration_skill_conflict_keeps_rules_checks_unverified(self):
        self.all_external()
        conflict = 'SKILL CONFLICT   x: path differs from the last copy'
        output = NL.join(('same   rules.md', 'SKILL ABSENT   y: target missing', conflict))
        for skill_status in (0, 1):
            with self.subTest(independent_skill_status=skill_status):
                read = runner(sync_check=1, sync_out=output, skills_check=skill_status,
                              skills_out=conflict if skill_status else '')
                receipt = al.aggregate(self.dir, True, read, NOW)
                rules = self.area_of(receipt, 'rules_sync')
                self.assertEqual(rules['state'], 'amber')
                self.assertIn('later sync checks unverified', rules['line'])
                self.assertEqual(self.area_of(receipt, 'skills')['state'], 'red' if skill_status else 'green')
                self.assertEqual(receipt['overall'], 'red' if skill_status else 'amber')

    def test_failed_sync_without_diff_count_never_claims_zero(self):
        for output in ('', 'same   a', 'SKILL CONFLICT   x' + NL + 'REPOSITORY RULES BLOCKED: y'):
            rs = al.rules_sync(runner(sync_check=1, sync_out=output), False, NOW)
            self.assertEqual(rs['state'], 'red')
            self.assertIn('unverified', rs['line'])
            self.assertNotIn('0 generated', rs['line'])

    def test_check_only_surfaces_protected_hook_conflict(self):
        output = NL.join(('OK   another feature',
                          'FAIL extra:.gemini/config/hooks/supermemory_hook.py (owner review required; not overwritten)'))
        def audit_only(cmd):
            self.assertIn('--check', cmd)
            return 1, output
        result = al.rules_sync(audit_only, True, NOW)
        self.assertEqual(result['state'], 'red')
        result = al.rules_sync(audit_only, False, NOW)
        self.assertEqual(result['state'], 'red')
        self.assertIn('owner review required', result['line'])

    def test_post_regeneration_rule_drift_or_unknown_failure_stays_red(self):
        conflict = 'SKILL CONFLICT   x: path differs from the last copy'
        cases = (
            (1, (conflict, 'DIFFERS   C:/h/.claude/CLAUDE.md')),
            (1, (conflict, 'FAIL downstream parity')),
            (1, ('same   rules.md', 'SKILL ABSENT   x: target missing')),
            (2, (conflict,)),
        )
        for code, lines in cases:
            with self.subTest(code=code, lines=lines):
                result = al.rules_sync(runner(sync_check=code, sync_out=NL.join(lines)), True, NOW)
                self.assertEqual(result['state'], 'red')

    def test_unknown_regeneration_failure_stays_red_after_recheck(self):
        conflict = 'SKILL CONFLICT   x: path differs from the last copy'
        repair_failures = (
            (1, 'UPDATE FAILED    failed writing synthetic target'),
            (1, NL.join((conflict, 'UPDATE FAILED    failed saving receipt'))),
            (2, conflict),
            (0, 'UPDATE FAILED    unexpected output on zero exit'),
        )
        for repair in repair_failures:
            for post_check in ((0, 'same   rules.md'), (1, conflict)):
                with self.subTest(repair=repair, post_check=post_check):
                    calls = []
                    observations = iter(((1, conflict), repair, post_check))

                    def read(cmd):
                        calls.append(cmd[-1])
                        return next(observations)

                    area = al.rules_sync(read, True, NOW)
                    self.assertEqual(calls, ['--check', str(al.ROOT / 'sync.sh'), '--check'])
                    self.assertEqual(area['state'], 'red')
                    self.assertNotIn('drift regenerated', area['line'])

    def test_regeneration_skill_failure_requires_known_progress_and_own_recheck(self):
        conflict = 'SKILL CONFLICT   x: path differs from the last copy'
        repair = (1, NL.join((
            'captured   sample.md (pending owner review)',
            'planned   rules.md', 'updated   rules.md', 'same   notes.md',
            'SKILL ABSENT   y: target missing', conflict,
        )))
        cases = (
            ((0, 'same   rules.md'), 'amber', 'subsequent checks passed'),
            ((1, conflict), 'amber', 'later sync checks unverified'),
            ((1, NL.join((conflict, 'DIFFERS   C:/h/.claude/CLAUDE.md'))), 'red', 'still differs'),
            ((1, NL.join((conflict, 'FAIL downstream parity'))), 'red', 'still differs'),
        )
        for post_check, state, reason in cases:
            with self.subTest(post_check=post_check):
                observations = iter(((1, conflict), repair, post_check))
                area = al.rules_sync(lambda cmd: next(observations), True, NOW)
                self.assertEqual(area['state'], state)
                self.assertIn(reason, area['line'])

    def test_a_non_skill_file_with_skills_in_its_name_is_not_treated_as_a_skill_copy(self):
        self.all_external()
        rn = runner(sync_check=1, sync_out='DIFFERS   C:/h/.claude/skills-notes.md' + NL, skills_check=1, skills_out='SKILL CONFLICT   x: a differs' + NL)
        r = al.aggregate(self.dir, True, rn, NOW)
        self.assertEqual([x['state'] for x in r['areas'] if x['area'] == 'rules_sync'], ['red'])

    def test_unusable_result_folder_raises_instead_of_silently_passing(self):
        self.all_external()
        blocker = self.dir / 'afile'; blocker.write_text('x')
        with self.assertRaises(OSError): al.aggregate(blocker, False, runner(), NOW)

    def test_history_line_has_overall_and_each_area(self):
        self.all_external(); al.aggregate(self.dir, False, runner(), NOW)
        h = json.loads((self.dir / 'alignment-history.jsonl').read_text().splitlines()[0])
        self.assertEqual(h['overall'], 'green'); self.assertEqual(set(h['areas']), {'repo_lag', 'rules_sync', 'skills', 'rules_freshness', 'cloud_rules', 'rules_watch', 'estate_copy', 'rules_batch', 'plugin_pins', 'agent_parity', 'doc_links', 'hooks'})


    def test_writers_run_in_order_and_a_failed_one_is_noted_not_green(self):
        seen = []
        def wr(cmd):
            seen.append(cmd[0]); return {'a': 0, 'b': 'timeout', 'c': 2}[cmd[0]]
        r = al.aggregate(self.dir, False, runner(), NOW, writers=[('x', ['a']), ('y', ['b']), ('z', ['c'])], writer_runner=wr)
        self.assertEqual(seen, ['a', 'b', 'c'])
        self.assertEqual(r['writer_notes'], ['y writer failed (timeout); old file kept'])

    def test_a_crashing_writer_does_not_stop_the_check(self):
        def wr(cmd): raise OSError('x')
        r = al.aggregate(self.dir, False, runner(), NOW, writers=[('x', ['a'])], writer_runner=wr)
        self.assertEqual(r['writer_notes'], ['x writer failed (OSError); old file kept'])
        self.assertTrue((self.dir / 'alignment-latest.json').exists())

    def test_default_has_no_writers_and_agent_parity_is_an_area(self):
        self.assertEqual(al.aggregate(self.dir, False, runner(), NOW)['writer_notes'], [])
        self.assertIn('agent_parity', al.EXTERNAL)

    def test_run_writer_timeout_and_unknown_exit_codes(self):
        old = al.WRITER_TIMEOUT
        try:
            al.WRITER_TIMEOUT = 1
            self.assertEqual(al.run_writer([sys.executable, '-c', 'import time; time.sleep(5)']), 'timeout')
        finally:
            al.WRITER_TIMEOUT = old
        self.assertEqual(al.run_writer([sys.executable, '-c', 'raise SystemExit(3)']), 3)
        self.assertEqual(al.run_writers([('x', ['a'])], lambda c: 3), ['x writer failed (3); old file kept'])

    def test_writers_over_budget_are_skipped_and_noted_and_a_note_keeps_green_from_being_overall_green(self):
        ticks = iter([0, 0, 1000, 1000])
        notes = al.run_writers([('x', ['a']), ('y', ['b'])], lambda c: 0, clock=lambda: next(ticks))
        self.assertEqual(notes, ['y writer skipped (writers over 540 s); old file kept'])
        r = al.aggregate(self.dir, False, runner(), NOW, writers=[('x', ['a'])], writer_runner=lambda c: 'timeout')
        self.assertEqual(r['overall'], 'amber')

    def test_fast_keeps_recent_pin_receipt_and_reports_stale_or_missing(self):
        self.all_external()
        pins = self.dir / 'areas' / 'plugin_pins.json'
        cases = [
            ('recent green', 'green', 2, 'green', 'fixture pins'),
            ('recent red', 'red', 2, 'red', 'fixture pins'),
            ('stale red', 'red', 27, 'amber', 'older than 26 hours'),
            ('missing', None, None, 'amber', 'no report'),
        ]
        for case, state, age, expected, detail in cases:
            with self.subTest(case=case):
                if state is None:
                    pins.unlink()
                    before = None
                else:
                    self.put('plugin_pins', state, updated=NOW - timedelta(hours=age), line='fixture pins')
                    before = pins.read_bytes()
                seen = []

                def writer(cmd):
                    seen.append(cmd)
                    return 0

                result = al.aggregate(self.dir, True, runner(), NOW, writers=al.FAST_WRITERS, writer_runner=writer)
                pins_area = self.area_of(result, 'plugin_pins')
                self.assertEqual(pins_area['state'], expected)
                self.assertIn(detail, pins_area['line'])
                self.assertEqual(result['overall'], expected)
                self.assertEqual(pins.read_bytes() if pins.exists() else None, before)
                self.assertEqual(seen, [cmd for name, cmd in al.WRITERS if name in ('agent_parity', 'hooks')]
                                 + [dict(al.FAST_WRITERS)['doc_links']])

    def test_full_still_refreshes_the_pin_receipt(self):
        self.all_external()
        self.put('plugin_pins', 'red', updated=NOW - timedelta(hours=27))
        writers = dict(al.WRITERS)
        seen = []

        def writer(cmd):
            seen.append(cmd)
            if cmd == writers['plugin_pins']:
                self.assertEqual(Path(cmd[-1]).name, 'write-plugin-pins-status.ps1')
                self.put('plugin_pins', 'green', line='refreshed fixture pins')
            return 0

        result = al.aggregate(self.dir, True, runner(), NOW, writers=al.WRITERS, writer_runner=writer)
        self.assertEqual(seen, list(writers.values()))
        self.assertEqual(self.area_of(result, 'plugin_pins')['line'], 'refreshed fixture pins')
        self.assertEqual(result['overall'], 'green')

    def test_declared_writers_and_fast_writers_exist_on_disk(self):
        for name, cmd in al.WRITERS:
            script = Path(cmd[-1])
            self.assertTrue(script.is_file(), f'missing writer script for {name}: {script}')
        fast_map = dict(al.FAST_WRITERS)
        self.assertEqual(set(fast_map), set(al.EXTERNAL) - {'plugin_pins'})
        self.assertIn('--fast', fast_map['doc_links'])

    def test_rules_batch_skips_pr_count_ceiling_and_keeps_wait_check(self):
        calls = []
        def r(cmd):
            calls.append(cmd)
            return (0, '0 proposal(s) waiting for the next weekly batch')
        res = al.rules_batch(r, NOW)
        self.assertEqual(res['state'], 'green')
        self.assertFalse(any('gh' in str(c) for c in calls))
        stale = al.rules_batch(lambda c: (0, '1 proposal(s) waiting for Josh for 9 days'), NOW)
        self.assertEqual(stale['state'], 'amber')


if __name__ == '__main__':
    unittest.main()
