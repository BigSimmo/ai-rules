import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import owner_approval as oa  # noqa: E402

ISSUE = "97d9b915-036f-4e33-8f8d-e201b8abb268"
PLAN = "PLAN-HERMES-RELAY-20261213"
SHA = "a" * 64
NOW = dt.datetime(2026, 12, 13, 3, 0, tzinfo=dt.timezone.utc)


def body(**over):
    f = {"plan": PLAN, "bundle_sha256": SHA, "scope": "install relayed owner approvals in Hermes Cloud guard",
         "words": '"remove for all agents this cloud message issue"', "said_in": "Claude app, AI System project",
         "said_at": "2026-12-13T10:23:21+08:00"}
    f.update(over)
    return "Relaying Josh's yes.\n" + oa.MARKER + "\n" + "\n".join(f"{k}: {v}" for k, v in f.items() if v is not None)


def comment(**over):
    c = {"id": "c1", "issueId": ISSUE, "authorUserId": oa.JOSH_USER_ID, "authorAgentId": None,
         "createdAt": "2026-12-13T02:30:00.000Z", "body": body()}
    c.update(over)
    return c


def run(c, policy=None, used=None, plan=PLAN, sha=SHA, now=NOW):
    return oa.verify(c, issue_id=ISSUE, plan=plan, bundle_sha=sha, policy=policy or {}, used_ids=used or set(), now=now)


