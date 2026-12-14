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
        self.apply_rc = 0

        def fake_sign(**kw):
            self.signed.append(kw)
            return {"payload": {"nonce": str(len(self.signed)), "action": kw["action"], "operator_words": kw["words"]}, "sig": "s"}

        def fake_ssh(cmd, stdin_text=None, timeout=30):
            self.ssh_calls.append(cmd)
            if "cloud_health_check" in cmd or cmd == "HC":
                rc = self.health_rcs.pop(0) if len(self.health_rcs) > 1 else self.health_rcs[0]
                return rc, "{}", ""
            if "apply-bundle" in cmd:
                return self.apply_rc, '{"status":"applied"}', ""
            return 0, '{"status":"confirmed"}', ""

        for p in (
            mock.patch.object(ac, "PRIVATE_KEY_PATH", key),
            mock.patch.object(ac, "AUDIT_LOG_PATH", self.audit),
            mock.patch.object(ac, "sign_proof", fake_sign),
            mock.patch.object(ac, "ssh_run", fake_ssh),
            mock.patch.object(ac, "check_not_incoming_ssh", lambda env=None: (True, None)),
            mock.patch.object(ac.time, "sleep", lambda s: self.sleeps.append(s)),
        ):
            p.start()
            self.addCleanup(p.stop)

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


class ApplyAndConfirm(Harness):
    def test_confirms_after_health_pass(self):
        self.health_rcs = [1, 0]
        rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--confirm-wait", "60"))
        self.assertEqual(rc, 0, out)
        self.assertTrue(out["confirmed"])
        self.assertEqual(self.sleeps, [30])
        self.assertIn("cloud_health_check.py --json", self.ssh_calls[1])
        self.assertIn("preflight_rollback.py confirm", self.ssh_calls[-1])
        self.assertEqual([s["action"] for s in self.signed], ["apply-bundle", "confirm"])
        self.assertEqual(self.signed[1]["words"], f"Confirm {PLAN}")
        self.assertNotEqual(self.signed[0], self.signed[1])

    def test_custom_health_cmd(self):
        rc, _ = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--health-cmd", "HC"))
        self.assertEqual(rc, 0)
        self.assertEqual(self.ssh_calls[1], "HC")

    def test_no_confirm_when_health_fails(self):
        self.health_rcs = [1]
        rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm", "--confirm-wait", "60"))
        self.assertEqual(rc, 1)
        self.assertFalse(out["ok"])
        self.assertFalse(out["confirmed"])
        self.assertIn("NOT confirming", out["error"])
        self.assertEqual(self.sleeps, [30, 30])
        self.assertEqual([s["action"] for s in self.signed], ["apply-bundle"])
        self.assertFalse(any("confirm" in c and "preflight_rollback.py confirm" in c for c in self.ssh_calls))

    def test_apply_failure_skips_health(self):
        self.apply_rc = 1
        rc, out = self.run_main(*self.apply_args("--approval-ref", REF, "--apply-and-confirm"))
        self.assertEqual(rc, 1)
        self.assertEqual(out["stage"], "apply")
        self.assertEqual(len(self.ssh_calls), 1)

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


if __name__ == "__main__":
    unittest.main()
