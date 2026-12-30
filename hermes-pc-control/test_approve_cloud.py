import contextlib
import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("approve_cloud", HERE / "_approve-cloud.py")
ac = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ac)

SHA = "a" * 64
PLAN = "PLAN-X1"
REF = "Claude chat card cmsg_abc 2026-12-14 21:58 AWST"


class Harness(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        key = pathlib.Path(self.td.name) / "key"
        key.write_text("x")
        self.audit = pathlib.Path(self.td.name) / "audit.jsonl"
        self.signed = []
        self.ssh_calls = []
        self.sleeps = []
        self.health_rcs = [0]
        self.health_outs = ["Overall: OK"]  # post-apply outputs
        self.baseline_rc = 0
        self.baseline_out = "Overall: OK"
        self.applied = False
        self.apply_rc = 0
        self.now = 1000.0
        self.health_cost = 0.0
        self.health_timeouts = []

        def fake_sign(**kw):
            self.signed.append(kw)
            return {"payload": {"nonce": str(len(self.signed)), "action": kw["action"], "operator_words": kw["words"]}, "sig": "s"}

        def fake_ssh(cmd, stdin_text=None, timeout=30):
            self.ssh_calls.append(cmd)
            if "cloud_health_check" in cmd and not self.applied:
                return self.baseline_rc, self.baseline_out, ""
            if "cloud_health_check" in cmd:
                self.health_timeouts.append(timeout)
                self.now += self.health_cost
                rc = self.health_rcs.pop(0) if len(self.health_rcs) > 1 else self.health_rcs[0]
                out = self.health_outs.pop(0) if len(self.health_outs) > 1 else self.health_outs[0]
                return rc, out, ""
            if "apply-bundle" in cmd:
                self.applied = True
                return self.apply_rc, '{"status":"applied"}', ""
            return 0, '{"status":"confirmed"}', ""

        for p in (
            mock.patch.object(ac, "PRIVATE_KEY_PATH", key),
            mock.patch.object(ac, "AUDIT_LOG_PATH", self.audit),
            mock.patch.object(ac, "sign_proof", fake_sign),
            mock.patch.object(ac, "ssh_run", fake_ssh),
            mock.patch.object(ac, "check_not_incoming_ssh", lambda env=None: (True, None)),
            mock.patch.object(ac.time, "sleep", self._sleep),
            mock.patch.object(ac.time, "monotonic", lambda: self.now),
        ):
            p.start()
            self.addCleanup(p.stop)

    def _sleep(self, s):
        self.sleeps.append(s)
        self.now += s

    def run_main(self, *argv):
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["x", *argv]), contextlib.redirect_stdout(buf):
            rc = ac.main()
        return rc, json.loads(buf.getvalue().strip().splitlines()[-1])

    def apply_args(self, *extra):
        return ["--apply-bundle", PLAN, "--manifest", "m.json", "--expect-sha", SHA, "--from", "claude-chat", *extra]


class CanonicalWords(Harness):
    def test_canonical_words_filled(self):
        rc, out = self.run_main("--confirm-task", PLAN, "--from", "claude-chat", "--canonical-words", "--approval-ref", REF)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.signed[0]["words"], f"Confirm {PLAN}")
        self.assertEqual(out["approval_ref"], REF)
        self.assertIn(REF, self.audit.read_text())

    def test_canonical_apply_bundle_words(self):
        rc, _ = self.run_main(*self.apply_args("--canonical-words", "--approval-ref", REF))
        self.assertEqual(rc, 0)
        self.assertEqual(self.signed[0]["words"], f"Apply bundle {PLAN} {SHA}")

    def test_approval_ref_required_with_canonical_words(self):
        rc, out = self.run_main("--confirm-task", PLAN, "--from", "claude-chat", "--canonical-words")
        self.assertEqual(rc, 2)
        self.assertIn("--approval-ref", out["error"])
        self.assertEqual(self.signed, [])

    def test_approval_ref_sensitive_rejected(self):
        rc, out = self.run_main("--confirm-task", PLAN, "--from", "claude-chat", "--canonical-words",
                                "--approval-ref", "Bearer abcdefghijkl")
        self.assertEqual(rc, 2)
        self.assertTrue(out["blocked"])

    def test_legacy_words_unchanged(self):
        rc, out = self.run_main("--confirm-task", PLAN, "--from", "codex", "--words", "wrong")
        self.assertEqual(rc, 2)
        self.assertIn("must match exact authorizing phrase", out["error"])
        rc, out = self.run_main("--confirm-task", PLAN, "--from", "codex", "--words", f"Confirm {PLAN}")
        self.assertEqual(rc, 0)
        self.assertNotIn("approval_ref", out)


