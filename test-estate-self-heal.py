import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.estate_self_heal import CHECKS, diagnose, run


class EstateSelfHealTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.now = datetime(2026, 12, 4, tzinfo=timezone.utc)
        self.cloud = self.home / "cloud.json"
        (self.home / "run").mkdir()
        self.write(self.cloud, {"completed_utc": self.now.isoformat(), "cloud_health": {
            "overall": "Overall: OK", "exit_code": 0,
        }})
        self.snapshot = self.home / "logs" / "watchdog-v2-state.json"
        self.rows = [{"check": check, "status": "Healthy"} for check in CHECKS]
        self.watchdog()

    @staticmethod
    def write(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8-sig")

    def watchdog(self, **overrides):
        self.write(self.snapshot, {"observed_utc": self.now.isoformat(), "dry_run": False,
                                   "checks": self.rows, **overrides})

    def diagnose(self):
        return diagnose(self.home, self.cloud, self.now)

    def test_requires_fresh_live_sources(self):
        self.assertEqual(self.diagnose(), {})
        self.watchdog(dry_run=True)
        self.assertEqual(list(self.diagnose()), ["watchdog"])
        self.watchdog(observed_utc=(self.now - timedelta(minutes=16)).isoformat())
        self.cloud.touch()
        self.assertIn("watchdog", self.diagnose())
        self.write(self.cloud, {"completed_utc": (self.now + timedelta(minutes=1)).isoformat()})
        self.assertIn("cloud-snapshot", self.diagnose())

    def test_weekly_export_overdue_or_missing_is_reported(self):
        root = self.home / "cloudflare-export"
        now = datetime(2026, 12, 20, 4, tzinfo=timezone.utc)

        def finding():
            return diagnose(self.home, self.cloud, now, root).get("cloudflare-export")

        def made(days, suffix=""):
            stamp = (now - timedelta(days=days)).astimezone().strftime("%Y%m%d-%H%M")
            (root / (stamp + suffix)).mkdir(parents=True)

        self.assertIn("No completed run found", finding())
        made(9)
        made(1, ".partial1")
        self.assertIn("overdue. Last completed run", finding())
        first = finding()
        self.assertEqual(first, finding())
        made(7)
        self.assertIsNone(finding())
        self.assertNotIn("cloudflare-export", diagnose(self.home, self.cloud, now))

    def test_weekly_export_ignores_files_future_and_impossible_names(self):
        root = self.home / "cloudflare-export"
        root.mkdir()
        (root / "20261204-1000").write_text("a file, not a run")
        (root / "20261399-9999").mkdir()
        (root / "20271201-1000").mkdir()
        found = diagnose(self.home, self.cloud, self.now, root)
        self.assertIn("No completed run found", found["cloudflare-export"])

    def test_recovery_requires_later_healthy_check(self):
        self.write(self.home / "pc-control/watchdog/known-faults.json", {"faults": [{
            "id": "gateway-down", "check": "gateway",
        }]})
        ledger = self.home / "logs/self-heal-ledger.jsonl"
        event = {"observed_utc": self.now.isoformat(), "dry_run": False,
                 "report": "fixed", "items": ["gateway-down: requested start"]}
        self.write(ledger, event)
        self.assertEqual(self.diagnose(), {})
        event["observed_utc"] = (self.now - timedelta(minutes=1)).isoformat()
        self.write(ledger, event)
        self.assertIn("recovered/gateway", self.diagnose())
        self.rows[0]["status"] = "Down"
        self.watchdog(faults={"gateway-down": {"gave_up": True}})
        self.assertIn("retries ran out", self.diagnose()["gateway"])
        self.assertNotIn("recovered/gateway", self.diagnose())

    def test_cloud_diagnosis_only_exports_allowlisted_labels(self):
        self.write(self.cloud, {"completed_utc": self.now.isoformat(), "cloud_health": {
            "overall": "Overall: PROBLEM", "exit_code": 1,
            "problems": ["Supermemory MCP: synthetic secret", "synthetic work mail"],
        }})
        self.rows[-1]["alarm_text"] = "synthetic secret"
        self.watchdog()
        output = json.dumps(self.diagnose())
        self.assertIn("Cloud Supermemory connection", output)
        self.assertNotIn("synthetic", output)

    def test_alert_is_deduplicated_after_receipt(self):
        self.watchdog(dry_run=True)
        notices = []

        def notify(msg):
            notices.append(msg)
            return True

        run(self.home, self.cloud, self.now, notify)
        run(self.home, self.cloud, self.now, notify)
        self.assertEqual(len(notices), 1)
        self.watchdog()
        run(self.home, self.cloud, self.now, notify)
        self.watchdog(dry_run=True)
        run(self.home, self.cloud, self.now, notify)
        self.assertEqual(len(notices), 2)

    def test_cloud_connectivity_and_application_faults_are_both_kept(self):
        next(row for row in self.rows if row["check"] == "cloud-reachability")["status"] = "Degraded"
        self.watchdog()
        self.write(self.cloud, {"completed_utc": self.now.isoformat(), "cloud_health": {
            "overall": "Overall: PROBLEM", "exit_code": 1, "problems": ["Supermemory MCP: unavailable"],
        }})
        self.assertEqual(set(self.diagnose()), {"cloud-reachability", "cloud-health"})

    def test_rejected_alert_fails_and_can_retry(self):
        self.watchdog(dry_run=True)
        with self.assertRaisesRegex(OSError, "did not accept"):
            run(self.home, self.cloud, self.now, lambda _: False)
        report = run(self.home, self.cloud, self.now, lambda _: True)
        self.assertIn("watchdog", report["notified"])

    def test_ambiguous_route_failure_preserves_pending_without_retry(self):
        self.watchdog(dry_run=True)

        def notify(_):
            raise OSError("uncertain")

        with self.assertRaises(OSError):
            run(self.home, self.cloud, self.now, notify)
        report = run(self.home, self.cloud, self.now, notify)
        self.assertIn("delivery_pending", report)
        self.assertEqual(report["notified"], {})

    def test_preview_never_writes(self):
        self.watchdog(dry_run=True)
        self.assertIn("watchdog", run(self.home, self.cloud, self.now, None)["findings"])
        self.assertEqual(list((self.home / "run").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
