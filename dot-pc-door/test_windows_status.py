import ctypes
import unittest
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

    def test_success(self):
        observed, wait = self.observe(self.api())
        self.assertEqual(observed, ["uptime hours: 1.0", "cpu load %: 60.0", "memory free GB: 4.0 of 32.0"])
        wait.assert_called_once_with(0.12)

    def test_cpu_failure_keeps_memory(self):
        observed, wait = self.observe(self.api(have_cpu=False))
        self.assertIn("cpu load %: unavailable (native metric failed)", observed)
        self.assertIn("memory free GB: 4.0 of 32.0", observed)
        wait.assert_not_called()

    def test_multi_group_cpu_is_never_reported_as_system_wide(self):
        api = self.api(groups=2)
        api.GetSystemTimes = lambda *_: self.fail("must not sample one group")
        observed, wait = self.observe(api)
        self.assertEqual(observed, ["uptime hours: 1.0",
                                    "cpu load %: unavailable (native metric failed)",
                                    "memory free GB: 4.0 of 32.0"])
        wait.assert_not_called()

    def test_memory_failure_keeps_cpu(self):
        observed, _ = self.observe(self.api(have_memory=False))
        self.assertIn("cpu load %: 60.0", observed)
        self.assertIn("memory free GB: unavailable (native metric failed)", observed)

    def test_loader_failure_is_sanitised(self):
        with patch.object(ctypes, "WinDLL", side_effect=OSError("not for display"), create=True):
            self.assertEqual(server._windows_status_lines(), [
                "uptime hours: unavailable (native API unavailable)",
                "cpu load %: unavailable (native API unavailable)",
                "memory free GB: unavailable (native API unavailable)",
            ])


if __name__ == "__main__":
    unittest.main()
