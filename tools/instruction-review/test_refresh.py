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


if __name__ == "__main__":
    unittest.main()