class DeployCanonical(Harness):
    def test_canonical_words_rejected_for_deploys(self):
        c = "c" * 64
        for flag in ("--deploy-task", "--confirm-deploy"):
            rc, out = self.run_main(flag, PLAN, "--from", "claude-chat", "--expect-sha", SHA, "--candidate-sha", c,
                                    "--canonical-words", "--approval-ref", REF)
            self.assertEqual(rc, 2)
            self.assertIn("explicit --words", out["error"])
        self.assertEqual(self.signed, [])


    def test_direct_rule(self):
        c = "c" * 64
        ref = f"codex/test 2026-12-16 09:57 AWST {PLAN} {SHA}"
        base = ["--rule", "--from", "codex", "--expect-sha", SHA, "--candidate-sha", c,
                "--canonical-words", "--approval-ref", ref, "--words", "ok... I approve."]
        deploy = ["--deploy-task", PLAN, "--manifest", "m", "--candidate", "c"]
        confirm = ["--confirm-deploy", PLAN, "--challenge", "f"*32]
        for extra in (["--words", "go ahead if tested"], ["--words", "do not go ahead"],
                      ["--words", "yes if tested"], ["--words", "no"], ["--approval-ref", REF],
                      ["--expect-sha", "d"*64], ["--deploy-task", "PLAN-X2"], ["--token-only"]):
            self.assertEqual(self.run_main(*deploy, *base, *extra)[0], 2)
        self.assertEqual(self.run_main(*confirm, *base)[0], 2)
        self.assertFalse(self.signed)
        with mock.patch.object(ac, "ssh_run", return_value=(1, "{}", "")):
            self.assertEqual(self.run_main(*deploy, *base, "--words", "go ahead")[0], 1)
        self.assertEqual(self.signed.pop()["words"], f"Approve live deploy {PLAN} {c} {SHA}")
        self.assertIn("go ahead", self.audit.read_text())
        self.assertEqual(self.run_main(*confirm, *base, "--words", "go ahead")[0], 2)
        receipt = dict(task_id=PLAN, status="verified-pending", confirmation_challenge="f"*32, manifest_sha256=SHA, candidate_sha256=c)
        with mock.patch.object(ac, "ssh_run", return_value=(0, json.dumps(receipt), "")):
            self.assertEqual(self.run_main(*deploy, *base)[0], 0)
        self.assertIn("ok... I approve.", self.audit.read_text())
        self.assertEqual(self.run_main(*confirm, *base, "--challenge", "e"*32)[0], 2)
        self.assertEqual(self.run_main(*confirm, *base, "--candidate-sha", "d"*64)[0], 2)
        self.assertEqual(self.run_main(*confirm, *base)[0], 0)
        self.assertEqual([s["words"] for s in self.signed],
                         [f"{verb} live deploy {PLAN} {c} {SHA}" for verb in ("Approve", "Confirm")])


