import json
import os
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock

import sweep_alert

T0 = 1_800_000_000.0


class SweepAlertTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name)
        self.beat, self.state = self.root / "beat", self.root / "made" / "state"
        self.sent, self.route_works = 0, True

    def send(self):
        self.sent += self.route_works
        return self.route_works

    def look(self, minutes):
        return sweep_alert.check(self.beat, self.state, self.send, now=lambda: T0 + minutes * 60)

    def finish_sweep(self, minutes):
        self.beat.write_text("1")
        os.utime(self.beat, (T0 + minutes * 60,) * 2)

    def test_one_alert_per_fault(self):
        self.finish_sweep(0)
        self.assertEqual([self.look(m) for m in (15, 45, 60, 75, 90, 1500)],
                         ["ok", "ok", "seen", "sent", "already sent", "already sent"])
        self.finish_sweep(1510)
        self.assertEqual([self.look(m) for m in (1515, 1560, 1575)], ["ok", "seen", "sent"])
        self.assertEqual(self.sent, 2)

    def test_a_sweep_that_finished_unseen_ends_the_fault(self):
        self.finish_sweep(0)
        self.assertEqual([self.look(m) for m in (60, 75)], ["seen", "sent"])
        self.finish_sweep(500)  # after a restart, then it stopped again before josh signed in
        self.assertEqual([self.look(m) for m in (560, 575, 590)], ["seen", "sent", "already sent"])
        self.assertEqual(self.sent, 2)

    def test_one_missed_look_still_alerts(self):
        self.finish_sweep(0)
        self.assertEqual([self.look(m) for m in (60, 90, 120)], ["seen", "sent", "already sent"])

    def test_a_missing_or_future_heartbeat_counts_as_old(self):
        self.assertEqual([self.look(m) for m in (0, 15)], ["seen", "sent"])
        self.state.unlink()
        self.finish_sweep(300)
        self.assertEqual([self.look(m) for m in (30, 45)], ["seen", "sent"])

    def test_waking_from_sleep_is_not_a_fault(self):
        self.finish_sweep(0)
        self.assertEqual([self.look(m) for m in (60, 600, 1200)], ["seen", "seen", "seen"])
        self.finish_sweep(1205)
        self.assertEqual(self.look(1215), "ok")
        self.assertEqual(self.sent, 0)

    def test_an_alert_that_did_not_go_out_is_tried_again(self):
        self.route_works = False
        self.assertEqual([self.look(m) for m in (0, 15, 30)], ["seen", "seen", "seen"])
        self.route_works = True
        self.assertEqual([self.look(m) for m in (45, 60)], ["sent", "already sent"])
        self.assertEqual(self.sent, 1)

    def test_notify_uses_the_route_and_reports_failure(self):
        script = self.root / "notify-josh.ps1"
        self.assertFalse(sweep_alert.notify(script, run=self.fail))
        script.write_text("")
        run = mock.Mock()
        for code, receipt, went in ((0, {"ok": True, "file": "a.md"}, True), (0, {"ok": True, "queued": True}, True),
                                    (0, {"ok": True}, False), (0, {"ok": False, "file": "a.md"}, False), (0, [], False),
                                    (1, {"ok": True, "file": "a.md"}, False)):
            run.return_value = mock.Mock(returncode=code, stdout=json.dumps(receipt).encode())
            self.assertEqual(sweep_alert.notify(script, run=run), went, (code, receipt))
        self.assertEqual(run.call_args.args[0][-3:], [str(script), "-Json", sweep_alert.MESSAGE])
        run.return_value = mock.Mock(returncode=0, stdout=b"")
        self.assertFalse(sweep_alert.notify(script, run=run))
        self.assertFalse(sweep_alert.notify(script, run=mock.Mock(side_effect=OSError)))

    @unittest.skipUnless(os.name == "nt", "needs Windows PowerShell")
    def test_setup_script_has_no_syntax_errors(self):
        script = pathlib.Path(__file__).with_name("setup-dot-account.ps1")
        parse = ("$e = $null; [void][Management.Automation.Language.Parser]::ParseFile($env:SETUP_SCRIPT, [ref]$null, [ref]$e); "
                 "$e | ForEach-Object { $_.ToString() }; exit $e.Count")
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", parse], capture_output=True, text=True,
                              env={**os.environ, "SETUP_SCRIPT": str(script)})
        self.assertEqual((done.returncode, done.stdout), (0, ""), done.stderr)


if __name__ == "__main__":
    unittest.main()
