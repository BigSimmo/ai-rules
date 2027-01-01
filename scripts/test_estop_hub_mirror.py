"""Offline tests for estop_hub_mirror.py. Made-up answers and temporary folders only; the live hub is never contacted."""
import datetime as dt
import errno
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import estop_hub_mirror as mirror  # noqa: E402
import hardstops  # noqa: E402

NOW = dt.datetime(2026, 12, 20, 0, 0, tzinfo=dt.timezone.utc)
STOPPED = {"stopped": True, "corrupt": False, "effective_expiry": None, "server_time": "2026-12-20T00:00:00.000Z"}
CLEAR = {**STOPPED, "stopped": False}
LATER = NOW + dt.timedelta(minutes=2)
LATER_CLEAR = {**CLEAR, "server_time": "2026-12-20T00:02:00.000Z"}
NODE_READER = """
const [root, estopPath, now] = process.argv.slice(1);
const { pathToFileURL } = await import('node:url');
const load = f => import(pathToFileURL(`${root}/${f}`).href);
const { estopStatus } = await load('protect-ward-flow.mjs');
const { checkEstop } = await load('hardstops.mjs');
console.log(JSON.stringify([estopStatus({ estopPath, now: Number(now) }).blocked, checkEstop({ estopPath, now: Number(now) }).blocked]));
"""


def fail(_url):
    raise OSError("made-up outage")


