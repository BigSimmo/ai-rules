import os
import pathlib
import tempfile
import unittest

import hardstops

# JOSA-999 I89: scrub the runner's own agent markers so prod-window cases do not depend on who runs the suite.
for _marker in hardstops.AGENT_ENV_MARKERS:
    os.environ.pop(_marker, None)
# The verifier lets the host's prod-approval.key file override the test key; point it at a path that does not exist.
os.environ["HERMES_PROD_KEY_FILE"] = os.path.join(tempfile.gettempdir(), "josa-999-no-such-prod-approval.key")

SECRET = "synthetic-test-hmac-key-not-real"
JOSH_ID = "999000111"
BASE_NOW = 1796691600000  # 2026-12-08T01:00:00Z


def evaluate_strict(request, opts=None):
    """Josh, 19 Dec 2026 (full autonomy): the older tests exercise the pre-19-Dec checks, kept as HARDSTOPS_STRICT=1 (the one-step undo)."""
    cfg = dict(opts) if isinstance(opts, dict) else {}
    cfg.setdefault("strict", True)
    return hardstops.evaluate_hardstops(request, cfg)


class HardstopsTests(unittest.TestCase):
    def test_vital_fence_and_estop(self):
        with tempfile.TemporaryDirectory() as tmp:
            estop = pathlib.Path(tmp) / "ESTOP"
            opts = {"estop_path": estop, "secret_key": SECRET, "josh_approver_id": JOSH_ID, "now_ms": BASE_NOW}
            self.assertTrue(evaluate_strict({"command": "git status"}, opts)["allowed"])
            self.assertEqual(evaluate_strict({"command": "git push origin main"}, opts)["code"], "PUSH_MAIN_BLOCKED")
            for bulk_cmd in (
                "git push --all origin",
                "git push origin --mirror",
                "git push --branches origin",
                "git push origin refs/heads/*",
            ):
                with self.subTest(bulk_cmd=bulk_cmd):
                    self.assertEqual(evaluate_strict({"command": bulk_cmd}, opts)["code"], "PUSH_MAIN_BLOCKED")
            self.assertTrue(evaluate_strict({"command": "git push -u origin l7/phaseB-gated-batch"}, opts)["allowed"])
            self.assertEqual(evaluate_strict({"command": "git push -f origin feat/x"}, opts)["code"], "FORCE_PUSH_BLOCKED")
            for fpush_cmd in (
                "git push -uf origin feature",
                "git push origin -fu feature",
                "git push --force-if-includes origin feat/x",
            ):
                with self.subTest(fpush_cmd=fpush_cmd):
                    self.assertEqual(evaluate_strict({"command": fpush_cmd}, opts)["code"], "FORCE_PUSH_BLOCKED")
            self.assertTrue(evaluate_strict({"command": "git push --follow-tags origin feat/x"}, opts)["allowed"])
            self.assertEqual(evaluate_strict({"command": "Remove-Item C:\\Users\\joshs\\Backups\\x"}, opts)["code"], "PROTECTED_DELETE_BLOCKED")
            self.assertEqual(evaluate_strict({"command": "printenv"}, opts)["code"], "SECRET_PRINT_BLOCKED")
            self.assertEqual(
                evaluate_strict(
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
                        evaluate_strict(
                            {"toolName": tool_name, "toolInput": {"mailbox": "wa_health", "to": "a@health.wa.gov.au"}},
                            opts,
                        )["code"],
                        "WA_HEALTH_SEND_BLOCKED",
                    )
            self.assertTrue(
                evaluate_strict(
                    {"toolName": "mcp__outlook_local__outlook_draft", "toolInput": {"mailbox": "wa_health", "body": "draft"}},
                    opts,
                )["allowed"]
            )
            estop.write_text('{"active": true, "reason": "drill"}', encoding="utf-8")
            # Josh, 10 Dec 2026: writes stay blocked while ESTOP is active; clearly read-only checks run.
            self.assertEqual(evaluate_strict({"command": "git commit -m drill"}, opts)["code"], "ESTOP_ACTIVE")
            self.assertEqual(evaluate_strict({"command": "touch out.txt"}, opts)["code"], "ESTOP_ACTIVE")
            for ok_cmd in ("git status", "git log --oneline | head -5", "git diff", "ls -la"):
                self.assertTrue(evaluate_strict({"command": ok_cmd}, opts)["allowed"], ok_cmd)
            self.assertTrue(evaluate_strict({"toolName": "Read", "command": ""}, opts)["allowed"])
            for bad_cmd in ("git status > out.txt", "cat a > b", "ls; rm x", "git push", "git diff --output=x", "find . -delete", "echo $(touch x)", "rg --pre ./x foo", "git checkout main", 'node -e "1"'):
                self.assertEqual(evaluate_strict({"command": bad_cmd}, opts)["code"], "ESTOP_ACTIVE", bad_cmd)
            self.assertTrue(evaluate_strict({"command": "node scripts/estop.mjs status"}, opts)["allowed"])
            for bad_cmd in ("node --require=/tmp/evil.cjs scripts/estop.mjs status", "node -r /tmp/evil.cjs scripts/estop.mjs status", "NODE_OPTIONS=--require=/tmp/evil.cjs node scripts/estop.mjs status", "node scripts/estop.mjs status --x", "node scripts/estop.mjs status; rm x", "node scripts/estop.mjs status && ls", "node scripts/estop.mjs status | cat", "node scripts/estop.mjs status\nls", "node scripts/estop.mjs status > out.txt", "node scripts/estop.mjs status `id`", "node scripts/estop.mjs status $(id)", "ls; node scripts/estop.mjs status", "node evil.mjs status"):
                self.assertEqual(evaluate_strict({"command": bad_cmd}, opts)["code"], "ESTOP_ACTIVE", bad_cmd)
            # Second review round: bare program names only; node script path pinned; `git -C <dir>` allowed, `-c` rejected; MCP unsafe-name check covers the server part.
            for bad_cmd in ("./ls.ps1", "/tmp/cat.exe", "C:\\x\\cat.exe", "/bin/ls", "cat.cmd x", "ls.sh", "cat.py", "x.mjs status", "node /tmp/estop.mjs status", "node /tmp/scripts/estop.mjs status", "node ../scripts/estop.mjs status", "git -c core.pager=x status", "git -C . -c core.pager=x status"):
                self.assertEqual(evaluate_strict({"command": bad_cmd}, opts)["code"], "ESTOP_ACTIVE", bad_cmd)
            for ok_cmd in ("ls", "cat README.md", "git status", "rg.exe foo", "git -C /tmp/repo status", "git -C /tmp/repo log --oneline", "node ./scripts/estop.mjs status", "node .\\scripts\\estop.mjs status", "node /home/u/ai-rules/scripts/estop.mjs status"):
                self.assertTrue(evaluate_strict({"command": ok_cmd}, opts)["allowed"], ok_cmd)
            self.assertEqual(evaluate_strict({"toolName": "mcp__secret_store__get", "command": ""}, opts)["code"], "ESTOP_ACTIVE")
            self.assertTrue(evaluate_strict({"toolName": "mcp__notes__get_page", "command": ""}, opts)["allowed"])
            self.assertEqual(evaluate_strict({"command": "git status", "action": "prod_write"}, opts)["code"], "ESTOP_ACTIVE")

    def test_r38_r41_signed_approvals(self):
        direct = hardstops.sign_approval(
            {
                "channel": "josh_chat",
                "sender_id": JOSH_ID,
                "scope": "prod_open",
                "timestamp": "2026-12-08T01:00:00Z",
                "nonce": "n1",
            },
            SECRET,
        )
        self.assertTrue(
            hardstops.verify_approval(direct, secret_key=SECRET, josh_approver_id=JOSH_ID, required_scope="prod_open", now_ms=BASE_NOW)["ok"]
        )
        self.assertFalse(
            hardstops.verify_approval({**direct, "signature": "bad"}, secret_key=SECRET, josh_approver_id=JOSH_ID, now_ms=BASE_NOW)["ok"]
        )
        self.assertFalse(
            hardstops.verify_approval({**direct, "untrusted": True}, secret_key=SECRET, josh_approver_id=JOSH_ID, now_ms=BASE_NOW)["ok"]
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
                "josh_approver_id": JOSH_ID,
                "now_ms": BASE_NOW,
            }
            # Josh, 10 Dec 2026: godmode / obliteratus no longer hard-denied; no lock is needed.
            self.assertTrue(evaluate_strict({"action": "godmode", "sessionId": "s1"}, opts)["allowed"])
            self.assertTrue(evaluate_strict({"command": "obliteratus run", "sessionId": "s1"}, opts)["allowed"])
            self.assertEqual(evaluate_strict({"command": "godmode git push origin main", "sessionId": "s1"}, opts)["code"], "PUSH_MAIN_BLOCKED")
            lock = hardstops.sign_godmode_lock(
                {
                    "active": True,
                    "session_id": "s1",
                    "host_id": "pc-local",
                    "opened_by": f"josh:{JOSH_ID}",
                    "expires_at": "2026-12-08T02:00:00Z",
                },
                SECRET,
            )
            import json
            lock_path.write_text(json.dumps(lock), encoding="utf-8")
            self.assertTrue(evaluate_strict({"action": "godmode", "sessionId": "s1"}, opts)["allowed"])
            self.assertEqual(
                evaluate_strict({"action": "prod_deploy", "scope": "railway", "source": "mail"}, opts)["code"],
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
                "josh_approver_id": JOSH_ID,
                "env": clean_env,
                "now_ms": BASE_NOW,
            }
            # (a) closed
            self.assertEqual(evaluate_strict({"action": "prod_write", "scope": "railway"}, opts)["code"], "PROD_WINDOW_CLOSED")

            # (e) agent denied
            approval = hardstops.sign_approval(
                {
                    "channel": "josh_chat",
                    "sender_id": JOSH_ID,
                    "scope": "prod_open",
                    "timestamp": "2026-12-08T01:00:00Z",
                    "nonce": "p1",
                    "prod_scopes": ["railway"],
                    "max_duration_ms": 5 * 60_000,
                },
                SECRET,
            )
            self.assertEqual(
                hardstops.open_prod_window(
                    window_path=win_path, duration_ms=5 * 60_000, scopes=["railway"],
                    approval=approval, secret_key=SECRET, josh_approver_id=JOSH_ID,
                    env={"HERMES_AGENT": "1"}, now_ms=BASE_NOW,
                )["code"],
                "AGENT_PROD_OPEN_DENIED",
            )

            # (b) open 5m -> in-scope allowed, out-of-scope refused
            opened = hardstops.open_prod_window(
                window_path=win_path, duration_ms=5 * 60_000, scopes=["railway"],
                approval=approval, secret_key=SECRET, josh_approver_id=JOSH_ID,
                env=clean_env, now_ms=BASE_NOW,
            )
            self.assertTrue(opened["ok"])
            self.assertTrue(evaluate_strict({"action": "prod_write", "scope": "railway", "summary": "deploy"}, opts)["allowed"])
            self.assertEqual(evaluate_strict({"action": "prod_write", "scope": "cloudflare"}, opts)["code"], "PROD_WINDOW_OUT_OF_SCOPE")

            # (f) migration refused without per-migration OK
            mig_sql_sha = "1" * 64
            self.assertEqual(
                evaluate_strict(
                    {
                        "action": "db_migration",
                        "scope": "railway",
                        "migrationId": "001-add-index",
                        "sqlSha256": mig_sql_sha,
                        "dbTarget": "psychsift-prod",
                    },
                    opts,
                )["code"],
                "MIGRATION_REQUIRES_EXPLICIT_OK",
            )
            mig_ok = hardstops.sign_approval(
                {
                    "channel": "josh_chat",
                    "sender_id": JOSH_ID,
                    "scope": "db_migration",
                    "timestamp": "2026-12-08T01:01:00Z",
                    "nonce": "m1",
                    "migration_id": "001-add-index",
                    "sql_sha256": mig_sql_sha,
                    "db_target": "psychsift-prod",
                },
                SECRET,
            )
            self.assertTrue(
                evaluate_strict(
                    {
                        "action": "db_migration",
                        "scope": "railway",
                        "migrationId": "001-add-index",
                        "sqlSha256": mig_sql_sha,
                        "dbTarget": "psychsift-prod",
                        "migrationApproval": mig_ok,
                    },
                    opts,
                )["allowed"]
            )

            # (c) expired after 5m
            self.assertEqual(
                evaluate_strict({"action": "prod_write", "scope": "railway"}, {**opts, "now_ms": BASE_NOW + 5 * 60_000 + 1})["code"],
                "PROD_WINDOW_EXPIRED",
            )

            # (d) prod close
            self.assertEqual(hardstops.close_prod_window(window_path=win_path, env={"CODEX_CI": "1"})["code"], "AGENT_PROD_CLOSE_DENIED")
            self.assertTrue(hardstops.close_prod_window(window_path=win_path, env=clean_env)["ok"])
            self.assertEqual(evaluate_strict({"action": "prod_write", "scope": "railway"}, opts)["code"], "PROD_WINDOW_CLOSED")

    def test_prod_window_all_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            win_path = pathlib.Path(tmp) / "PROD_OPEN.json"
            day = 24 * 3_600_000
            opts = {
                "estop_path": pathlib.Path(tmp) / "ESTOP",
                "prod_window_path": win_path,
                "prod_log_path": pathlib.Path(tmp) / "prod-writes.jsonl",
                "secret_key": SECRET,
                "josh_approver_id": JOSH_ID,
                "env": {},
                "now_ms": BASE_NOW,
            }

            def mk(nonce, scopes, ms=day):
                return hardstops.sign_approval({
                    "channel": "josh_chat", "sender_id": JOSH_ID, "scope": "prod_open",
                    "timestamp": "2026-12-08T01:00:00Z", "nonce": nonce, "prod_scopes": scopes, "max_duration_ms": ms,
                }, SECRET)

            def open_(approval, scopes, duration_ms=day, wp=win_path):
                return hardstops.open_prod_window(
                    window_path=wp, duration_ms=duration_ms, scopes=scopes, approval=approval,
                    secret_key=SECRET, josh_approver_id=JOSH_ID, env={}, now_ms=BASE_NOW,
                )

            self.assertEqual(open_(mk("a-1", ["railway"]), ["all"])["code"], "PROD_OPEN_APPROVAL_INVALID")
            self.assertEqual(open_(mk("a-2", ["railway"]), ["*"])["code"], "PROD_OPEN_APPROVAL_INVALID")
            self.assertEqual(open_(mk("a-3", ["all"], 2 * day), ["all"], day + 1)["code"], "PROD_OPEN_INVALID_DURATION")

            opened = open_(mk("a-4", ["all"]), ["*"])
            self.assertTrue(opened["ok"])
            self.assertEqual(opened["window"]["scopes"], ["all"])
            for scope in ("supabase", "railway", "cloudflare", "some-new-service"):
                self.assertTrue(evaluate_strict({"action": "prod_write", "scope": scope}, opts)["allowed"], scope)
            self.assertFalse(evaluate_strict({"action": "prod_write", "scope": ""}, opts)["allowed"])

            sha = "2" * 64
            mig = {"action": "db_migration", "scope": "supabase", "migrationId": "m-1", "sqlSha256": sha, "dbTarget": "psychsift-prod"}
            self.assertEqual(evaluate_strict(mig, opts)["code"], "MIGRATION_REQUIRES_EXPLICIT_OK")
            mig_ok = hardstops.sign_approval({
                "channel": "josh_chat", "sender_id": JOSH_ID, "scope": "db_migration", "timestamp": "2026-12-08T01:01:00Z",
                "nonce": "mig-all", "migration_id": "m-1", "sql_sha256": sha, "db_target": "psychsift-prod",
            }, SECRET)
            self.assertTrue(evaluate_strict({**mig, "migrationApproval": mig_ok}, opts)["allowed"])

            self.assertEqual(
                evaluate_strict({"action": "prod_write", "scope": "railway"}, {**opts, "now_ms": BASE_NOW + day + 1})["code"],
                "PROD_WINDOW_EXPIRED",
            )

            narrow = pathlib.Path(tmp) / "NARROW.json"
            self.assertTrue(open_(mk("a-5", ["all"]), ["railway"], day, narrow)["ok"])
            nopts = {**opts, "prod_window_path": narrow}
            self.assertTrue(evaluate_strict({"action": "prod_write", "scope": "railway"}, nopts)["allowed"])
            self.assertEqual(evaluate_strict({"action": "prod_write", "scope": "supabase"}, nopts)["code"], "PROD_WINDOW_OUT_OF_SCOPE")

    def test_sensitive_actions_fail_closed_without_signed_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            opts = {
                "estop_path": pathlib.Path(tmp) / "ESTOP",
                "secret_key": SECRET,
                "josh_approver_id": JOSH_ID,
                "now_ms": BASE_NOW,
            }
            for action in hardstops.VITAL_ACTIONS:
                if action == "rule_edit":
                    continue
                with self.subTest(vital_action=action):
                    self.assertFalse(evaluate_strict({"action": action}, opts)["allowed"])
            self.assertNotIn("rule_edit", hardstops.SENSITIVE_APPROVAL_ACTIONS)
            self.assertTrue(evaluate_strict({"action": "rule_edit"}, opts)["allowed"])
            self.assertEqual(
                evaluate_strict({"action": "rule_edit", "source": "mail"}, opts)["code"],
                "UNTRUSTED_TAINT_VITAL_ACTION",
            )

            for action in ("guard_edit", "prod_open", "prod_close", "estop_release", "approval_grant"):
                with self.subTest(action=action):
                    self.assertEqual(
                        evaluate_strict({"action": action}, opts)["code"],
                        "SENSITIVE_ACTION_APPROVAL_REQUIRED",
                    )
                    wrong_scope = hardstops.sign_approval(
                        {
                            "channel": "josh_chat",
                            "sender_id": JOSH_ID,
                            "scope": "other_scope",
                            "timestamp": "2026-12-08T01:00:00Z",
                            "nonce": f"bad-{action}",
                        },
                        SECRET,
                    )
                    self.assertEqual(
                        evaluate_strict({"action": action, "approval": wrong_scope}, opts)["code"],
                        "SENSITIVE_ACTION_APPROVAL_REQUIRED",
                    )
                    good_approval = hardstops.sign_approval(
                        {
                            "channel": "josh_chat",
                            "sender_id": JOSH_ID,
                            "scope": action,
                            "timestamp": "2026-12-08T01:00:00Z",
                            "nonce": f"ok-{action}",
                        },
                        SECRET,
                    )
                    self.assertTrue(evaluate_strict({"action": action, "approval": good_approval}, opts)["allowed"])
                    self.assertEqual(
                        evaluate_strict({"action": action, "approval": good_approval, "source": "mail"}, opts)["code"],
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
                    "channel": "josh_chat",
                    "sender_id": JOSH_ID,
                    "scope": "prod_open",
                    "timestamp": "2026-12-08T01:00:00Z",
                    "nonce": "open-log-fail",
                    "prod_scopes": ["railway"],
                    "max_duration_ms": 5 * 60_000,
                },
                SECRET,
            )
            opened = hardstops.open_prod_window(
                window_path=win_path, duration_ms=5 * 60_000, scopes=["railway"],
                approval=approval, secret_key=SECRET, josh_approver_id=JOSH_ID,
                env=clean_env, now_ms=BASE_NOW,
            )
            self.assertTrue(opened["ok"])
            res = evaluate_strict(
                {"action": "prod_write", "scope": "railway", "summary": "should fail on audit log error"},
                {
                    "estop_path": pathlib.Path(tmp) / "ESTOP",
                    "prod_window_path": win_path,
                    "prod_log_path": bad_log_path,
                    "secret_key": SECRET,
                    "josh_approver_id": JOSH_ID,
                    "env": clean_env,
                    "now_ms": BASE_NOW,
                },
            )
            self.assertFalse(res["allowed"])
            self.assertEqual(res["code"], "PROD_AUDIT_LOG_WRITE_FAILED")

    def test_codex_p1_expiry_is_signed(self):
        approval = hardstops.sign_approval(
            {
                "channel": "josh_chat", "sender_id": JOSH_ID, "scope": "guard_edit",
                "timestamp": "2026-12-08T01:00:00Z", "nonce": "exp-1", "expires_at": "2026-12-08T01:30:00Z",
            },
            SECRET,
        )
        kw = {"secret_key": SECRET, "josh_approver_id": JOSH_ID, "required_scope": "guard_edit"}
        self.assertTrue(hardstops.verify_approval(approval, now_ms=BASE_NOW, **kw)["ok"])
        later = BASE_NOW + 3_600_000
        self.assertEqual(hardstops.verify_approval(approval, now_ms=later, **kw)["reason"], "approval_expired")
        stripped = {k: v for k, v in approval.items() if k != "expires_at"}
        self.assertEqual(hardstops.verify_approval(stripped, now_ms=later, **kw)["reason"], "approval_signature_invalid")
        extended = {**approval, "expires_at": "2027-12-08T01:30:00Z"}
        self.assertEqual(hardstops.verify_approval(extended, now_ms=later, **kw)["reason"], "approval_signature_invalid")

    def test_codex_p1_r52_bound_to_draft_and_hash(self):
        sha_a, sha_b = "a" * 64, "b" * 64
        opts = {"secret_key": SECRET, "josh_approver_id": JOSH_ID, "now_ms": BASE_NOW}
        base = {"channel": "josh_chat", "sender_id": JOSH_ID, "scope": "wa_health_send", "timestamp": "2026-12-08T01:00:00Z"}
        approval = hardstops.sign_approval({**base, "nonce": "r52-1", "draft_id": "draft-111", "content_sha256": sha_a}, SECRET)
        unbound = hardstops.sign_approval({**base, "nonce": "r52-2"}, SECRET)

        def send(draft_id, sha, receipt):
            return evaluate_strict(
                {"toolName": "outlook_send_draft",
                 "toolInput": {"draft_id": draft_id, "expected_sha256": sha, "to": "someone@health.wa.gov.au"},
                 "r52Receipt": receipt},
                opts,
            )

        good = {"draft_id": "draft-111", "sha256": sha_a, "approval": approval}
        self.assertEqual(send("draft-111", sha_a, good)["code"], "WA_HEALTH_SEND_BLOCKED")
        self.assertEqual(send("draft-222", sha_a, good)["code"], "WA_HEALTH_SEND_BLOCKED")
        self.assertEqual(send("draft-111", sha_b, good)["code"], "WA_HEALTH_SEND_BLOCKED")
        self.assertEqual(send("draft-222", sha_b, {"draft_id": "draft-222", "sha256": sha_b, "approval": approval})["code"], "WA_HEALTH_SEND_BLOCKED")
        tampered = {**approval, "draft_id": "draft-222"}
        self.assertEqual(send("draft-222", sha_a, {"draft_id": "draft-222", "sha256": sha_a, "approval": tampered})["code"], "WA_HEALTH_SEND_BLOCKED")
        self.assertEqual(send("draft-111", sha_a, {"draft_id": "draft-111", "sha256": sha_a, "approval": unbound})["code"], "WA_HEALTH_SEND_BLOCKED")
        self.assertEqual(
            evaluate_strict({"toolName": "outlook_send_draft", "toolInput": {"to": "x@health.wa.gov.au"}, "r52Receipt": good}, opts)["code"],
            "WA_HEALTH_SEND_BLOCKED",
        )

    def test_codex_p1_prod_open_bound_to_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            win_path = pathlib.Path(tmp) / "PROD_OPEN.json"
            base = {"channel": "josh_chat", "sender_id": JOSH_ID, "scope": "prod_open", "timestamp": "2026-12-08T01:00:00Z"}
            approval = hardstops.sign_approval({**base, "nonce": "bind-1", "prod_scopes": ["railway"], "max_duration_ms": 5 * 60_000}, SECRET)
            unbound = hardstops.sign_approval({**base, "nonce": "bind-2"}, SECRET)

            def open_(approval_rec, duration_ms, scopes):
                return hardstops.open_prod_window(
                    window_path=win_path, duration_ms=duration_ms, scopes=scopes, approval=approval_rec,
                    secret_key=SECRET, josh_approver_id=JOSH_ID, env={}, now_ms=BASE_NOW,
                )

            self.assertEqual(open_(approval, 5 * 60_000, ["cloudflare"])["code"], "PROD_OPEN_APPROVAL_INVALID")
            self.assertEqual(open_(approval, 24 * 3_600_000, ["railway"])["code"], "PROD_OPEN_APPROVAL_INVALID")
            self.assertEqual(open_(approval, 5 * 60_000, ["railway", "cloudflare"])["code"], "PROD_OPEN_APPROVAL_INVALID")
            self.assertEqual(open_({**approval, "prod_scopes": ["cloudflare"]}, 5 * 60_000, ["cloudflare"])["code"], "PROD_OPEN_APPROVAL_INVALID")
            self.assertEqual(open_({**approval, "max_duration_ms": 24 * 3_600_000}, 24 * 3_600_000, ["railway"])["code"], "PROD_OPEN_APPROVAL_INVALID")
            self.assertEqual(open_(unbound, 60_000, ["railway"])["code"], "PROD_OPEN_APPROVAL_INVALID")
            self.assertFalse(win_path.exists())
            self.assertTrue(open_(approval, 5 * 60_000, ["railway"])["ok"])
            second_approval = hardstops.sign_approval(
                {**base, "nonce": "bind-1b", "prod_scopes": ["railway"], "max_duration_ms": 5 * 60_000},
                SECRET,
            )
            self.assertTrue(open_(second_approval, 60_000, ["Railway"])["ok"])

    def test_codex_p1_estop_v2_integrity_and_schema(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            estop_path = pathlib.Path(tmp) / "ESTOP"
            fixture_dir = pathlib.Path(__file__).resolve().parent / "fixtures" / "emergency-stop"

            # tampered-checksum.json (active: false with zeroed digest) MUST fail closed.
            estop_path.write_text((fixture_dir / "tampered-checksum.json").read_text(encoding="utf-8"), encoding="utf-8")
            tampered = hardstops.check_estop(estop_path, now_ms=BASE_NOW)
            self.assertTrue(tampered["blocked"])
            self.assertIn("integrity_mismatch", tampered["reason"])
            # Josh, 10 Dec 2026: a corrupt ESTOP still blocks writes (fail-closed), lets read-only checks run, and logs an alert.
            self.assertEqual(evaluate_strict({"command": "touch out.txt"}, {"estop_path": estop_path, "now_ms": BASE_NOW})["code"], "ESTOP_ACTIVE")
            self.assertTrue(evaluate_strict({"command": "git status"}, {"estop_path": estop_path, "now_ms": BASE_NOW})["allowed"])
            self.assertIn("ESTOP state unreadable/corrupt", (pathlib.Path(tmp) / "estop-alerts.log").read_text(encoding="utf-8"))

            # corrupt-estop.raw MUST fail closed.
            estop_path.write_text((fixture_dir / "corrupt-estop.raw").read_text(encoding="utf-8"), encoding="utf-8")
            self.assertTrue(hardstops.check_estop(estop_path, now_ms=BASE_NOW)["blocked"])
            # Remove the earlier alert log so the 60-second dedup cannot mask this case's alert.
            (pathlib.Path(tmp) / "estop-alerts.log").unlink(missing_ok=True)
            # Josh, 10 Dec 2026: a corrupt ESTOP still blocks writes (fail-closed), lets read-only checks run, and logs an alert.
            self.assertEqual(evaluate_strict({"command": "touch out.txt"}, {"estop_path": estop_path, "now_ms": BASE_NOW})["code"], "ESTOP_ACTIVE")
            self.assertTrue(evaluate_strict({"command": "git status"}, {"estop_path": estop_path, "now_ms": BASE_NOW})["allowed"])
            self.assertIn("ESTOP state unreadable/corrupt", (pathlib.Path(tmp) / "estop-alerts.log").read_text(encoding="utf-8"))

            base_v2 = {
                "schema_version": 2,
                "active": False,
                "mode": "until_cleared",
                "stop_id": "estop-test-1",
                "reason": "cleared",
                "source": "cli",
                "set_by": "josh:cli",
                "created_at": "2026-12-08T01:00:00+08:00",
                "expires_at": None,
                "hard_max_at": "2026-12-15T01:00:00+08:00",
                "reminder_interval_hours": 12,
            }
            for variant in (
                [],
                dict(base_v2),
                {**base_v2, "schema_version": 1, "integrity": {"alg": "sha256", "value": "0" * 64}},
                {**base_v2, "active": "false", "integrity": {"alg": "sha256", "value": "0" * 64}},
                {**base_v2, "created_at": "not-a-date", "integrity": {"alg": "sha256", "value": "0" * 64}},
                {**base_v2, "integrity": {"alg": "md5", "value": hardstops.compute_estop_digest(base_v2)}},
                {**base_v2, "active": True, "expires_at": "2020-01-01T00:00:00Z", "integrity": {"alg": "sha256", "value": "f" * 64}},
            ):
                estop_path.write_text(json.dumps(variant), encoding="utf-8")
                self.assertTrue(hardstops.check_estop(estop_path, now_ms=BASE_NOW)["blocked"])

            valid_inactive = {**base_v2, "integrity": {"alg": "sha256", "value": hardstops.compute_estop_digest(base_v2)}}
            estop_path.write_text(json.dumps(valid_inactive), encoding="utf-8")
            self.assertFalse(hardstops.check_estop(estop_path, now_ms=BASE_NOW)["blocked"])
            self.assertTrue(evaluate_strict({"command": "git status"}, {"estop_path": estop_path, "now_ms": BASE_NOW})["allowed"])

            hardmax_raw = (fixture_dir / "expired-7d-hardmax.json").read_text(encoding="utf-8")
            hardmax_obj = json.loads(hardmax_raw)
            self.assertEqual(hardstops.compute_estop_digest(hardmax_obj), hardmax_obj["integrity"]["value"])
            estop_path.write_text(hardmax_raw, encoding="utf-8")
            before_hardmax = hardstops._parse_estop_timestamp_ms("2026-12-08T04:00:00+08:00")
            after_hardmax = hardstops._parse_estop_timestamp_ms("2026-12-15T03:31:00+08:00")
            self.assertTrue(hardstops.check_estop(estop_path, now_ms=before_hardmax)["blocked"])
            self.assertFalse(hardstops.check_estop(estop_path, now_ms=after_hardmax)["blocked"])

    def test_codex_p1_db_migration_bound_to_identity_hash_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            win_path = pathlib.Path(tmp) / "PROD_OPEN.json"
            log_path = pathlib.Path(tmp) / "prod-writes.jsonl"
            opts = {
                "estop_path": pathlib.Path(tmp) / "ESTOP",
                "prod_window_path": win_path,
                "prod_log_path": log_path,
                "secret_key": SECRET,
                "josh_approver_id": JOSH_ID,
                "env": {},
                "now_ms": BASE_NOW,
            }
            open_approval = hardstops.sign_approval(
                {
                    "channel": "josh_chat", "sender_id": JOSH_ID, "scope": "prod_open",
                    "timestamp": "2026-12-08T01:00:00Z", "nonce": "open-mig-bind",
                    "prod_scopes": ["railway"], "max_duration_ms": 10 * 60_000,
                },
                SECRET,
            )
            self.assertTrue(
                hardstops.open_prod_window(
                    window_path=win_path, duration_ms=10 * 60_000, scopes=["railway"],
                    approval=open_approval, secret_key=SECRET, josh_approver_id=JOSH_ID,
                    env={}, now_ms=BASE_NOW,
                )["ok"]
            )
            sha_a, sha_b = "a" * 64, "b" * 64
            mig_approval = hardstops.sign_approval(
                {
                    "channel": "josh_chat", "sender_id": JOSH_ID, "scope": "db_migration",
                    "timestamp": "2026-12-08T01:01:00Z", "nonce": "mig-bind-1",
                    "migration_id": "add-index", "sql_sha256": sha_a, "db_target": "psychsift-prod",
                },
                SECRET,
            )
            self.assertTrue(
                evaluate_strict(
                    {
                        "action": "db_migration", "scope": "railway",
                        "migrationId": "add-index", "sqlSha256": sha_a, "dbTarget": "psychsift-prod",
                        "migrationApproval": mig_approval,
                    },
                    opts,
                )["allowed"]
            )
            self.assertTrue(
                evaluate_strict(
                    {
                        "action": "db_migration", "scope": "railway",
                        "toolInput": {"migration_id": "add-index", "sql_sha256": sha_a.upper(), "db_target": "PsychSift-Prod"},
                        "migrationApproval": mig_approval,
                    },
                    opts,
                )["allowed"]
            )
            # Codex repro: add-index approval must refuse drop-patients, wrong hash, or wrong target.
            for bad_req in (
                {"migrationId": "drop-patients", "sqlSha256": sha_a, "dbTarget": "psychsift-prod"},
                {"migrationId": "add-index", "sqlSha256": sha_b, "dbTarget": "psychsift-prod"},
                {"migrationId": "add-index", "sqlSha256": sha_a, "dbTarget": "staging-db"},
                {"sqlSha256": sha_a, "dbTarget": "psychsift-prod"},
                {"migrationId": "add-index", "dbTarget": "psychsift-prod"},
                {"migrationId": "add-index", "sqlSha256": sha_a},
                {"migrationId": "add-index", "sqlSha256": "not-a-sha", "dbTarget": "psychsift-prod"},
            ):
                self.assertEqual(
                    evaluate_strict(
                        {"action": "db_migration", "scope": "railway", "migrationApproval": mig_approval, **bad_req},
                        opts,
                    )["code"],
                    "MIGRATION_REQUIRES_EXPLICIT_OK",
                )
            unbound = hardstops.sign_approval(
                {
                    "channel": "josh_chat", "sender_id": JOSH_ID, "scope": "db_migration",
                    "timestamp": "2026-12-08T01:01:00Z", "nonce": "mig-unbound",
                },
                SECRET,
            )
            self.assertEqual(
                evaluate_strict(
                    {
                        "action": "db_migration", "scope": "railway",
                        "migrationId": "add-index", "sqlSha256": sha_a, "dbTarget": "psychsift-prod",
                        "migrationApproval": unbound,
                    },
                    opts,
                )["code"],
                "MIGRATION_REQUIRES_EXPLICIT_OK",
            )
            self.assertEqual(
                evaluate_strict(
                    {
                        "action": "db_migration", "scope": "railway",
                        "migrationId": "drop-patients", "sqlSha256": sha_a, "dbTarget": "psychsift-prod",
                        "migrationApproval": {**mig_approval, "migration_id": "drop-patients"},
                    },
                    opts,
                )["code"],
                "MIGRATION_REQUIRES_EXPLICIT_OK",
            )
            self.assertEqual(
                evaluate_strict(
                    {
                        "action": "prod_write", "scope": "railway", "isMigration": True,
                        "migrationId": "drop-patients", "sqlSha256": sha_a, "dbTarget": "psychsift-prod",
                        "migrationApproval": mig_approval,
                    },
                    opts,
                )["code"],
                "MIGRATION_REQUIRES_EXPLICIT_OK",
            )

    def test_signed_payload_matches_node_implementation(self):
        import json
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        record = {
            "channel": "josh_chat", "sender_id": JOSH_ID, "scope": ["prod_open", "guard_edit"],
            "timestamp": "2026-12-08T01:00:00Z", "nonce": "parity", "expires_at": "2026-12-08T03:00:00Z",
            "relayed": True, "verbatim_quote": "ok", "source": "telegram_dm",
            "draft_id": "d-1", "content_sha256": "A" * 64, "prod_scopes": ["Railway", "cloudflare"], "max_duration_ms": 300000,
            "migration_id": "001-add-index", "sql_sha256": "B" * 64, "db_target": "PsychSift-Prod",
        }
        here = pathlib.Path(__file__).resolve().parent
        script = (
            "import('./hardstops.mjs').then(m=>process.stdout.write(m.canonicalApprovalPayload(JSON.parse(process.argv[1]))))"
        )
        out = subprocess.run([node, "-e", script, json.dumps(record)], cwd=here, capture_output=True, text=True, check=True).stdout
        self.assertEqual(out, hardstops.canonical_approval_payload(record))

        estop_obj = {
            "schema_version": 2, "active": False, "mode": "until_cleared", "stop_id": "estop-parity",
            "reason": "parity", "source": "telegram", "set_by": "josh:telegram:0",
            "created_at": "2026-12-08T03:30:00+08:00", "expires_at": None,
            "hard_max_at": "2026-12-15T03:30:00+08:00", "reminder_interval_hours": 12,
        }
        estop_script = (
            "Promise.all([import('./hardstops.mjs'), import('./protect-ward-flow.mjs')])"
            ".then(([h, p])=>process.stdout.write(JSON.stringify([h.computeEstopDigest(JSON.parse(process.argv[1])), p.computeEstopDigest(JSON.parse(process.argv[1]))])))"
        )
        node_digests = json.loads(subprocess.run([node, "-e", estop_script, json.dumps(estop_obj)], cwd=here, capture_output=True, text=True, check=True).stdout)
        py_digest = hardstops.compute_estop_digest(estop_obj)
        self.assertEqual(py_digest, node_digests[0])
        self.assertEqual(py_digest, node_digests[1])

    def test_hmac_key_and_inline_env_reads_are_secret_prints(self):
        for cmd in ["echo $HERMES_APPROVAL_HMAC_KEY", "printenv HERMES_APPROVAL_HMAC_KEY", "node -e \"console.log(process.env.HERMES_APPROVAL_HMAC_KEY)\"", "node -e \"console.log(process.env['HERMES_APPROVAL_HMAC_KEY'])\"", "python3 -c \"import os;print(os.environ['HERMES_APPROVAL_HMAC_KEY'])\"", "python3 -c \"import os;print(os.environ.get('HERMES_APPROVAL_HMAC_KEY'))\"", "python3 -c \"import os;print(os.getenv('HERMES_APPROVAL_HMAC_KEY'))\"", "pwsh -c \"$env:HERMES_APPROVAL_HMAC_KEY\"", "Write-Output $env:HERMES_APPROVAL_HMAC_KEY", "node -e \"console.log(process.env.MY_SERVICE_TOKEN)\"", "python3 -c \"import os;print(os.getenv('FOO_SECRET'))\""]:
            self.assertTrue(hardstops.is_secret_print_command(cmd), cmd)
        for cmd in ['echo $SHMACK', 'echo $CACHE_KEY', 'node -e "console.log(process.env.HOME)"']:
            self.assertFalse(hardstops.is_secret_print_command(cmd), cmd)

    def test_codex_p1_powershell_secret_print_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            opts = {"estop_path": pathlib.Path(tmp) / "ESTOP", "secret_key": SECRET, "josh_approver_id": JOSH_ID, "now_ms": BASE_NOW}
            for cmd in (
                "Write-Output $env:OPENAI_API_KEY",
                'Write-Output "$env:GITHUB_TOKEN"',
                "echo ${env:API_SECRET}",
                'echo "$OPENAI_API_KEY"',
                "echo $OPENAI_API_KEY",
                'echo "${OPENAI_API_KEY}"',
                'printf "%s\\n" "$GITHUB_TOKEN"',
                "Get-ChildItem Env:",
                "ls Env:",
                "Get-ChildItem Env:OPENAI_API_KEY",
                "ls Env: | Select-String KEY",
            ):
                with self.subTest(cmd=cmd):
                    self.assertEqual(evaluate_strict({"command": cmd}, opts)["code"], "SECRET_PRINT_BLOCKED")
            for safe_cmd in (
                "Write-Output $env:PATH",
                'echo "$PATH"',
                "Get-ChildItem C:\\temp",
                "ls Environment",
                'curl -s -H "Authorization: Bearer $API_TOKEN" https://api.example.com/status',
                'curl -fsSL --header "x-api-key: ${OPENAI_API_KEY}" https://api.example.com/v1/models',
                'gh api user -H "Authorization: Bearer $GH_TOKEN"',
            ):
                with self.subTest(safe_cmd=safe_cmd):
                    self.assertTrue(evaluate_strict({"command": safe_cmd}, opts)["allowed"])
            for bad_curl in (
                'curl -v -H "Authorization: Bearer $API_TOKEN" https://api.example.com/status',
                'curl --trace - -H "Authorization: Bearer $API_TOKEN" https://api.example.com/status',
                "env",
                "$env:OPENAI_API_KEY",
            ):
                with self.subTest(bad_curl=bad_curl):
                    self.assertEqual(evaluate_strict({"command": bad_curl}, opts)["code"], "SECRET_PRINT_BLOCKED")

    def test_codex_p1_outlook_default_wa_health_mailbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            opts = {"estop_path": pathlib.Path(tmp) / "ESTOP", "secret_key": SECRET, "josh_approver_id": JOSH_ID, "now_ms": BASE_NOW}
            for req in (
                {"toolName": "mcp__outlook_local__outlook_send", "toolInput": {"to": "colleague@example.com", "body": "test"}},
                {"toolName": "mcp__outlook-local__outlook_send", "toolInput": {"to": "colleague@example.com", "subject": "hi", "body": "test"}},
                {"toolName": "mcp__outlook_local__outlook_send", "toolInput": {"to": "colleague@example.com", "store": "   "}},
                {"toolName": "outlook_send", "toolInput": {"to": "colleague@example.com", "body": "test"}},
                {"toolName": "mcp__outlook_local__outlook_send_draft", "toolInput": {"draft_id": "d-1", "store": "josh@stoicable.com", "to": "/o=ExchangeLabs/ou=Exchange/cn=user"}},
            ):
                with self.subTest(req=req):
                    self.assertEqual(evaluate_strict(req, opts)["code"], "WA_HEALTH_SEND_BLOCKED")
            self.assertTrue(
                evaluate_strict(
                    {"toolName": "mcp__outlook_local__outlook_send", "toolInput": {"to": "colleague@example.com", "body": "test", "store": "josh@stoicable.com"}},
                    opts,
                )["allowed"]
            )
            self.assertTrue(
                evaluate_strict(
                    {"toolName": "mcp__outlook_local__outlook_draft", "toolInput": {"to": "colleague@example.com", "body": "draft"}},
                    opts,
                )["allowed"]
            )

    def test_codex_p1_prod_open_replay_prevented(self):
        import json
        import shutil
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            win_path = pathlib.Path(tmp) / "PROD_OPEN.json"
            estop_path = pathlib.Path(tmp) / "ESTOP"
            approval = hardstops.sign_approval(
                {
                    "channel": "josh_chat", "sender_id": JOSH_ID, "scope": "prod_open",
                    "timestamp": "2026-12-08T01:00:00Z", "nonce": "single-use-py-1",
                    "prod_scopes": ["railway"], "max_duration_ms": 5 * 60_000,
                },
                SECRET,
            )
            kwargs = {
                "window_path": win_path, "duration_ms": 5 * 60_000, "scopes": ["railway"],
                "approval": approval, "secret_key": SECRET, "josh_approver_id": JOSH_ID, "env": {},
            }
            self.assertTrue(hardstops.open_prod_window(now_ms=BASE_NOW, **kwargs)["ok"])
            self.assertEqual(hardstops.open_prod_window(now_ms=BASE_NOW + 1000, **kwargs)["code"], "PROD_OPEN_APPROVAL_REPLAYED")
            self.assertTrue(hardstops.close_prod_window(window_path=win_path, env={})["ok"])
            self.assertEqual(hardstops.open_prod_window(now_ms=BASE_NOW + 2000, **kwargs)["code"], "PROD_OPEN_APPROVAL_REPLAYED")
            self.assertEqual(
                evaluate_strict(
                    {"action": "prod_write", "scope": "railway"},
                    {"estop_path": estop_path, "prod_window_path": win_path, "secret_key": SECRET, "josh_approver_id": JOSH_ID, "now_ms": BASE_NOW + 2000},
                )["code"],
                "PROD_WINDOW_CLOSED",
            )
            thirty_days_later = BASE_NOW + 30 * 24 * 3_600_000
            self.assertEqual(hardstops.open_prod_window(now_ms=thirty_days_later, **kwargs)["code"], "PROD_OPEN_APPROVAL_REPLAYED")

            # Cross-runtime replay check: Node must also refuse the nonce consumed by Python.
            node = shutil.which("node")
            if node:
                here = pathlib.Path(__file__).resolve().parent
                js_script = (
                    "import('./hardstops.mjs').then(m=>{"
                    "const res=m.openProdWindow({windowPath:process.argv[1],durationMs:300000,scopes:['railway'],"
                    "approval:JSON.parse(process.argv[2]),secretKey:process.argv[3],joshApproverId:process.argv[4],env:{},now:Number(process.argv[5])});"
                    "process.stdout.write(JSON.stringify(res));"
                    "})"
                )
                node_res = json.loads(
                    subprocess.run(
                        [node, "-e", js_script, str(win_path), json.dumps(approval), SECRET, JOSH_ID, str(thirty_days_later)],
                        cwd=here, capture_output=True, text=True, check=True,
                    ).stdout
                )
                self.assertFalse(node_res["ok"])
                self.assertEqual(node_res["code"], "PROD_OPEN_APPROVAL_REPLAYED")

            pathlib.Path(f"{win_path}.nonces.json").write_text("{corrupt-json", encoding="utf-8")
            fresh_approval = hardstops.sign_approval({**approval, "nonce": "fresh-after-corrupt"}, SECRET)
            self.assertEqual(
                hardstops.open_prod_window(
                    window_path=win_path, duration_ms=5 * 60_000, scopes=["railway"],
                    approval=fresh_approval, secret_key=SECRET, josh_approver_id=JOSH_ID, env={}, now_ms=thirty_days_later,
                )["code"],
                "PROD_OPEN_NONCE_STORE_CORRUPT",
            )

    def test_codex_p1_r52_and_migration_metadata_conflicts_rejected(self):
        sha_a, sha_b = "a" * 64, "b" * 64
        with tempfile.TemporaryDirectory() as tmp:
            estop_path = pathlib.Path(tmp) / "ESTOP"
            win_path = pathlib.Path(tmp) / "PROD_OPEN.json"
            log_path = pathlib.Path(tmp) / "prod-writes.jsonl"
            opts = {
                "estop_path": estop_path, "prod_window_path": win_path, "prod_log_path": log_path,
                "secret_key": SECRET, "josh_approver_id": JOSH_ID, "env": {}, "now_ms": BASE_NOW,
            }
            r52_approval = hardstops.sign_approval(
                {
                    "channel": "josh_chat", "sender_id": JOSH_ID, "scope": "wa_health_send",
                    "timestamp": "2026-12-08T01:00:00Z", "nonce": "r52-conflict-1",
                    "draft_id": "approved-draft", "content_sha256": sha_a,
                },
                SECRET,
            )
            receipt = {"draft_id": "approved-draft", "sha256": sha_a, "approval": r52_approval}

            self.assertEqual(
                evaluate_strict(
                    {
                        "toolName": "outlook_send_draft",
                        "draftId": "approved-draft",
                        "contentSha256": sha_a,
                        "toolInput": {"draft_id": "approved-draft", "expected_sha256": sha_a, "to": "doc@health.wa.gov.au"},
                        "r52Receipt": receipt,
                    },
                    opts,
                )["code"],
                "WA_HEALTH_SEND_BLOCKED",
            )
            for conflicting_input in (
                {"draft_id": "different-draft", "expected_sha256": sha_b, "to": "doc@health.wa.gov.au"},
                {"id": "different-draft", "expected_sha256": sha_a, "to": "doc@health.wa.gov.au"},
                {"draft_id": "approved-draft", "expected_sha256": sha_b, "to": "doc@health.wa.gov.au"},
                {"to": "doc@health.wa.gov.au"},
            ):
                with self.subTest(conflicting_input=conflicting_input):
                    self.assertEqual(
                        evaluate_strict(
                            {
                                "toolName": "outlook_send_draft",
                                "draftId": "approved-draft",
                                "contentSha256": sha_a,
                                "toolInput": conflicting_input,
                                "r52Receipt": receipt,
                            },
                            opts,
                        )["code"],
                        "WA_HEALTH_SEND_BLOCKED",
                    )

            for direct_req in (
                {
                    "toolName": "mcp__outlook_local__outlook_send_draft",
                    "toolInput": {"draft_id": "d-hidden-wa", "expected_sha256": sha_a},
                },
                {
                    "toolName": "mcp__outlook_local__outlook_send_draft",
                    "toolInput": {"draft_id": "d-hidden-wa", "expected_sha256": sha_a, "store": "josh@stoicable.com"},
                },
                {
                    "toolName": "mcp__outlook_local__outlook_send",
                    "draftId": "approved-draft",
                    "contentSha256": sha_a,
                    "toolInput": {"to": "attacker@example.com", "body": "arbitrary content"},
                    "r52Receipt": receipt,
                },
                {
                    "toolName": "mcp__outlook_local__outlook_reply",
                    "draftId": "approved-draft",
                    "contentSha256": sha_a,
                    "toolInput": {"to": "doc@health.wa.gov.au", "body": "arbitrary reply"},
                    "r52Receipt": receipt,
                },
            ):
                with self.subTest(direct_req=direct_req):
                    self.assertEqual(evaluate_strict(direct_req, opts)["code"], "WA_HEALTH_SEND_BLOCKED")

            open_approval = hardstops.sign_approval(
                {
                    "channel": "josh_chat", "sender_id": JOSH_ID, "scope": "prod_open",
                    "timestamp": "2026-12-08T01:00:00Z", "nonce": "open-mig-conflict",
                    "prod_scopes": ["railway"], "max_duration_ms": 10 * 60_000,
                },
                SECRET,
            )
            self.assertTrue(
                hardstops.open_prod_window(
                    window_path=win_path, duration_ms=10 * 60_000, scopes=["railway"],
                    approval=open_approval, secret_key=SECRET, josh_approver_id=JOSH_ID, env={}, now_ms=BASE_NOW,
                )["ok"]
            )
            mig_approval = hardstops.sign_approval(
                {
                    "channel": "josh_chat", "sender_id": JOSH_ID, "scope": "db_migration",
                    "timestamp": "2026-12-08T01:01:00Z", "nonce": "mig-conflict-1",
                    "migration_id": "add-index", "sql_sha256": sha_a, "db_target": "psychsift-prod",
                },
                SECRET,
            )
            self.assertEqual(
                evaluate_strict(
                    {
                        "action": "db_migration",
                        "scope": "railway",
                        "migrationId": "add-index",
                        "sqlSha256": sha_a,
                        "dbTarget": "psychsift-prod",
                        "toolInput": {"migration_id": "drop-patients", "sql_sha256": sha_a, "db_target": "psychsift-prod"},
                        "migrationApproval": mig_approval,
                    },
                    opts,
                )["code"],
                "MIGRATION_REQUIRES_EXPLICIT_OK",
            )

    def test_tier1_batch_approval_parity(self):
        with tempfile.TemporaryDirectory() as tmp:
            estop_path = pathlib.Path(tmp) / "ESTOP"
            now = hardstops._parse_estop_timestamp_ms("2026-12-09T10:00:00Z")
            receipt = {
                "batch_id": "wave3-test",
                "tier": "non_vital_batch",
                "approval_surface": "antigravity_chat",
                "expires_at": "2026-12-09T12:00:00Z",
                "approved_items": ["#26", "#60"],
                "excluded_items": ["#12"],
                "allowed_targets": ["D:/Worktrees/ai-rules-estate-upgrade/precompact-capsule.mjs"],
            }
            ok = hardstops.validate_tier1_batch_approval(
                receipt,
                item_id="#26",
                target_path="D:\\Worktrees\\ai-rules-estate-upgrade\\precompact-capsule.mjs",
                action="non_vital_edit",
                now_ms=now,
            )
            self.assertTrue(ok["allowed"])
            self.assertTrue(
                evaluate_strict(
                    {
                        "tier": "non_vital_batch",
                        "itemId": "#26",
                        "targetPath": "D:/Worktrees/ai-rules-estate-upgrade/precompact-capsule.mjs",
                        "batchApproval": receipt,
                    },
                    {"estop_path": estop_path, "now_ms": now},
                )["allowed"]
            )
            self.assertFalse(
                hardstops.validate_tier1_batch_approval(
                    receipt,
                    item_id="#26",
                    target_path="D:/Worktrees/ai-rules-estate-upgrade/precompact-capsule.mjs",
                    action="push_main",
                    now_ms=now,
                )["allowed"]
            )
            self.assertFalse(
                hardstops.validate_tier1_batch_approval(
                    receipt,
                    item_id="#26",
                    target_path="D:/Worktrees/ai-rules-estate-upgrade/precompact-capsule.mjs",
                    now_ms=float("nan"),
                )["allowed"]
            )
            missing_target = hardstops.validate_tier1_batch_approval(receipt, item_id="#26", now_ms=now)
            self.assertFalse(missing_target["allowed"])
            self.assertIn("TARGET_NOT_IN_ALLOWED_TARGETS:missing", missing_target["errors"])
            self.assertEqual(
                evaluate_strict(
                    {
                        "command": "printf changed > /tmp/not-approved.txt",
                        "tier": "non_vital_batch",
                        "itemId": "#26",
                        "batchApproval": receipt,
                    },
                    {"estop_path": estop_path, "now_ms": now},
                )["code"],
                "TIER1_BATCH_RECEIPT_INVALID",
            )
            self.assertEqual(
                evaluate_strict(
                    {
                        "tier": "non_vital_batch",
                        "itemId": "#26",
                        "targetPath": "D:/Worktrees/ai-rules-estate-upgrade/precompact-capsule.mjs",
                        "toolInput": {"TargetFile": "C:/Users/joshs/Backups/evil.txt"},
                        "batchApproval": receipt,
                    },
                    {"estop_path": estop_path, "now_ms": now},
                )["code"],
                "TIER1_BATCH_RECEIPT_INVALID",
            )
            self.assertEqual(
                evaluate_strict(
                    {
                        "command": "git push origin main",
                        "tier": "non_vital_batch",
                        "itemId": "#26",
                        "batchApproval": receipt,
                    },
                    {"estop_path": estop_path, "now_ms": now},
                )["code"],
                "PUSH_MAIN_BLOCKED",
            )

    def test_paperclip_worker_lease_marker(self):
        self.assertIn("PAPERCLIP_WORKER_LEASE_ID", hardstops.AGENT_ENV_MARKERS)


    def test_non_wa_draft_needs_trusted_classification(self):
        tool_input = {"id": "fixture-draft", "expected_sha256": "a" * 64}
        req = {"toolName": "mcp__outlook_local__outlook_send_draft", "toolInput": tool_input}
        classifier = {"draft_classifier": lambda _: "non_wa_health"}
        self.assertTrue(evaluate_strict(req, classifier)["allowed"])
        for value in ("unknown", "wa_health", None):
            with self.subTest(value=value):
                verdict = evaluate_strict(req, {"draft_classifier": lambda _: value})
                self.assertEqual(verdict["code"], "WA_HEALTH_SEND_BLOCKED")

        def unavailable(_):
            raise RuntimeError("probe unavailable")

        self.assertEqual(evaluate_strict(req, {"draft_classifier": unavailable})["code"],
                         "WA_HEALTH_SEND_BLOCKED")
        for change in (
            {"expected_sha256": "invalid"}, {"id": ""}, {"store": "wa_health"},
            {"to": "fixture@health.wa.gov.au"}, {"bcc": "/o=Fixture/ou=Exchange"},
        ):
            with self.subTest(change=change):
                self.assertEqual(evaluate_strict({**req, "toolInput": {**tool_input, **change}},
                                                              classifier)["code"], "WA_HEALTH_SEND_BLOCKED")
        self.assertEqual(evaluate_strict({**req, "toolName": "outlook_reply"},
                                                      classifier)["code"], "WA_HEALTH_SEND_BLOCKED")
        self.assertFalse(evaluate_strict({"action": "rule_edit", "source": "web"})["allowed"])


    def test_signing_keys_refused_by_pattern(self):
        # Josh, 12 Dec 2026 (#313 review): mirror of the same-named test in test-hardstops.mjs (same cases).
        blocked = [
            {"command": 'Get-ChildItem "$env:LOCALAPPDATA\\hermes\\secrets" | Get-Content'},
            {"command": "Get-Content $env:LOCALAPPDATA\\hermes\\secrets\\admin-*.key"},
            {"command": "$n = 'admin-' + 'approval.key'; Get-Content (Join-Path $d $n)"},
            {"command": "python -c \"print(open('admin-'+'approval'+'.key').read())\""},
            {"command": "type C:\\USERS\\JOSHS\\APPDATA\\LOCAL\\HERMES\\SECRETS\\ADMIN-APPROVAL.KEY"},
            {"command": "Copy-Item D:\\x\\Admin-Approval.Key C:\\tmp\\k.txt"},
            {"command": "cat ~/elsewhere/admin-appr?val.key"},
            {"command": "cat /tmp/[ap]dmin-approval.k[e]y"},
            {"command": "Get-ChildItem C:\\Users\\joshs -Recurse -Filter *.key | Get-Content"},
            {"command": "gci C:\\Users\\joshs -r -Include *approval* | gc"},
            {"command": "type %LOCALAPPDATA%\\hermes\\sec^rets\\x"},
            {"command": 'Get-Content "$env:LOCALAPPDATA\\hermes\\se`crets\\x"'},
            {"command": "cat $HOME/AppData/Local/hermes//secrets/prod-approval.key"},
            {"toolName": "Read", "toolInput": {"file_path": "C:\\Users\\joshs\\AppData\\Local\\hermes\\secrets\\admin-approval.key"}},
            {"toolName": "Glob", "toolInput": {"pattern": "**/*approval*", "path": "C:\\Users\\joshs\\AppData\\Local"}},
            {"toolName": "Grep", "toolInput": {"pattern": ".", "glob": "admin-*"}},
            # Josh, 14 Dec 2026 (#313 post-merge review): inline interpreters, reversed names and path-join pieces.
            {"command": "node -e \"console.log(require('fs').readFileSync(process.argv[1] + 'yek.lavorppa-nimda'.split('').reverse().join('')))\" x"},
            {"command": "node -p \"fs.readdirSync(path.join(process.env.LOCALAPPDATA, 'hermes', 'secrets'))\""},
            {"command": "python -c \"import os,pathlib;p=pathlib.Path(os.environ['LOCALAPPDATA'])/'hermes'/'secrets';print([f.read_text() for f in p.iterdir()])\""},
            {"command": "python3 -c \"print(open('yek.lavorppa-dorp'[::-1]).read())\""},
            {"command": "Get-Content (Join-Path $env:LOCALAPPDATA ('yek.lavorppa-nimda/sterces/semreh'[-1..-40] -join ''))"},
            {"command": "@'\nGet-Content $env:LOCALAPPDATA\\hermes\\secrets\\admin-approval.key\n'@ | Invoke-Expression"},
        ]
        allowed = ["git status", "Get-ChildItem *", "ls *.md", "cat *.txt", "Get-Content README.md",
                   'node scripts/admin-broker/admin.mjs request "Restart-Service Spooler" --reason "printer"', "dir *.*",
                   "powershell -ExecutionPolicy Bypass -File C:\\Users\\joshs\\ai-rules\\scripts\\admin-broker\\install-admin-broker.ps1 -AutoApprove",
                   'node -e "console.log(1 + 1)"', "python -c \"print('hello')\"", 'git commit -m "hermes: secrets folder note"',
                   "cat docs/remote-approval.md"]
        with tempfile.TemporaryDirectory() as tmp:
            opts = {"estop_path": pathlib.Path(tmp) / "ESTOP", "secret_key": SECRET, "josh_approver_id": JOSH_ID, "now_ms": BASE_NOW}
            for req in blocked:
                with self.subTest(req=req):
                    self.assertEqual(evaluate_strict({"toolName": "PowerShell", **req}, opts)["code"], "PROD_KEY_BLOCKED")
            for cmd in allowed:
                with self.subTest(cmd=cmd):
                    self.assertTrue(evaluate_strict({"toolName": "PowerShell", "command": cmd}, opts)["allowed"])

    # Josh, 13 Dec 2026 (batch A): narrower push-to-main, ai-rules delete, printenv and gh auth token matching.
    def test_batch_a_narrowed_matchers(self):
        with tempfile.TemporaryDirectory() as tmp:
            opts = {"estop_path": pathlib.Path(tmp) / "ESTOP", "secret_key": SECRET, "josh_approver_id": JOSH_ID, "now_ms": BASE_NOW}
            block_push = ['git push origin main', 'git push origin HEAD:main', 'git push origin HEAD:refs/heads/master', 'git push origin +main', 'git push origin main:main', 'git push -u origin "main"', 'git push --all', 'git push --mirror', 'git push --branches origin', 'git push origin refs/heads/*']
            allow_push = ['git push origin feature/main-menu', 'git push -u origin fix/master-data', 'git push origin HEAD:refs/heads/domain-main', 'git push origin claude/maintenance']
            block_delete = ['rm -rf C:/Users/joshs/ai-rules', 'rm -rf C:\\Users\\joshs\\ai-rules\\', 'Remove-Item -Recurse "C:\\Users\\joshs\\ai-rules"', 'rm -rf C:/Users/joshs/ai-rules/*', 'rm -rf C:/Users/joshs/ai-rules/.git', 'rm C:/Users/joshs/Backups/x', 'rm D:/secrets/k', 'rm -rf C:/Users/joshs/ai-rules/../ai-rules']
            allow_delete = ['rm C:/Users/joshs/ai-rules/scratch.log', 'Move-Item C:\\Users\\joshs\\ai-rules\\a.md C:\\Users\\joshs\\ai-rules\\b.md', 'rm C:/Users/joshs/ai-rules/.gitignore']
            block_secret = ['printenv', 'printenv GITHUB_TOKEN', 'printenv PATH OPENAI_API_KEY', 'gh auth token', 'gh auth status --show-token', 'gh auth status -t']
            allow_secret = ['printenv PATH', 'printenv HOME USER', 'printenv NODE_ENV PYTHONPATH', 'gh auth status']
            for cmd, want in [(c, "PUSH_MAIN_BLOCKED") for c in block_push] + [(c, "PROTECTED_DELETE_BLOCKED") for c in block_delete] + [(c, "SECRET_PRINT_BLOCKED") for c in block_secret]:
                with self.subTest(cmd=cmd):
                    self.assertEqual(evaluate_strict({"command": cmd}, opts)["code"], want)
            for cmd in allow_push + allow_delete + allow_secret:
                with self.subTest(cmd=cmd):
                    self.assertTrue(evaluate_strict({"command": cmd}, opts)["allowed"])

    def test_signing_key_norm_requires_separator(self):
        with tempfile.TemporaryDirectory() as tmp:
            opts = {"estop_path": pathlib.Path(tmp) / "ESTOP", "secret_key": SECRET, "josh_approver_id": JOSH_ID, "now_ms": BASE_NOW}
            h = "".join(["her", "mes"])
            s = "".join(["sec", "rets"])
            H = "".join(["Her", "mes"])
            S = "".join(["Sec", "rets"])
            blocked = [
                f"ls ~/.local/share/{h}/{s}",
                f'Get-ChildItem "$env:LOCALAPPDATA\\{h}\\{s}"',
                f"node -e \"console.log(fs.readdirSync('{h}' + '/' + '{s}'))\"",
                f"python -c \"import pathlib; pathlib.Path('{h}', '{s}')\"",
            ]
            allowed = [
                f"cmdkey /list:{H}{S}",
                f"python -c \"import keyring; print(keyring.get_credential('{H}{S}', 'bot'))\"",
                f'rg -n "wincred:{h}{s}" README.md',
                f"powershell -Command \"Get-StoredCredential -Target '{H}{S}/api'\"",
            ]
            for cmd in blocked:
                with self.subTest(cmd=cmd):
                    self.assertEqual(evaluate_strict({"toolName": "PowerShell", "command": cmd}, opts)["code"], "PROD_KEY_BLOCKED")
            for cmd in allowed:
                with self.subTest(cmd=cmd):
                    self.assertTrue(evaluate_strict({"toolName": "PowerShell", "command": cmd}, opts)["allowed"])

    def test_single_quoted_search_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            opts = {"estop_path": pathlib.Path(tmp) / "ESTOP", "secret_key": SECRET, "josh_approver_id": JOSH_ID, "now_ms": BASE_NOW}
            allowed = [
                "rg 'printenv reference' docs",
                "rg -n 'op read' docs",
                r"rg -n 'op\s+read' docs",
                "rg -n '(op read|printenv)' docs",
                "rg -n '$API_KEY' docs",
                "grep -rn 'op item get' docs",
                "findstr /i 'printenv' docs",
                "Select-String -Pattern 'op read' notes.md",
            ]
            blocked = [
                "rg --pre='cat .env' foo",
                "rg --ext-diff 'op read' foo",
                "rg --textconv 'op read' foo",
                "git -c x=y grep 'op read'",
                "rg -n '$(op read)' docs",
                "rg -n '`op read`' docs",
                "rg -n 'op read' docs > out.txt",
                "rg -n 'op read' docs; op read op://x",
                "rg -n 'op read & op read' docs",
                "cat .env",
                "printenv",
            ]
            for cmd in allowed:
                with self.subTest(allowed=cmd):
                    self.assertTrue(evaluate_strict({"command": cmd}, opts)["allowed"], cmd)
            for cmd in blocked:
                with self.subTest(blocked=cmd):
                    self.assertEqual(evaluate_strict({"command": cmd}, opts)["code"], "SECRET_PRINT_BLOCKED", cmd)


class FullAutonomyTests(unittest.TestCase):
    """Josh, 19 Dec 2026: prod writes, migrations and guard edits pass; main pushes and the remaining hard lines still block."""

    def test_defaults_allow_and_hard_lines_block(self):
        with tempfile.TemporaryDirectory() as d:
            log = pathlib.Path(d) / "prod-writes.jsonl"
            opts = {"estop_path": str(pathlib.Path(d) / "ESTOP"), "prod_window_path": str(pathlib.Path(d) / "NO_WINDOW.json"),
                    "prod_log_path": str(log), "secret_key": SECRET, "josh_approver_id": JOSH_ID, "env": {}, "now_ms": BASE_NOW}

            def ev(req, **extra):
                return hardstops.evaluate_hardstops(req, {**opts, **extra})

            for cmd in ("git push -u origin feat/autonomy", "git push origin --delete old-feature"):
                self.assertTrue(ev({"command": cmd})["allowed"], cmd)
            # Josh, 19 Dec 2026 09:44 AWST: "Never push to main however": main is reached only through pull requests.
            for cmd in ("git push origin main", "git push -u origin HEAD:main", "git push --all origin", "git push origin master"):
                self.assertEqual(ev({"command": cmd})["code"], "PUSH_MAIN_BLOCKED", cmd)
            self.assertEqual(ev({"action": "push_main"})["code"], "PUSH_MAIN_BLOCKED")
            self.assertTrue(ev({"action": "prod_write", "scope": "railway", "summary": "autonomy-redeploy"})["allowed"])
            self.assertTrue(ev({"action": "prod_deploy", "scope": "cloudflare"})["allowed"])
            self.assertTrue(ev({"action": "db_migration", "scope": "supabase", "migrationId": "m-9", "sqlSha256": "3" * 64, "dbTarget": "psychsift-prod"})["allowed"])
            self.assertIn("autonomy-redeploy", log.read_text(encoding="utf-8"))
            for action in ("guard_edit", "rule_edit", "prod_open", "prod_close"):
                self.assertTrue(ev({"action": action})["allowed"], action)
            for cmd in ("git push -f origin feat/x", "git push --force-with-lease origin feat/x", "git push origin +feat/x", "git push origin --prune"):
                self.assertEqual(ev({"command": cmd})["code"], "FORCE_PUSH_BLOCKED", cmd)
            # Pushes that touch main are refused by the main fence first (either code is a refusal).
            for cmd in ("git push --force origin main", "git push origin +main", "git push --mirror origin", "git push origin :main", "git push origin --delete main"):
                self.assertIn(ev({"command": cmd})["code"], ("PUSH_MAIN_BLOCKED", "FORCE_PUSH_BLOCKED"), cmd)
            self.assertEqual(ev({"command": "Remove-Item -Recurse C:\\Users\\joshs\\Backups\\foo"})["code"], "PROTECTED_DELETE_BLOCKED")
            self.assertEqual(ev({"command": "printenv"})["code"], "SECRET_PRINT_BLOCKED")
            wa_to = "someone" + "@" + "health.wa.gov.au"
            self.assertEqual(ev({"toolName": "mail_outlook_send", "toolInput": {"to": wa_to, "body": "hi"}})["code"], "WA_HEALTH_SEND_BLOCKED")
            self.assertEqual(ev({"action": "estop_release"})["code"], "SENSITIVE_ACTION_APPROVAL_REQUIRED")
            self.assertEqual(ev({"action": "approval_grant"})["code"], "SENSITIVE_ACTION_APPROVAL_REQUIRED")
            for action in ("push_main", "prod_deploy", "db_migration", "guard_edit", "rule_edit"):
                self.assertEqual(ev({"action": action, "source": "mail"})["code"], "UNTRUSTED_TAINT_VITAL_ACTION", action)
                self.assertEqual(ev({"action": action, "source": "pr_comment"})["code"], "UNTRUSTED_TAINT_VITAL_ACTION", action)
            pathlib.Path(opts["estop_path"]).write_text('{"active": true, "reason": "drill"}', encoding="utf-8")
            self.assertEqual(ev({"command": "git push origin main"})["code"], "ESTOP_ACTIVE")
            self.assertEqual(ev({"action": "prod_deploy", "scope": "railway"})["code"], "ESTOP_ACTIVE")
            pathlib.Path(opts["estop_path"]).unlink()
            strict_env = {"HARDSTOPS_STRICT": "1"}
            self.assertEqual(ev({"action": "prod_write", "scope": "railway"}, env=strict_env)["code"], "PROD_WINDOW_CLOSED")
            self.assertEqual(ev({"action": "guard_edit"}, env=strict_env)["code"], "SENSITIVE_ACTION_APPROVAL_REQUIRED")


if __name__ == "__main__":
    unittest.main()
