"""Offline fixture tests for Emergency stop temporary holds, automatic expiry, and one-line release."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import emergency_stop_holds as holds_mod

HERE = Path(__file__).resolve().parent
FIXTURE_DIR = HERE / "fixtures" / "emergency-stop"


class EmergencyStopHoldTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="fx-emergency-hold-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.registry_path = self.tmp / "registry.json"
        self.state_path = self.tmp / "holds.json"
        shutil.copy2(FIXTURE_DIR / "registry.json", self.registry_path)
        shutil.copy2(FIXTURE_DIR / "holds.json", self.state_path)
        self.registry = holds_mod.JsonFileRegistry(self.registry_path)
        self.store = holds_mod.HoldStore(self.state_path)

    def states(self) -> dict[str, str]:
        return {r["id"]: r["state"] for r in self.registry.list_routines()}

    def test_hold_record_captures_all_required_fields_and_skips_pre_paused(self) -> None:
        fresh_state = holds_mod.HoldStore(self.tmp / "fresh-holds.json")
        fresh_reg_path = self.tmp / "fresh-registry.json"
        fresh_reg_path.write_text(
            json.dumps(
                {
                    "routines": [
                        {"id": "fx-pre", "state": "paused"},
                        {"id": "fx-a", "state": "enabled"},
                        {"id": "fx-b", "state": "enabled"},
                    ]
                }
            ),
            encoding="utf-8",
        )
        fresh_reg = holds_mod.JsonFileRegistry(fresh_reg_path)

        rec = holds_mod.create_hold(
            fresh_state,
            fresh_reg,
            owner="Rules",
            reason="Synthetic hold creation check",
            duration_minutes=45,
            hold_id="fx-created-1",
            now="2026-11-25T17:35:00+08:00",
        )

        self.assertEqual(rec["id"], "fx-created-1")
        self.assertEqual(rec["owner"], "Rules")
        self.assertEqual(rec["reason"], "Synthetic hold creation check")
        self.assertEqual(rec["created_at"], "2026-11-25T17:35:00+08:00")
        self.assertEqual(rec["expires_at"], "2026-11-25T18:20:00+08:00")
        self.assertEqual(rec["paused_routines"], ["fx-a", "fx-b"])
        self.assertEqual(rec["skipped_already_paused"], ["fx-pre"])
        self.assertEqual(rec["status"], "active")
        self.assertEqual(
            {r["id"]: r["state"] for r in fresh_reg.list_routines()},
            {"fx-pre": "paused", "fx-a": "paused", "fx-b": "paused"},
        )

    def test_automatic_expiry_releases_only_expired_hold_and_preserves_pre_paused_and_active(self) -> None:
        receipts = holds_mod.expire_holds(
            self.store,
            self.registry,
            now="2026-11-25T17:35:00+08:00",
        )

        self.assertEqual(len(receipts), 1)
        r = receipts[0]
        self.assertEqual(r["id"], "fx-hold-expired")
        self.assertEqual(r["status"], "expired")
        self.assertEqual(r["release_reason"], "auto-expired")
        self.assertEqual(r["resumed_routines"], ["fx-routine-expired-only"])

        self.assertEqual(
            self.states(),
            {
                "fx-pre-paused": "paused",
                "fx-routine-expired-only": "enabled",
                "fx-routine-overlap-a": "paused",
                "fx-routine-active-2": "paused",
                "fx-routine-free": "enabled",
            },
        )
        by_id = {h["id"]: h for h in self.store.list_holds()}
        self.assertEqual(by_id["fx-hold-expired"]["status"], "expired")
        self.assertEqual(by_id["fx-hold-active-1"]["status"], "active")
        self.assertEqual(by_id["fx-hold-active-2"]["status"], "active")

    def test_overlapping_holds_and_manual_release_restore_only_that_holds_paused_list(self) -> None:
        receipt = holds_mod.release_hold(
            self.store,
            self.registry,
            "fx-hold-active-2",
            now="2026-11-25T17:35:00+08:00",
            auto_expire_first=False,
        )

        self.assertEqual(receipt["id"], "fx-hold-active-2")
        self.assertEqual(receipt["status"], "released")
        self.assertEqual(receipt["release_reason"], "manual-release")
        self.assertEqual(receipt["resumed_routines"], ["fx-routine-active-2"])
        self.assertFalse(receipt["already_inactive"])

        # fx-pre-paused, fx-routine-expired-only, and fx-routine-overlap-a (held by active-1) stay paused.
        self.assertEqual(
            self.states(),
            {
                "fx-pre-paused": "paused",
                "fx-routine-expired-only": "paused",
                "fx-routine-overlap-a": "paused",
                "fx-routine-active-2": "enabled",
                "fx-routine-free": "enabled",
            },
        )

    def test_overlapping_creation_excludes_routines_paused_by_earlier_hold_and_pre_paused(self) -> None:
        fresh_state = holds_mod.HoldStore(self.tmp / "overlap-holds.json")
        fresh_reg_path = self.tmp / "overlap-registry.json"
        fresh_reg_path.write_text(
            json.dumps(
                {
                    "routines": [
                        {"id": "fx-pre", "state": "paused"},
                        {"id": "fx-shared", "state": "enabled"},
                        {"id": "fx-only-b", "state": "enabled"},
                    ]
                }
            ),
            encoding="utf-8",
        )
        fresh_reg = holds_mod.JsonFileRegistry(fresh_reg_path)

        hold_a = holds_mod.create_hold(
            fresh_state,
            fresh_reg,
            owner="Claw",
            reason="Hold A",
            duration_minutes=60,
            routine_ids=["fx-pre", "fx-shared"],
            hold_id="hold-a",
            now="2026-11-25T17:00:00+08:00",
        )
        hold_b = holds_mod.create_hold(
            fresh_state,
            fresh_reg,
            owner="Rules",
            reason="Hold B",
            duration_minutes=90,
            routine_ids=["fx-pre", "fx-shared", "fx-only-b"],
            hold_id="hold-b",
            now="2026-11-25T17:05:00+08:00",
        )

        self.assertEqual(hold_a["paused_routines"], ["fx-shared"])
        self.assertEqual(hold_b["paused_routines"], ["fx-only-b"])
        self.assertEqual(hold_b["skipped_already_paused"], ["fx-pre", "fx-shared"])

        # Releasing hold-b must resume only fx-only-b; fx-shared stays paused under hold-a, fx-pre stays paused.
        rel_b = holds_mod.release_hold(fresh_state, fresh_reg, "hold-b", now="2026-11-25T17:10:00+08:00")
        self.assertEqual(rel_b["resumed_routines"], ["fx-only-b"])
        self.assertEqual(
            {r["id"]: r["state"] for r in fresh_reg.list_routines()},
            {"fx-pre": "paused", "fx-shared": "paused", "fx-only-b": "enabled"},
        )

        # Automatic expiry of hold-a resumes fx-shared and still leaves fx-pre paused.
        exp_a = holds_mod.expire_holds(fresh_state, fresh_reg, now="2026-11-25T18:01:00+08:00")
        self.assertEqual([x["id"] for x in exp_a], ["hold-a"])
        self.assertEqual(exp_a[0]["resumed_routines"], ["fx-shared"])
        self.assertEqual(
            {r["id"]: r["state"] for r in fresh_reg.list_routines()},
            {"fx-pre": "paused", "fx-shared": "enabled", "fx-only-b": "enabled"},
        )

    def test_one_line_manual_release_cli_and_idempotency(self) -> None:
        env = dict(
            os.environ,
            EMERGENCY_HOLD_STATE=str(self.state_path),
            EMERGENCY_HOLD_REGISTRY=str(self.registry_path),
        )
        cmd = [
            sys.executable,
            str(HERE / "emergency_stop_holds.py"),
            "release-hold",
            "fx-hold-active-1",
            "--now",
            "2026-11-25T17:35:00+08:00",
        ]
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, check=True)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["id"], "fx-hold-active-1")
        self.assertEqual(payload["status"], "released")
        self.assertEqual(payload["resumed_routines"], ["fx-routine-overlap-a"])

        # Auto-expiry also swept fx-hold-expired; fx-hold-active-2 and fx-pre-paused remain paused.
        self.assertEqual(
            self.states(),
            {
                "fx-pre-paused": "paused",
                "fx-routine-expired-only": "enabled",
                "fx-routine-overlap-a": "enabled",
                "fx-routine-active-2": "paused",
                "fx-routine-free": "enabled",
            },
        )

        # Repeating the one-line manual release is an explicit no-op.
        res2 = subprocess.run(cmd, env=env, capture_output=True, text=True, check=True)
        payload2 = json.loads(res2.stdout)
        self.assertTrue(payload2["already_inactive"])
        self.assertEqual(payload2["resumed_routines"], [])

        # On POSIX, the ./release-hold <id> one-line wrapper works identically.
        if os.name != "nt":
            res_wrap = subprocess.run(
                [str(HERE / "release-hold"), "fx-hold-active-2", "--now", "2026-11-25T17:36:00+08:00"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            wrap_payload = json.loads(res_wrap.stdout)
            self.assertEqual(wrap_payload["resumed_routines"], ["fx-routine-active-2"])
            self.assertEqual(self.states()["fx-pre-paused"], "paused")

    def test_validation_and_unknown_hold_errors(self) -> None:
        with self.assertRaises(ValueError):
            holds_mod.create_hold(
                self.store,
                self.registry,
                owner="Rules",
                reason="Invalid past expiry",
                expires_at="2026-11-25T17:00:00+08:00",
                now="2026-11-25T17:35:00+08:00",
            )
        with self.assertRaises(ValueError):
            holds_mod.create_hold(
                self.store,
                self.registry,
                owner="Rules",
                reason="Naive expiry rejected",
                expires_at="2026-11-25T18:00:00",
                now="2026-11-25T17:35:00+08:00",
            )

        env = dict(
            os.environ,
            EMERGENCY_HOLD_STATE=str(self.state_path),
            EMERGENCY_HOLD_REGISTRY=str(self.registry_path),
        )
        missing = subprocess.run(
            [sys.executable, str(HERE / "emergency_stop_holds.py"), "release-hold", "does-not-exist"],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("hold not found", missing.stderr)

    def test_batch_expiry_releases_multiple_expired_holds_together(self) -> None:
        # Advance clock past all three fixture holds (16:30, 19:00, 20:00).
        receipts = holds_mod.expire_holds(
            self.store,
            self.registry,
            now="2026-11-25T20:05:00+08:00",
        )
        self.assertEqual(
            [r["id"] for r in receipts],
            ["fx-hold-expired", "fx-hold-active-1", "fx-hold-active-2"],
        )
        self.assertEqual(
            self.states(),
            {
                "fx-pre-paused": "paused",
                "fx-routine-expired-only": "enabled",
                "fx-routine-overlap-a": "enabled",
                "fx-routine-active-2": "enabled",
                "fx-routine-free": "enabled",
            },
        )


    def test_cli_create_list_and_expire_holds_end_to_end(self) -> None:
        env = dict(
            os.environ,
            EMERGENCY_HOLD_STATE=str(self.state_path),
            EMERGENCY_HOLD_REGISTRY=str(self.registry_path),
        )
        # Create a hold targeting fx-pre-paused and fx-routine-free at 17:35 (expires 18:05).
        # Auto-expiry during create-hold also releases fx-hold-expired -> fx-routine-expired-only becomes enabled.
        create_res = subprocess.run(
            [
                sys.executable,
                str(HERE / "emergency_stop_holds.py"),
                "create-hold",
                "--id",
                "fx-cli-hold",
                "--owner",
                "Rules",
                "--reason",
                "CLI fixture hold",
                "--duration-minutes",
                "30",
                "--routines",
                "fx-pre-paused,fx-routine-free",
                "--now",
                "2026-11-25T17:35:00+08:00",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        created = json.loads(create_res.stdout)
        self.assertEqual(created["paused_routines"], ["fx-routine-free"])
        self.assertEqual(created["skipped_already_paused"], ["fx-pre-paused"])
        self.assertEqual(created["expires_at"], "2026-11-25T18:05:00+08:00")

        # At 18:10, expire-holds releases fx-cli-hold (resuming fx-routine-free) while keeping fx-pre-paused paused
        # and keeping fx-hold-active-1 (19:00) / fx-hold-active-2 (20:00) active.
        exp_res = subprocess.run(
            [
                sys.executable,
                str(HERE / "emergency_stop_holds.py"),
                "expire-holds",
                "--now",
                "2026-11-25T18:10:00+08:00",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        exp_payload = json.loads(exp_res.stdout)
        self.assertEqual([x["id"] for x in exp_payload["expired"]], ["fx-cli-hold"])
        self.assertEqual(exp_payload["expired"][0]["resumed_routines"], ["fx-routine-free"])
        self.assertEqual(
            self.states(),
            {
                "fx-pre-paused": "paused",
                "fx-routine-expired-only": "enabled",
                "fx-routine-overlap-a": "paused",
                "fx-routine-active-2": "paused",
                "fx-routine-free": "enabled",
            },
        )

if __name__ == "__main__":
    unittest.main()