class MirrorTest(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.estop = self.dir / "ESTOP"
        self.target = self.dir / "scripts" / "state" / "estop-edge-cache.json"

    def poll(self, body, now=NOW):
        return mirror.main("https://hub.invalid", self.target, (lambda _url: body) if body is not None else fail, now)

    def blocked(self, now=NOW):
        """Every reader must give the same answer."""
        ms = int(now.timestamp() * 1000)
        verdicts = [hardstops.check_estop(self.estop, now_ms=ms)["blocked"]]
        out = subprocess.run(["node", "--input-type=module", "-e", NODE_READER, str(HERE.parent), str(self.estop), str(ms)],
                             capture_output=True, text=True, check=True).stdout
        verdicts += json.loads(out)
        self.assertEqual(len(set(verdicts)), 1, verdicts)
        return verdicts[0]

    def test_stop_blocks_and_go_releases(self):
        self.assertFalse(self.blocked())
        self.assertEqual(self.poll(STOPPED), 0)
        self.assertTrue(self.blocked())
        self.assertEqual(self.poll(LATER_CLEAR, LATER), 0)
        self.assertFalse(self.blocked(LATER))

    def test_an_older_or_too_early_clear_never_replaces_a_stop(self):
        at = lambda seconds: (NOW + dt.timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")
        for stop in (STOPPED, {**CLEAR, "corrupt": True}, {**STOPPED, "server_time": None}, {**STOPPED, "server_time": at(-30)}):
            self.poll(stop)
            before = self.target.read_text(encoding="utf-8")
            for seconds in (-60, -31, 0, 1, 59):
                self.assertEqual(self.poll({**CLEAR, "server_time": at(seconds)}, NOW + dt.timedelta(seconds=30)), 1, (stop, seconds))
                self.assertEqual(self.target.read_text(encoding="utf-8"), before)
            self.assertTrue(self.blocked())
        self.poll(STOPPED)
        self.poll({**STOPPED, "server_time": at(60)}, NOW + dt.timedelta(seconds=60))
        self.poll({**STOPPED, "server_time": at(20)}, NOW + dt.timedelta(seconds=61))  # a late answer does not move the time back
        self.assertEqual(self.poll({**CLEAR, "server_time": at(149)}, NOW + dt.timedelta(seconds=149)), 1)
        self.assertEqual(self.poll({**CLEAR, "server_time": at(150)}, NOW + dt.timedelta(seconds=150)), 0)
        self.assertFalse(self.blocked(NOW + dt.timedelta(seconds=150)))

    def test_the_last_stop_time_survives_a_clear(self):
        at = lambda seconds: (NOW + dt.timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")
        when = lambda seconds: NOW + dt.timedelta(seconds=seconds)
        self.poll({**STOPPED, "server_time": at(60)}, when(60))
        self.assertEqual(self.poll({**CLEAR, "server_time": at(150)}, when(150)), 0)
        self.assertFalse(self.blocked(when(150)))
        self.poll({**STOPPED, "server_time": at(30)}, when(140))  # a delayed stop still stops, but can't move the time back
        self.assertTrue(self.blocked(when(140)))
        self.assertEqual(self.poll({**CLEAR, "server_time": at(149)}, when(149)), 1)
        self.assertEqual(self.poll({**CLEAR, "server_time": at(150)}, when(150)), 0)

    def test_a_copy_the_readers_call_damaged_waits_from_its_write_time(self):
        at = lambda seconds: (NOW + dt.timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")
        self.poll(STOPPED)
        good = json.loads(self.target.read_text(encoding="utf-8"))
        early = {"hub_time": "2026-12-19T00:00:00.000Z"}
        damaged = [{**good, **early, "estop": {**good["estop"], "reason": "edited"}}, {**good, **early, "estop": {**good["estop"], "schema_version": 1}},
                   {**good, **early, "estop": {}}, {**good, **early, "estop": False}, {**good, **early, "estop": {**good["estop"], "active": False}},
                   {**good, **early, "last_success_at": "2026-13-40T00:00:00Z", "estop": None}, {**good, "hub_time": "x"}, {**good, "hub_time": 5, "estop": None},
                   {**good, "hub_time": "2036-01-01T00:00:00.000Z"}, {"last_success_at": "2026-02-30T00:00:00Z", "estop": None}]
        for copy in damaged:
            self.target.write_text(json.dumps(copy), encoding="utf-8")
            os.utime(self.target, (NOW.timestamp(), NOW.timestamp()))
            before = self.target.read_text(encoding="utf-8")
            self.assertEqual(self.poll({**CLEAR, "server_time": at(89)}, NOW + dt.timedelta(seconds=89)), 1, copy)
            self.assertEqual(self.target.read_text(encoding="utf-8"), before)
            self.assertEqual(self.poll({**CLEAR, "server_time": at(90)}, NOW + dt.timedelta(seconds=90)), 0, copy)

    def test_a_damaged_copy_with_a_future_date_waits_90_seconds_not_for_ever(self):
        self.target.parent.mkdir(parents=True)
        self.target.write_text("damaged", encoding="utf-8")
        later = NOW.timestamp() + 86_400
        os.utime(self.target, (later, later))
        for seconds, code in ((0, 1), (89, 1), (90, 0)):
            when = NOW + dt.timedelta(seconds=seconds)
            self.assertEqual(self.poll({**CLEAR, "server_time": when.isoformat().replace("+00:00", "Z")}, when), code, seconds)

    def test_corrupt_hub_state_is_a_stop(self):
        self.poll({**CLEAR, "corrupt": True})
        self.assertTrue(self.blocked())

    def test_untrusted_answers_never_release_a_stop(self):
        self.poll(STOPPED)
        before = self.target.read_text(encoding="utf-8")
        bad = [None, {}, [], "x", {"stopped": False}, {**CLEAR, "corrupt": None}, {**CLEAR, "stopped": 0}, {**CLEAR, "stopped": "false"},
               {**CLEAR, "server_time": None}, {**CLEAR, "server_time": "2026-12-19T23:50:00Z"}, {**CLEAR, "server_time": "2026-12-20T00:10:00Z"},
               *({**CLEAR, "server_time": t} for t in (int(NOW.timestamp() * 1000), "2026-12-20", "2026-12-20T08:00:00", "2026-12-20 00:00:00Z", True,
                                                          "2026-12-20T08:00:00+08:00", "2026-12-20T00:00:00+00:60", "2026-12-20T00:00:00+99:99", "2026-13-20T00:00:00Z"))]
        for body in bad:
            self.assertEqual(self.poll(body), 1, body)
            self.assertEqual(self.target.read_text(encoding="utf-8"), before, body)
        self.assertTrue(self.blocked())

    def test_long_stop_does_not_lapse_while_the_hub_still_says_stopped(self):
        for day in range(0, 10):
            self.poll(STOPPED, NOW + dt.timedelta(days=day))
        self.assertTrue(self.blocked(NOW + dt.timedelta(days=9, hours=1)))

    def test_a_copied_stop_never_ends_by_itself(self):
        for expiry in (None, "2026-12-20T01:00:00.000Z", "2026-12-19T00:00:00Z", "garbage", 0):
            self.poll({**STOPPED, "effective_expiry": expiry})
            for later in (dt.timedelta(minutes=61), dt.timedelta(days=8), dt.timedelta(days=60)):
                self.assertTrue(self.blocked(NOW + later), (expiry, later))
            after = NOW + dt.timedelta(days=60)
            self.assertEqual(self.poll({**CLEAR, "server_time": after.isoformat().replace("+00:00", "Z")}, after), 0)
            self.assertFalse(self.blocked(after))

    def test_an_end_time_inside_an_active_copy_is_ignored(self):
        self.poll(STOPPED)
        cache = json.loads(self.target.read_text(encoding="utf-8"))
        cache["estop"]["expires_at"] = "2026-12-20T09:00:00+08:00"
        cache["estop"]["integrity"]["value"] = hardstops.compute_estop_digest(cache["estop"])
        self.target.write_text(json.dumps(cache), encoding="utf-8")
        self.assertTrue(self.blocked(NOW + dt.timedelta(days=30)))

    def test_never_touches_a_stop_set_on_this_pc(self):
        state = self.target.parent / "stop-all-agents.json"
        state.parent.mkdir(parents=True)
        self.estop.write_text("local stop", encoding="utf-8")
        state.write_text('{"active": true}', encoding="utf-8")
        self.poll(STOPPED)
        self.assertEqual(self.poll(LATER_CLEAR, LATER), 0)
        self.assertEqual(self.estop.read_text(encoding="utf-8"), "local stop")
        self.assertEqual(state.read_text(encoding="utf-8"), '{"active": true}')
        self.assertTrue(self.blocked())

    def test_damaged_copy_blocks_until_the_next_good_answer(self):
        self.poll(STOPPED)
        good = json.loads(self.target.read_text(encoding="utf-8"))
        released = json.loads(json.dumps(good))
        released["estop"]["active"] = False
        for text in ("", "{", "[]", "null", "5", json.dumps(released), json.dumps({"estop": None}), json.dumps({"last_success_at": good["last_success_at"]}),
                     json.dumps({**good, "estop": {"active": False}}), json.dumps({**good, "estop": []})):
            self.target.write_text(text, encoding="utf-8")
            self.assertTrue(self.blocked(), text)
            os.utime(self.target, (NOW.timestamp(), NOW.timestamp()))
            self.assertEqual(self.poll(CLEAR), 1, text)  # it may have held a stop, so wait as for one
            self.assertEqual(self.target.read_text(encoding="utf-8"), text)
        self.assertEqual(self.poll(LATER_CLEAR, LATER), 0)
        self.assertFalse(self.blocked(LATER))

    def test_repeated_fields_are_refused(self):
        with self.assertRaises(ValueError):
            json.loads('{"stopped": true, "stopped": false}', object_pairs_hook=mirror._unique)

    def test_odd_content_blocks_in_every_reader(self):
        self.poll(CLEAR)
        good = self.target.read_text(encoding="utf-8")
        copy = json.loads(good)
        extra = lambda value: good[:-1].encode() + b', "x": ' + value + b"}"
        odd = [extra(b"NaN"), extra(b"Infinity"), extra(b'"\xff"'), extra(b"9" * 5000), extra(b"[" * 3000 + b"]" * 3000), extra(b'"' + b"a" * 9000 + b'"')]
        for time in ("22/12/2026", "22 Dec 2026", "2026-1-2", "2026-13-01T00:00:00Z", "2026-02-30T00:00:00Z", "0099-01-01T00:00:00Z",
                     "\ufeff2026-12-20T00:00:00Z", "2026-12-20T00:00:00Z\n", "2026-12-20T00:00:00Z\x85", "\uff12026-12-20T00:00:00Z", None, 5, True):
            odd.append(json.dumps({**copy, "last_success_at": time}).encode())
        for data in odd:
            self.target.write_bytes(data)
            self.assertTrue(self.blocked(), data[:80])
        self.target.write_bytes(b"\xef\xbb\xbf" + good.encode())
        self.assertFalse(self.blocked(), "a byte order mark is fine")

    @unittest.skipIf(os.name == "nt", "links need extra rights on Windows")
    def test_a_link_to_nowhere_blocks(self):
        self.target.parent.mkdir(parents=True)
        self.target.symlink_to(self.dir / "nowhere")
        self.assertTrue(self.blocked())

    def test_plain_http_address_is_refused(self):
        self.assertEqual(mirror.main("http://hub.invalid", self.target, now=NOW), 1)
        self.assertFalse(self.target.exists())

    def receipt(self):
        return json.loads(self.target.with_name(self.target.name + ".attempt.json").read_text(encoding="utf-8"))

    def test_read_only_child_serializes_only_minimal_status(self):
        extra = {"unused": "SYNTHETIC_NOT_FOR_OUTPUT", "reason": {"nested": "SYNTHETIC_VALUE"}}
        payload = mirror._status_payload({**STOPPED, **extra, "server_time": "SYNTHETIC_INVALID_TIME"})
        self.assertEqual(json.loads(payload), {"stopped": True, "corrupt": False, "server_time": None})
        self.assertNotIn(b"SYNTHETIC", payload)
        self.assertIsNotNone(mirror.build_cache(json.loads(payload), NOW)["estop"])
        payload = mirror._status_payload({**CLEAR, **extra})
        self.assertEqual(json.loads(payload), {"stopped": False, "corrupt": False, "server_time": CLEAR["server_time"]})
        self.assertNotIn(b"SYNTHETIC", payload)

    def test_child_malformed_clear_never_becomes_clear(self):
        for bad in (
            {**CLEAR, "stopped": 0}, {**CLEAR, "stopped": "false"},
            {**CLEAR, "corrupt": 0}, {**CLEAR, "corrupt": "false"},
            {**CLEAR, "server_time": "2026-02-30T00:00:00Z"},
            {**CLEAR, "server_time": "x" * 4096},
            {**CLEAR, "server_time": {"nested": "SYNTHETIC"}},
        ):
            normalized = json.loads(mirror._status_payload(bad))
            with self.assertRaises(ValueError):
                mirror.build_cache(normalized, NOW)
        with self.assertRaises(ValueError):
            mirror._status_payload(["SYNTHETIC"])
        with self.assertRaises(ValueError):
            mirror._status_payload(json.loads('{"stopped":true,"stopped":false}', object_pairs_hook=mirror._unique))
        # A true stop (or corrupt flag) survives missing or malformed other fields and time.
        for body in ({"stopped": True, "corrupt": {}, "server_time": {}}, {"stopped": [], "corrupt": True}):
            normalized = json.loads(mirror._status_payload(body))
            self.assertIsNotNone(mirror.build_cache(normalized, NOW)["estop"])


    def test_scheduled_timeout_preserves_stopped_cache(self):
        self.poll(STOPPED)
        before = self.target.read_bytes()
        def hung(_):
            raise subprocess.TimeoutExpired("synthetic", 0.01)
        self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=hung), 1)
        self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual(self.receipt()["outcome"], "timeout")
        self.assertEqual(self.receipt()["stage"], "fetch")

    def test_network_fetch_worker_has_absolute_timeout(self):
        failure = subprocess.TimeoutExpired("synthetic", 0.01)
        with mock.patch.object(mirror.subprocess, "run", side_effect=failure) as launch:
            with self.assertRaises(subprocess.TimeoutExpired):
                mirror.bounded_fetch("https://hub.invalid", deadline_s=0.01)
            self.assertEqual(launch.call_args.kwargs["timeout"], 0.01)
            self.assertIs(launch.call_args.kwargs["stdin"], subprocess.DEVNULL)
            self.assertIn("--fetch-json", launch.call_args.args[0])
            self.assertNotIn(str(self.target), launch.call_args.args[0])

    def test_actual_offline_subprocess_timeout_is_reaped(self):
        self.poll(STOPPED)
        before = self.target.read_bytes()
        real_run = subprocess.run
        def sleeping_child(_args, **kwargs):
            # Inject an offline process that never reaches a network call or cache.
            return real_run([sys.executable, "-c", "import time; time.sleep(5)"], **kwargs)
        with mock.patch.object(mirror.subprocess, "run", side_effect=sleeping_child):
            self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target,
                fetcher=lambda url: mirror.bounded_fetch(url, deadline_s=0.1)), 1)
        self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual(self.receipt()["outcome"], "timeout")
        self.assertEqual(self.receipt()["error_kind"], "TimeoutExpired")

    @staticmethod
    def child(code, stdout=b""):
        return subprocess.CompletedProcess(["synthetic"], code, stdout=stdout)

    def test_scheduled_dns_failure_preserves_stopped_cache(self):
        self.poll(STOPPED)
        before = self.target.read_bytes()
        with mock.patch.object(mirror.subprocess, "run", return_value=self.child(mirror.FETCH_FAILED)), \
                mock.patch.object(mirror, "fetch", side_effect=AssertionError("must not fetch twice")):
            self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target), 1)
        self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual(self.receipt()["stage"], "fetch")
        self.assertEqual(self.receipt()["outcome"], "failed")

    def test_scheduled_locked_cache_preserved(self):
        self.poll(STOPPED)
        before = self.target.read_bytes()
        orig = mirror.os.replace
        def locked(a, b):
            if pathlib.Path(b) == self.target:
                raise PermissionError("synthetic file lock")
            return orig(a, b)
        with mock.patch.object(mirror.os, "replace", side_effect=locked):
            self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: LATER_CLEAR,
                                              utcnow=lambda: LATER), 1)
        self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual(self.receipt()["stage"], "commit")
        self.assertEqual(self.receipt()["outcome"], "failed")

    def test_scheduled_overlap_leaves_a_clear_and_the_receipt_to_the_other_run(self):
        self.poll(STOPPED)
        before = self.target.read_bytes()
        with mirror._writer_lock(self.target):
            self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: LATER_CLEAR,
                                                utcnow=lambda: LATER), 2)
            self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=fail), 1)
        self.assertEqual(self.target.read_bytes(), before)
        self.assertFalse(self.target.with_name(self.target.name + ".attempt.json").exists())

    def test_scheduled_overlap_still_copies_a_stop(self):
        for body in (STOPPED, {**CLEAR, "corrupt": True}):
            self.target.unlink(missing_ok=True)
            with mirror._writer_lock(self.target):
                self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: body,
                                                    utcnow=lambda: NOW), 0)
            self.assertTrue(self.blocked())
        self.assertFalse(self.target.with_name(self.target.name + ".attempt.json").exists())

    def test_a_clear_in_hand_never_replaces_a_stop_copied_meanwhile(self):
        self.assertEqual(self.poll(CLEAR), 0)
        real, inner = mirror.last_stop_ms, []

        def overlap(target, now):
            found = real(target, now)
            if not inner:  # just after the lock holder looked for an earlier stop, another run copies one
                inner.append(1)
                inner.append(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: STOPPED,
                                                utcnow=lambda: NOW))
            return found
        with mock.patch.object(mirror, "last_stop_ms", side_effect=overlap):
            self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: CLEAR,
                                                utcnow=lambda: NOW), 1)
        self.assertEqual(inner[1], 0)
        self.assertTrue(self.blocked())

    def test_scheduled_only_fresh_valid_clear_commits(self):
        self.poll(STOPPED)
        before = self.target.read_bytes()
        self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: CLEAR,
                                          utcnow=lambda: NOW), 1)
        self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual(self.receipt()["stage"], "validate")
        self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: LATER_CLEAR,
                                          utcnow=lambda: LATER), 0)
        self.assertEqual(self.receipt()["outcome"], "success")
        self.assertFalse(self.blocked(LATER))

    def test_scheduled_elapsed_deadline_aborts_commit(self):
        self.poll(STOPPED)
        before = self.target.read_bytes()
        clock = mock.Mock(side_effect=[0, mirror.ATTEMPT_DEADLINE_S, mirror.ATTEMPT_DEADLINE_S])
        self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: LATER_CLEAR,
                                          utcnow=lambda: LATER, clock=clock), 1)
        self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual(self.receipt()["outcome"], "timeout")

    def test_scheduled_late_stop_is_still_copied(self):
        for body in (STOPPED, {"stopped": None, "corrupt": True, "server_time": None}):
            self.poll(CLEAR)
            self.assertFalse(self.blocked())
            ticks = iter([0])
            clock = lambda: next(ticks, mirror.ATTEMPT_DEADLINE_S + 1)
            self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: body,
                                                utcnow=lambda: NOW, clock=clock), 0)
            self.assertTrue(self.blocked())
            self.assertEqual(self.receipt()["outcome"], "success")
            self.target.unlink()

    def test_attempt_fence_and_exact_committed_digest(self):
        self.poll(STOPPED)
        before = self.target.read_bytes()
        def inspect_then_answer(_):
            self.assertEqual(self.target.read_bytes(), before)
            self.assertEqual(self.receipt()["outcome"], "in_progress")
            self.assertIsNone(self.receipt()["cache_sha256"])
            return LATER_CLEAR
        self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target,
                         fetcher=inspect_then_answer, utcnow=lambda: LATER), 0)
        self.assertEqual(self.receipt()["cache_sha256"], hashlib.sha256(self.target.read_bytes()).hexdigest())
        self.assertEqual(self.receipt()["outcome"], "success")

    def assert_stop_only(self, rc_stop, now=LATER):
        """With a lock or receipt fault in place: a clear is refused and a stop still lands."""
        self.poll(STOPPED)
        before = self.target.read_bytes()
        self.assertNotEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: LATER_CLEAR,
                                               utcnow=lambda: now), 0)
        self.assertEqual(self.target.read_bytes(), before)
        for body in (STOPPED, {"stopped": None, "corrupt": True, "server_time": None}):
            self.target.unlink()
            self.assertFalse(self.blocked(now))
            self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: body,
                                                utcnow=lambda: now), rc_stop)
            self.assertTrue(self.blocked(now))

    def test_preattempt_fence_failure_copies_a_stop_but_refuses_a_clear(self):
        self.target.parent.mkdir(parents=True, exist_ok=True)
        self.target.with_name(self.target.name + ".attempt.json").mkdir()
        self.assert_stop_only(rc_stop=1)

    def test_one_failed_fence_still_refuses_the_clear(self):
        self.poll(STOPPED)
        before = self.target.read_bytes()
        orig, calls = mirror.write_cache, []
        def first_fails(target, data, **kwargs):
            calls.append(target)
            if len(calls) == 1:
                raise PermissionError("synthetic fence failure")
            return orig(target, data, **kwargs)
        with mock.patch.object(mirror, "write_cache", side_effect=first_fails):
            self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: LATER_CLEAR,
                                                utcnow=lambda: LATER), 1)
        self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual(self.receipt()["outcome"], "failed")

    def test_lock_file_fault_copies_a_stop_but_refuses_a_clear(self):
        self.target.parent.mkdir(parents=True, exist_ok=True)
        self.target.with_name(self.target.name + ".lock").mkdir()
        self.assert_stop_only(rc_stop=0)

    @unittest.skipIf(os.name == "nt", "flock is POSIX-only")
    def test_lock_call_fault_is_not_another_run(self):
        import fcntl
        with mock.patch.object(fcntl, "flock", side_effect=OSError(errno.ENOLCK, "synthetic")):
            self.assert_stop_only(rc_stop=0)

    @unittest.skipIf(os.name == "nt", "stands in for the Windows lock call")
    def test_windows_lock_errors_tell_another_run_from_a_fault(self):
        for code, wanted in ((errno.EACCES, mirror._AlreadyRunning), (errno.EDEADLK, mirror._AlreadyRunning),
                             (errno.EIO, OSError)):
            fake = mock.Mock(LK_NBLCK=1, LK_UNLCK=2)
            fake.locking.side_effect = OSError(code, "synthetic")
            fake_os = mock.Mock(wraps=os, name="os")
            fake_os.name = "nt"
            with mock.patch.dict(sys.modules, {"msvcrt": fake}), mock.patch.object(mirror, "os", fake_os):
                with self.assertRaises(wanted):
                    with mirror._writer_lock(self.target):
                        self.fail("must not get the lock")

    def test_slow_stop_within_the_task_limit_is_copied(self):
        def slow_child(seconds):
            def run(args, **kwargs):
                if seconds > kwargs["timeout"]:
                    raise subprocess.TimeoutExpired("synthetic", kwargs["timeout"])
                return subprocess.CompletedProcess(args, 0, stdout=mirror._status_payload(STOPPED))
            return run
        for seconds in (18, 60, 115):
            with mock.patch.object(mirror.subprocess, "run", side_effect=slow_child(seconds)):
                self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, utcnow=lambda: NOW), 0)
            self.assertTrue(self.blocked())
            self.target.unlink()
        installer = (HERE / "install-estop-hub-mirror.ps1").read_text(encoding="utf-8")
        limit = int(re.search(r"-ExecutionTimeLimit \(New-TimeSpan -Minutes (\d+)\)", installer).group(1)) * 60
        self.assertLessEqual(mirror.FETCH_DEADLINE_S, limit - 45)  # room to write before the scheduler ends the task

    def test_stop_is_fetched_here_when_the_child_crashes(self):
        for child in (self.child(0xC0000142), self.child(-11), self.child(1), self.child(0), self.child(0, b"{"),
                      self.child(0, b" " * 513), self.child(0, b"\xff")):
            with mock.patch.object(mirror.subprocess, "run", return_value=child), \
                    mock.patch.object(mirror, "fetch", return_value=STOPPED):
                self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, utcnow=lambda: NOW), 0)
            self.assertTrue(self.blocked())
            self.target.unlink()

    def test_fetch_here_keeps_to_the_time_left(self):
        began = mirror.time.monotonic()
        release = threading.Event()
        self.addCleanup(release.set)
        with mock.patch.object(mirror.subprocess, "run", return_value=self.child(1)), \
                mock.patch.object(mirror, "fetch", side_effect=lambda _url: release.wait(20)):
            with self.assertRaises(TimeoutError):
                mirror.bounded_fetch("https://hub.invalid", deadline_s=0.2)
        self.assertLess(mirror.time.monotonic() - began, 5)

    def test_late_clear_after_a_child_crash_is_refused(self):
        self.poll(STOPPED)
        before, tick = self.target.read_bytes(), [0.0]
        def slow_fetch(_url):
            tick[0] = mirror.ATTEMPT_DEADLINE_S
            return LATER_CLEAR
        with mock.patch.object(mirror.subprocess, "run", return_value=self.child(1)), \
                mock.patch.object(mirror, "fetch", side_effect=slow_fetch):
            self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, utcnow=lambda: LATER,
                                                clock=lambda: tick[0]), 1)
        self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual(self.receipt()["outcome"], "timeout")

    def test_real_child_reports_a_failed_fetch_with_its_own_code(self):
        # A plain http address is refused before any network use.
        done = subprocess.run([sys.executable, "-B", str(HERE / "estop_hub_mirror.py"), "--fetch-json", "http://hub.invalid"],
                              capture_output=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (mirror.FETCH_FAILED, b"", b""))

    def test_fsync_fault_copies_a_stop_but_refuses_a_clear(self):
        with mock.patch.object(mirror.os, "fsync", side_effect=OSError(errno.EIO, "synthetic")):
            self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: STOPPED,
                                                utcnow=lambda: NOW), 1)
            self.assertTrue(self.blocked())
            before = self.target.read_bytes()
            self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: LATER_CLEAR,
                                                utcnow=lambda: LATER), 1)
            with self.assertRaises(OSError):
                mirror.write_cache(self.target, {"estop": None})
        self.assertEqual(self.target.read_bytes(), before)

    def test_stop_is_fetched_here_when_the_child_cannot_start(self):
        with mock.patch.object(mirror.subprocess, "run", side_effect=OSError("synthetic")), \
                mock.patch.object(mirror, "fetch", return_value=STOPPED):
            self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, utcnow=lambda: NOW), 0)
        self.assertTrue(self.blocked())

    def test_crash_before_final_receipt_holds_newly_committed_clear(self):
        self.poll(STOPPED)
        orig = mirror.write_cache
        path = self.target.with_name(self.target.name + ".attempt.json")
        def crash(target, data, **kwargs):
            if target == path and data.get("outcome") == "success":
                raise PermissionError("synthetic final receipt failure")
            return orig(target, data, **kwargs)
        with mock.patch.object(mirror, "write_cache", side_effect=crash):
            self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: LATER_CLEAR, utcnow=lambda: LATER), 1)
        self.assertIsNone(json.loads(self.target.read_text())["estop"])
        self.assertEqual(self.receipt()["outcome"], "in_progress")
        self.assertIsNone(self.receipt()["cache_sha256"])

    def test_failed_refresh_invalidates_previous_success(self):
        self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: CLEAR, utcnow=lambda: NOW), 0)
        old = self.target.read_bytes()
        self.assertEqual(self.receipt()["outcome"], "success")
        self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=fail, utcnow=lambda: NOW), 1)
        self.assertEqual(self.target.read_bytes(), old)
        self.assertEqual(self.receipt()["outcome"], "failed")
        self.assertIsNone(self.receipt()["cache_sha256"])

    @unittest.skipIf(os.name == "nt", "links need extra rights on Windows")
    def test_writer_lock_rejects_symlink_without_touching_target(self):
        self.target.parent.mkdir(parents=True, exist_ok=True)
        sentinel = self.dir / "sentinel"
        sentinel.write_bytes(b"keep")
        lock = self.target.with_name(self.target.name + ".lock")
        lock.symlink_to(sentinel)
        self.assert_stop_only(rc_stop=0)
        self.assertEqual(sentinel.read_bytes(), b"keep")

    @unittest.skipIf(os.name == "nt", "FIFOs are POSIX-only")
    def test_writer_lock_rejects_fifo_without_blocking(self):
        self.target.parent.mkdir(parents=True, exist_ok=True)
        lock = self.target.with_name(self.target.name + ".lock")
        os.mkfifo(lock)
        self.assert_stop_only(rc_stop=0)

    @unittest.skipIf(os.name == "nt", "links need extra rights on Windows")
    def test_write_cache_ignores_predictable_pid_temp_symlink(self):
        self.target.parent.mkdir(parents=True, exist_ok=True)
        victim = self.dir / "victim"
        victim.write_bytes(b"untouched")
        planted = self.target.with_name(f"{self.target.name}.tmp-{os.getpid()}")
        planted.symlink_to(victim)
        digest = mirror.write_cache(self.target, {"estop": None})
        self.assertEqual(victim.read_bytes(), b"untouched")
        self.assertFalse(self.target.is_symlink())
        self.assertEqual(digest, hashlib.sha256(self.target.read_bytes()).hexdigest())

    def test_write_cache_fsyncs_before_atomic_replace(self):
        events = []
        orig_fsync = mirror.os.fsync
        orig_replace = mirror.os.replace
        def track_fsync(fd):
            events.append("fsync")
            return orig_fsync(fd)
        def track_replace(src, dst):
            events.append("replace")
            return orig_replace(src, dst)
        with mock.patch.object(mirror.os, "fsync", side_effect=track_fsync), \
                mock.patch.object(mirror.os, "replace", side_effect=track_replace):
            digest = mirror.write_cache(self.target, {"estop": None})
        self.assertEqual(events, ["fsync", "replace"])
        self.assertEqual(digest, hashlib.sha256(self.target.read_bytes()).hexdigest())

    def test_elapsed_deadline_does_not_clamp_target_mtime(self):
        self.target.parent.mkdir(parents=True, exist_ok=True)
        self.target.write_text("damaged", encoding="utf-8")
        future = NOW.timestamp() + 86_400
        os.utime(self.target, (future, future))
        before_mtime = self.target.lstat().st_mtime
        clock = mock.Mock(side_effect=[0, mirror.ATTEMPT_DEADLINE_S, mirror.ATTEMPT_DEADLINE_S])
        self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: LATER_CLEAR,
                                            utcnow=lambda: NOW, clock=clock), 1)
        self.assertEqual(self.target.lstat().st_mtime, before_mtime)
        self.assertEqual(self.receipt()["outcome"], "timeout")

    def test_deadline_elapsed_during_validation_aborts_commit(self):
        self.poll(STOPPED)
        before = self.target.read_bytes()
        now_clock = [0.0]
        orig_last_stop = mirror.last_stop_ms
        def slow_last_stop(target, now):
            result = orig_last_stop(target, now)
            now_clock[0] = mirror.ATTEMPT_DEADLINE_S
            return result
        with mock.patch.object(mirror, "last_stop_ms", side_effect=slow_last_stop):
            self.assertEqual(mirror.run_attempt(
                "https://hub.invalid", self.target, fetcher=lambda _: LATER_CLEAR,
                utcnow=lambda: LATER, clock=lambda: now_clock[0]), 1)
        self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual(self.receipt()["outcome"], "timeout")
        self.assertEqual(self.receipt()["stage"], "validate")
        self.assertIsNone(self.receipt()["cache_sha256"])

    def test_deadline_elapsed_during_fsync_aborts_replace(self):
        self.poll(STOPPED)
        before = self.target.read_bytes()
        clock_calls = [0]
        now_clock = [29.0]
        def fake_clock():
            clock_calls[0] += 1
            return 0.0 if clock_calls[0] == 1 else now_clock[0]
        orig_fsync = mirror.os.fsync
        fsync_calls = [0]
        def slow_fsync(fd):
            fsync_calls[0] += 1
            result = orig_fsync(fd)
            if fsync_calls[0] == 2:  # 1st is in_progress receipt, 2nd is target cache
                now_clock[0] = 31.0
            return result
        with mock.patch.object(mirror.os, "fsync", side_effect=slow_fsync):
            self.assertEqual(mirror.run_attempt(
                "https://hub.invalid", self.target, fetcher=lambda _: LATER_CLEAR,
                utcnow=lambda: LATER, clock=fake_clock), 1)
        self.assertEqual(fsync_calls[0], 3)  # in_progress, target cache, timeout receipt
        self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual(self.receipt()["outcome"], "timeout")
        self.assertEqual(self.receipt()["stage"], "commit")
        self.assertEqual(self.receipt()["error_kind"], "TimeoutError")
        self.assertIsNone(self.receipt()["cache_sha256"])
        self.assertEqual(
            sorted(p.name for p in self.target.parent.iterdir()),
            sorted([self.target.name, f"{self.target.name}.lock", f"{self.target.name}.attempt.json"]),
        )

    def test_duration_ms_clamped_non_negative(self):
        clock = mock.Mock(side_effect=[10.0, 9.0, 8.0, 7.0, 6.0])
        self.assertEqual(mirror.run_attempt("https://hub.invalid", self.target, fetcher=lambda _: CLEAR,
                                            utcnow=lambda: NOW, clock=clock), 0)
        self.assertEqual(self.receipt()["duration_ms"], 0)

    @unittest.skipIf(os.name == "nt", "links need extra rights on Windows")
    def test_last_stop_ms_does_not_utime_symlink_target(self):
        self.target.parent.mkdir(parents=True, exist_ok=True)
        victim = self.dir / "victim"
        victim.write_text("keep", encoding="utf-8")
        future = NOW.timestamp() + 86_400
        os.utime(victim, (future, future))
        self.target.symlink_to(victim)
        os.utime(self.target, (future, future), follow_symlinks=False)
        self.assertEqual(mirror.last_stop_ms(self.target, NOW), int(NOW.timestamp() * 1000))
        self.assertEqual(int(victim.lstat().st_mtime), int(future))

    def test_installer_status_url_pattern_rejects_trailing_newline(self):
        installer = (HERE / "install-estop-hub-mirror.ps1").read_text(encoding="utf-8")
        self.assertIn(r"ValidatePattern('^https://[A-Za-z0-9./-]+\z')", installer)

    def test_no_temporary_files_are_left(self):
        self.poll(STOPPED)
        self.assertEqual([p.name for p in self.target.parent.iterdir()], [self.target.name])


if __name__ == "__main__":
    unittest.main()
