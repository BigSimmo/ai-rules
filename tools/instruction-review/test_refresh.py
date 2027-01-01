"""Read-only integration checks for instruction refresh, using scratch targets."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Lock
import unittest
from unittest.mock import Mock, patch

import refresh


class InstructionRefreshTests(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(TemporaryDirectory())
        self.home = Path(scratch)

    def test_mixed_managed_blocks_preserve_conflicting_and_local_text(self):
        target = self.home / "AGENTS.md"
        original = (
            "\ufeff# Local instructions\r\n\r\n"
            "<!-- BEGIN:josh-rules-core (generated from global-rules.md) -->\r\n"
            "Use the previous approved route.\r\n"
            "<!-- END:josh-rules-core -->\r\n"
            "Keep this project note verbatim.  \r\n"
            "<!-- BEGIN:josh-rules-reference -->\r\n"
            "This copy has a local change.\r\n"
            "<!-- END:josh-rules-reference -->\r\n"
            "<!-- BEGIN:curated-supermemory-saving -->\r\n"
            "The third block already matches.\r\n"
            "<!-- END:curated-supermemory-saving -->\r\n"
        )
        desired = original.replace(
            "Use the previous approved route.", "Use the current approved route."
        ).encode()
        target.write_bytes(original.encode())
        targets = {
            "AGENTS.md": {
                "josh-rules-core": (
                    "Use the current approved route.\n",
                    ["Use the previous approved route.\n"],
                ),
                "josh-rules-reference": (
                    "Use the current reference.\n",
                    ["Use the old reference.\n"],
                ),
                "curated-supermemory-saving": (
                    "The third block already matches.\n",
                    [],
                ),
            }
        }

        findings, replacements = refresh.inspect(self.home, targets)
        self.assertEqual(
            findings["AGENTS.md"],
            {
                "josh-rules-core": "updated",
                "josh-rules-reference": "conflict",
                "curated-supermemory-saving": "current",
            },
        )
        self.assertEqual(replacements, [(target, original.encode(), desired)])
        self.assertEqual(target.read_bytes(), original.encode())

        verify = Mock()
        refresh.install(replacements, verify)
        verify.assert_called_once()
        self.assertEqual(target.read_bytes(), desired)
        findings, replacements = refresh.inspect(self.home, targets)
        self.assertEqual(findings["AGENTS.md"]["josh-rules-core"], "current")
        self.assertEqual(findings["AGENTS.md"]["josh-rules-reference"], "conflict")
        self.assertEqual(replacements, [])

    def test_absent_optional_target_is_skipped(self):
        targets = refresh.Targets({".openclaw/workspace/AGENTS.md": {"b": ("x\n", [])}})
        targets.optional = frozenset({".openclaw/workspace/AGENTS.md"})
        findings, changes = refresh.inspect(self.home, targets)
        self.assertNotIn(".openclaw/workspace/AGENTS.md", findings)
        self.assertEqual(changes, [])

    def test_present_malformed_optional_target_is_flagged(self):
        rel = ".openclaw/workspace/AGENTS.md"
        path = self.home / rel
        path.parent.mkdir(parents=True)
        path.write_text("no markers here\n", encoding="utf-8")
        targets = refresh.Targets({rel: {"b": ("x\n", [])}})
        targets.optional = frozenset({rel})
        findings, _ = refresh.inspect(self.home, targets)
        self.assertEqual(findings[rel], {"b": "missing"})

    def test_absent_required_target_is_still_unavailable(self):
        targets = refresh.Targets({"AGENTS.md": {"b": ("x\n", [])}})
        findings, _ = refresh.inspect(self.home, targets)
        self.assertEqual(findings["AGENTS.md"], {"b": "unavailable"})

    def make_changes(self, *names):
        changes = []
        for name in names:
            path = self.home / f"{name}.md"
            path.write_bytes(b"approved older bytes\n")
            changes.append((path, b"approved older bytes\n", b"approved newer bytes\n"))
        return changes

    def test_failed_replacement_rolls_back_batch_and_keeps_later_files_untouched(self):
        changes = self.make_changes("canary", "first", "later", "tail")
        canary, first, fail, last = (path for path, _, _ in changes)
        replace = refresh.os.replace
        attempted = []

        def fail_one_replacement(staged, target):
            attempted.append(target)
            if target == fail and Path(staged).read_bytes() == changes[2][2]:
                raise OSError("synthetic replacement failure")
            return replace(staged, target)

        with patch.object(refresh.os, "replace", side_effect=fail_one_replacement):
            with self.assertRaises(OSError):
                refresh.install(changes, Mock())

        self.assertIn(first, attempted)
        self.assertIn(fail, attempted)
        self.assertNotIn(last, attempted)
        self.assertEqual(canary.read_bytes(), changes[0][2])
        for path, before, _ in changes[1:]:
            self.assertEqual(path.read_bytes(), before)

    def test_estop_between_batches_prevents_further_writes(self):
        changes = self.make_changes("canary", "later")
        stop = self.home / "ESTOP"
        origin_replace = refresh.os.replace
        installed = []

        def stop_when_canary_is_written(staged, target):
            origin_replace(staged, target)
            installed.append(target)
            stop.touch()

        with patch.object(refresh, "STOP", stop), patch.object(
            refresh.os, "replace", side_effect=stop_when_canary_is_written
        ):
            with self.assertRaisesRegex(RuntimeError, "owner stop"):
                refresh.install(changes, refresh.check_stop)

        self.assertEqual(installed, [changes[0][0]])
        self.assertTrue(stop.exists())
        self.assertEqual(changes[1][0].read_bytes(), changes[1][1])

    def test_lock_excludes_simultaneous_writers_in_twenty_trials(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            for trial in range(20):
                with self.subTest(trial=trial):
                    path = self.home / "update.lock"
                    ready = Barrier(2, timeout=5)
                    contested = Event()
                    counter_lock = Lock()
                    active = peak = 0

                    def race():
                        nonlocal active, peak
                        ready.wait()
                        try:
                            with refresh.delivery.lock(path):
                                with counter_lock:
                                    active += 1
                                    peak = max(active, peak)
                                    if active > 1:
                                        contested.set()
                                contested.wait(0.05)
                                with counter_lock:
                                    active -= 1
                            return True
                        except (OSError, ValueError, RuntimeError):
                            contested.set()
                            return False

                    left, right = pool.submit(race), pool.submit(race)
                    results = [left.result(timeout=5), right.result(timeout=5)]
                    self.assertTrue(any(results), "neither racer acquired the lock")
                    self.assertEqual(peak, 1)
                    # The next scheduled run must be able to acquire the same path.
                    with refresh.delivery.lock(path):
                        pass

    def test_week_boundary_is_sunday_0800_perth(self):
        before = datetime(2026, 12, 19, 23, 59, 59, tzinfo=timezone.utc)
        at_cutoff = datetime(2026, 12, 20, 0, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(refresh.week(before), "2026-12-13")
        self.assertEqual(refresh.week(at_cutoff), "2026-12-20")

    def test_outbox_persists_retry_key_and_deduplicates_week_and_active_problem(self):
        state = {}
        period = "2026-12-13"
        problem = "default josh-rules-core conflict"
        failed_publish = Mock(side_effect=OSError("synthetic publisher unavailable"))

        refresh.report_queue(state, [problem], "week one", period, failed_publish)
        problem_key = state["active"][problem]
        weekly_key = f"weekly-{period}"
        payloads = dict(state["pending"])
        self.assertEqual(set(payloads), {problem_key, weekly_key})
        failed_publish.assert_called_once_with(problem_key, *payloads[problem_key])

        receipt_path = self.home / "latest.json"
        refresh.save(receipt_path, state)
        state = json.loads(receipt_path.read_bytes())
        publish = Mock(side_effect=lambda key, *_: "receipt-" + key)
        refresh.report_queue(state, [problem], "changed summary", period, publish)
        self.assertEqual(
            {call.args[0]: list(call.args[1:]) for call in publish.call_args_list},
            payloads,
        )
        self.assertEqual(publish.call_count, 2)
        self.assertEqual(state["pending"], {})
        self.assertEqual(set(state["published"]), {problem_key, weekly_key})

        publish.reset_mock()
        refresh.report_queue(state, [problem], "more checks", period, publish)
        publish.assert_not_called()
        next_period = "2026-12-20"
        refresh.report_queue(state, [problem], "week two", next_period, publish)
        publish.assert_called_once()
        self.assertEqual(publish.call_args.args[0], f"weekly-{next_period}")
        self.assertEqual(state["active"][problem], problem_key)


    def test_recovery_preserves_history_and_never_replays_resolved_report(self):
        state = {}
        missing = Mock(side_effect=FileNotFoundError)
        period = '2026-12-13'
        refresh.report_queue(state, ['conflict'], 'summary', period, missing)
        key = state['active']['conflict']
        payload = state['pending'][key]
        refresh.report_queue(state, ['offline'], 'next', period, missing, complete=False)
        self.assertEqual(state['active']['conflict'], key)
        self.assertIn(key, state['pending'])
        missing.reset_mock()
        refresh.report_queue(state, [], 'next', period, missing)
        self.assertEqual(state['recovered'][key]['payload'], payload)
        self.assertEqual(list(state['pending']), ['weekly-'+period])
        self.assertEqual([c.args[0] for c in missing.call_args_list], ['weekly-'+period])
        refresh.report_queue(state, ['conflict'], 'next', period, missing)
        self.assertNotEqual(state['active']['conflict'], key)

    def test_late_receipt_after_recovery(self):
        import hashlib
        key = 'instruction-old-1'
        state = {'pending': {key: ['title', 'text']}}
        with patch.object(refresh, 'STATE', self.home):
            refresh.report_queue(state, [], 'next', '2026-12-13', refresh.confirmed_receipt)
            self.assertIn(key, state['recovered'])
            receipts = self.home / 'receipts'
            receipts.mkdir(exist_ok=True)
            path = receipts / (hashlib.sha256(key.encode()).hexdigest()+'.json')
            path.write_text(json.dumps({'key':key, 'identifier':'JOSA-901'}))
            refresh.report_queue(state, [], 'next', '2026-12-13', refresh.confirmed_receipt)
            self.assertEqual(state['published'][key], 'JOSA-901')
            self.assertNotIn(key, state['pending'])


    def test_follow_up_includes_unverified_installations_and_respects_pauses(self):
        rows = {key: {"status": key, "native_runtime": "unverified"}
                for key in ("pending", "installed", "drift", "manual-pause", "docs-only", "retired")}
        rows["ok"] = {"status": "verified", "native_runtime": "verified"}
        self.assertEqual(refresh.follow_up(rows), ["pending", "installed", "drift"])

    def test_windows_node_only_skips_current_local_prompt_check(self):
        row = {"status": "installed", "native_runtime": "node-only"}
        rows = {"OpenClaw Local": row, "OpenClaw Cloud": dict(row)}
        self.assertEqual(refresh.follow_up(rows), ["OpenClaw Cloud"])
        for status in ("pending", "drift"):
            row["status"] = status
            self.assertIn("OpenClaw Local", refresh.follow_up(rows))

    def test_missing_cloud_proof_retains_drift_and_nonzero_result(self):
        drift = 'Hermes Cloud published text differs'
        path = self.home/'latest.json'
        path.write_text(json.dumps({'active': {drift:'instruction-1'}}))
        fleet = {'Hermes Cloud': {'status':'pending','installed':'unverified'}}
        with patch.object(refresh, 'STATE', self.home), patch.object(refresh, 'HOME', self.home), \
             patch.object(refresh, 'source', return_value=('a'*40,{})), \
             patch.object(refresh, 'inspect', return_value=({'file':{'block':'current'}},[])), \
             patch.object(refresh, 'weekly_review', return_value=[]), \
             patch('fleet.inventory', return_value=fleet):
            self.assertEqual(refresh.run(), 1)
        self.assertIn(drift, json.loads(path.read_bytes())['problems'])

    def test_bad_receipt_does_not_block_independent_readback(self):
        import hashlib
        state = {}
        with patch.object(refresh, 'STATE', self.home):
            refresh.report_queue(state, ['a', 'b'], 'test', 'period', refresh.confirmed_receipt)
            folder = self.home/'receipts'
            folder.mkdir()
            for key in state['active'].values():
                (folder/(hashlib.sha256(key.encode()).hexdigest()+'.json')).write_text(
                    '{' if key == state['active']['a'] else json.dumps({'key':key,'identifier':'JOSA-1'}))
            refresh.report_queue(state, ['a', 'b'], 'test', 'period', refresh.confirmed_receipt)
            self.assertIn(state['active']['a'], state['pending'])
            self.assertEqual(state['published'][state['active']['b']], 'JOSA-1')

    def test_source_fetches_into_dedicated_ref_not_origin_main(self):
        rev = 'b' * 40
        old = 'a' * 40
        refs = {
            refresh.REVIEW_REF: old,
            'refs/remotes/origin/main': old,
        }
        calls = []

        def fake_git(*args, **_kwargs):
            calls.append(args)
            if args[:2] == ('rev-parse', '--verify'):
                return (refs[args[2]] + '\n').encode()
            if args[:4] == ('fetch', '--no-tags', '--refmap=', 'origin'):
                self.assertEqual(args[4], f'refs/heads/main:{refresh.REVIEW_REF}')
                refs[refresh.REVIEW_REF] = rev
                return b''
            raise AssertionError(f'unexpected git call: {args}')

        with patch.object(refresh.delivery, 'safe_path'), \
             patch.object(refresh, 'remote_head', return_value=rev), \
             patch.object(refresh, 'git', side_effect=fake_git), \
             patch.object(refresh, 'snapshots', side_effect=ValueError('stop-after-fetch')):
            with self.assertRaisesRegex(ValueError, 'stop-after-fetch'):
                refresh.source(fetch=True)

        self.assertEqual(refs[refresh.REVIEW_REF], rev)
        self.assertEqual(refs['refs/remotes/origin/main'], old)
        self.assertIn(('fetch', '--no-tags', '--refmap=', 'origin', f'refs/heads/main:{refresh.REVIEW_REF}'), calls)

    def test_real_git_fetch_refmap_disabled_keeps_origin_main_unchanged(self):
        import subprocess
        with TemporaryDirectory() as root:
            base = Path(root)
            origin = base / 'origin.git'
            work = base / 'work'
            clone = base / 'clone'
            env = {
                'PATH': refresh.os.environ.get('PATH', ''),
                'GIT_AUTHOR_NAME': 'Test',
                'GIT_AUTHOR_EMAIL': 'test@example.invalid',
                'GIT_COMMITTER_NAME': 'Test',
                'GIT_COMMITTER_EMAIL': 'test@example.invalid',
                'GIT_CONFIG_NOSYSTEM': '1',
            }
            def run_git(cwd, *args):
                return subprocess.check_output(['git', *args], cwd=cwd, env=env, text=True).strip()
            run_git(base, 'init', '--bare', '-b', 'main', str(origin))
            run_git(base, 'clone', str(origin), str(work))
            (work / 'a.txt').write_text('v1\n', encoding='utf-8')
            run_git(work, 'add', 'a.txt')
            run_git(work, 'commit', '-m', 'c1')
            run_git(work, 'push', '-u', 'origin', 'main')
            first = run_git(work, 'rev-parse', 'HEAD')
            run_git(base, 'clone', str(origin), str(clone))
            (work / 'a.txt').write_text('v2\n', encoding='utf-8')
            run_git(work, 'add', 'a.txt')
            run_git(work, 'commit', '-m', 'c2')
            run_git(work, 'push', 'origin', 'main')
            second = run_git(work, 'rev-parse', 'HEAD')
            self.assertNotEqual(first, second)

            with patch.object(refresh, 'REPO', clone), \
                 patch.object(refresh.delivery, 'safe_path'), \
                 patch.object(refresh, 'remote_head', return_value=second), \
                 patch.object(refresh, 'snapshots', side_effect=ValueError('reached-snapshots')):
                with self.assertRaisesRegex(ValueError, 'reached-snapshots'):
                    refresh.source(fetch=True)

            self.assertEqual(run_git(clone, 'rev-parse', 'HEAD'), first)
            self.assertEqual(run_git(clone, 'rev-parse', 'refs/remotes/origin/main'), first)
            self.assertEqual(run_git(clone, 'rev-parse', refresh.REVIEW_REF), second)

    def test_source_no_fetch_accepts_review_ref_or_origin_main_and_rejects_missing(self):
        rev = 'c' * 40
        for matched_ref in (refresh.REVIEW_REF, 'refs/remotes/origin/main', None):
            with self.subTest(matched_ref=matched_ref):
                def fake_git(*args, **_kwargs):
                    if args[:2] == ('rev-parse', '--verify'):
                        if args[2] == matched_ref:
                            return (rev + '\n').encode()
                        raise refresh.subprocess.CalledProcessError(128, args)
                    raise AssertionError(f'unexpected git call: {args}')

                with patch.object(refresh.delivery, 'safe_path'), \
                     patch.object(refresh, 'remote_head', return_value=rev), \
                     patch.object(refresh, 'git', side_effect=fake_git), \
                     patch.object(refresh, 'snapshots', side_effect=ValueError('reached-snapshots')):
                    expected = 'reached-snapshots' if matched_ref else 'release not available locally'
                    with self.assertRaisesRegex(ValueError, expected):
                        refresh.source(fetch=False)

    def test_a_block_that_moved_to_another_file_still_knows_its_old_text(self):
        rev = 'd' * 40
        # The real contract moves the Antigravity reference from the full rules to the short index.
        live = {n: [(refresh.CONFIG / n).read_text(encoding='utf-8')] for n in
                ('sync-contract.json', 'global-rules.md', 'hard-lines.md', *refresh.delivery.DERIVED_RULES.values())}
        contract = refresh.delivery.contract(refresh.CONFIG)['blocks']
        row = next(r for r in contract if r['name'] == 'josh-rules-reference')

        def snapshots(_revision, names, include_history=True):
            return {n: live.get(n, ['current ' + n]) + (['OLD ' + n] if include_history else []) for n in names}

        with patch.object(refresh.delivery, 'safe_path'), \
             patch.object(refresh, 'remote_head', return_value=rev), \
             patch.object(refresh, 'has_revision', return_value=True), \
             patch.object(refresh, 'snapshots', side_effect=snapshots):
            _, targets = refresh.source(fetch=False)
        desired, older = targets[row['target']][row['name']]
        self.assertEqual(desired, 'current ' + row['source'])
        self.assertIn('OLD ' + row['previous_source'], older)
        self.assertIn(live[row['previous_source']][0], older)


if __name__ == "__main__":
    unittest.main()
