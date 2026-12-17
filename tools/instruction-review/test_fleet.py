import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import fleet


REVISION = "a" * 40
FINGERPRINT = "b" * 64


class InventoryTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.snapshot = root / "cloud.json"
        self.state = root / "latest.json"
        overrides = patch.multiple(fleet, SNAPSHOT=self.snapshot, STATE=self.state)
        overrides.start()
        self.addCleanup(overrides.stop)
        self.now = datetime.now(timezone.utc)

    def test_covers_private_roster_and_preserves_manual_pause(self):
        roster = {
            "Antigravity", "Hermes Local", "Claude Code", "Grok Bot", "Hermes Cloud",
            "Dot", "OpenClaw Cloud", "OpenClaw Local", "Codex", "Claude Desktop",
        }
        result = fleet.inventory(REVISION)
        self.assertLess(roster, result.keys())
        self.assertEqual(result["Grok Bot"]["status"], "manual-pause")
        self.assertTrue(all(entry["pending_revision"] == REVISION for entry in result.values()))

    def test_installed_requires_all_sections_and_current_readback(self):
        flags = {"josh-rules-core": "current", "codex-subagent-allocation": "current"}
        receipt = {
            "revision": REVISION,
            "checked_at": self.now.isoformat(),
            "sections": {".codex/AGENTS.md": flags},
        }
        self.assertEqual(fleet.inventory(REVISION, local_receipt=receipt)["Codex"]["status"], "pending")

        contract = json.loads((fleet.CONFIG / "sync-contract.json").read_text(encoding="utf-8-sig"))
        flags.update({block["name"]: "current" for block in contract["blocks"] if block["target"] == ".codex/AGENTS.md"})
        self.state.write_text(json.dumps(receipt), encoding="utf-8")
        result = fleet.inventory(REVISION)["Codex"]
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["native_runtime"], "unverified")
        self.assertEqual(result["pending_revision"], REVISION)
        flags["josh-rules-core"] = "updated"
        self.assertEqual(fleet.inventory(REVISION, local_receipt=receipt)["Codex"]["status"], "pending")

    def test_stale_and_cross_release_installed_receipt_stays_pending(self):
        contract = json.loads((fleet.CONFIG / "sync-contract.json").read_text(encoding="utf-8-sig"))
        path = ".copilot/copilot-instructions.md"
        flags = {block["name"]: "current" for block in contract["blocks"] if block["target"] == path}
        receipt = {"sections": {path: flags}, "checked_at": self.now.isoformat(), "revision": "f" * 40}
        self.assertEqual(fleet.inventory(REVISION, local_receipt=receipt)["Copilot CLI"]["status"], "pending")
        receipt.update(revision=REVISION, checked_at=(self.now - timedelta(hours=2)).isoformat())
        self.assertEqual(fleet.inventory(REVISION, local_receipt=receipt)["Copilot CLI"]["status"], "pending")

    def cloud(self, *, snapshot_age=0, runtime_age=0, version=REVISION, observed_hash=FINGERPRINT):
        receipt = {
            "platform": "Hermes Cloud",
            "source_runtime": "hermes-cloud",
            "native_run_id": "synthetic-run-1",
            "observed_at": (self.now - timedelta(hours=runtime_age)).isoformat(),
            "revision": version,
            "installed_core_sha256": FINGERPRINT,
            "loaded_core_sha256": observed_hash,
        }
        snapshot = {
            "time": {"utc": (self.now - timedelta(hours=snapshot_age)).isoformat()},
            "HERMES_SHA256": FINGERPRINT,
            "rules_rollout_receipts": [receipt],
        }
        self.snapshot.write_text(json.dumps(snapshot), encoding="utf-8")
        with patch.object(fleet, "_core_fingerprint", return_value=FINGERPRINT):
            return fleet.inventory(REVISION)["Hermes Cloud"]

    def test_native_receipt_requires_matching_release_and_fresh_evidence(self):
        result = self.cloud()
        self.assertEqual(result["status"], "verified")
        self.assertIsNone(result["pending_revision"])
        for inputs, status in (
            ({"runtime_age": 2}, "installed"),
            ({"snapshot_age": 2}, "pending"),
            ({"version": "e" * 40}, "installed"),
            ({"observed_hash": "e" * 64}, "installed"),
        ):
            with self.subTest(inputs=inputs):
                result = self.cloud(**inputs)
                self.assertEqual(result["status"], status)
                self.assertEqual(result["native_runtime"], "unverified")
                self.assertEqual(result["pending_revision"], REVISION)


if __name__ == "__main__":
    unittest.main()
