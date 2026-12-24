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
        self._saved_agent_env = {k: os.environ.pop(k) for k in holds_mod.AGENT_ENV_MARKERS if k in os.environ}
        self.addCleanup(lambda: os.environ.update(self._saved_agent_env))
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
        self.assertEqual(rec["skipped_held_by"], {})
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
        self.assertEqual(hold_a["skipped_already_paused"], ["fx-pre"])
        self.assertEqual(hold_a["skipped_held_by"], {})
        self.assertEqual(hold_b["paused_routines"], ["fx-only-b"])
        self.assertEqual(hold_b["skipped_already_paused"], ["fx-pre"])
        self.assertEqual(hold_b["skipped_held_by"], {"fx-shared": "hold-a"})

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
        self.assertEqual(payload["resumed_routines"], [])
        self.assertEqual(payload["transferred_routines"], {"fx-routine-overlap-a": ["fx-hold-active-2"]})

        # Auto-expiry swept fx-hold-expired. overlap-a is transferred to active-2 and stays paused.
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
            self.assertEqual(
                wrap_payload["resumed_routines"],
                ["fx-routine-active-2", "fx-routine-overlap-a"],
            )
            self.assertEqual(self.states()["fx-pre-paused"], "paused")
            self.assertEqual(self.states()["fx-routine-overlap-a"], "enabled")
            self.assertEqual(self.states()["fx-routine-active-2"], "enabled")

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
        self.assertEqual(created["skipped_held_by"], {})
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
    def _ab_overlap_setup(self):
        """Fresh A-then-B fixture: A pauses R, B requests R (already held) plus its own routine.

        Routines: fx-pre (user pre-paused), fx-r (paused by A, requested by B), fx-b (paused by B).
        """
        state = holds_mod.HoldStore(self.tmp / "ab-holds.json")
        reg_path = self.tmp / "ab-registry.json"
        reg_path.write_text(
            json.dumps(
                {
                    "routines": [
                        {"id": "fx-pre", "state": "paused"},
                        {"id": "fx-r", "state": "enabled"},
                        {"id": "fx-b", "state": "enabled"},
                    ]
                }
            ),
            encoding="utf-8",
        )
        registry = holds_mod.JsonFileRegistry(reg_path)
        hold_a = holds_mod.create_hold(
            state,
            registry,
            owner="Claw",
            reason="Hold A",
            duration_minutes=60,
            routine_ids=["fx-pre", "fx-r"],
            hold_id="hold-a",
            now="2026-11-25T17:00:00+08:00",
        )
        hold_b = holds_mod.create_hold(
            state,
            registry,
            owner="Rules",
            reason="Hold B",
            duration_minutes=120,
            routine_ids=["fx-pre", "fx-r", "fx-b"],
            hold_id="hold-b",
            now="2026-11-25T17:10:00+08:00",
        )
        self.assertEqual(hold_a["paused_routines"], ["fx-r"])
        self.assertEqual(hold_a["skipped_already_paused"], ["fx-pre"])
        self.assertEqual(hold_a["skipped_held_by"], {})
        self.assertEqual(hold_b["paused_routines"], ["fx-b"])
        self.assertEqual(hold_b["skipped_already_paused"], ["fx-pre"])
        self.assertEqual(hold_b["skipped_held_by"], {"fx-r": "hold-a"})
        return state, registry

    def _ab_states(self, registry) -> dict[str, str]:
        return {r["id"]: r["state"] for r in registry.list_routines()}

    def test_earlier_hold_expiry_transfers_shared_routine_to_later_hold(self) -> None:
        # A-then-B: A expires first. R must stay paused and move into B's paused_routines.
        state, registry = self._ab_overlap_setup()
        receipts = holds_mod.expire_holds(state, registry, now="2026-11-25T18:01:00+08:00")
        self.assertEqual([x["id"] for x in receipts], ["hold-a"])
        self.assertEqual(receipts[0]["resumed_routines"], [])
        self.assertEqual(receipts[0]["transferred_routines"], {"fx-r": ["hold-b"]})
        self.assertEqual(self._ab_states(registry), {"fx-pre": "paused", "fx-r": "paused", "fx-b": "paused"})

        by_id = {h["id"]: h for h in state.list_holds()}
        self.assertEqual(by_id["hold-a"]["status"], "expired")
        self.assertEqual(by_id["hold-b"]["status"], "active")
        self.assertEqual(by_id["hold-b"]["paused_routines"], ["fx-b", "fx-r"])
        self.assertEqual(by_id["hold-b"]["skipped_held_by"], {})
        self.assertEqual(by_id["hold-b"]["skipped_already_paused"], ["fx-pre"])

        # B later expires and is the last covering hold, so it resumes R (and fx-b). fx-pre stays paused.
        later = holds_mod.expire_holds(state, registry, now="2026-11-25T19:15:00+08:00")
        self.assertEqual([x["id"] for x in later], ["hold-b"])
        self.assertEqual(later[0]["resumed_routines"], ["fx-b", "fx-r"])
        self.assertEqual(self._ab_states(registry), {"fx-pre": "paused", "fx-r": "enabled", "fx-b": "enabled"})

    def test_manual_release_of_earlier_hold_transfers_shared_routine_to_later_hold(self) -> None:
        state, registry = self._ab_overlap_setup()
        rel_a = holds_mod.release_hold(
            state,
            registry,
            "hold-a",
            now="2026-11-25T17:20:00+08:00",
            auto_expire_first=False,
        )
        self.assertEqual(rel_a["status"], "released")
        self.assertEqual(rel_a["resumed_routines"], [])
        self.assertEqual(rel_a["transferred_routines"], {"fx-r": ["hold-b"]})
        self.assertEqual(self._ab_states(registry), {"fx-pre": "paused", "fx-r": "paused", "fx-b": "paused"})

        by_id = {h["id"]: h for h in state.list_holds()}
        self.assertEqual(by_id["hold-b"]["paused_routines"], ["fx-b", "fx-r"])
        self.assertEqual(by_id["hold-b"]["skipped_held_by"], {})

        rel_b = holds_mod.release_hold(
            state,
            registry,
            "hold-b",
            now="2026-11-25T17:21:00+08:00",
            auto_expire_first=False,
        )
        self.assertEqual(rel_b["resumed_routines"], ["fx-b", "fx-r"])
        self.assertEqual(self._ab_states(registry), {"fx-pre": "paused", "fx-r": "enabled", "fx-b": "enabled"})

    def test_later_hold_released_first_then_earlier_resumes_shared_routine_only_at_the_end(self) -> None:
        state, registry = self._ab_overlap_setup()
        rel_b = holds_mod.release_hold(
            state,
            registry,
            "hold-b",
            now="2026-11-25T17:20:00+08:00",
            auto_expire_first=False,
        )
        self.assertEqual(rel_b["resumed_routines"], ["fx-b"])
        self.assertEqual(rel_b["transferred_routines"], {})
        self.assertEqual(self._ab_states(registry), {"fx-pre": "paused", "fx-r": "paused", "fx-b": "enabled"})

        by_id = {h["id"]: h for h in state.list_holds()}
        self.assertEqual(by_id["hold-a"]["paused_routines"], ["fx-r"])
        self.assertEqual(by_id["hold-a"]["status"], "active")

        rel_a = holds_mod.release_hold(
            state,
            registry,
            "hold-a",
            now="2026-11-25T17:21:00+08:00",
            auto_expire_first=False,
        )
        self.assertEqual(rel_a["resumed_routines"], ["fx-r"])
        self.assertEqual(rel_a["transferred_routines"], {})
        self.assertEqual(self._ab_states(registry), {"fx-pre": "paused", "fx-r": "enabled", "fx-b": "enabled"})

    def test_pre_paused_routine_stays_paused_throughout_overlapping_holds(self) -> None:
        state, registry = self._ab_overlap_setup()
        self.assertEqual(self._ab_states(registry)["fx-pre"], "paused")

        holds_mod.release_hold(
            state,
            registry,
            "hold-b",
            now="2026-11-25T17:20:00+08:00",
            auto_expire_first=False,
        )
        self.assertEqual(self._ab_states(registry)["fx-pre"], "paused")

        holds_mod.expire_holds(state, registry, now="2026-11-25T18:01:00+08:00")
        self.assertEqual(self._ab_states(registry), {"fx-pre": "paused", "fx-r": "enabled", "fx-b": "enabled"})

        # A second pass after both holds are gone still leaves the user pre-paused routine paused.
        again = holds_mod.expire_holds(state, registry, now="2026-11-25T19:30:00+08:00")
        self.assertEqual(again, [])
        self.assertEqual(self._ab_states(registry)["fx-pre"], "paused")

    def test_three_overlapping_holds_transfer_until_last_release(self) -> None:
        state = holds_mod.HoldStore(self.tmp / "abc-holds.json")
        reg_path = self.tmp / "abc-registry.json"
        reg_path.write_text(
            json.dumps({"routines": [{"id": "fx-r", "state": "enabled"}]}),
            encoding="utf-8",
        )
        registry = holds_mod.JsonFileRegistry(reg_path)
        holds_mod.create_hold(
            state, registry, owner="A", reason="A", duration_minutes=30,
            routine_ids=["fx-r"], hold_id="hold-a", now="2026-11-25T17:00:00+08:00",
        )
        holds_mod.create_hold(
            state, registry, owner="B", reason="B", duration_minutes=60,
            routine_ids=["fx-r"], hold_id="hold-b", now="2026-11-25T17:05:00+08:00",
        )
        holds_mod.create_hold(
            state, registry, owner="C", reason="C", duration_minutes=90,
            routine_ids=["fx-r"], hold_id="hold-c", now="2026-11-25T17:10:00+08:00",
        )
        by_id = {h["id"]: h for h in state.list_holds()}
        self.assertEqual(by_id["hold-a"]["paused_routines"], ["fx-r"])
        self.assertEqual(by_id["hold-b"]["skipped_held_by"], {"fx-r": "hold-a"})
        self.assertEqual(by_id["hold-c"]["skipped_held_by"], {"fx-r": "hold-a"})

        exp_a = holds_mod.expire_holds(state, registry, now="2026-11-25T17:31:00+08:00")
        self.assertEqual(exp_a[0]["resumed_routines"], [])
        self.assertEqual(sorted(exp_a[0]["transferred_routines"]["fx-r"]), ["hold-b", "hold-c"])
        self.assertEqual(registry.get_state("fx-r"), "paused")
        by_id = {h["id"]: h for h in state.list_holds()}
        self.assertEqual(by_id["hold-b"]["paused_routines"], ["fx-r"])
        self.assertEqual(by_id["hold-c"]["paused_routines"], ["fx-r"])

        rel_b = holds_mod.release_hold(
            state, registry, "hold-b", now="2026-11-25T17:32:00+08:00", auto_expire_first=False
        )
        self.assertEqual(rel_b["resumed_routines"], [])
        self.assertEqual(rel_b["transferred_routines"], {"fx-r": ["hold-c"]})
        self.assertEqual(registry.get_state("fx-r"), "paused")

        rel_c = holds_mod.release_hold(
            state, registry, "hold-c", now="2026-11-25T17:33:00+08:00", auto_expire_first=False
        )
        self.assertEqual(rel_c["resumed_routines"], ["fx-r"])
        self.assertEqual(registry.get_state("fx-r"), "enabled")

    def test_a1_until_cleared_never_expires_and_timed_over_7d_rejected(self) -> None:
        rec = holds_mod.create_hold(
            self.store,
            self.registry,
            owner="Josh",
            reason="Indefinite emergency stop",
            mode="until_cleared",
            hold_id="a1-until-cleared",
            now="2026-12-08T03:30:00+08:00",
        )
        self.assertEqual(rec["schema_version"], 2)
        self.assertEqual(rec["mode"], "until_cleared")
        self.assertEqual(rec["hard_max_at"], "2026-12-15T03:30:00+08:00")
        self.assertIsNone(rec["expires_at"])
        self.assertEqual(holds_mod.expire_holds(self.store, self.registry, now="2027-12-15T03:30:00+08:00"), [])
        # A record from before this rule carries a 7-day end; it no longer ends the hold.
        data = self.store.load()
        data["holds"][0]["expires_at"] = "2026-12-15T03:30:00+08:00"
        data["holds"][0]["integrity"]["value"] = holds_mod._compute_hold_digest(data["holds"][0])
        self.store.save(data)
        self.assertEqual(holds_mod.expire_holds(self.store, self.registry, now="2027-12-15T03:30:00+08:00"), [])
        self.assertEqual(rec["reminder_interval_hours"], 12)
        self.assertEqual(rec["integrity"]["alg"], "sha256")
        with self.assertRaisesRegex(ValueError, "7-day hard maximum"):
            holds_mod.create_hold(
                self.store,
                self.registry,
                owner="Josh",
                reason="Too long",
                duration_minutes=8 * 24 * 60,
                hold_id="a1-too-long",
                now="2026-12-08T03:30:00+08:00",
            )

    def test_a1_corrupt_holds_store_fails_closed_exit_3(self) -> None:
        corrupt_path = FIXTURE_DIR / "corrupt-holds.raw"
        corrupt_store = holds_mod.HoldStore(corrupt_path)
        with self.assertRaises(holds_mod.CorruptHoldStoreError):
            corrupt_store.load()
        proc = subprocess.run(
            [
                sys.executable,
                str(HERE / "emergency_stop_holds.py"),
                "list-holds",
                "--state",
                str(corrupt_path),
                "--registry",
                str(self.registry_path),
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 3)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["status"], "STOP")
        self.assertTrue(payload["corrupt"])

    def test_a1_agent_release_denied_permission_error_and_exit_4(self) -> None:
        with self.assertRaises(PermissionError):
            holds_mod.release_hold(
                self.store,
                self.registry,
                "fx-hold-active-2",
                now="2026-11-25T17:35:00+08:00",
                caller_is_agent=True,
            )
        env = dict(os.environ)
        env["CLAUDECODE"] = "1"
        proc = subprocess.run(
            [
                sys.executable,
                str(HERE / "emergency_stop_holds.py"),
                "release-hold",
                "fx-hold-active-2",
                "--state",
                str(self.state_path),
                "--registry",
                str(self.registry_path),
                "--now",
                "2026-11-25T17:35:00+08:00",
            ],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(proc.returncode, 4)
        self.assertIn("cannot release", proc.stderr)

    def test_wave3_finding6_status_flip_and_schema_downgrade_fail_closed_exit_3(self) -> None:
        # 1. Tampering status from 'active' to 'released' without valid digest fails closed.
        tampered_status = self.tmp / "tampered-status.json"
        data = json.loads(self.state_path.read_text(encoding="utf-8"))
        data["holds"][0]["status"] = "released"
        tampered_status.write_text(json.dumps(data, indent=2), encoding="utf-8")
        with self.assertRaises(holds_mod.CorruptHoldStoreError):
            holds_mod.HoldStore(tampered_status).load()
        proc = subprocess.run(
            [
                sys.executable,
                str(HERE / "emergency_stop_holds.py"),
                "list-holds",
                "--state",
                str(tampered_status),
                "--registry",
                str(self.registry_path),
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 3)

        # 2. Downgrading schema_version to 1 (or removing schema_version) fails closed.
        downgraded = self.tmp / "downgraded-v1.json"
        data_v1 = json.loads(self.state_path.read_text(encoding="utf-8"))
        data_v1["holds"][0]["schema_version"] = 1
        data_v1["holds"][0].pop("integrity", None)
        downgraded.write_text(json.dumps(data_v1, indent=2), encoding="utf-8")
        with self.assertRaises(holds_mod.CorruptHoldStoreError):
            holds_mod.HoldStore(downgraded).load()
        proc_v1 = subprocess.run(
            [
                sys.executable,
                str(HERE / "emergency_stop_holds.py"),
                "list-holds",
                "--state",
                str(downgraded),
                "--registry",
                str(self.registry_path),
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc_v1.returncode, 3)



if __name__ == "__main__":
    unittest.main()