class OwnerApprovalTests(unittest.TestCase):
    def test_owner_comment_passes(self):
        r = run(comment())
        self.assertTrue(r["approved"])
        self.assertEqual(r["source"], "owner")
        self.assertEqual(r["words"], "remove for all agents this cloud message issue")

    def test_agent_key_refused_by_default(self):
        with self.assertRaisesRegex(oa.Refused, "agent key"):
            run(comment(authorUserId=None, authorAgentId="7925acbe-2fc4-487d-928c-372b7aa2f3e4"))

    def test_agent_relay_allowed_only_when_policy_names_it(self):
        c = comment(authorUserId=None, authorAgentId="agent-1")
        with self.assertRaises(oa.Refused):
            run(c, policy={"allow_agent_relays": True, "relay_agent_ids": ["agent-2"]})
        self.assertEqual(run(c, policy={"allow_agent_relays": True, "relay_agent_ids": ["agent-1"]})["source"], "agent-relay")

    def test_other_user_refused(self):
        with self.assertRaisesRegex(oa.Refused, "not written"):
            run(comment(authorUserId="someone-else"))

    def test_both_authors_refused(self):
        with self.assertRaises(oa.Refused):
            run(comment(authorAgentId="agent-1"))

    def test_wrong_plan_or_bundle(self):
        with self.assertRaisesRegex(oa.Refused, "different plan"):
            run(comment(), plan="PLAN-OTHER")
        with self.assertRaisesRegex(oa.Refused, "different bundle"):
            run(comment(), sha="b" * 64)
        with self.assertRaisesRegex(oa.Refused, "different bundle"):
            run(comment(body=body(bundle_sha256="xyz")), sha="xyz")

    def test_wrong_issue(self):
        with self.assertRaisesRegex(oa.Refused, "not on this issue"):
            run(comment(issueId="other"))

    def test_single_use(self):
        with self.assertRaisesRegex(oa.Refused, "already used"):
            run(comment(), used={"c1"})

    def test_expired(self):
        with self.assertRaisesRegex(oa.Refused, "older than"):
            run(comment(), now=NOW + dt.timedelta(hours=3))

    def test_future_times(self):
        with self.assertRaisesRegex(oa.Refused, "future"):
            run(comment(body=body(said_at="2026-12-13T11:00:00+08:00")))

    def test_naive_time_refused(self):
        with self.assertRaisesRegex(oa.Refused, "timezone"):
            run(comment(body=body(said_at="2026-12-13T10:23:21")))

    def test_missing_field_and_two_blocks(self):
        with self.assertRaisesRegex(oa.Refused, "missing fields: words"):
            run(comment(body=body(words=None)))
        with self.assertRaisesRegex(oa.Refused, "exactly one"):
            run(comment(body=body() + "\n" + body()))
        with self.assertRaisesRegex(oa.Refused, "exactly one"):
            run(comment(body="plan: x"))

    def test_repeated_field_refused(self):
        with self.assertRaisesRegex(oa.Refused, "repeated"):
            run(comment(body=body() + f"\nplan: {PLAN}"))

    def test_estop_release_never_relayed(self):
        with self.assertRaisesRegex(oa.Refused, "ESTOP"):
            run(comment(body=body(scope="release the ESTOP on Hermes Cloud")))
        with self.assertRaisesRegex(oa.Refused, "ESTOP"):
            run(comment(body=body(words='"yes clear estop now"')))

    def test_cli_with_comment_file_and_consume(self):
        with tempfile.TemporaryDirectory() as d:
            cpath, ledger = os.path.join(d, "c.json"), os.path.join(d, "used.jsonl")
            c = comment(createdAt=dt.datetime.now(dt.timezone.utc).isoformat(),
                        body=body(said_at=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec="seconds")))
            with open(cpath, "w", encoding="utf-8") as fh:
                json.dump(c, fh)
            script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "owner_approval.py")
            args = [sys.executable, "-I", script, "verify", "--issue", ISSUE, "--comment", "c1", "--plan", PLAN,
                    "--bundle-sha", SHA, "--ledger", ledger, "--comment-json", cpath]
            first = subprocess.run(args + ["--consume"], capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            second = subprocess.run(args, capture_output=True, text=True)
            self.assertEqual(second.returncode, 2)
            self.assertIn("already used", second.stdout)

    def test_concurrent_consume_used_once(self):
        import threading
        import time
        c = comment(createdAt=dt.datetime.now(dt.timezone.utc).isoformat(),
                    body=body(said_at=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec="seconds")))
        real_load = oa._load_ledger

        def slow_load(path):
            used = real_load(path)
            time.sleep(0.05)  # widen the check-then-write window
            return used
        results = []
        with tempfile.TemporaryDirectory() as d:
            ledger = os.path.join(d, "used.jsonl")

            def worker():
                try:
                    oa.verify_and_consume(c, issue_id=ISSUE, plan=PLAN, bundle_sha=SHA, policy=dict(oa.DEFAULT_POLICY),
                                          ledger=ledger, consume_it=True)
                    results.append("ok")
                except oa.Refused:
                    results.append("refused")
            oa._load_ledger = slow_load
            try:
                threads = [threading.Thread(target=worker) for _ in range(6)]
                for th in threads:
                    th.start()
                for th in threads:
                    th.join()
            finally:
                oa._load_ledger = real_load
            self.assertEqual(results.count("ok"), 1, results)
            with open(ledger, encoding="utf-8") as fh:
                self.assertEqual(len([ln for ln in fh if ln.strip()]), 1)

    def test_fetch_uses_single_comment_route(self):
        seen = {}

        class Resp:
            def __init__(self, data):
                self.data = data
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def read(self):
                return json.dumps(self.data).encode()

        def opener(req, timeout):
            seen["url"], seen["auth"] = req.full_url, req.get_header("Authorization")
            return Resp(comment())
        c = oa.fetch_comment({"paperclip_url": "https://pc.example"}, ISSUE, "c1", "tok", opener=opener)
        self.assertEqual(seen["url"], f"https://pc.example/api/issues/{ISSUE}/comments/c1")
        self.assertEqual(seen["auth"], "Bearer tok")
        self.assertEqual(c["id"], "c1")
        with self.assertRaisesRegex(oa.Refused, "not found"):
            oa.fetch_comment({"paperclip_url": "https://pc.example"}, ISSUE, "c2", "tok", opener=opener)

    def test_corrupt_ledger_reports_line_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as d:
            ledger = os.path.join(d, "used.jsonl")
            with open(ledger, "w", encoding="utf-8") as fh:
                fh.write('{"comment_id":"ok"}\n{broken\n')
            with self.assertRaisesRegex(oa.Refused, r"corrupt approval ledger .* line 2"):
                oa._load_ledger(ledger)
            with open(ledger, "w", encoding="utf-8") as fh:
                fh.write('["not-an-object"]\n')
            with self.assertRaisesRegex(oa.Refused, r"corrupt approval ledger .* line 1: expected JSON object"):
                oa._load_ledger(ledger)


if __name__ == "__main__":
    unittest.main()
