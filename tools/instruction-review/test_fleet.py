import hashlib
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
        self.home = root
        overrides = patch.multiple(fleet, HOME=root, RELEASE_CACHE=root, SNAPSHOT=self.snapshot, STATE=self.state)
        overrides.start()
        self.addCleanup(overrides.stop)
        self.now = datetime.now(timezone.utc)

    def test_local_block_readback_is_independent_of_cloud_and_not_runtime(self):
        path = self.home / ".openclaw/workspace/AGENTS.md"
        path.parent.mkdir(parents=True)
        block = "<!-- BEGIN:josh-rules-core -->\nbody\n<!-- END:josh-rules-core -->\n"
        with patch.object(fleet, "_core_fingerprint", return_value=hashlib.sha256(b"body\n").hexdigest()):
            for text, status in [(block, "installed"), (block*2, "pending"),
                                 (block.replace("body", "edit"), "pending"), (block[:-5], "pending")]:
                path.write_text(text, encoding="utf8")
                row = fleet.inventory(REVISION)["OpenClaw Local"]
                self.assertEqual(row["status"], status)
                current = status == "installed"
                self.assertEqual(row["native_runtime"], "node-only" if current else "unverified")
                self.assertEqual(row["pending_revision"], None if current else REVISION)

    def test_direct_cloud_probe_without_snapshot(self):
        with patch.object(fleet, "_core_fingerprint", return_value=FINGERPRINT):
            for sha, status in [(None, "pending"), (FINGERPRINT, "installed"), ("c"*64, "drift"),
                                ("MULTIPLE_BLOCKS", "pending")]:
                checker = fleet.runpy.run_path(str(fleet.CONFIG / "rules-rollout.py"))
                with patch.object(fleet.runpy, "run_path", return_value=dict(checker, openclaw_cloud_sha256=lambda: sha)):
                    row = fleet.inventory(REVISION, probe_cloud=True)["OpenClaw Cloud"]
                self.assertEqual(row["status"], status)
                self.assertEqual(row["native_runtime"], "unverified")

    def test_optional_checker_failure_does_not_lose_local_evidence(self):
        with patch.object(fleet, "_core_fingerprint", return_value=FINGERPRINT), \
             patch.object(fleet, "_openclaw_local", return_value=True), \
             patch.object(fleet.runpy, "run_path", side_effect=[FileNotFoundError(), {}, SyntaxError()]):
            for _ in range(3):
                rows = fleet.inventory(REVISION, probe_cloud=True)
                self.assertEqual(rows["OpenClaw Local"]["status"], "installed")
                self.assertEqual(rows["OpenClaw Cloud"]["status"], "pending")

    def test_covers_private_roster_and_preserves_manual_pause(self):
        roster = {
            "Antigravity", "Hermes Local", "Claude Code", "Grok Bot", "Hermes Cloud",
            "Dot", "OpenClaw Cloud", "OpenClaw Local", "Codex", "Claude Desktop",
        }
        result = fleet.inventory(REVISION)
        self.assertLess(roster, result.keys())
        self.assertEqual(result["Grok Bot"]["status"], "manual-pause")
        excluded = {"Cursor GUI": "retired", "Notion custom agents": "docs-only"}
        for name, entry in result.items():
            if name in excluded:
                self.assertEqual(entry["status"], excluded[name])
                self.assertEqual(entry["installed"], "unverified")
                self.assertEqual(entry["native_runtime"], "unverified")
                self.assertIsNone(entry["pending_revision"])
            else:
                self.assertEqual(entry["pending_revision"], REVISION)
        self.assertLessEqual(excluded.keys(), result.keys())

    def test_retired_crosswalk_is_not_a_required_fleet_or_directory_entry(self):
        result = fleet.inventory(REVISION)
        retired = {"Crosswalk", "Crosswalk directory"}
        self.assertTrue(retired.isdisjoint(fleet.ROUTES))
        self.assertTrue(retired.isdisjoint(fleet.INVENTORY_ONLY))
        self.assertTrue(retired.isdisjoint(result))
        self.assertFalse(any("crosswalk" in name.lower() for name in result))
        self.assertFalse(any("crosswalk" in str(row.get("route", "")).lower() for row in result.values()))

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
