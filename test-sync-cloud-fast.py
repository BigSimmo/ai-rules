"""Unit tests for sync_cloud_fast.py (all subprocesses mocked; zero live Cloud mutations)."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location("sync_cloud_fast", ROOT / "sync_cloud_fast.py")
assert _SPEC and _SPEC.loader
scf = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = scf
_SPEC.loader.exec_module(scf)


def _cp(stdout: str = "", stderr: str = "", returncode: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


class SyncCloudFastTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.td.name)
        self.root = self.base / "ai-rules"
        self.home = self.base / "home"
        self.root.mkdir()
        self.home.mkdir()

        # Synthetic clean core.md and skills-contract.json
        self.core_text = "# Shared Rules\nKeep it clean.\n"
        (self.root / "core.md").write_text(self.core_text, encoding="utf-8")
        self.core_sha = scf.sha256_normalized(self.core_text)

        (self.root / "skills" / "auto-capabilities").mkdir(parents=True)
        (self.root / "skills" / "auto-capabilities" / "SKILL.md").write_text(
            "---\nname: auto-capabilities\n---\nUse tools cleanly.\n", encoding="utf-8"
        )
        (self.root / "skills" / "remember-grok-hermes").mkdir(parents=True)
        (self.root / "skills" / "remember-grok-hermes" / "SKILL.md").write_text(
            "---\nname: remember\n---\nSummarise the UMRN list.\n", encoding="utf-8"
        )
        (self.root / "skills" / "self-heal-surgeon").mkdir(parents=True)
        (self.root / "skills" / "self-heal-surgeon" / "SKILL.md").write_text(
            "---\nname: self-heal-surgeon\n---\nSafe heal.\n", encoding="utf-8"
        )

        # Mirror targets under fake home
        (self.home / "hermes-cloud-mirror" / "skills" / "auto-capabilities").mkdir(parents=True)
        (self.home / "hermes-cloud-mirror" / "skills" / "auto-capabilities" / "SKILL.md").write_text(
            "---\nname: auto-capabilities\n---\nUse tools cleanly.\n", encoding="utf-8"
        )
        (self.home / "hermes-cloud-mirror" / "skills" / "remember").mkdir(parents=True)
        (self.home / "hermes-cloud-mirror" / "skills" / "remember" / "SKILL.md").write_text(
            "---\nname: remember\n---\nSummarise the UMRN list.\n", encoding="utf-8"
        )
        # Note: self-heal-surgeon mirror target intentionally absent

        contract = {
            "version": 1,
            "skills": [
                {
                    "name": "auto-capabilities",
                    "source": "skills/auto-capabilities/SKILL.md",
                    "targets": ["hermes-cloud-mirror/skills/auto-capabilities/SKILL.md"],
                },
                {
                    "name": "remember-grok-hermes",
                    "source": "skills/remember-grok-hermes/SKILL.md",
                    "targets": ["hermes-cloud-mirror/skills/remember/SKILL.md"],
                },
                {
                    "name": "self-heal-surgeon",
                    "source": "skills/self-heal-surgeon/SKILL.md",
                    "targets": ["hermes-cloud-mirror/skills/self-heal-surgeon/SKILL.md"],
                },
            ],
        }
        (self.root / "skills-contract.json").write_text(json.dumps(contract), encoding="utf-8")

        # Dummy helper scripts so Path.is_file() checks pass cleanly
        self.pc_dir = self.base / "pc-control"
        self.pc_dir.mkdir()
        self.dispatch_ps1 = self.pc_dir / "dispatch-cloud.ps1"
        self.approve_ps1 = self.pc_dir / "approve-cloud.ps1"
        self.dispatch_ps1.write_text("# stub\n", encoding="utf-8")
        self.approve_ps1.write_text("# stub\n", encoding="utf-8")
        self.sync_rules_ps1 = self.root / "sync-cloud-rules.ps1"
        self.sync_rules_ps1.write_text("# stub\n", encoding="utf-8")
        self.sync_delivery_py = self.root / "sync_delivery.py"
        self.sync_delivery_py.write_text("# stub\n", encoding="utf-8")
        self.oc_mjs = self.base / "hosted_health.mjs"
        self.oc_mjs.write_text("// stub\n", encoding="utf-8")

        self.auto_sha = scf.sha256_normalized(
            (self.home / "hermes-cloud-mirror" / "skills" / "auto-capabilities" / "SKILL.md").read_text("utf-8")
        )
        self.rem_sha = scf.sha256_normalized(
            (self.home / "hermes-cloud-mirror" / "skills" / "remember" / "SKILL.md").read_text("utf-8")
        )

    def tearDown(self) -> None:
        self.td.cleanup()

    def _make_cfg(self, handler) -> scf.EnvConfig:
        return scf.EnvConfig(
            root_dir=self.root,
            home_dir=self.home,
            dispatch_ps1=self.dispatch_ps1,
            dispatch_api_py=self.base / "nonexistent_api.py",
            approve_ps1=self.approve_ps1,
            sync_cloud_rules_ps1=self.sync_rules_ps1,
            sync_delivery_py=self.sync_delivery_py,
            openclaw_node=pathlib.Path("node"),
            openclaw_health_mjs=self.oc_mjs,
            ssh_exe="ssh",
            powershell_exe="powershell",
            python_exe="python",
            run_cmd=handler,
        )

    def _default_ssh_out(self, *, soul_sha=None, rem_sha=None, auto_sha=None, multiple_blocks=False) -> str:
        soul = (
            {"status": "multiple_blocks", "sha256": None, "multiple_blocks": True}
            if multiple_blocks
            else {"status": "ok", "sha256": soul_sha or self.core_sha, "multiple_blocks": False}
        )
        return json.dumps({
            "ok": True,
            "soul": soul,
            "files": {
                "skills/auto-capabilities/SKILL.md": auto_sha if auto_sha is not None else self.auto_sha,
                "skills/remember/SKILL.md": rem_sha if rem_sha is not None else self.rem_sha,
                "skills/self-heal-surgeon/SKILL.md": None,
            },
        })

    def test_check_all_match_returns_0(self) -> None:
        approvals_json = json.dumps({
            "ok": True,
            "api_runs": [],
            "api_waiting_count": 0,
            "pending_skills_count": 1,
            "pending_skills": [{"id": "abc12345", "summary": "test"}],
            "pending_memory_count": 0,
            "pending_memory": [],
            "preflight_open": [],
        })

        def handler(cmd, **_kwargs):
            joined = " ".join(cmd)
            if cmd[0] == "ssh":
                return _cp(self._default_ssh_out())
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": self.core_sha, "multiple_blocks": False}))
            if "-List" in cmd:
                return _cp(approvals_json)
            raise AssertionError(f"Unexpected cmd: {joined}")

        res, rc = scf.run_cli(["--check", "--json"], self._make_cfg(handler))
        self.assertEqual(rc, 0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "match")
        self.assertEqual(res["approvals"]["total_pending"], 1)
        by_name = {r["name"]: r for r in res["skills"]}
        self.assertEqual(by_name["auto-capabilities"]["status"], "match")
        self.assertEqual(by_name["remember-grok-hermes"]["status"], "match")
        self.assertEqual(by_name["self-heal-surgeon"]["status"], "absent")

    def test_check_drift_in_skill_or_rules_returns_1(self) -> None:
        def handler(cmd, **_kwargs):
            if cmd[0] == "ssh":
                return _cp(self._default_ssh_out(rem_sha="0" * 64))
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": self.core_sha, "multiple_blocks": False}))
            if "-List" in cmd:
                return _cp(json.dumps({"ok": True, "api_runs": [], "api_waiting_count": 0, "pending_skills_count": 0, "pending_skills": [], "pending_memory_count": 0, "pending_memory": [], "preflight_open": []}))
            raise AssertionError(cmd)

        res, rc = scf.run_cli(["--check"], self._make_cfg(handler))
        self.assertEqual(rc, 1)
        self.assertEqual(res["status"], "diff")

        # OpenClaw drift also returns 1
        def handler_oc_diff(cmd, **_kwargs):
            if cmd[0] == "ssh":
                return _cp(self._default_ssh_out())
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": "1" * 64, "multiple_blocks": False}))
            if "-List" in cmd:
                return _cp(json.dumps({"ok": True, "api_runs": [], "api_waiting_count": 0, "pending_skills_count": 0, "pending_skills": [], "pending_memory_count": 0, "pending_memory": [], "preflight_open": []}))
            raise AssertionError(cmd)

        res2, rc2 = scf.run_cli(["--check"], self._make_cfg(handler_oc_diff))
        self.assertEqual(rc2, 1)
        self.assertEqual(res2["rules"]["openclaw_cloud"]["status"], "diff")

    def test_check_probe_error_or_missing_core_returns_2(self) -> None:
        def handler_ssh_fail(cmd, **_kwargs):
            if cmd[0] == "ssh":
                return _cp("", "Connection timed out", 255)
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": self.core_sha, "multiple_blocks": False}))
            if "-List" in cmd:
                return _cp(json.dumps({"ok": True, "api_runs": [], "api_waiting_count": 0, "pending_skills_count": 0, "pending_skills": [], "pending_memory_count": 0, "pending_memory": [], "preflight_open": []}))
            raise AssertionError(cmd)

        res, rc = scf.run_cli(["--check"], self._make_cfg(handler_ssh_fail))
        self.assertEqual(rc, 2)
        self.assertEqual(res["status"], "error")

        # Missing core.md
        (self.root / "core.md").unlink()
        res_missing, rc_missing = scf.run_cli(["--check"], self._make_cfg(handler_ssh_fail))
        self.assertEqual(rc_missing, 2)
        self.assertIn("core.md not found", res_missing["error"])

    @mock.patch.dict(os.environ, {"HARDSTOPS_STRICT": "1"})  # UMRN-label rule is strict-only since 19 Dec 2026 (core filter)
    def test_dry_run_default_makes_zero_mutations_and_flags_filters(self) -> None:
        calls: list[list[str]] = []

        def handler(cmd, **_kwargs):
            calls.append(cmd)
            if cmd[0] == "ssh":
                return _cp(self._default_ssh_out())
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": self.core_sha, "multiple_blocks": False}))
            if "-List" in cmd:
                return _cp(json.dumps({"ok": True, "api_runs": [], "api_waiting_count": 0, "pending_skills_count": 0, "pending_skills": [], "pending_memory_count": 0, "pending_memory": [], "preflight_open": []}))
            raise AssertionError(f"Mutating cmd called in dry-run: {cmd}")

        res, rc = scf.run_cli(["--all-skills"], self._make_cfg(handler))
        self.assertEqual(rc, 0)
        self.assertTrue(res["dry_run"])
        self.assertFalse(res["mutated"])
        self.assertFalse(any("dispatch-cloud.ps1" in " ".join(c) for c in calls))
        by_skill = {p["skill"]: p for p in res["planned_payloads"]}
        self.assertIsNone(by_skill["auto-capabilities"]["would_block_filter"])
        self.assertEqual(by_skill["remember"]["would_block_filter"], "patient_umrn")

    # Josh, 13 Dec 2026 (batch A): plain WA Health / Medicare mentions no longer block; the UMRN label stands in for the label tripwire here.
    @mock.patch.dict(os.environ, {"HARDSTOPS_STRICT": "1"})  # UMRN-label rule is strict-only since 19 Dec 2026 (core filter)
    def test_secret_and_phi_filter_refusal_blocks_before_dispatch(self) -> None:
        calls: list[list[str]] = []

        def handler(cmd, **_kwargs):
            calls.append(cmd)
            return _cp("", "", 0)

        cfg = self._make_cfg(handler)
        # 1. Local skill file containing a UMRN label refused without -Instruction
        res, rc = scf.run_cli(["--skill", "remember", "--apply"], cfg)
        self.assertEqual(rc, 2)
        self.assertTrue(res["blocked"])
        self.assertEqual(res["reason"], "patient_umrn")
        self.assertFalse(any("dispatch-cloud.ps1" in " ".join(c) for c in calls))

        # 2. Secret/PHI in -Instruction refused
        for bad_text in (
            "use token sk-proj-abcdefghijklmnopqrstuvwxyz1234",
            "patient UMRN 1234567",
            "use pcp_secret_token",
            "bearer Bearer abcdef123456",
            "-----BEGIN PRIVATE KEY-----",
            "ntn_1234567890abcdef",
        ):
            calls.clear()
            res_i, rc_i = scf.run_cli(
                ["--skill", "remember", "--apply", "--instruction", bad_text],
                cfg,
            )
            self.assertEqual(rc_i, 2, msg=bad_text)
            self.assertTrue(res_i["blocked"], msg=bad_text)
            self.assertFalse(any("dispatch-cloud.ps1" in " ".join(c) for c in calls))

        # 3. core.md containing a UMRN label refused on -Rules -Apply
        (self.root / "core.md").write_text("# Rules\nThe UMRN list is draft-only.\n", encoding="utf-8")
        calls.clear()
        res_r, rc_r = scf.run_cli(["--rules", "--apply"], cfg)
        self.assertEqual(rc_r, 2)
        self.assertTrue(res_r["blocked"])
        self.assertEqual(res_r["reason"], "patient_umrn")

    def test_rules_apply_dispatches_verifies_and_prints_approval(self) -> None:
        state = {"dispatched": False}

        def handler(cmd, **_kwargs):
            joined = " ".join(cmd)
            if "dispatch-cloud.ps1" in joined and "-Health" in cmd:
                return _cp(json.dumps({"ok": True, "transport": "tailscale-https-443"}))
            if "dispatch-cloud.ps1" in joined:
                state["dispatched"] = True
                return _cp(json.dumps({"ok": True, "transport": "ssh-api-8642", "run_id": "run_1", "reply": "Staged"}))
            if "-List" in cmd:
                if not state["dispatched"]:
                    return _cp(json.dumps({"ok": True, "api_runs": [], "api_waiting_count": 0, "pending_skills_count": 0, "pending_skills": [], "pending_memory_count": 0, "pending_memory": [], "preflight_open": []}))
                return _cp(json.dumps({
                    "ok": True,
                    "api_runs": [],
                    "api_waiting_count": 0,
                    "pending_skills_count": 0,
                    "pending_skills": [],
                    "pending_memory_count": 0,
                    "pending_memory": [],
                    "preflight_open": [{"task_id": "PLAN-RULES-1", "status": "armed", "bundle_sha256": "a" * 64}],
                }))
            if cmd[0] == "ssh":
                return _cp(self._default_ssh_out())
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": self.core_sha, "multiple_blocks": False}))
            raise AssertionError(f"Unexpected cmd: {joined}")

        res, rc = scf.run_cli(["--rules", "--apply"], self._make_cfg(handler))
        self.assertEqual(rc, 0)
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["pending_actions"]), 1)
        self.assertIn("-ConfirmTask PLAN-RULES-1", res["pending_actions"][0]["command"])
        self.assertEqual(res["executed_approvals"], [])

    def test_rules_apply_fallback_only_when_8642_down(self) -> None:
        calls: list[str] = []

        def handler(cmd, **_kwargs):
            joined = " ".join(cmd)
            calls.append(joined)
            if "dispatch-cloud.ps1" in joined and "-Health" in cmd:
                return _cp(json.dumps({"ok": False, "error": "down"}), "", 1)
            if "sync-cloud-rules.ps1" in joined and "-Send" in cmd:
                return _cp("cloud reported the expected fingerprint", "", 0)
            if cmd[0] == "ssh":
                return _cp(self._default_ssh_out())
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": self.core_sha, "multiple_blocks": False}))
            if "-List" in cmd:
                return _cp(json.dumps({"ok": True, "api_runs": [], "api_waiting_count": 0, "pending_skills_count": 0, "pending_skills": [], "pending_memory_count": 0, "pending_memory": [], "preflight_open": []}))
            raise AssertionError(f"Unexpected cmd: {joined}")

        # Without -Fallback: refuses and never touches sync-cloud-rules.ps1
        res_no, rc_no = scf.run_cli(["--rules", "--apply"], self._make_cfg(handler))
        self.assertEqual(rc_no, 1)
        self.assertFalse(any("sync-cloud-rules.ps1" in c for c in calls))

        # With -Fallback: runs sync-cloud-rules.ps1 -Send
        calls.clear()
        res_fb, rc_fb = scf.run_cli(["--rules", "--apply", "--fallback"], self._make_cfg(handler))
        self.assertEqual(rc_fb, 0)
        self.assertEqual(res_fb["transport"], "inbox-fallback")
        self.assertTrue(any("sync-cloud-rules.ps1" in c and "-Send" in c for c in calls))

    def test_rules_apply_fallback_staged_soul_is_pending_approval(self) -> None:
        old_soul = "1" * 64
        staged_sha = "ab" * 32

        def handler(cmd, **_kwargs):
            joined = " ".join(cmd)
            if "dispatch-cloud.ps1" in joined and "-Health" in cmd:
                return _cp(json.dumps({"ok": False, "error": "down"}), "", 1)
            if "sync-cloud-rules.ps1" in joined and "-Send" in cmd:
                return _cp(
                    "STAGED_PLAN=<full plan id>\n"
                    f"STAGED PLAN-Rules-Sync-1 {staged_sha} (not live yet): post Josh one Apply card\n",
                    "",
                    0,
                )
            if cmd[0] == "ssh":
                # The live SOUL.md is unchanged until Josh's approval and signed activation.
                return _cp(self._default_ssh_out(soul_sha=old_soul))
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": old_soul, "multiple_blocks": False}))
            if "-List" in cmd:
                return _cp(json.dumps({"ok": True, "api_runs": [], "api_waiting_count": 0, "pending_skills_count": 0, "pending_skills": [], "pending_memory_count": 0, "pending_memory": [], "preflight_open": []}))
            raise AssertionError(f"Unexpected cmd: {joined}")

        res, rc = scf.run_cli(["--rules", "--apply", "--fallback"], self._make_cfg(handler))
        self.assertEqual(rc, 0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["fallback_rc"], 0)
        self.assertEqual(
            res["staged_apply"],
            {"plan": "PLAN-Rules-Sync-1", "sha256": staged_sha, "status": "awaiting-apply-approval"},
        )
        self.assertIn(f"STAGED PLAN-Rules-Sync-1 {staged_sha}", scf.format_human_report(res))
        self.assertIn("one scoped decision", scf.format_human_report(res))
        self.assertNotIn("then a Confirm card", scf.format_human_report(res))

    def test_rules_apply_fallback_without_staged_line_still_needs_live_match(self) -> None:
        old_soul = "1" * 64

        def handler(cmd, **_kwargs):
            joined = " ".join(cmd)
            if "dispatch-cloud.ps1" in joined and "-Health" in cmd:
                return _cp(json.dumps({"ok": False, "error": "down"}), "", 1)
            if "sync-cloud-rules.ps1" in joined and "-Send" in cmd:
                # A placeholder or a short sha is not a staged plan.
                return _cp("STAGED_PLAN=<full plan id>\nSTAGED PLAN-x abc\n", "", 0)
            if cmd[0] == "ssh":
                return _cp(self._default_ssh_out(soul_sha=old_soul))
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": old_soul, "multiple_blocks": False}))
            if "-List" in cmd:
                return _cp(json.dumps({"ok": True, "api_runs": [], "api_waiting_count": 0, "pending_skills_count": 0, "pending_skills": [], "pending_memory_count": 0, "pending_memory": [], "preflight_open": []}))
            raise AssertionError(f"Unexpected cmd: {joined}")

        res, rc = scf.run_cli(["--rules", "--apply", "--fallback"], self._make_cfg(handler))
        self.assertEqual(rc, 1)
        self.assertFalse(res["ok"])
        self.assertNotIn("staged_apply", res)

    @mock.patch.dict(os.environ, {"HARDSTOPS_STRICT": "1"})  # UMRN-label rule is strict-only since 19 Dec 2026 (core filter)
    def test_rules_apply_sensitive_core_routes_through_fallback_even_when_8642_healthy(self) -> None:
        (self.root / "core.md").write_text("# Rules\nThe UMRN list is draft-only.\n", encoding="utf-8")
        core_sha = scf.sha256_normalized((self.root / "core.md").read_text("utf-8"))
        calls: list[str] = []

        def handler(cmd, **_kwargs):
            joined = " ".join(cmd)
            calls.append(joined)
            if "dispatch-cloud.ps1" in joined and "-Health" in cmd:
                return _cp(json.dumps({"ok": True, "transport": "tailscale-https-443"}))
            if "dispatch-cloud.ps1" in joined:
                raise AssertionError(f"Sensitive core.md must never dispatch via :8642: {joined}")
            if "sync-cloud-rules.ps1" in joined and "-Send" in cmd:
                return _cp("cloud reported the expected fingerprint", "", 0)
            if cmd[0] == "ssh":
                return _cp(json.dumps({
                    "ok": True,
                    "soul": {"status": "ok", "sha256": core_sha, "multiple_blocks": False},
                    "files": {
                        "skills/auto-capabilities/SKILL.md": self.auto_sha,
                        "skills/remember/SKILL.md": self.rem_sha,
                        "skills/self-heal-surgeon/SKILL.md": None,
                    },
                }))
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": core_sha, "multiple_blocks": False}))
            if "-List" in cmd:
                return _cp(json.dumps({"ok": True, "api_runs": [], "api_waiting_count": 0, "pending_skills_count": 0, "pending_skills": [], "pending_memory_count": 0, "pending_memory": [], "preflight_open": []}))
            raise AssertionError(f"Unexpected cmd: {joined}")

        # Without -Fallback: blocked locally before any dispatch
        res_no, rc_no = scf.run_cli(["--rules", "--apply"], self._make_cfg(handler))
        self.assertEqual(rc_no, 2)
        self.assertTrue(res_no["blocked"])
        self.assertEqual(res_no["reason"], "patient_umrn")
        self.assertEqual(calls, [])

        # With -Fallback: routes through sync-cloud-rules.ps1 -Send even when :8642 is healthy
        calls.clear()
        res_fb, rc_fb = scf.run_cli(["--rules", "--apply", "--fallback"], self._make_cfg(handler))
        self.assertEqual(rc_fb, 0)
        self.assertTrue(res_fb["ok"])
        self.assertEqual(res_fb["transport"], "inbox-fallback")
        self.assertIn("patient_umrn", res_fb["fallback_reason"])
        self.assertTrue(any("sync-cloud-rules.ps1" in c and "-Send" in c for c in calls))

    def test_rules_apply_rejects_fallback_with_instruction(self) -> None:
        calls: list[str] = []

        def handler(cmd, **_kwargs):
            joined = " ".join(cmd)
            calls.append(joined)
            if "dispatch-cloud.ps1" in joined and "-Health" in cmd:
                return _cp(json.dumps({"ok": False, "error": "down"}), "", 1)
            raise AssertionError(f"Should not invoke fallback or dispatch: {joined}")

        # --instruction + --fallback must be rejected cleanly without invoking sync-cloud-rules.ps1 -Send
        res, rc = scf.run_cli(
            ["--rules", "--apply", "--instruction", "Tighten rule 3 wording.", "--fallback"],
            self._make_cfg(handler),
        )
        self.assertEqual(rc, 2)
        self.assertFalse(res["ok"])
        self.assertIn("-Fallback cannot be combined with -Instruction", res["error"])
        self.assertFalse(any("sync-cloud-rules.ps1" in c for c in calls))

        # --instruction without --fallback when :8642 is down fails with exit 1 and accurate hint
        calls.clear()
        res_down, rc_down = scf.run_cli(
            ["--rules", "--apply", "--instruction", "Tighten rule 3 wording."],
            self._make_cfg(handler),
        )
        self.assertEqual(rc_down, 1)
        self.assertFalse(res_down["ok"])
        self.assertIn("-Fallback is not supported with -Instruction", res_down["error"])
        self.assertFalse(any("sync-cloud-rules.ps1" in c for c in calls))

    def test_skill_apply_fails_when_post_dispatch_ssh_or_approvals_probe_fails(self) -> None:
        empty_approvals = json.dumps({
            "ok": True,
            "api_runs": [],
            "api_waiting_count": 0,
            "pending_skills_count": 0,
            "pending_skills": [],
            "pending_memory_count": 0,
            "pending_memory": [],
            "preflight_open": [],
        })

        # 1. Post-dispatch SSH probe failure (verify_rc == 2)
        def handler_ssh_fail(cmd, **_kwargs):
            joined = " ".join(cmd)
            if "sync_delivery.py" in joined:
                return _cp("same ...", "", 0)
            if "dispatch-cloud.ps1" in joined:
                return _cp(json.dumps({"ok": True, "transport": "ssh-api-8642", "run_id": "run_1", "reply": "Done"}))
            if "-List" in cmd:
                return _cp(empty_approvals)
            if cmd[0] == "ssh":
                return _cp("", "Connection timed out", 255)
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": self.core_sha, "multiple_blocks": False}))
            raise AssertionError(f"Unexpected cmd: {joined}")

        res_ssh, rc_ssh = scf.run_cli(["--skill", "auto-capabilities", "--apply"], self._make_cfg(handler_ssh_fail))
        self.assertEqual(rc_ssh, 2)
        self.assertFalse(res_ssh["ok"])
        self.assertEqual(res_ssh["status"], "error")
        self.assertIn("Post-dispatch verification probe failed", res_ssh["error"])

        # 2. Post-dispatch approvals probe failure (verify_rc == 2)
        list_calls = {"n": 0}

        def handler_approvals_fail(cmd, **_kwargs):
            joined = " ".join(cmd)
            if "sync_delivery.py" in joined:
                return _cp("same ...", "", 0)
            if "dispatch-cloud.ps1" in joined:
                return _cp(json.dumps({"ok": True, "transport": "ssh-api-8642", "run_id": "run_2", "reply": "Done"}))
            if "-List" in cmd:
                list_calls["n"] += 1
                if list_calls["n"] == 1:
                    return _cp(empty_approvals)
                return _cp("", "approve-cloud list failed", 1)
            if cmd[0] == "ssh":
                return _cp(self._default_ssh_out())
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": self.core_sha, "multiple_blocks": False}))
            raise AssertionError(f"Unexpected cmd: {joined}")

        res_app, rc_app = scf.run_cli(["--skill", "auto-capabilities", "--apply"], self._make_cfg(handler_approvals_fail))
        self.assertEqual(rc_app, 2)
        self.assertFalse(res_app["ok"])
        self.assertEqual(res_app["status"], "error")
        self.assertIn("Post-dispatch verification probe failed", res_app["error"])

    def test_skill_apply_exact_content_fails_when_cloud_unchanged_without_approval(self) -> None:
        empty_approvals = json.dumps({
            "ok": True,
            "api_runs": [],
            "api_waiting_count": 0,
            "pending_skills_count": 0,
            "pending_skills": [],
            "pending_memory_count": 0,
            "pending_memory": [],
            "preflight_open": [],
        })

        # 1. Exact-content delivery leaves Cloud file unchanged and stages no approval -> fails cleanly
        def handler_noop(cmd, **_kwargs):
            joined = " ".join(cmd)
            if "sync_delivery.py" in joined:
                return _cp("same ...", "", 0)
            if "dispatch-cloud.ps1" in joined:
                return _cp(json.dumps({"ok": True, "transport": "ssh-api-8642", "run_id": "run_noop", "reply": "Acknowledged"}))
            if "-List" in cmd:
                return _cp(empty_approvals)
            if cmd[0] == "ssh":
                return _cp(self._default_ssh_out(auto_sha="0" * 64))
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": self.core_sha, "multiple_blocks": False}))
            raise AssertionError(f"Unexpected cmd: {joined}")

        res_noop, rc_noop = scf.run_cli(["--skill", "auto-capabilities", "--apply"], self._make_cfg(handler_noop))
        self.assertEqual(rc_noop, 1)
        self.assertFalse(res_noop["ok"])
        self.assertEqual(res_noop["status"], "unverified")
        self.assertIn("auto-capabilities", res_noop["error"])

        # 2. Exact-content delivery stages a genuine pending approval -> ok=True, status="pending_approval", exit 0
        state = {"dispatched": False}

        def handler_staged(cmd, **_kwargs):
            joined = " ".join(cmd)
            if "sync_delivery.py" in joined:
                return _cp("same ...", "", 0)
            if "dispatch-cloud.ps1" in joined:
                state["dispatched"] = True
                return _cp(json.dumps({"ok": True, "transport": "ssh-api-8642", "run_id": "run_st", "reply": "Staged a1b2c3d4"}))
            if "-List" in cmd:
                if not state["dispatched"]:
                    return _cp(empty_approvals)
                return _cp(json.dumps({
                    "ok": True,
                    "api_runs": [],
                    "api_waiting_count": 0,
                    "pending_skills_count": 1,
                    "pending_skills": [{"id": "a1b2c3d4", "summary": "update auto-capabilities"}],
                    "pending_memory_count": 0,
                    "pending_memory": [],
                    "preflight_open": [],
                }))
            if "-Skills" in cmd and "-Diff" in cmd:
                return _cp(json.dumps({"ok": True, "subsystem": "skills", "action": "diff", "target": "a1b2c3d4", "output": "--- a\n+++ b"}))
            if cmd[0] == "ssh":
                return _cp(self._default_ssh_out(auto_sha="0" * 64))
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": self.core_sha, "multiple_blocks": False}))
            raise AssertionError(f"Unexpected cmd: {joined}")

        res_st, rc_st = scf.run_cli(["--skill", "auto-capabilities", "--apply"], self._make_cfg(handler_staged))
        self.assertEqual(rc_st, 0)
        self.assertTrue(res_st["ok"])
        self.assertEqual(res_st["status"], "pending_approval")

        # 3. Exact-content delivery updates Cloud to match local mirror -> ok=True, status="applied", exit 0
        def handler_applied(cmd, **_kwargs):
            joined = " ".join(cmd)
            if "sync_delivery.py" in joined:
                return _cp("same ...", "", 0)
            if "dispatch-cloud.ps1" in joined:
                return _cp(json.dumps({"ok": True, "transport": "ssh-api-8642", "run_id": "run_ok", "reply": "Applied"}))
            if "-List" in cmd:
                return _cp(empty_approvals)
            if cmd[0] == "ssh":
                return _cp(self._default_ssh_out(auto_sha=self.auto_sha))
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": self.core_sha, "multiple_blocks": False}))
            raise AssertionError(f"Unexpected cmd: {joined}")

        res_ok, rc_ok = scf.run_cli(["--skill", "auto-capabilities", "--apply"], self._make_cfg(handler_applied))
        self.assertEqual(rc_ok, 0)
        self.assertTrue(res_ok["ok"])
        self.assertEqual(res_ok["status"], "applied")

    def test_skill_apply_with_instruction_stages_and_inspects_diff_without_auto_approve(self) -> None:
        state = {"dispatched": False}
        calls: list[list[str]] = []

        def handler(cmd, **_kwargs):
            calls.append(cmd)
            joined = " ".join(cmd)
            if "sync_delivery.py" in joined:
                return _cp("same ...", "", 0)
            if "dispatch-cloud.ps1" in joined:
                state["dispatched"] = True
                return _cp(json.dumps({"ok": True, "transport": "ssh-api-8642", "run_id": "run_sk", "reply": "Staged f4f72eb0"}))
            if "-List" in cmd:
                if not state["dispatched"]:
                    return _cp(json.dumps({"ok": True, "api_runs": [], "api_waiting_count": 0, "pending_skills_count": 0, "pending_skills": [], "pending_memory_count": 0, "pending_memory": [], "preflight_open": []}))
                return _cp(json.dumps({
                    "ok": True,
                    "api_runs": [],
                    "api_waiting_count": 0,
                    "pending_skills_count": 1,
                    "pending_skills": [{"id": "f4f72eb0", "summary": "patch remember/SKILL.md"}],
                    "pending_memory_count": 0,
                    "pending_memory": [],
                    "preflight_open": [],
                }))
            if "-Skills" in cmd and "-Diff" in cmd:
                return _cp(json.dumps({"ok": True, "subsystem": "skills", "action": "diff", "target": "f4f72eb0", "output": "--- a\n+++ b"}))
            if cmd[0] == "ssh":
                return _cp(self._default_ssh_out())
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": self.core_sha, "multiple_blocks": False}))
            raise AssertionError(f"Unexpected cmd: {joined}")

        res, rc = scf.run_cli(
            ["--skill", "remember", "--apply", "--instruction", "Add bounded parallel writes."],
            self._make_cfg(handler),
        )
        self.assertEqual(rc, 0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "pending_approval")
        self.assertEqual(res["pending_actions"][0]["id"], "f4f72eb0")
        self.assertIn("-Skills f4f72eb0 -Json", res["pending_actions"][0]["command"])
        self.assertEqual(len(res["staged_diffs"]), 1)
        self.assertEqual(res["executed_approvals"], [])
        # Ensure approve-cloud.ps1 was NEVER called without -List or -Diff
        for c in calls:
            if "approve-cloud.ps1" in " ".join(c):
                self.assertTrue("-List" in c or "-Diff" in c, msg=f"Unexpected approve call: {c}")

    def test_approve_words_refused_unless_exact_match_and_executed_when_exact(self) -> None:
        bundle_sha = "abcdef123456" + ("0" * 52)
        actions = scf.format_approval_commands(
            self._make_cfg(lambda *_a, **_k: _cp()),
            before={"pending_skills": [], "api_runs": [], "preflight_open": []},
            after={
                "pending_skills": [],
                "api_runs": [],
                "preflight_open": [{"task_id": "PLAN-XYZ", "status": "open", "bundle_sha256": bundle_sha}],
            },
            sender="antigravity",
        )
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["kind"], "apply_guard")
        self.assertIn("-ApplyGuard PLAN-XYZ -BundleSha abcdef123456", actions[0]["command"])

        called: list[list[str]] = []

        def handler(cmd, **_kwargs):
            called.append(cmd)
            return _cp(json.dumps({"ok": True, "action": "apply-guard", "task_id": "PLAN-XYZ"}))

        cfg = self._make_cfg(handler)
        # Wrong wording refused
        ok_bad, _, err_bad = scf.maybe_execute_approval(cfg, actions, "yes go ahead", sender="antigravity")
        self.assertFalse(ok_bad)
        self.assertIn("Apply guard PLAN-XYZ abcdef123456", err_bad or "")
        self.assertEqual(called, [])

        # Exact wording executes
        ok_good, executed, err_good = scf.maybe_execute_approval(
            cfg, actions, "Apply guard PLAN-XYZ abcdef123456", sender="antigravity"
        )
        self.assertTrue(ok_good, msg=err_good)
        self.assertEqual(len(executed), 1)
        self.assertIn("-ApplyGuard", called[0])
        self.assertIn("-TokenOnly", called[0])

    def test_json_output_and_human_report(self) -> None:
        def handler(cmd, **_kwargs):
            if cmd[0] == "ssh":
                return _cp(self._default_ssh_out())
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": self.core_sha, "multiple_blocks": False}))
            if "-List" in cmd:
                return _cp(json.dumps({"ok": True, "api_runs": [], "api_waiting_count": 0, "pending_skills_count": 0, "pending_skills": [], "pending_memory_count": 0, "pending_memory": [], "preflight_open": []}))
            raise AssertionError(cmd)

        cfg = self._make_cfg(handler)
        res, rc = scf.run_cli(["--check", "--json"], cfg)
        self.assertEqual(rc, 0)
        encoded = json.dumps(res)
        self.assertEqual(json.loads(encoded)["status"], "match")
        report = scf.format_human_report(res)
        self.assertIn("sync-cloud-fast -Check", report)
        self.assertIn("Pending approvals: total=0", report)

        # Also test CLI main() --help exits 0 cleanly
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            with self.assertRaises(SystemExit) as ctx:
                scf.main(["--help"])
        self.assertEqual(ctx.exception.code, 0)

    def test_rules_apply_verify_rc_2_not_masked_by_new_actions(self) -> None:
        state = {"dispatched": False}

        def handler(cmd, **_kwargs):
            joined = " ".join(cmd)
            if "dispatch-cloud.ps1" in joined and "-Health" in cmd:
                return _cp(json.dumps({"ok": True, "transport": "tailscale-https-443"}))
            if "dispatch-cloud.ps1" in joined:
                state["dispatched"] = True
                return _cp(json.dumps({"ok": True, "transport": "ssh-api-8642", "run_id": "run_x"}))
            if "-List" in cmd:
                if not state["dispatched"]:
                    return _cp(json.dumps({"ok": True, "api_runs": [], "api_waiting_count": 0, "pending_skills_count": 0, "pending_skills": [], "pending_memory_count": 0, "pending_memory": [], "preflight_open": []}))
                return _cp(json.dumps({
                    "ok": True,
                    "api_runs": [],
                    "api_waiting_count": 0,
                    "pending_skills_count": 1,
                    "pending_skills": [{"id": "sk_unrelated", "summary": "other"}],
                    "pending_memory_count": 0,
                    "pending_memory": [],
                    "preflight_open": [],
                }))
            if cmd[0] == "ssh":
                return _cp("", "Connection timed out", 255)
            if "--rules-sha" in cmd:
                return _cp(json.dumps({"ok": True, "sha256": self.core_sha, "multiple_blocks": False}))
            raise AssertionError(f"Unexpected cmd: {joined}")

        res, rc = scf.run_cli(["--rules", "--apply"], self._make_cfg(handler))
        self.assertEqual(rc, 2)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "error")
        self.assertIn("Post-dispatch verification probe failed", res["error"])

    def test_approve_words_targets_matching_action_when_unrelated_pending_exists(self) -> None:
        bundle_sha = "abcdef123456" + ("0" * 52)
        actions = scf.format_approval_commands(
            self._make_cfg(lambda *_a, **_k: _cp()),
            before={"pending_skills": [], "api_runs": [], "preflight_open": []},
            after={
                "pending_skills": [{"id": "sk_other", "summary": "unrelated"}],
                "api_runs": [],
                "preflight_open": [{"task_id": "PLAN-GUARD", "status": "open", "bundle_sha256": bundle_sha}],
            },
            sender="antigravity",
        )
        called: list[list[str]] = []

        def handler(cmd, **_kwargs):
            called.append(cmd)
            return _cp(json.dumps({"ok": True, "action": "apply-guard", "task_id": "PLAN-GUARD"}))

        ok, executed, err = scf.maybe_execute_approval(
            self._make_cfg(handler), actions, "Apply guard PLAN-GUARD abcdef123456", sender="antigravity"
        )
        self.assertTrue(ok, msg=err)
        self.assertEqual(len(executed), 1)
        self.assertEqual(executed[0]["id"], "PLAN-GUARD")
        self.assertEqual(len(called), 1)

    def test_dispatch_passes_deterministic_idempotency_key_and_fallback_handles_timeout(self) -> None:
        keys: list[str] = []

        def handler(cmd, **_kwargs):
            if "-IdempotencyKey" in cmd:
                keys.append(cmd[cmd.index("-IdempotencyKey") + 1])
            if "sync-cloud-rules.ps1" in " ".join(cmd):
                raise subprocess.TimeoutExpired(cmd, 1800)
            return _cp(json.dumps({"ok": True, "transport": "ssh-api-8642"}))

        cfg = self._make_cfg(handler)
        scf.dispatch_prompt(cfg, prompt_text="Hello\n", sender="antigravity", session="s1", timeout_sec=30)
        scf.dispatch_prompt(cfg, prompt_text="Hello\r\n", sender="antigravity", session="s1", timeout_sec=30)
        self.assertEqual(len(keys), 2)
        self.assertEqual(keys[0], keys[1])
        self.assertTrue(keys[0].startswith("sync-"))

        res_to, rc_to = scf._run_rules_inbox_fallback(cfg, self.core_sha, reason="down")
        self.assertEqual(rc_to, 1)
        self.assertFalse(res_to["ok"])
        self.assertTrue(res_to["timed_out"])
        self.assertEqual(res_to["fallback_rc"], 124)

    def test_all_skills_partial_failure_reports_succeeded_and_not_attempted(self) -> None:
        empty_approvals = json.dumps({
            "ok": True,
            "api_runs": [],
            "api_waiting_count": 0,
            "pending_skills_count": 0,
            "pending_skills": [],
            "pending_memory_count": 0,
            "pending_memory": [],
            "preflight_open": [],
        })
        disp_calls = {"n": 0}

        def handler(cmd, **_kwargs):
            joined = " ".join(cmd)
            if "sync_delivery.py" in joined:
                return _cp("same ...", "", 0)
            if "-List" in cmd:
                return _cp(empty_approvals)
            if "dispatch-cloud.ps1" in joined:
                disp_calls["n"] += 1
                if disp_calls["n"] == 1:
                    return _cp(json.dumps({"ok": True, "transport": "ssh-api-8642"}))
                return _cp(json.dumps({"ok": False, "error": "boom"}), "", 1)
            raise AssertionError(f"Unexpected cmd: {joined}")

        # Add the 3rd mirror file so all 3 skills are attempted (1 ok, 2 fail, 3 not_attempted)
        third_dir = self.home / "hermes-cloud-mirror" / "skills" / "self-heal-surgeon"
        third_dir.mkdir(parents=True, exist_ok=True)
        (third_dir / "SKILL.md").write_text("---\nname: self-heal-surgeon\n---\nSafe heal.\n", encoding="utf-8")

        res, rc = scf.run_cli(["--all-skills", "--apply"], self._make_cfg(handler))
        self.assertEqual(rc, 1)
        self.assertFalse(res["ok"])
        self.assertTrue(res["partial"])
        self.assertEqual(res["succeeded"], ["auto-capabilities"])
        self.assertEqual(res["failed"], "remember")
        self.assertEqual(res["not_attempted"], ["self-heal-surgeon"])

    def test_prompts_preserve_self_heal_guard_and_no_bypass_wording(self) -> None:
        cfg = self._make_cfg(lambda *_a, **_k: _cp())
        spec = scf.load_mirror_skills(cfg)[0]
        core_text = "# Core rules\nSafe standing guidance.\n"
        skill_text = "---\nname: auto-capabilities\n---\nSafe skill body.\n"

        rules_full = scf.build_rules_prompt(core_text, self.core_sha, "")
        rules_targeted = scf.build_rules_prompt(core_text, self.core_sha, "Clarify check-in wording.")
        skill_full = scf.build_skill_prompt(spec, skill_text, "")
        skill_targeted = scf.build_skill_prompt(spec, None, "Add read-back reminder.")

        for prompt in (rules_full, rules_targeted):
            self.assertIn("self-heal-begin guard", prompt)
            self.assertIn("do not bypass approvals", prompt)
            self.assertIn("ESTOP", prompt)
            self.assertIn("patient-filter", prompt)
            self.assertIn("OPENCLAW_SHA256=", prompt)
            self.assertIsNone(scf.check_sensitive(prompt, cfg.dispatch_api_py))

        for prompt in (skill_full, skill_targeted):
            self.assertIn("native /skills staging", prompt)
            self.assertIn("self-heal-begin guard", prompt)
            self.assertIn("do not bypass approvals", prompt)
            self.assertIn("ESTOP", prompt)
            self.assertIn("patient-filter", prompt)
            self.assertIsNone(scf.check_sensitive(prompt, cfg.dispatch_api_py))


if __name__ == "__main__":
    unittest.main()