class ApplyAndConfirm(Harness):
    def test_confirms_after_health_pass(self):
        self.health_rcs = [1, 0]
        rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--confirm-wait", "60"))
        self.assertEqual(rc, 0, out)
        self.assertTrue(out["confirmed"])
        self.assertEqual(self.sleeps, [20, 30])
        self.assertIn("cloud_health_check.py --snapshot", self.ssh_calls[2])
        self.assertIn("preflight_rollback.py confirm", self.ssh_calls[-1])
        self.assertEqual([s["action"] for s in self.signed], ["apply-bundle", "confirm"])
        self.assertEqual(self.signed[1]["words"], f"Confirm {PLAN}")
        self.assertNotEqual(self.signed[0], self.signed[1])

    def test_baseline_parsed_and_pass_when_count_equal(self):
        self.baseline_out = "noise\nOverall: PROBLEM (3)\n"; self.health_outs = ["Overall: PROBLEM (3)"]
        rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--settle", "0"))
        self.assertEqual(rc, 0, out)
        self.assertTrue(out["confirmed"])
        self.assertIn("cloud_health_check", self.ssh_calls[0])
        self.assertIn("apply-bundle", self.ssh_calls[1])

    def test_pass_when_count_drops(self):
        self.baseline_out = "Overall: PROBLEM (3)"; self.health_outs = ["Overall: OK"]
        rc, _ = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--settle", "0"))
        self.assertEqual(rc, 0)

    def test_fail_when_count_rises(self):
        self.baseline_out = "Overall: PROBLEM (3)"; self.health_outs = ["Overall: PROBLEM (4)"]
        rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--confirm-wait", "60", "--settle", "0"))
        self.assertEqual(rc, 1)
        self.assertFalse(out["confirmed"])
        self.assertFalse(any("preflight_rollback.py confirm" in c for c in self.ssh_calls))

    def test_fail_when_ok_baseline_then_problem(self):
        self.baseline_out = "Overall: OK"; self.health_outs = ["Overall: PROBLEM (1)"]
        rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--confirm-wait", "60", "--settle", "0"))
        self.assertEqual(rc, 1)
        self.assertFalse(out["confirmed"])

    def test_fail_when_post_apply_unparseable(self):
        self.baseline_out = "Overall: OK"; self.health_outs = ["garbage"]
        rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--confirm-wait", "60", "--settle", "0"))
        self.assertEqual(rc, 1)
        self.assertFalse(out["confirmed"])

    def test_refuse_on_unparseable_baseline(self):
        self.baseline_out = "no overall line here"
        rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm"))
        self.assertEqual(rc, 2)
        self.assertEqual(out["stage"], "baseline")
        self.assertFalse(out["applied"])
        self.assertEqual(self.signed, [])
        self.assertFalse(any("apply-bundle" in c for c in self.ssh_calls))

    def test_refuse_on_baseline_nonzero_rc(self):
        self.baseline_rc = 2
        rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm"))
        self.assertEqual(rc, 2)
        self.assertEqual(self.signed, [])

    def test_custom_health_cmd_rejected(self):
        rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--health-cmd", "HC"))
        self.assertEqual(rc, 2)
        self.assertEqual(self.signed, [])
        self.assertEqual(self.ssh_calls, [])

    def test_default_health_cmd_explicit_ok(self):
        rc, _ = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--health-cmd", ac.DEFAULT_HEALTH_CMD))
        self.assertEqual(rc, 0)

    def test_settle_range_and_default(self):
        rc, _ = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--settle", "61"))
        self.assertEqual(rc, 2)
        rc, _ = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm"))
        self.assertEqual(rc, 0)
        self.assertEqual(self.sleeps, [20])
        self.sleeps.clear()
        rc, _ = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--settle", "0"))
        self.assertEqual(rc, 0)
        self.assertEqual(self.sleeps, [])

    def test_no_confirm_when_health_fails(self):
        self.health_rcs = [1]
        rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--confirm-wait", "60", "--settle", "0"))
        self.assertEqual(rc, 1)
        self.assertFalse(out["confirmed"])
        self.assertIn("NOT confirming", out["error"])
        self.assertEqual(self.sleeps, [30, 30])
        self.assertEqual([s["action"] for s in self.signed], ["apply-bundle"])
        self.assertFalse(any("preflight_rollback.py confirm" in c for c in self.ssh_calls))

    def test_slow_health_counts_against_deadline(self):
        self.health_rcs = [1]
        self.health_cost = 50.0
        rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--confirm-wait", "100", "--settle", "0"))
        self.assertEqual(rc, 1)
        self.assertFalse(out["confirmed"])
        self.assertTrue(all(t <= 60 for t in self.health_timeouts))
        self.assertLessEqual(min(self.health_timeouts), 50)  # last call bounded by remaining time
        self.assertFalse(any("preflight_rollback.py confirm" in c for c in self.ssh_calls))

    def test_healthy_but_past_deadline_not_confirmed(self):
        self.health_cost = 70.0  # passes, but only after the 60 s deadline
        rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--confirm-wait", "60", "--settle", "0"))
        self.assertEqual(rc, 1)
        self.assertFalse(out["confirmed"])
        self.assertFalse(any("preflight_rollback.py confirm" in c for c in self.ssh_calls))

    def test_wait_capped_at_780(self):
        self.health_rcs = [1]
        rc, _ = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--confirm-wait", "780", "--settle", "60"))
        self.assertEqual(rc, 1)
        self.assertLessEqual(self.now - 1000.0, 780 + 1e-6)

    def test_apply_and_confirm_only_with_apply_bundle(self):
        for extra in (["--confirm-task", PLAN], ["--apply-guard", PLAN, "--bundle-sha", SHA]):
            rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", *extra))
            self.assertEqual(rc, 2, extra)
            self.assertEqual(self.signed, [])

    def test_apply_failure_skips_health(self):
        self.apply_rc = 1
        rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm"))
        self.assertEqual(rc, 1)
        self.assertEqual(out["stage"], "apply")
        self.assertEqual(len(self.ssh_calls), 2)  # baseline snapshot + apply, no post-apply health

    def test_rejects_token_only(self):
        rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--token-only"))
        self.assertEqual(rc, 2)
        self.assertIn("--token-only", out["error"])
        self.assertEqual(self.signed, [])

    def test_requires_approval_ref_and_wait_cap(self):
        rc, out = self.run_main(*self.apply_args("--apply-and-confirm"))
        self.assertEqual(rc, 2)
        self.assertIn("--approval-ref", out["error"])
        rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--confirm-wait", "781"))
        self.assertEqual(rc, 2)
        rc, out = self.run_main(*self.apply_args("--words", f"Apply bundle {PLAN} {SHA}"))
        self.assertEqual(rc, 2)
        self.assertIn("--approval-ref", out["error"])


if __name__ == "__main__":
    unittest.main()
