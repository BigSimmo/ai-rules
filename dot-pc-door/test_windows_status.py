import ctypes
import pathlib
import tempfile
import threading
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

import server


class NativeWindowsStatusTest(unittest.TestCase):
    def api(self, *, have_cpu=True, have_memory=True, groups=1):
        counts = iter(((10, 20, 10), (30, 60, 20)))

        def cpu(*outputs):
            if not have_cpu:
                return 0
            for pointer, value in zip(outputs, next(counts)):
                pointer._obj.low = value
            return 1

        def memory(output):
            data = output._obj
            assert ctypes.sizeof(data) == 64
            assert data.length == 64
            data.total = 32 * 1024 ** 3
            data.available = 4 * 1024 ** 3
            return int(have_memory)

        return SimpleNamespace(GetTickCount64=lambda: 3600000, GetSystemTimes=cpu,
                               GlobalMemoryStatusEx=memory,
                               GetActiveProcessorGroupCount=lambda: groups)

    def observe(self, api):
        with patch.object(ctypes, "WinDLL", return_value=api, create=True), \
             patch.object(server.time, "sleep") as wait, \
             patch.object(server.subprocess, "run", side_effect=AssertionError("no shell")):
            result = server._windows_status_lines()
        return result, wait

    def door(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        return server.Door("t" * 48, root / "state", estop_path=str(root / "no-estop.json"))

    def test_native_structs_match_windows_layout(self):
        self.assertEqual(ctypes.sizeof(server._WindowsFileTime), 8)
        self.assertEqual(ctypes.alignment(server._WindowsFileTime), 4)
        memory = server._WindowsMemoryStatus
        self.assertEqual(ctypes.sizeof(memory), 64)
        self.assertEqual(memory.length.offset, 0)
        self.assertEqual(memory.load.offset, 4)
        self.assertEqual(memory.total.offset, 8)
        self.assertEqual(memory.available.offset, 16)
        self.assertEqual(memory.extended_available.offset, 56)

    def test_sample_window_and_timeout_stay_bounded(self):
        self.assertGreater(server._CPU_SAMPLE_SECONDS, 0)
        self.assertLessEqual(server._CPU_SAMPLE_SECONDS, 0.25)
        self.assertLessEqual(server._METRIC_TIMEOUT_SECONDS, server._MAX_METRIC_TIMEOUT_SECONDS)
        self.assertGreater(server._timeout_seconds(server._CPU_SAMPLE_SECONDS), server._CPU_SAMPLE_SECONDS)
        self.assertLessEqual(server._timeout_seconds(30), server._MAX_METRIC_TIMEOUT_SECONDS)

    def test_success(self):
        observed, wait = self.observe(self.api())
        self.assertEqual(observed, ["uptime hours: 1.0", "cpu load %: 60.0", "memory free GB: 4.0 of 32.0"])
        wait.assert_called_once_with(server._CPU_SAMPLE_SECONDS)

    def test_cpu_failure_keeps_memory(self):
        observed, wait = self.observe(self.api(have_cpu=False))
        self.assertEqual(observed, [
            "uptime hours: 1.0",
            "cpu load %: unavailable (native metric failed)",
            "memory free GB: 4.0 of 32.0",
        ])
        wait.assert_not_called()

    def test_cpu_winerror_is_numeric_only(self):
        error = {"code": 0}

        def set_last_error(code):
            error["code"] = int(code)

        def get_last_error():
            return error["code"]

        api = self.api()

        def fail(*_outputs):
            ctypes.set_last_error(5)
            return 0

        api.GetSystemTimes = fail
        with ExitStack() as stack:
            stack.enter_context(patch.object(ctypes, "set_last_error", set_last_error, create=True))
            stack.enter_context(patch.object(ctypes, "get_last_error", get_last_error, create=True))
            observed, wait = self.observe(api)
        self.assertEqual(observed, [
            "uptime hours: 1.0",
            "cpu load %: unavailable (native metric failed, winerror 5)",
            "memory free GB: 4.0 of 32.0",
        ])
        self.assertNotIn("GetSystemTimes", "\n".join(observed))
        wait.assert_not_called()

    def test_multi_group_cpu_is_never_reported_as_system_wide(self):
        api = self.api(groups=2)
        api.GetSystemTimes = lambda *_: self.fail("must not sample one group")
        observed, wait = self.observe(api)
        self.assertEqual(observed, ["uptime hours: 1.0",
                                    "cpu load %: unavailable (multiple processor groups)",
                                    "memory free GB: 4.0 of 32.0"])
        wait.assert_not_called()

    def test_processor_group_failure_does_not_sample_cpu(self):
        api = self.api(groups=0)
        api.GetSystemTimes = lambda *_: self.fail("must not sample one group")
        observed, wait = self.observe(api)
        self.assertEqual(observed[1], "cpu load %: unavailable (native metric failed)")
        self.assertEqual(observed[2], "memory free GB: 4.0 of 32.0")
        wait.assert_not_called()

    def test_flat_or_backwards_cpu_sample_is_invalid(self):
        api = self.api()
        samples = iter(((30, 60, 20), (10, 20, 10)))

        def cpu(*outputs):
            for pointer, value in zip(outputs, next(samples)):
                pointer._obj.low = value
            return 1

        api.GetSystemTimes = cpu
        observed, wait = self.observe(api)
        self.assertEqual(observed[0], "uptime hours: 1.0")
        self.assertEqual(observed[1], "cpu load %: unavailable (invalid sample)")
        self.assertEqual(observed[2], "memory free GB: 4.0 of 32.0")
        wait.assert_called_once_with(server._CPU_SAMPLE_SECONDS)

    def test_memory_failure_keeps_cpu(self):
        observed, _ = self.observe(self.api(have_memory=False))
        self.assertEqual(observed, [
            "uptime hours: 1.0",
            "cpu load %: 60.0",
            "memory free GB: unavailable (native metric failed)",
        ])

    def test_invalid_memory_keeps_cpu(self):
        api = self.api()

        def memory(output):
            data = output._obj
            data.total = 1024 ** 3
            data.available = 2 * 1024 ** 3
            return 1

        api.GlobalMemoryStatusEx = memory
        observed, _ = self.observe(api)
        self.assertEqual(observed[1], "cpu load %: 60.0")
        self.assertEqual(observed[2], "memory free GB: unavailable (invalid sample)")
        self.assertNotIn("invalid native", "\n".join(observed))

    def test_unexpected_error_stays_on_one_metric(self):
        api = self.api()

        def boom():
            raise RuntimeError(r"C:\Users\secret\hidden")

        api.GetTickCount64 = boom
        observed, _ = self.observe(api)
        text = "\n".join(observed)
        self.assertEqual(observed[0], "uptime hours: unavailable (native metric failed)")
        self.assertEqual(observed[1], "cpu load %: 60.0")
        self.assertEqual(observed[2], "memory free GB: 4.0 of 32.0")
        self.assertNotIn("secret", text)
        self.assertNotIn("RuntimeError", text)

    def test_argument_error_stays_on_one_metric(self):
        api = self.api()

        def bad():
            raise ctypes.ArgumentError("bad pointer secret")

        api.GetTickCount64 = bad
        observed, _ = self.observe(api)
        text = "\n".join(observed)
        self.assertEqual(observed[0], "uptime hours: unavailable (native metric failed)")
        self.assertIn("memory free GB: 4.0 of 32.0", observed)
        self.assertNotIn("pointer", text)
        self.assertNotIn("ArgumentError", text)

    def test_oversized_sample_window_is_refused(self):
        with patch.object(server, "_CPU_SAMPLE_SECONDS", 30):
            observed, wait = self.observe(self.api())
        self.assertEqual(observed[0], "uptime hours: 1.0")
        self.assertEqual(observed[1], "cpu load %: unavailable (native metric failed)")
        self.assertEqual(observed[2], "memory free GB: 4.0 of 32.0")
        wait.assert_not_called()

    def test_hung_metric_times_out_without_starting_another(self):
        release = threading.Event()
        started = threading.Event()
        calls = {"n": 0}

        def hang():
            calls["n"] += 1
            started.set()
            release.wait(2)
            return "9.9"

        def cleanup():
            release.set()
            slot = server._metric_slots["uptime hours"]
            if slot.acquire(timeout=2):
                slot.release()

        self.addCleanup(cleanup)
        api = self.api()
        api.GetTickCount64 = hang
        with patch.object(server, "_METRIC_TIMEOUT_SECONDS", 0.2), \
             patch.object(ctypes, "WinDLL", return_value=api, create=True), \
             patch.object(server.time, "sleep"), \
             patch.object(server.subprocess, "run", side_effect=AssertionError("no shell")):
            first = server._windows_status_lines()
            self.assertTrue(started.wait(1))
            second = server._windows_status_lines()
        text = "\n".join(first + second)
        self.assertEqual(first[0], "uptime hours: unavailable (timed out)")
        self.assertEqual(first[1], "cpu load %: 60.0")
        self.assertEqual(first[2], "memory free GB: 4.0 of 32.0")
        self.assertEqual(second[0], "uptime hours: unavailable (already running)")
        self.assertEqual(calls["n"], 1)
        self.assertNotIn("9.9", text)

    def test_loader_failure_is_sanitised(self):
        with patch.object(ctypes, "WinDLL", side_effect=OSError("not for display"), create=True):
            self.assertEqual(server._windows_status_lines(), [
                "uptime hours: unavailable (native API unavailable)",
                "cpu load %: unavailable (native API unavailable)",
                "memory free GB: unavailable (native API unavailable)",
            ])

    def test_loader_error_text_is_not_shown(self):
        with patch.object(ctypes, "WinDLL", side_effect=RuntimeError("token=secret"), create=True):
            lines = server._windows_status_lines()
        self.assertEqual(lines, [
            "uptime hours: unavailable (native API unavailable)",
            "cpu load %: unavailable (native API unavailable)",
            "memory free GB: unavailable (native API unavailable)",
        ])
        self.assertNotIn("secret", "\n".join(lines))

    def test_collector_bug_does_not_raise(self):
        with patch.object(server, "_collect_windows_status", side_effect=RuntimeError("secret-marker")):
            lines = server._windows_status_lines()
        self.assertEqual(lines, [
            "uptime hours: unavailable (native metric failed)",
            "cpu load %: unavailable (native metric failed)",
            "memory free GB: unavailable (native metric failed)",
        ])

    def test_pc_status_keeps_disk_when_native_loader_fails(self):
        door = self.door()
        with patch.object(server.platform, "system", return_value="Windows"), \
             patch.object(ctypes, "WinDLL", side_effect=OSError("hidden-loader"), create=True), \
             patch.object(server.subprocess, "run", side_effect=AssertionError("no shell")):
            text = door._t_pc_status({})
        self.assertIn("system disk free:", text)
        self.assertIn("memory free GB: unavailable (native API unavailable)", text)
        self.assertNotIn("hidden-loader", text)
        self.assertNotIn("cpu/memory: unavailable", text)

    def test_pc_status_keeps_disk_when_metrics_raise(self):
        door = self.door()
        with patch.object(server.platform, "system", return_value="Windows"), \
             patch.object(server, "_windows_status_lines", side_effect=RuntimeError("secret-marker")):
            text = door._t_pc_status({})
        self.assertIn("computer:", text)
        self.assertIn("system disk free:", text)
        self.assertIn("uptime hours: unavailable (native metric failed)", text)
        self.assertIn("cpu load %: unavailable (native metric failed)", text)
        self.assertIn("memory free GB: unavailable (native metric failed)", text)
        self.assertNotIn("secret-marker", text)

    def test_pc_status_skips_native_metrics_off_windows(self):
        door = self.door()
        with patch.object(server.platform, "system", return_value="Linux"), \
             patch.object(server, "_windows_status_lines") as native:
            text = door._t_pc_status({})
        native.assert_not_called()
        self.assertIn("system disk free:", text)
        self.assertNotIn("uptime hours:", text)


if __name__ == "__main__":
    unittest.main()
