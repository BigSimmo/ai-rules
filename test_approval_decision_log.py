"""Tests for the append-only private approval decision log (Item 25). Synthetic data only."""
import dataclasses
import datetime as dt
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import approval_record as ar
import channel_approval as ca

NOW = dt.datetime(2026, 12, 22, 4, 0, tzinfo=dt.timezone.utc)
ASKED = (NOW - dt.timedelta(minutes=2)).isoformat()
SENT = (NOW - dt.timedelta(minutes=1)).isoformat()
OWNER = "123456789"


# These tests are about the log, so their made-up targets count as listed: a bare Telegram yes reaches only listed ones.
_REAL_PLAIN_PR_RE = ca.PLAIN_PR_RE


def setUpModule():
    ca.PLAIN_PR_RE = ca.re.compile(r"(?s).*")


def tearDownModule():
    ca.PLAIN_PR_RE = _REAL_PLAIN_PR_RE


class DecisionLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.log_path = self.tmp / "approval-decisions.jsonl"

    def test_default_path_is_outside_repo(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("APPROVAL_DECISION_LOG_PATH", None)
            p = ar.default_decision_log_path()
            self.assertFalse(p.resolve().is_relative_to(Path(ar.__file__).resolve().parent))
        inside = Path(ar.__file__).resolve().parent / "bad-decisions.jsonl"
        with self.assertRaises(ValueError):
            ar.DecisionLog(inside)

    def test_logs_exact_seven_fields_no_message_text_phi_keys_or_telegram_id(self):
        dl = ar.DecisionLog(self.log_path)
        res = dl.record(
            request_id="req-101",
            action="test-service:restart",
            decision="yes",
            decider="josh",
            channel="telegram",
            recorded_by="hermes-local",
            at=NOW,
        )
        self.assertTrue(res["written"])
        lines = self.log_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(
            set(row.keys()),
            {"at_awst", "request_id", "action", "decision", "decider", "channel", "recorded_by"},
        )
        self.assertTrue(row["at_awst"].endswith("+08:00"))
        self.assertEqual(row["decision"], "yes")
        self.assertEqual(row["decider"], "josh")
        # Reject raw Telegram IDs, secret-shaped strings, invalid decision values.
        for bad in (
            dict(request_id="r2", action="svc:op", decision="yes", decider=OWNER, channel="telegram", recorded_by="hermes-local"),
            dict(request_id="r3", action="svc:op", decision="yes", decider="josh", channel=OWNER, recorded_by="hermes-local"),
            dict(request_id="r4", action="svc:op", decision="maybe", decider="josh", channel="telegram", recorded_by="hermes-local"),
            dict(request_id="r5", action="ghp_" + "FAKE1234567890", decision="yes", decider="josh", channel="telegram", recorded_by="hermes-local"),
            dict(request_id="r6", action="-----" + "BEGIN PRIVATE KEY-----", decision="yes", decider="josh", channel="telegram", recorded_by="hermes-local"),
        ):
            with self.assertRaises(ValueError):
                dl.record(**bad, at=NOW)
        self.assertEqual(len(self.log_path.read_text(encoding="utf-8").splitlines()), 1)

    def test_idempotent_repeat_makes_zero_new_lines(self):
        dl = ar.DecisionLog(self.log_path)
        first = dl.record(
            request_id="pr-12",
            action="BigSimmo/example#12@" + "a" * 40,
            decision="yes",
            decider="codex",
            channel="github-pr",
            recorded_by="agent-approved-merge",
            at=NOW,
        )
        second = dl.record(
            request_id="pr-12",
            action="BigSimmo/example#12@" + "a" * 40,
            decision="yes",
            decider="codex",
            channel="github-pr",
            recorded_by="agent-approved-merge",
            at=NOW + dt.timedelta(minutes=5),
        )
        self.assertTrue(first["written"])
        self.assertFalse(second["written"])
        self.assertTrue(second["duplicate"])
        # Fresh instance also sees the persisted entry.
        dl2 = ar.DecisionLog(self.log_path)
        third = dl2.record(
            request_id="pr-12",
            action="BigSimmo/example#12@" + "a" * 40,
            decision="yes",
            decider="codex",
            channel="github-pr",
            recorded_by="agent-approved-merge",
            at=NOW + dt.timedelta(minutes=10),
        )
        self.assertTrue(third["duplicate"])
        self.assertEqual(len(self.log_path.read_text(encoding="utf-8").splitlines()), 1)

    def test_write_failure_logs_warning_and_retries_without_losing_or_inventing_approval(self):
        dl = ar.DecisionLog(self.log_path)
        real_open = open

        def fail_once(path, mode="r", *a, **kw):
            if str(path) == str(self.log_path) and "a" in mode:
                raise OSError("disk full")
            return real_open(path, mode, *a, **kw)

        with mock.patch("builtins.open", side_effect=fail_once), self.assertLogs(ar.logger.name, level="WARNING") as cm:
            res = dl.record(
                request_id="req-retry",
                action="svc:restart",
                decision="yes",
                decider="josh",
                channel="telegram",
                recorded_by="hermes-local",
                at=NOW,
            )
        self.assertFalse(res["written"])
        self.assertTrue(res["queued_retry"])
        self.assertEqual(len(cm.records), 1)
        self.assertFalse(self.log_path.exists())
        flushed = dl.flush_retries()
        self.assertEqual(flushed, 1)
        self.assertEqual(len(self.log_path.read_text(encoding="utf-8").splitlines()), 1)
        # Flushing again adds zero duplicate lines.
        self.assertEqual(dl.flush_retries(), 0)

    def test_channel_approval_and_pr_approval_wire_into_decision_log(self):
        key = Ed25519PrivateKey.generate()
        store = ca.RecordStore(str(self.tmp / "records.jsonl"))
        dl = ar.DecisionLog(self.log_path)
        pending = ca.Pending(
            request_id="req-ch1",
            channel="telegram",
            chat_id=OWNER,
            asked_at=ASKED,
            target="test-service-x",
            step="restart",
            question="Restart secret synthetic service X?",
            asked_by="hermes-local",
        )
        ev = ca.ChannelEvent(
            channel="telegram",
            chat_id=OWNER,
            chat_type="private",
            sender_id=OWNER,
            message_id="42",
            text="yes, restart test-service-x",
            sent_at=SENT,
        )
        ca.take_approval(
            ev,
            pending,
            taken_by="hermes-local",
            allowlist={"telegram": {OWNER}},
            signer=key,
            store=store,
            sinks=[],
            now=NOW,
            decision_log=dl,
        )
        # Refused event logs decision=no without message text or Telegram ID.
        bad_ev = ca.ChannelEvent(
            channel="telegram",
            chat_id=OWNER,
            chat_type="private",
            sender_id=OWNER,
            message_id="43",
            text="no, cancel secret text",
            sent_at=SENT,
        )
        with self.assertRaises(ca.Declined):
            ca.take_approval(
                bad_ev,
                pending,
                taken_by="hermes-local",
                allowlist={"telegram": {OWNER}},
                signer=key,
                store=store,
                sinks=[],
                now=NOW,
                decision_log=dl,
            )
        # Agent PR approval decision via agent_approved_merge helper.
        import importlib.util
        spec = importlib.util.spec_from_file_location("agent_approved_merge", Path(ar.__file__).parent / "scripts" / "agent_approved_merge.py")
        aam = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(aam)
        aam.record_pr_decision(
            repo="BigSimmo/example",
            number=77,
            head="b" * 40,
            action="merge",
            decider="codex",
            decision_log=dl,
            at=NOW,
        )
        raw = self.log_path.read_text(encoding="utf-8")
        self.assertNotIn("yes, restart", raw)
        self.assertNotIn("no, cancel secret text", raw)
        self.assertNotIn("Restart secret synthetic", raw)
        self.assertNotIn(OWNER, raw)
        rows = [json.loads(line) for line in raw.splitlines()]
        self.assertEqual([r["decision"] for r in rows], ["yes", "no", "yes"])
        self.assertEqual([r["decider"] for r in rows], ["josh", "josh", "codex"])
        self.assertEqual([r["channel"] for r in rows], ["telegram", "telegram", "github-pr"])

    def test_two_live_instances_do_not_duplicate_rows(self):
        dl1 = ar.DecisionLog(self.log_path)
        dl2 = ar.DecisionLog(self.log_path)
        r1 = dl1.record(request_id="req-dup", action="svc:op", decision="yes", decider="josh",
                        channel="claude-chat", recorded_by="hermes-local", at=NOW)
        # Prime dl2 cache after r1, then write r2 via dl1 and repeat r2 via dl2.
        r2 = dl2.record(request_id="req-dup2", action="svc:op", decision="yes", decider="josh",
                        channel="claude-chat", recorded_by="hermes-local", at=NOW)
        r2_from_dl1 = dl1.record(request_id="req-dup2", action="svc:op", decision="yes", decider="josh",
                                 channel="claude-chat", recorded_by="hermes-local", at=NOW)
        self.assertTrue(r1["written"])
        self.assertTrue(r2["written"])
        self.assertTrue(r2_from_dl1["duplicate"])
        self.assertEqual(len(self.log_path.read_text(encoding="utf-8").splitlines()), 2)

    def test_validation_error_attributes_system_not_josh(self):
        key = Ed25519PrivateKey.generate()
        store = ca.RecordStore(str(self.tmp / "records.jsonl"))
        dl = ar.DecisionLog(self.log_path)
        pending = ca.Pending(request_id="req-val", channel="telegram", chat_id=OWNER, asked_at=ASKED,
                             target="svc", step="restart", question="Restart svc?", asked_by="hermes-local")
        early_yes = ca.ChannelEvent(channel="telegram", chat_id=OWNER, chat_type="private", sender_id=OWNER,
                                    message_id="99", text="yes, restart it",
                                    sent_at=(NOW - dt.timedelta(minutes=5)).isoformat())
        with self.assertRaises(ca.Declined) as cx:
            ca.take_approval(early_yes, pending, taken_by="hermes-local", allowlist={"telegram": {OWNER}},
                             signer=key, store=store, sinks=[], now=NOW, decision_log=dl)
        self.assertEqual(cx.exception.code, "before-request")
        row = json.loads(self.log_path.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual((row["decision"], row["decider"]), ("no", "system"))

    def test_review_decider_and_shared_retry_instance(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("agent_approved_merge", Path(ar.__file__).parent / "scripts" / "agent_approved_merge.py")
        aam = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(aam)
        sha = "c" * 40
        comments = [
            {"body": f"REVIEW: APPROVE {sha}\nREVIEWER: grokbot", "author_association": "OWNER",
             "user": {"login": "BigSimmo", "type": "User"}},
        ]
        self.assertEqual(aam.review_decider(comments, [sha], "BigSimmo", "codex", "REVIEW: APPROVE"), "grokbot")
        self.assertEqual(aam.review_decider([], [sha], "BigSimmo", "codex", "OWNER-OVERRIDE + SELF-REVIEW: PASS"), "josh")
        self.assertEqual(aam.review_decider([], [sha], "BigSimmo", "codex", "CODEX-REVIEW: CLEAN + SELF-REVIEW: PASS"), "codex")
        self.assertEqual(aam.review_decider([], [sha], "BigSimmo", "codex", "LOW-RISK: green checks"), "policy:low-risk")
        changes = [
            {"body": f"REVIEW: CHANGES {sha}\nREVIEWER: claude-duet", "author_association": "OWNER",
             "user": {"login": "BigSimmo", "type": "User"}},
        ]
        self.assertEqual(aam.review_decider(changes, [sha], "BigSimmo", "codex", "CHANGES"), "claude-duet")
        # Shared module-level DecisionLog retains queued retry across calls.
        aam._DECISION_LOG = ar.DecisionLog(self.log_path)
        real_open = open
        failed = {"n": 0}

        def fail_first(path, mode="r", *a, **kw):
            if str(path) == str(self.log_path) and "a" in mode and failed["n"] == 0:
                failed["n"] += 1
                raise OSError("temp fail")
            return real_open(path, mode, *a, **kw)

        with mock.patch("builtins.open", side_effect=fail_first), self.assertLogs(ar.logger.name, level="WARNING"):
            aam.record_pr_decision(repo="BigSimmo/example", number=1, head="d" * 40, action="merge", decider="grokbot", at=NOW)
        self.assertFalse(self.log_path.exists())
        aam.record_pr_decision(repo="BigSimmo/example", number=2, head="e" * 40, action="merge", decider="codex", at=NOW)
        rows = [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r["request_id"] for r in rows], ["pr-1", "pr-2"])

    def test_default_owner_logging_without_injected_log(self):
        key = Ed25519PrivateKey.generate()
        store = ca.RecordStore(str(self.tmp / "records.jsonl"))
        pending = ca.Pending(request_id="req-def", channel="telegram", chat_id=OWNER, asked_at=ASKED,
                             target="svc", step="restart", question="Restart svc?", asked_by="hermes-local")
        ev = ca.ChannelEvent(channel="telegram", chat_id=OWNER, chat_type="private", sender_id=OWNER,
                             message_id="70", text="yes, restart it", sent_at=SENT)
        with mock.patch.dict(os.environ, {"APPROVAL_DECISION_LOG_PATH": str(self.log_path)}):
            ca.take_approval(ev, pending, taken_by="hermes-local", allowlist={"telegram": {OWNER}},
                             signer=key, store=store, sinks=[], now=NOW)
        rows = [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["request_id"], rows[0]["decision"], rows[0]["decider"]), ("req-def", "yes", "josh"))

    def test_retry_spool_recovers_across_restart_and_structured_action_validation(self):
        # Reject free text, PHI hints, emails, and embedded numeric IDs in action field.
        dl = ar.DecisionLog(self.log_path)
        for bad_action in (
            "Send note for Jane Doe UMRN 1234567",
            "restart server please",
            "user:123456789",
            "patient:lookup",
            "mail:alice@example.invalid",
        ):
            with self.assertRaises(ValueError, msg=bad_action):
                dl.record(request_id="req-bad", action=bad_action, decision="yes", decider="josh",
                          channel="claude-chat", recorded_by="hermes-local", at=NOW)
        # Durable retry spool survives discarding dl1 and creating a brand-new DecisionLog instance.
        real_open = open
        failed = {"n": 0}

        def fail_log_only(path, mode="r", *a, **kw):
            if str(path) == str(self.log_path) and "a" in mode and failed["n"] == 0:
                failed["n"] += 1
                raise OSError("disk full")
            return real_open(path, mode, *a, **kw)

        with mock.patch("builtins.open", side_effect=fail_log_only), self.assertLogs(ar.logger.name, level="WARNING"):
            res = dl.record(request_id="req-spool", action="svc:restart", decision="yes", decider="josh",
                            channel="claude-chat", recorded_by="hermes-local", at=NOW)
        self.assertTrue(res["queued_retry"])
        self.assertTrue(dl.pending_path.exists())
        restarted = ar.DecisionLog(self.log_path)
        self.assertEqual(restarted.flush_retries(), 1)
        rows = [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r["request_id"] for r in rows], ["req-spool"])
        self.assertEqual(restarted.pending_path.read_text(encoding="utf-8"), "")

    def test_concurrent_threads_and_held_pr_observation(self):
        import concurrent.futures
        import importlib.util
        dl = ar.DecisionLog(self.log_path)
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            futs = [
                ex.submit(dl.record, request_id="req-race", action="svc:restart", decision="yes",
                          decider="josh", channel="claude-chat", recorded_by="hermes-local", at=NOW)
                for _ in range(12)
            ]
            for f in futs:
                f.result()
        rows = [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 1)
        # Held PR with explicit REVIEW: APPROVE is observed even without merging.
        spec = importlib.util.spec_from_file_location("agent_approved_merge_obs", Path(ar.__file__).parent / "scripts" / "agent_approved_merge.py")
        aam = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(aam)
        sha = "f" * 40
        pr = {"head": {"sha": sha}, "user": {"login": "BigSimmo"}, "body": "AUTHOR-AGENT: codex",
              "labels": [{"name": "josh-merge"}]}
        comments = [{"body": f"REVIEW: APPROVE {sha}\nREVIEWER: grokbot", "author_association": "OWNER",
                     "user": {"login": "BigSimmo", "type": "User"}}]
        self.assertEqual(aam.observed_pr_decision(pr, ["scripts/x.py"], comments), ("merge", "grokbot"))
        # Held low-risk PR with zero review verdict produces no synthetic approval entry.
        self.assertIsNone(aam.observed_pr_decision(pr, ["docs/note.md"], []))

    def test_atomic_spool_replace_non_action_field_validation_and_replay_healing(self):
        dl = ar.DecisionLog(self.log_path)
        # Non-action fields must be canonical identifiers (no free text, PHI hints, emails, or embedded account IDs).
        for kw in (
            dict(request_id="req with spaces"),
            dict(request_id="req-123456789"),
            dict(decider="Josh free text"),
            dict(decider="patient-josh"),
            dict(channel="telegram 123456"),
            dict(recorded_by="agent@example.invalid"),
        ):
            args = dict(request_id="req-ok", action="svc:restart", decision="yes", decider="josh",
                        channel="claude-chat", recorded_by="hermes-local", at=NOW)
            args.update(kw)
            with self.assertRaises(ValueError, msg=str(kw)):
                dl.record(**args)
        # Spool rewrites use atomic os.replace (tempfile + flush + fsync + replace).
        real_replace = os.replace
        replaced = []

        def track_replace(src, dst):
            replaced.append((Path(src), Path(dst)))
            return real_replace(src, dst)

        with mock.patch("approval_record.os.replace", side_effect=track_replace):
            self.assertTrue(dl._write_pending_spool([{
                "at_awst": "2026-12-22T12:00:00+08:00",
                "request_id": "req-atom",
                "action": "svc:restart",
                "decision": "yes",
                "decider": "josh",
                "channel": "claude-chat",
                "recorded_by": "hermes-local",
            }]))
        self.assertEqual(len(replaced), 1)
        self.assertEqual(replaced[0][1], dl.pending_path)
        self.assertEqual(replaced[0][0].parent, dl.pending_path.parent)
        self.assertFalse(replaced[0][0].exists())
        # Replay of a stored approval heals a missing DecisionLog entry without duplicating on repeat.
        key = Ed25519PrivateKey.generate()
        store = ca.RecordStore(str(self.tmp / "records.jsonl"))
        replay_log = self.tmp / "replay.jsonl"
        pending = ca.Pending(request_id="req-replay", channel="telegram", chat_id=OWNER, asked_at=ASKED,
                             target="svc", step="restart", question="Restart svc?", asked_by="hermes-local")
        ev = ca.ChannelEvent(channel="telegram", chat_id=OWNER, chat_type="private", sender_id=OWNER,
                             message_id="81", text="yes, restart it", sent_at=SENT)
        first_log = ar.DecisionLog(self.tmp / "first-only.jsonl")
        ca.take_approval(ev, pending, taken_by="hermes-local", allowlist={"telegram": {OWNER}},
                         signer=key, store=store, sinks=[], now=NOW, decision_log=first_log)
        healed = ar.DecisionLog(replay_log)
        ca.take_approval(ev, pending, taken_by="hermes-local", allowlist={"telegram": {OWNER}},
                         signer=key, store=store, sinks=[], now=NOW, decision_log=healed)
        ca.take_approval(ev, pending, taken_by="hermes-local", allowlist={"telegram": {OWNER}},
                         signer=key, store=store, sinks=[], now=NOW, decision_log=healed)
        rows = [json.loads(line) for line in replay_log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["request_id"], rows[0]["decision"], rows[0]["decider"]), ("req-replay", "yes", "josh"))

    def test_replay_under_another_pending_logs_the_stored_action_only(self):
        # One "yes" approved svc:restart. Replaying that message with a different pending must not log a yes
        # for the other action: the row comes from the signed record's own scope. A Claude chat carries no
        # "replied to" link, so there one message can meet two asks; Telegram refuses it earlier.
        key = Ed25519PrivateKey.generate()
        store = ca.RecordStore(str(self.tmp / "records-cross.jsonl"))
        dl = ar.DecisionLog(self.tmp / "cross.jsonl")
        first = ca.Pending(request_id="req-a", channel="claude-chat", chat_id=OWNER, asked_at=ASKED,
                           target="svc", step="restart", question="Restart svc?", asked_by="hermes-local")
        other = ca.Pending(request_id="req-b", channel="claude-chat", chat_id=OWNER, asked_at=ASKED,
                           target="web", step="restart", question="Restart web?", asked_by="hermes-local")
        ev = ca.ChannelEvent(channel="claude-chat", chat_id=OWNER, chat_type="private", sender_id=OWNER,
                             message_id="93", text="yes", sent_at=SENT, host_verified_owner=True)
        rec = ca.take_approval(ev, first, taken_by="hermes-local", allowlist={"telegram": {OWNER}},
                               signer=key, store=store, sinks=[], now=NOW, decision_log=dl)
        again = ca.take_approval(ev, other, taken_by="hermes-local", allowlist={"telegram": {OWNER}},
                                 signer=key, store=store, sinks=[], now=NOW, decision_log=dl)
        self.assertEqual(again, rec)
        rows = [json.loads(line) for line in (self.tmp / "cross.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual({row["action"] for row in rows}, {"svc:restart"})
        self.assertNotIn("web:restart", {row["action"] for row in rows})

    def test_replay_never_borrows_the_current_request_id_or_logs_an_unsigned_scope(self):
        key = Ed25519PrivateKey.generate()
        owner = {"telegram": {OWNER}}
        other = ca.Pending(request_id="req-b", channel="claude-chat", chat_id=OWNER, asked_at=ASKED,
                           target="web", step="restart", question="Restart web?", asked_by="hermes-local")
        # 1. A stored record with no request id: the replay logs nothing rather than pair it with req-b.
        store = ca.RecordStore(str(self.tmp / "records-noid.jsonl"))
        noid = ca.Pending(request_id="", channel="claude-chat", chat_id=OWNER, asked_at=ASKED,
                          target="svc", step="restart", question="Restart svc?", asked_by="hermes-local")
        ev = ca.ChannelEvent(channel="claude-chat", chat_id=OWNER, chat_type="private", sender_id=OWNER,
                             message_id="94", text="yes", sent_at=SENT, host_verified_owner=True)
        ca.take_approval(ev, noid, taken_by="hermes-local", allowlist=owner, signer=key, store=store, sinks=[],
                         now=NOW, decision_log=ar.DecisionLog(self.tmp / "noid-first.jsonl"))
        noid_log = self.tmp / "noid.jsonl"
        ca.take_approval(ev, other, taken_by="hermes-local", allowlist=owner, signer=key, store=store, sinks=[],
                         now=NOW, decision_log=ar.DecisionLog(noid_log))
        rows = [json.loads(line) for line in noid_log.read_text(encoding="utf-8").splitlines()] if noid_log.exists() else []
        self.assertNotIn("req-b", {row["request_id"] for row in rows})
        # 2. A stored record whose scope was edited after signing must not be relayed or logged.
        path = self.tmp / "records-forged.jsonl"
        store = ca.RecordStore(str(path))
        first = ca.Pending(request_id="req-a", channel="claude-chat", chat_id=OWNER, asked_at=ASKED,
                           target="svc", step="restart", question="Restart svc?", asked_by="hermes-local")
        ev = ca.ChannelEvent(channel="claude-chat", chat_id=OWNER, chat_type="private", sender_id=OWNER,
                             message_id="95", text="yes", sent_at=SENT, host_verified_owner=True)
        ca.take_approval(ev, first, taken_by="hermes-local", allowlist=owner, signer=key, store=store, sinks=[],
                         now=NOW, decision_log=ar.DecisionLog(self.tmp / "forged-first.jsonl"))
        path.write_text(path.read_text(encoding="utf-8").replace('"svc"', '"db"').replace('"restart"', '"drop"'),
                        encoding="utf-8")
        forged_log = self.tmp / "forged.jsonl"
        delivered = []
        with self.assertRaises(ca.Declined) as refusal:
            ca.take_approval(ev, other, taken_by="hermes-local", allowlist=owner, signer=key,
                             store=ca.RecordStore(str(path)), sinks={"paperclip": delivered.append},
                             now=NOW, decision_log=ar.DecisionLog(forged_log))
        self.assertEqual(refusal.exception.code, "invalid-stored-approval")
        self.assertEqual(delivered, [])
        rows = [json.loads(line) for line in forged_log.read_text(encoding="utf-8").splitlines()] if forged_log.exists() else []
        self.assertNotIn("db:drop", {row["action"] for row in rows})
        self.assertNotIn("web:restart", {row["action"] for row in rows})

    def test_retry_keeps_signed_scope_when_a_sink_edits_its_payload(self):
        key = Ed25519PrivateKey.generate()
        owner = {"telegram": {OWNER}}
        store = ca.RecordStore(str(self.tmp / "records-sink-copy.jsonl"))
        pending = ca.Pending(request_id="req-sink", channel="telegram", chat_id=OWNER, asked_at=ASKED,
                             target="svc", step="restart", question="Restart svc?", asked_by="hermes-local")
        ev = ca.ChannelEvent(channel="telegram", chat_id=OWNER, chat_type="private", sender_id=OWNER,
                             message_id="89", text="yes", sent_at=SENT, reply_to="req-sink")
        issued = ca.take_approval(ev, pending, taken_by="hermes-local", allowlist=owner, signer=key, store=store,
                                  sinks=[], now=NOW, decision_log=ar.DecisionLog(self.tmp / "sink-first.jsonl"))
        received = []

        def edit_payload(record):
            record["scope"]["targets"][0] = "different-service"

        replayed = ca.take_approval(ev, pending, taken_by="hermes-local", allowlist=owner, signer=key, store=store,
                                   sinks={"paperclip": edit_payload, "hub": received.append}, now=NOW,
                                   decision_log=ar.DecisionLog(self.log_path))
        self.assertEqual(replayed, issued)
        self.assertEqual(received, [issued])
        rows = [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([row["action"] for row in rows], ["svc:restart"])

    def test_repo_qualified_pr_target_logs_on_initial_and_replay_without_duplicating(self):
        key = Ed25519PrivateKey.generate()
        store = ca.RecordStore(str(self.tmp / "records-pr.jsonl"))
        dl = ar.DecisionLog(self.log_path)
        pending = ca.Pending(request_id="req-repo-pr", channel="telegram", chat_id=OWNER, asked_at=ASKED,
                             target="BigSimmo/ai-rules#12", step="merge",
                             question="Merge BigSimmo/ai-rules#12?", asked_by="hermes-local")
        ev = ca.ChannelEvent(channel="telegram", chat_id=OWNER, chat_type="private", sender_id=OWNER,
                             message_id="92", text="yes, go ahead", sent_at=SENT, reply_to="req-repo-pr")
        ca.take_approval(ev, pending, taken_by="hermes-local", allowlist={"telegram": {OWNER}},
                         signer=key, store=store, sinks=[], now=NOW, decision_log=dl)
        # Replay must not create a duplicate row.
        ca.take_approval(ev, pending, taken_by="hermes-local", allowlist={"telegram": {OWNER}},
                         signer=key, store=store, sinks=[], now=NOW, decision_log=dl)
        rows = [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["action"], "BigSimmo/ai-rules#12:merge")
        self.assertEqual((rows[0]["request_id"], rows[0]["decision"], rows[0]["decider"]), ("req-repo-pr", "yes", "josh"))
        # Still rejects PHI hints, spaces, and 6+ digit IDs in PR-step actions.
        for bad in ("BigSimmo/patient#12:merge", "BigSimmo/ai-rules#1234567:merge", "BigSimmo/ai-rules#12:merge please"):
            with self.assertRaises(ValueError, msg=bad):
                dl.record(request_id="req-bad2", action=bad, decision="yes", decider="josh",
                          channel="telegram", recorded_by="hermes-local", at=NOW)

    def test_record_history_persists_pr_verdicts_read_only_and_idempotent(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("aam_h", Path(__file__).parent / "scripts" / "agent_approved_merge.py")
        aam = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(aam)
        old, head, low = "a" * 40, "b" * 40, "c" * 40

        def comment(body):
            return {"author_association": "OWNER", "user": {"login": "owner", "type": "User"}, "body": body,
                    "updated_at": "2026-12-20T01:00:00Z"}

        now = dt.datetime.now(dt.timezone.utc).isoformat()
        prs = {
            1: {"number": 1, "updated_at": now, "head": {"sha": head}, "user": {"login": "owner"},
                "body": "AUTHOR-AGENT: alpha"},
            2: {"number": 2, "updated_at": now, "head": {"sha": low}, "user": {"login": "owner"}, "body": "",
                "merged_at": "2026-12-20T02:00:00Z", "merged_by": {"login": "github-actions[bot]"}},
        }
        comments = {1: [comment(f"REVIEW: CHANGES {old}\nREVIEWER: codex"),
                        comment(f"REVIEW: APPROVE {head}\nREVIEWER: beta")], 2: []}
        methods = []

        def call(method, path, token, body=None):
            methods.append(method)
            if "state=all" in path:
                return list(prs.values())
            number = int(path.split("?")[0].split("/")[5])
            if "/comments" in path:
                return comments[number]
            return [] if "/files" in path else prs[number]

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(aam, "_call", call), \
                mock.patch.dict(os.environ, {"GITHUB_ACTIONS": ""}):
            log = ar.DecisionLog(Path(tmp) / "log.jsonl")
            self.assertEqual(aam.record_history("BigSimmo/example", "t", 14, log), 0)
            self.assertEqual(aam.record_history("BigSimmo/example", "t", 14, log), 0)
            rows = [json.loads(x) for x in log.path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(set(methods), {"GET"})
        self.assertEqual([(r["request_id"], r["decision"], r["decider"]) for r in rows],
                         [("pr-1", "no", "codex"), ("pr-1", "yes", "beta"), ("pr-2", "yes", "policy:low-risk")])
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "APPROVAL_DECISION_LOG_PATH": ""}):
            self.assertEqual(aam.record_history("BigSimmo/example", "t", 14), 1)

    def test_private_log_captures_acceptance_and_refusal_durably_and_idempotently(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("aam_dur", Path(__file__).parent / "scripts" / "agent_approved_merge.py")
        aam = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(aam)
        head_yes, head_no = "d" * 40, "e" * 40
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        prs = {
            10: {"number": 10, "updated_at": now, "head": {"sha": head_yes}, "user": {"login": "owner"},
                 "body": "AUTHOR-AGENT: alpha"},
            11: {"number": 11, "updated_at": now, "head": {"sha": head_no}, "user": {"login": "owner"},
                 "body": "AUTHOR-AGENT: alpha"},
        }
        comments = {
            10: [{"author_association": "OWNER", "user": {"login": "owner", "type": "User"},
                  "body": f"REVIEW: APPROVE {head_yes}\nREVIEWER: beta", "updated_at": "2026-12-22T09:00:00Z"}],
            11: [{"author_association": "OWNER", "user": {"login": "owner", "type": "User"},
                  "body": f"REVIEW: CHANGES {head_no}\nREVIEWER: codex", "updated_at": "2026-12-22T09:05:00Z"}],
        }

        def call(method, path, token, body=None):
            if "state=all" in path:
                return list(prs.values())
            number = int(path.split("?")[0].split("/")[5])
            if "/comments" in path:
                return comments[number]
            return [] if "/files" in path else prs[number]

        with tempfile.TemporaryDirectory() as tmp:
            private_log = Path(tmp) / "ai-rules" / "approval-decisions.jsonl"
            store = ca.RecordStore(str(Path(tmp) / "records.jsonl"))
            key = Ed25519PrivateKey.generate()
            with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "", "APPROVAL_DECISION_LOG_PATH": str(private_log)}), \
                    mock.patch.object(aam, "_call", call):
                # PR verdicts: acceptance + refusal, replayed twice -> zero duplicates.
                self.assertEqual(aam.record_history("BigSimmo/ai-rules", "t", 14), 0)
                self.assertEqual(aam.record_history("BigSimmo/ai-rules", "t", 14), 0)
                # Decision-time channel acceptance + refusal, replayed twice -> zero duplicates.
                p_yes = ca.Pending(request_id="req-dur-yes", channel="telegram", chat_id=OWNER, asked_at=ASKED,
                                   target="svc-a", step="restart", question="Restart svc-a?", asked_by="hermes-local")
                e_yes = ca.ChannelEvent(channel="telegram", chat_id=OWNER, chat_type="private", sender_id=OWNER,
                                        message_id="201", text="yes, restart svc-a", sent_at=SENT, reply_to="req-dur-yes")
                p_no = ca.Pending(request_id="req-dur-no", channel="telegram", chat_id=OWNER, asked_at=ASKED,
                                  target="svc-b", step="deploy", question="Deploy svc-b?", asked_by="hermes-local")
                e_no = ca.ChannelEvent(channel="telegram", chat_id=OWNER, chat_type="private", sender_id=OWNER,
                                       message_id="202", text="no, do not deploy", sent_at=SENT, reply_to="req-dur-no")
                for _ in range(2):
                    ca.take_approval(e_yes, p_yes, taken_by="hermes-local", allowlist={"telegram": {OWNER}},
                                     signer=key, store=store, sinks=[], now=NOW)
                    with self.assertRaises(ca.Declined):
                        ca.take_approval(e_no, p_no, taken_by="hermes-local", allowlist={"telegram": {OWNER}},
                                         signer=key, store=store, sinks=[], now=NOW)
            rows = [json.loads(line) for line in private_log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 4)
        expected_keys = {"at_awst", "request_id", "action", "decision", "decider", "channel", "recorded_by"}
        for row in rows:
            self.assertEqual(set(row.keys()), expected_keys)
        self.assertEqual(
            {(r["request_id"], r["decision"], r["decider"], r["channel"]) for r in rows},
            {
                ("pr-10", "yes", "beta", "github-pr"),
                ("pr-11", "no", "codex", "github-pr"),
                ("req-dur-yes", "yes", "josh", "telegram"),
                ("req-dur-no", "no", "josh", "telegram"),
            },
        )

    def test_comment_decisions_preserves_original_verdict_timestamp_across_later_comments(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("aam_ts", Path(__file__).parent / "scripts" / "agent_approved_merge.py")
        aam = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(aam)
        head = "f" * 40
        pr = {"number": 42, "head": {"sha": head}, "user": {"login": "owner"}, "body": "AUTHOR-AGENT: alpha"}

        def msg(body, created_at, updated_at=None):
            return {
                "author_association": "OWNER",
                "user": {"login": "owner", "type": "User"},
                "body": body,
                "created_at": created_at,
                "updated_at": updated_at or created_at,
            }

        comments = [
            # Edited later, must keep original created_at.
            msg(f"REVIEW: APPROVE {head}\nREVIEWER: beta", "2026-12-20T01:00:00Z", "2026-12-22T09:00:00Z"),
            # Later non-verdict comment must not re-emit or overwrite the approval timestamp.
            msg("Thanks, waiting on CI checks.", "2026-12-20T05:00:00Z"),
            msg(f"REVIEW: CHANGES {head}\nREVIEWER: codex", "2026-12-21T02:00:00Z"),
            # Later non-verdict comment must not re-emit or overwrite the refusal timestamp.
            msg("Acknowledged, working on fix.", "2026-12-21T06:00:00Z"),
        ]
        found = aam.comment_decisions(pr, ["scripts/x.py"], comments)
        self.assertEqual(
            [(h, a, d, at.isoformat()) for h, a, d, at in found],
            [
                (head, "merge", "beta", "2026-12-20T01:00:00+00:00"),
                (head, "changes", "codex", "2026-12-21T02:00:00+00:00"),
            ],
        )

        # Combined verdict (owner override + self-review) uses the comment that completed the verdict, not a later chat note.
        combined = [
            msg(f'OWNER-OVERRIDE: {head}\nJOSH-WORDS: "override the review on PR 42" (2026-12-22 19:00 AWST)', "2026-12-22T01:00:00Z"),
            msg(f"SELF-REVIEW: PASS {head}\nREVIEWER: alpha", "2026-12-22T02:00:00Z"),
            msg("Nice, ready to go.", "2026-12-22T04:00:00Z"),
        ]
        found_combined = aam.comment_decisions(pr, ["scripts/x.py"], combined)
        self.assertEqual(
            [(h, a, d, at.isoformat()) for h, a, d, at in found_combined],
            [(head, "merge", "josh", "2026-12-22T02:00:00+00:00")],
        )

        # gh-cli mode must be strictly read-only and restricted to --record-decisions.
        with self.assertRaises(ValueError):
            aam._call("POST", "/repos/BigSimmo/example/issues/1/comments", aam.GH_CLI_TOKEN, {"body": "x"})
        self.assertEqual(aam.main(["--pr", "1", "--use-gh-cli"]), 1)
        runner_text = (Path(__file__).parent / "scripts" / "run-approval-log-sync.ps1").read_text(encoding="utf-8")
        self.assertNotIn("gh auth token", runner_text.lower())


class LogFailureNeverAffectsDecisionTests(unittest.TestCase):
    """The log is a side record: its failures are visible, but never block, change or invent a decision."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.log_path = self.tmp / "log" / "approval-decisions.jsonl"
        self.key = Ed25519PrivateKey.generate()
        self.store = ca.RecordStore(str(self.tmp / "records.jsonl"))
        self.pending = ca.Pending(request_id="req-lf", channel="telegram", chat_id=OWNER, asked_at=ASKED,
                                  target="svc", step="restart", question="Restart svc?", asked_by="hermes-local")

    def take(self, log=None, text="yes, restart it", store=None, now=NOW):
        ev = ca.ChannelEvent(channel="telegram", chat_id=OWNER, chat_type="private", sender_id=OWNER,
                             message_id="300", text=text, sent_at=SENT)
        return ca.take_approval(ev, self.pending, taken_by="hermes-local", allowlist={"telegram": {OWNER}},
                                signer=self.key, store=store or self.store, sinks=[], now=now, decision_log=log)

    def test_any_log_error_leaves_yes_replay_and_no_unchanged_and_is_visible(self):
        for exc in (OSError(28, "secret-detail"), PermissionError("secret-detail"), TimeoutError("secret-detail"),
                    KeyError("secret-detail"), RuntimeError("secret-detail"), ValueError("secret-detail")):
            with self.subTest(type(exc).__name__):
                self.store = ca.RecordStore(str(self.tmp / f"{type(exc).__name__}.jsonl"))
                log = mock.Mock()
                log.record.side_effect = exc
                with self.assertLogs(ar.logger.name, level="WARNING") as cm:
                    rec = self.take(log)
                    self.assertEqual(self.take(log), rec)   # replay returns the same signed record
                    with self.assertRaises(ca.Declined) as cx:
                        self.take(log, text="no, private words")
                self.assertEqual(cx.exception.code, "not-affirmative")
                self.assertEqual(self.store.find(rec["id"]), rec)
                self.assertEqual(len(cm.records), 3)
                out = "\n".join(cm.output)
                self.assertIn(type(exc).__name__, out)
                for private in ("secret-detail", "private words", "restart it", OWNER):
                    self.assertNotIn(private, out)

    def test_unusable_lock_queues_row_and_later_recovers(self):
        self.log_path.parent.mkdir()
        log = ar.DecisionLog(self.log_path)
        log.lock_path.mkdir()   # opening the lock file now fails with an OSError on every platform
        with self.assertLogs(ar.logger.name, level="WARNING"):
            self.assertEqual(self.take(log)["request_id"], "req-lf")
        self.assertFalse(self.log_path.exists())
        log.lock_path.rmdir()
        self.assertEqual(log.flush_retries(), 1)

    def test_held_lock_times_out_instead_of_hanging(self):
        import threading
        log, other = ar.DecisionLog(self.log_path), ar.DecisionLog(self.log_path)
        done = threading.Event()
        result = {}

        def run():
            try:
                result["rec"] = self.take(log)
            finally:
                done.set()

        with mock.patch.object(ar, "_LOCK_TIMEOUT_S", 0.2, create=True), \
                self.assertLogs(ar.logger.name, level="WARNING") as cm:
            with ar._file_lock(other.lock_path):
                worker = threading.Thread(target=run, daemon=True)
                worker.start()
                finished = done.wait(5)
            worker.join(5)
            ar.logger.warning("sentinel")
        self.assertTrue(finished, "approval blocked on the log lock")
        self.assertEqual(result["rec"]["request_id"], "req-lf")
        self.assertIn("TimeoutError", "\n".join(cm.output))
        self.assertEqual(log.flush_retries(), 1)

    def test_corrupt_log_and_spool_do_not_block(self):
        self.log_path.parent.mkdir()
        log = ar.DecisionLog(self.log_path)
        self.log_path.write_bytes(b"\xff{not json\n")
        log.pending_path.write_text('{"request_id": "only"}\n', encoding="utf-8")
        with self.assertLogs(ar.logger.name, level="WARNING"):
            self.assertEqual(self.take(log)["request_id"], "req-lf")

    def test_unusable_default_log_is_visible_and_does_not_block(self):
        for exc in (OSError("secret-detail"), ValueError("secret-detail"), RuntimeError("secret-detail")):
            self.store = ca.RecordStore(str(self.tmp / f"d-{type(exc).__name__}.jsonl"))
            with self.subTest(type(exc).__name__), \
                    mock.patch.object(ar, "default_decision_log_path", side_effect=exc), \
                    self.assertLogs(ar.logger.name, level="WARNING") as cm:
                self.assertEqual(self.take()["request_id"], "req-lf")
            self.assertNotIn("secret-detail", "\n".join(cm.output))

    def test_approval_record_store_still_fails_closed_and_logs_no_yes(self):
        log = mock.Mock()
        with mock.patch.object(self.store, "add", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.take(log)
        Path(self.store.path).write_text("{corrupt\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.take(log)
        log.record.assert_not_called()

    def test_expired_record_is_refused_even_when_the_log_is_down(self):
        log = mock.Mock()
        log.record.side_effect = OSError("disk full")
        with self.assertLogs(ar.logger.name, level="WARNING"):
            rec = self.take(log)
        req, acted = {"target": "svc", "step": "restart"}, set()
        kw = {"public_keys": {"k1": self.key.public_key()}, "agent": "codex", "acted": acted}
        ar.verify(rec, req, now=NOW, **kw)
        with self.assertRaises(ar.Refused):
            ar.verify(rec, req, now=NOW + dt.timedelta(hours=25), **kw)
        acted.add((rec["id"], "svc", "restart"))   # already consumed
        with self.assertRaises(ar.Refused):
            ar.verify(rec, req, now=NOW, **kw)

    def test_pr_decision_log_failure_is_visible(self):
        import contextlib
        import importlib.util
        import io
        spec = importlib.util.spec_from_file_location("aam_lf", Path(__file__).parent / "scripts" / "agent_approved_merge.py")
        aam = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(aam)
        log, err = mock.Mock(), io.StringIO()
        log.record.side_effect = OSError("secret-detail")
        with contextlib.redirect_stderr(err):
            self.assertIsNone(aam.record_pr_decision(repo="BigSimmo/example", number=1, head="a" * 40,
                                                     action="merge", decider="codex", decision_log=log))
        self.assertIn("OSError", err.getvalue())
        self.assertNotIn("secret-detail", err.getvalue())


class DeliverFirstTests(unittest.TestCase):
    """Delivery comes before the log row, and a stalled log write never holds up the return."""

    setUp = LogFailureNeverAffectsDecisionTests.setUp

    def go(self, log, sinks, text="yes, restart it", mid="300", request_id="req-lf"):
        ev = ca.ChannelEvent(channel="telegram", chat_id=OWNER, chat_type="private", sender_id=OWNER,
                             message_id=mid, text=text, sent_at=SENT)
        pending = dataclasses.replace(self.pending, request_id=request_id)
        return ca.take_approval(ev, pending, taken_by="hermes-local", allowlist={"telegram": {OWNER}},
                                signer=self.key, store=self.store, sinks=sinks, now=NOW, decision_log=log)

    def rows(self):
        return [json.loads(x) for x in self.log_path.read_text(encoding="utf-8").splitlines()]

    def test_delivery_runs_before_the_log_on_new_and_replayed_approvals(self):
        order = []
        log = mock.Mock()
        log.record.side_effect = lambda **kw: order.append("log")
        self.go(log, {"a": lambda r: order.append("a")})
        self.go(log, {"a": lambda r: order.append("again"), "b": lambda r: order.append("b")})
        self.assertEqual(order, ["a", "log", "b", "log"])

    def test_delivery_failure_is_raised_unchanged_and_still_logged(self):
        def broken(rec):
            raise ConnectionError("private-detail")

        log = ar.DecisionLog(self.log_path)
        for _ in range(2):   # first try, then replay
            with self.assertRaises(ca.DeliveryFailed) as cx:
                self.go(log, {"hub": broken})
            self.assertEqual(cx.exception.failed, {"hub": "ConnectionError"})
            self.assertEqual(self.store.find(cx.exception.record["id"]), cx.exception.record)
        self.assertEqual([(r["request_id"], r["decision"]) for r in self.rows()], [("req-lf", "yes")])
        with mock.patch.object(self.store, "delivered", side_effect=OSError("disk")), self.assertRaises(OSError):
            self.go(ar.DecisionLog(self.tmp / "other.jsonl"), {})
        self.assertTrue((self.tmp / "other.jsonl").exists())

    def test_stalled_write_never_blocks_and_rows_land_once_in_order(self):
        log, gate, real = ar.DecisionLog(self.log_path), threading.Event(), ar.DecisionLog._append_row
        got = []

        def stalled(this, row):
            gate.wait(20)
            real(this, row)

        try:
            with mock.patch.object(ar.DecisionLog, "_append_row", stalled), \
                    mock.patch.object(ar, "_LOG_WAIT_S", 0.1, create=True), \
                    self.assertLogs(ar.logger.name, level="WARNING") as cm:
                started = time.monotonic()
                self.go(log, [got.append], mid="1", request_id="req-1")
                self.go(log, [got.append], mid="1", request_id="req-1")
                self.go(log, [got.append], mid="2", request_id="req-2")
                with self.assertRaises(ca.Declined):
                    self.go(log, [], text="no", mid="3", request_id="req-3")
                self.assertLess(time.monotonic() - started, 5)
                self.assertEqual(len(got), 2)
                self.assertFalse(self.log_path.exists())
                self.assertEqual(len(cm.records), 4)
                self.assertTrue(all("TimeoutError" in x and "req-" not in x for x in cm.output))
                gate.set()
                self.go(log, [], mid="4", request_id="req-4")
                self.assertTrue(ar.wait_for_decision_writes(10))
        finally:
            gate.set()
        self.assertEqual([r["request_id"] for r in self.rows()], ["req-1", "req-2", "req-3", "req-4"])

    def test_stalled_default_path_lookup_does_not_block(self):
        gate = threading.Event()

        def stalled():
            gate.wait(20)
            return self.log_path

        try:
            with mock.patch.object(ar, "default_decision_log_path", stalled), \
                    mock.patch.object(ar, "_LOG_WAIT_S", 0.1, create=True), \
                    self.assertLogs(ar.logger.name, level="WARNING"):
                started = time.monotonic()
                self.go(None, [])
                self.assertLess(time.monotonic() - started, 5)
                gate.set()
                self.assertTrue(ar.wait_for_decision_writes(10))
        finally:
            gate.set()
        self.assertEqual(len(self.rows()), 1)

    def test_full_backlog_or_no_thread_is_reported_and_kept(self):
        log = ar.DecisionLog(self.log_path)
        thread = mock.patch.object(ar.threading.Thread, "start", side_effect=RuntimeError("secret-detail"))
        thread.start()
        self.addCleanup(mock.patch.stopall)
        with self.assertLogs(ar.logger.name, level="WARNING") as cm:
            self.go(log, [], mid="1", request_id="req-1")
            thread.stop()   # threads work again: the next call also writes the row and warning that were kept
            self.go(log, [], mid="2", request_id="req-2")
        self.assertIn("RuntimeError", "\n".join(cm.output))
        self.assertNotIn("secret-detail", "\n".join(cm.output))
        self.assertEqual([r["request_id"] for r in self.rows()], ["req-1", "req-2"])
        with mock.patch.object(ar, "_MAX_PENDING_DECISIONS", 0), self.assertLogs(ar.logger.name, level="WARNING") as cm:
            self.go(log, [], mid="3", request_id="req-3")
        self.assertIn("NOT logged", cm.output[0])

    def test_one_shot_process_writes_its_row_and_exits_when_stalled(self):
        code = (
            "import sys, time, approval_record as ar\n"
            "log = ar.DecisionLog(sys.argv[1])\n"
            "if sys.argv[2] == 'stall': ar._LOG_WAIT_S = 0.2; log._append_row = lambda row: time.sleep(60)\n"
            "ar.write_decision_bounded(lambda: log.record(request_id='req-cli', action='svc:restart', decision='yes',"
            " decider='josh', channel='telegram', recorded_by='codex'))\n")
        for mode in ("ok", "stall"):
            path = self.tmp / f"{mode}.jsonl"
            run = subprocess.run([sys.executable, "-B", "-c", code, str(path), mode], cwd=Path(ar.__file__).parent,
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(path.exists(), mode == "ok")
            self.assertEqual("TimeoutError" in run.stderr, mode == "stall")

    def test_stalled_warning_handler_never_holds_the_caller_past_the_limit(self):
        gate, seen = threading.Event(), []

        class Stalled(logging.Handler):
            def emit(self, record):
                gate.wait(20)
                seen.append(record.getMessage())

        def full():
            with mock.patch.object(ar, "_MAX_PENDING_DECISIONS", 0):
                self.go(log, [], mid="2", request_id="req-2")

        log, handler = ar.DecisionLog(self.log_path), Stalled()
        ar.logger.addHandler(handler)
        try:
            with mock.patch.object(ar.DecisionLog, "_append_row", lambda this, row: gate.wait(20)), \
                    mock.patch.object(ar, "_LOG_WAIT_S", 0.3):
                for call in (lambda: self.go(log, [], mid="1", request_id="req-1"), full):
                    worker = threading.Thread(target=call, daemon=True)
                    worker.start()
                    worker.join(3)
                    self.assertFalse(worker.is_alive(), "a stalled log handler held the approval")
                gate.set()
                self.assertTrue(ar.wait_for_decision_writes(10))
                self.assertTrue(ar._warnings.wait_idle(10))
        finally:
            gate.set()
            ar.logger.removeHandler(handler)
        self.assertTrue(any("TimeoutError" in m for m in seen) and any("NOT logged" in m for m in seen), seen)

    def test_row_lost_at_exit_is_rebuilt_once_from_the_signed_store(self):
        code = (
            "import os, sys, time, datetime as dt, approval_record as ar, channel_approval as ca\n"
            "from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey as K\n"
            "store, path, key, owner, asked, sent, now = sys.argv[1:]\n"
            "ar._LOG_WAIT_S = 0.2; log = ar.DecisionLog(path); log._append_row = lambda row: time.sleep(60)\n"
            "ev = ca.ChannelEvent('telegram', owner, 'private', owner, '1', 'yes, restart it', sent, reply_to='req-1')\n"
            "p = ca.Pending('req-1', 'telegram', owner, asked, 'svc', 'restart', 'Restart svc?', 'hermes-local')\n"
            "ca.take_approval(ev, p, taken_by='codex', allowlist={'telegram': {owner}}, decision_log=log, sinks=[],\n"
            "                 signer=K.from_private_bytes(bytes.fromhex(key)), store=ca.RecordStore(store),\n"
            "                 now=dt.datetime.fromisoformat(now))\n")
        run = subprocess.run([sys.executable, "-B", "-c", code, self.store.path, str(self.log_path),
                              self.key.private_bytes_raw().hex(), OWNER, ASKED, SENT, NOW.isoformat()],
                             cwd=Path(ar.__file__).parent, capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertFalse(self.log_path.exists())
        before = Path(self.store.path).read_bytes()
        for _ in range(2):   # two later runs: rebuilt once, never duplicated
            with self.assertRaises(ca.Declined):
                self.go(ar.DecisionLog(self.log_path), [], text="no", mid="2", request_id="req-2")
        self.assertEqual([(r["request_id"], r["decision"], r["recorded_by"], r["at_awst"]) for r in self.rows()],
                         [("req-1", "yes", "codex", NOW.astimezone(ar.AWST).isoformat(timespec="seconds")),
                          ("req-2", "no", "hermes-local", NOW.astimezone(ar.AWST).isoformat(timespec="seconds"))])
        self.assertEqual(Path(self.store.path).read_bytes(), before)

    def test_a_second_yes_to_a_used_ask_is_refused_and_leaves_its_one_row(self):
        log = ar.DecisionLog(self.log_path)
        self.go(log, [], mid="1", request_id="req-1")
        with self.assertRaises(ca.Declined) as cx:
            self.go(log, [], mid="2", request_id="req-1")
        self.assertEqual(cx.exception.code, "request-already-used")
        self.assertEqual([(r["request_id"], r["decision"]) for r in self.rows()], [("req-1", "yes")])

    def test_a_no_is_josh_saying_no_and_an_unclear_reply_is_not(self):
        log = ar.DecisionLog(self.log_path)
        for i, text in enumerate(("no", "leave it", "restart what", "not sure", "don't know", "maybe", "no, maybe later"), 1):
            with self.assertRaises(ca.Declined) as cx:
                self.go(log, [], text=text, mid=str(i), request_id=f"req-{i}")
            self.assertEqual(cx.exception.code, "not-affirmative")
        self.assertEqual([(r["decision"], r["decider"]) for r in self.rows()],
                         [("no", "josh")] * 2 + [("no", "system")] * 4 + [("no", "josh")])

    def test_rebuild_never_invents_or_duplicates_a_row(self):
        self.go(ar.DecisionLog(self.tmp / "first.jsonl"), [], mid="1", request_id="req-1")
        good = Path(self.store.path).read_text(encoding="utf-8")
        forged = {**json.loads(good), "id": "ch-forged", "request_id": "req-forged"}   # signature no longer matches
        Path(self.store.path).write_text(good + json.dumps(forged) + "\n", encoding="utf-8")
        with self.assertLogs(ar.logger.name, level="WARNING"), self.assertRaises(ca.Declined):
            self.go(ar.DecisionLog(self.log_path), [], text="no", mid="2", request_id="req-2")
        self.assertEqual([r["request_id"] for r in self.rows()], ["req-1", "req-2"])
        real = ar._parse_lines

        def unreadable(path, parse, what):   # the log cannot be read, so nothing can be proven missing
            if what == "log":
                raise PermissionError("denied")
            return real(path, parse, what)

        with mock.patch.object(ar, "_parse_lines", unreadable), self.assertLogs(ar.logger.name, level="WARNING"), \
                self.assertRaises(ca.Declined):
            self.go(ar.DecisionLog(self.log_path), [], text="no", mid="3", request_id="req-3")
        self.assertEqual([r["request_id"] for r in self.rows()], ["req-1", "req-2", "req-3"])

    def test_unreadable_signed_store_stops_a_yes_but_not_the_log_of_a_no(self):
        Path(self.store.path).write_text("{corrupt\n", encoding="utf-8")
        log = ar.DecisionLog(self.log_path)
        with self.assertRaises(ValueError):
            self.go(log, [])
        self.assertFalse(self.log_path.exists())
        with self.assertLogs(ar.logger.name, level="WARNING"), self.assertRaises(ca.Declined):
            self.go(log, [], text="no", mid="2", request_id="req-2")
        self.assertEqual([(r["request_id"], r["decision"]) for r in self.rows()], [("req-2", "no")])


class SpoolRevalidationTests(unittest.TestCase):
    GOOD = {"at_awst": "2026-12-22T12:00:00+08:00", "request_id": "req-good", "action": "svc:restart", "decision": "yes",
            "decider": "josh", "channel": "claude-chat", "recorded_by": "hermes-local"}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.log = ar.DecisionLog(self.tmp / "log.jsonl")

    def rows(self):
        return [json.loads(x) for x in self.log.path.read_text(encoding="utf-8").splitlines()]

    def record(self, request_id, log=None):
        return (log or self.log).record(request_id=request_id, action="svc:restart", decision="yes", decider="josh",
                                        channel="claude-chat", recorded_by="hermes-local", at=NOW)

    def test_bad_spool_rows_are_set_aside_and_later_rows_still_land(self):
        bad = [json.dumps({**self.GOOD, **kw}).encode() for kw in (
            {"action": "call Jane Doe"}, {"decider": "patient-x"}, {"request_id": "123456789"}, {"decision": "maybe"},
            {"at_awst": "private words"}, {"at_awst": "2026-12-22T12:00:00"}, {"at_awst": "0001-01-01T00:00:00+14:00"},
            {"channel": None}, {"channel": ["x"]})]
        bad += [b'{"request_id": "only"}', b"[1]", b"{not json", b"\xff\xfe", b"[" * 100000]
        late = {**self.GOOD, "request_id": "req-late", "note": "Jane Doe free text"}
        self.log.pending_path.write_bytes(b"\n".join(
            [bad[0], json.dumps(self.GOOD).encode(), *bad[1:], json.dumps(late).encode()]) + b"\n")
        with self.assertLogs(ar.logger.name, level="WARNING") as cm:
            self.assertTrue(self.record("req-new")["written"])
        self.assertEqual([r["request_id"] for r in self.rows()], ["req-good", "req-late", "req-new"])
        self.assertTrue(all(set(r) == set(self.GOOD) for r in self.rows()))
        # Bad rows stay only where they were, for a person to look at; no other file holds their content.
        self.assertEqual(self.log.pending_path.read_bytes().splitlines(), bad)
        for f in self.tmp.iterdir():
            if f != self.log.pending_path:
                self.assertNotIn(b"Jane", f.read_bytes(), f.name)
        out = "\n".join(cm.output)
        self.assertIn("ValueError", out)
        for private in ("Jane", "private words", "123456789"):
            self.assertNotIn(private, out)
        # Set-aside rows survive another failed write, and that row still recovers.
        with mock.patch.object(ar.DecisionLog, "_append_row", side_effect=OSError("disk full")), \
                self.assertLogs(ar.logger.name, level="WARNING"):
            self.assertTrue(self.record("req-retry")["queued_retry"])
        self.assertEqual(self.log.pending_path.read_bytes().splitlines()[:len(bad)], bad)
        with self.assertLogs(ar.logger.name, level="WARNING"):
            self.assertEqual(ar.DecisionLog(self.log.path).flush_retries(), 1)
        self.assertEqual(self.log.pending_path.read_bytes().splitlines(), bad)

    def test_unreadable_spool_is_left_alone_and_new_rows_still_land(self):
        self.log.pending_path.mkdir()   # reading it fails with an OSError on every platform
        with self.assertLogs(ar.logger.name, level="WARNING"):
            self.assertTrue(self.record("req-new")["written"])
            with mock.patch.object(ar.DecisionLog, "_append_row", side_effect=OSError("disk full")):
                self.assertTrue(self.record("req-mem")["queued_retry"])
        self.log.pending_path.rmdir()
        self.assertEqual(self.log.flush_retries(), 1)
        self.assertEqual([r["request_id"] for r in self.rows()], ["req-new", "req-mem"])

    def test_corrupt_or_cut_off_log_line_does_not_break_dedup_or_swallow_a_row(self):
        self.record("req-1")
        self.record("req-2")
        first, second = self.log.path.read_bytes().splitlines()
        self.log.path.write_bytes(first + b"\n\xff{bad\n" + second + b'\n{"cut": "of')
        with self.assertLogs(ar.logger.name, level="WARNING"):
            self.assertTrue(self.record("req-2")["duplicate"])
            self.assertTrue(self.record("req-3")["written"])
        self.assertEqual(json.loads(self.log.path.read_bytes().splitlines()[-1])["request_id"], "req-3")

    def test_row_queued_by_another_thread_during_a_flush_is_kept(self):
        self.log._pending = [dict(self.GOOD)]
        real = self.log._append_row

        def append(row):
            real(row)
            if row["request_id"] == "req-good":
                self.log._remember({**self.GOOD, "request_id": "req-mid"})

        with mock.patch.object(self.log, "_append_row", append):
            self.assertEqual(self.log.flush_retries(), 1)
        self.assertEqual(self.log.flush_retries(), 1)
        self.assertEqual([r["request_id"] for r in self.rows()], ["req-good", "req-mid"])

    def test_rows_over_the_retry_cap_are_reported(self):
        with mock.patch.object(ar, "_MAX_PENDING_DECISIONS", 1), \
                mock.patch.object(ar.DecisionLog, "_append_row", side_effect=OSError("disk full")), \
                self.assertLogs(ar.logger.name, level="WARNING") as cm:
            self.record("req-1")
            self.record("req-2")
        self.assertIn("NOT logged", "\n".join(cm.output))


if __name__ == "__main__":
    unittest.main()
