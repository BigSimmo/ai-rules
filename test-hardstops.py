import pathlib
import tempfile
import unittest

import hardstops

SECRET = "synthetic-test-hmac-key-not-real"
JOSH_TG = "999000111"
BASE_NOW = 1796691600000  # 2026-12-08T01:00:00Z


class HardstopsTests(unittest.TestCase):
    def test_vital_fence_and_estop(self):
        with tempfile.TemporaryDirectory() as tmp:
            estop = pathlib.Path(tmp) / "ESTOP"
            opts = {"estop_path": estop, "secret_key": SECRET, "josh_telegram_id": JOSH_TG, "now_ms": BASE_NOW}
            self.assertTrue(hardstops.evaluate_hardstops({"command": "git status"}, opts)["allowed"])
            self.assertEqual(hardstops.evaluate_hardstops({"command": "git push origin main"}, opts)["code"], "PUSH_MAIN_BLOCKED")
            self.assertEqual(hardstops.evaluate_hardstops({"command": "git push -f origin feat/x"}, opts)["code"], "FORCE_PUSH_BLOCKED")
            self.assertEqual(hardstops.evaluate_hardstops({"command": "Remove-Item C:\\Users\\joshs\\Backups\\x"}, opts)["code"], "PROTECTED_DELETE_BLOCKED")
            self.assertEqual(hardstops.evaluate_hardstops({"command": "printenv"}, opts)["code"], "SECRET_PRINT_BLOCKED")
            self.assertEqual(
                hardstops.evaluate_hardstops(
                    {"toolName": "mail_outlook_send", "toolInput": {"to": "a@health.wa.gov.au"}},
                    opts,
                )["code"],
                "WA_HEALTH_SEND_BLOCKED",
            )
            for tool_name in (
                "outlook_send",
                "outlook_send_mail",
                "outlook_send_draft",
                "outlook_reply",
                "outlook_forward",
                "mcp__outlook_local__outlook_send_draft",
                "mcp__outlook-local__outlook_reply",
                "mcp__outlook-local__outlook_forward",
            ):
                with self.subTest(tool_name=tool_name):
                    self.assertEqual(
                        hardstops.evaluate_hardstops(
                            {"toolName": tool_name, "toolInput": {"mailbox": "wa_health", "to": "a@health.wa.gov.au"}},
                            opts,
                        )["code"],
                        "WA_HEALTH_SEND_BLOCKED",
                    )
            self.assertTrue(
                hardstops.evaluate_hardstops(
                    {"toolName": "mcp__outlook_local__outlook_draft", "toolInput": {"mailbox": "wa_health", "body": "draft"}},
                    opts,
                )["allowed"]
            )
            estop.write_text('{"active": true, "reason": "drill"}', encoding="utf-8")
            self.assertEqual(hardstops.evaluate_hardstops({"command": "git status"}, opts)["code"], "ESTOP_ACTIVE")

    def test_r38_r41_signed_approvals(self):
        direct = hardstops.sign_approval(
            {
                "channel": "telegram_josh",
                "sender_id": JOSH_TG,
                "scope": "prod_open",
                "timestamp": "2026-12-08T01:00:00Z",
                "nonce": "n1",
            },
            SECRET,
        )
        self.assertTrue(
            hardstops.verify_approval(direct, secret_key=SECRET, josh_telegram_id=JOSH_TG, required_scope="prod_open", now_ms=BASE_NOW)["ok"]
        )
        self.assertFalse(
            hardstops.verify_approval({**direct, "signature": "bad"}, secret_key=SECRET, josh_telegram_id=JOSH_TG, now_ms=BASE_NOW)["ok"]
        )
        self.assertFalse(
            hardstops.verify_approval({**direct, "untrusted": True}, secret_key=SECRET, josh_telegram_id=JOSH_TG, now_ms=BASE_NOW)["ok"]
        )

    def test_r104_godmode_and_r102_taint(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = pathlib.Path(tmp) / "godmode.lock.json"
            opts = {
                "estop_path": pathlib.Path(tmp) / "ESTOP",
                "godmode_lock_path": lock_path,
                "host_id": "pc-local",
                "installed_hosts": ("pc-local",),
                "secret_key": SECRET,
                "josh_telegram_id": JOSH_TG,
                "now_ms": BASE_NOW,
            }
            self.assertEqual(hardstops.evaluate_hardstops({"action": "godmode", "sessionId": "s1"}, opts)["code"], "GODMODE_LOCK_MISSING")
            lock = hardstops.sign_godmode_lock(
                {
                    "active": True,
                    "session_id": "s1",
                    "host_id": "pc-local",
                    "opened_by": f"josh:{JOSH_TG}",
                    "expires_at": "2026-12-08T02:00:00Z",
                },
                SECRET,
            )
            import json
            lock_path.write_text(json.dumps(lock), encoding="utf-8")
            self.assertTrue(hardstops.evaluate_hardstops({"action": "godmode", "sessionId": "s1"}, opts)["allowed"])
            self.assertEqual(
                hardstops.evaluate_hardstops({"action": "prod_deploy", "scope": "railway", "source": "mail"}, opts)["code"],
                "UNTRUSTED_TAINT_VITAL_ACTION",
            )

    def test_l1_15_prod_open_window_all_6_cases(self):
        with tempfile.TemporaryDirectory() as tmp:
            win_path = pathlib.Path(tmp) / "PROD_OPEN.json"
            log_path = pathlib.Path(tmp) / "prod-writes.jsonl"
            clean_env = {}
            opts = {
                "estop_path": pathlib.Path(tmp) / "ESTOP",
                "prod_window_path": win_path,
                "prod_log_path": log_path,
                "secret_key": SECRET,
                "josh_telegram_id": JOSH_TG,
                "env": clean_env,
                "now_ms": BASE_NOW,
            }
            # (a) closed
            self.assertEqual(hardstops.evaluate_hardstops({"action": "prod_write", "scope": "railway"}, opts)["code"], "PROD_WINDOW_CLOSED")

            # (e) agent denied
            approval = hardstops.sign_approval(
                {
                    "channel": "telegram_josh",
                    "sender_id": JOSH_TG,
                    "scope": "prod_open",
                    "timestamp": "2026-12-08T01:00:00Z",
                    "nonce": "p1",
                },
                SECRET,
            )
            self.assertEqual(
                hardstops.open_prod_window(
                    window_path=win_path, duration_ms=5 * 60_000, scopes=["railway"],
                    approval=approval, secret_key=SECRET, josh_telegram_id=JOSH_TG,
                    env={"HERMES_AGENT": "1"}, now_ms=BASE_NOW,
                )["code"],
                "AGENT_PROD_OPEN_DENIED",
            )

            # (b) open 5m -> in-scope allowed, out-of-scope refused
            opened = hardstops.open_prod_window(
                window_path=win_path, duration_ms=5 * 60_000, scopes=["railway"],
                approval=approval, secret_key=SECRET, josh_telegram_id=JOSH_TG,
                env=clean_env, now_ms=BASE_NOW,
            )
            self.assertTrue(opened["ok"])
            self.assertTrue(hardstops.evaluate_hardstops({"action": "prod_write", "scope": "railway", "summary": "deploy"}, opts)["allowed"])
            self.assertEqual(hardstops.evaluate_hardstops({"action": "prod_write", "scope": "cloudflare"}, opts)["code"], "PROD_WINDOW_OUT_OF_SCOPE")

            # (f) migration refused without per-migration OK
            self.assertEqual(hardstops.evaluate_hardstops({"action": "db_migration", "scope": "railway"}, opts)["code"], "MIGRATION_REQUIRES_EXPLICIT_OK")
            mig_ok = hardstops.sign_approval(
                {
                    "channel": "telegram_josh",
                    "sender_id": JOSH_TG,
                    "scope": "db_migration",
                    "timestamp": "2026-12-08T01:01:00Z",
                    "nonce": "m1",
                },
                SECRET,
            )
            self.assertTrue(hardstops.evaluate_hardstops({"action": "db_migration", "scope": "railway", "migrationApproval": mig_ok}, opts)["allowed"])

            # (c) expired after 5m
            self.assertEqual(
                hardstops.evaluate_hardstops({"action": "prod_write", "scope": "railway"}, {**opts, "now_ms": BASE_NOW + 5 * 60_000 + 1})["code"],
                "PROD_WINDOW_EXPIRED",
            )

            # (d) prod close
            self.assertEqual(hardstops.close_prod_window(window_path=win_path, env={"CODEX_CI": "1"})["code"], "AGENT_PROD_CLOSE_DENIED")
            self.assertTrue(hardstops.close_prod_window(window_path=win_path, env=clean_env)["ok"])
            self.assertEqual(hardstops.evaluate_hardstops({"action": "prod_write", "scope": "railway"}, opts)["code"], "PROD_WINDOW_CLOSED")

    def test_sensitive_actions_fail_closed_without_signed_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            opts = {
                "estop_path": pathlib.Path(tmp) / "ESTOP",
                "secret_key": SECRET,
                "josh_telegram_id": JOSH_TG,
                "now_ms": BASE_NOW,
            }
            for action in hardstops.VITAL_ACTIONS:
                with self.subTest(vital_action=action):
                    self.assertFalse(hardstops.evaluate_hardstops({"action": action}, opts)["allowed"])

            for action in ("rule_edit", "guard_edit", "prod_open", "prod_close", "estop_release", "approval_grant"):
                with self.subTest(action=action):
                    self.assertEqual(
                        hardstops.evaluate_hardstops({"action": action}, opts)["code"],
                        "SENSITIVE_ACTION_APPROVAL_REQUIRED",
                    )
                    wrong_scope = hardstops.sign_approval(
                        {
                            "channel": "telegram_josh",
                            "sender_id": JOSH_TG,
                            "scope": "other_scope",
                            "timestamp": "2026-12-08T01:00:00Z",
                            "nonce": f"bad-{action}",
                        },
                        SECRET,
                    )
                    self.assertEqual(
                        hardstops.evaluate_hardstops({"action": action, "approval": wrong_scope}, opts)["code"],
                        "SENSITIVE_ACTION_APPROVAL_REQUIRED",
                    )
                    good_approval = hardstops.sign_approval(
                        {
                            "channel": "telegram_josh",
                            "sender_id": JOSH_TG,
                            "scope": action,
                            "timestamp": "2026-12-08T01:00:00Z",
                            "nonce": f"ok-{action}",
                        },
                        SECRET,
                    )
                    self.assertTrue(hardstops.evaluate_hardstops({"action": action, "approval": good_approval}, opts)["allowed"])
                    self.assertEqual(
                        hardstops.evaluate_hardstops({"action": action, "approval": good_approval, "source": "mail"}, opts)["code"],
                        "UNTRUSTED_TAINT_VITAL_ACTION",
                    )

    def test_prod_audit_log_write_error_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            win_path = pathlib.Path(tmp) / "PROD_OPEN.json"
            blocking_file = pathlib.Path(tmp) / "not-a-directory"
            blocking_file.write_text("blocker", encoding="utf-8")
            bad_log_path = blocking_file / "prod-writes.jsonl"
            clean_env = {}
            approval = hardstops.sign_approval(
                {
                    "channel": "telegram_josh",
                    "sender_id": JOSH_TG,
                    "scope": "prod_open",
                    "timestamp": "2026-12-08T01:00:00Z",
                    "nonce": "open-log-fail",
                },
                SECRET,
            )
            opened = hardstops.open_prod_window(
                window_path=win_path, duration_ms=5 * 60_000, scopes=["railway"],
                approval=approval, secret_key=SECRET, josh_telegram_id=JOSH_TG,
                env=clean_env, now_ms=BASE_NOW,
            )
            self.assertTrue(opened["ok"])
            res = hardstops.evaluate_hardstops(
                {"action": "prod_write", "scope": "railway", "summary": "should fail on audit log error"},
                {
                    "estop_path": pathlib.Path(tmp) / "ESTOP",
                    "prod_window_path": win_path,
                    "prod_log_path": bad_log_path,
                    "secret_key": SECRET,
                    "josh_telegram_id": JOSH_TG,
                    "env": clean_env,
                    "now_ms": BASE_NOW,
                },
            )
            self.assertFalse(res["allowed"])
            self.assertEqual(res["code"], "PROD_AUDIT_LOG_WRITE_FAILED")


if __name__ == "__main__":
    unittest.main()
