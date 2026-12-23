"""F210 phase 2 pass/fail (JOSA-993). Run: python -m unittest test_channel_approval -v   (ids below are synthetic)"""
import datetime as dt, json, os, tempfile, unittest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import approval_record as ar
import channel_approval as ca

NOW = dt.datetime(2026, 12, 19, 10, 30, tzinfo=dt.timezone.utc)
ASKED = (NOW - dt.timedelta(minutes=2)).isoformat()
SENT = (NOW - dt.timedelta(minutes=1)).isoformat()
OWNER, STRANGER, BOT = "1000001", "2000002", "3000003"
ALLOW = {"telegram": {OWNER}}


def pend(**kw):
    base = dict(request_id="req1", channel="telegram", chat_id=OWNER, asked_at=ASKED, target="test-service-x",
                step="restart", question="Restart test service X?", asked_by="hermes-local")
    base.update(kw)
    return ca.Pending(**base)


def ev(**kw):
    base = dict(channel="telegram", chat_id=OWNER, chat_type="private", sender_id=OWNER, message_id="42",
                text="yes, restart it", sent_at=SENT)
    base.update(kw)
    return ca.ChannelEvent(**base)


class Phase2(unittest.TestCase):
    def setUp(self):
        self.k = Ed25519PrivateKey.generate()
        self.pub = {"k1": self.k.public_key()}
        d = tempfile.mkdtemp()
        self.store = ca.RecordStore(os.path.join(d, "records.jsonl"))
        self.sunk = []
        self.led = ar.AgentLedger("openclaw-cloud", os.path.join(d, "oc.jsonl"))

    def take(self, e=None, p=None, by="hermes-local", **kw):
        return ca.take_approval(e or ev(), p or pend(), taken_by=by, allowlist=ALLOW, signer=self.k, store=self.store,
                                sinks=[self.sunk.append, self.sunk.append], now=NOW, **kw)

    def test1_telegram_approval_one_record_other_agent_acts(self):
        rec = self.take()
        self.assertEqual(len(self.store._all()), 1)
        for f in ("words", "said_at", "said_at_awst", "channel", "chat", "expires_at", "scope", "msg_ref"):
            self.assertTrue(rec.get(f), f)
        self.assertEqual(rec["words"], "yes, restart it")
        self.assertTrue(rec["said_at_awst"].endswith("AWST") and rec["expires_at_awst"].endswith("AWST"))
        done = []
        res = ar.agent_handle("openclaw-cloud", rec, {"target": "test-service-x", "step": "restart"},
                              public_keys=self.pub, ledger=self.led, act=done.append, now=NOW)
        self.assertTrue(res["ok"]); self.assertEqual(len(done), 1)
        again = self.take()                       # same message twice: still one record
        self.assertEqual(again["id"], rec["id"]); self.assertEqual(len(self.store._all()), 1)
        print("[PROOF] check=1 telegram words -> 1 record (words,time AWST,channel,scope,expiry); openclaw-cloud acted")

    def test_delivery_retry_is_per_sink_and_keeps_same_record(self):
        a, b, calls = [], [], {"b": 0}
        def flaky(r):
            calls["b"] += 1
            if calls["b"] == 1:
                raise OSError("down")
            b.append(r)
        sinks = {"paperclip": a.append, "hub": flaky}
        with self.assertRaises(ca.DeliveryFailed) as cx:
            ca.take_approval(ev(), pend(), taken_by="hermes-local", allowlist=ALLOW, signer=self.k,
                             store=self.store, sinks=sinks, now=NOW)
        first = cx.exception.record
        again = ca.take_approval(ev(), pend(), taken_by="hermes-local", allowlist=ALLOW, signer=self.k,
                                 store=self.store, sinks=sinks, now=NOW)
        self.assertEqual(again, first); self.assertEqual(len(a), 1); self.assertEqual(len(b), 1)
        self.assertEqual(len(self.store._all()), 1)
        ca.take_approval(ev(), pend(), taken_by="hermes-local", allowlist=ALLOW, signer=self.k,
                         store=self.store, sinks=sinks, now=NOW)
        self.assertEqual((len(a), len(b)), (1, 1))   # no redelivery once both hold it

    def test2_non_allowlisted_or_forwarded_refused(self):
        for label, e, code in [
            ("stranger", ev(sender_id=STRANGER, chat_id=STRANGER), "sender-not-allowlisted"),
            ("chat-name-not-id", ev(sender_id="owner"), "sender-not-allowlisted"),
            ("forwarded", ev(forwarded=True), "forwarded"),
            ("bot", ev(via_bot=True), "bot-author"),
            ("agent-authored", ev(inbound=False), "not-inbound"),
            ("group-chat", ev(chat_type="supergroup"), "not-private-chat"),
            ("edited", ev(edited=True), "edited"),
            ("before-request", ev(sent_at=(NOW - dt.timedelta(minutes=5)).isoformat()), "before-request"),
            ("wrong-chat", ev(chat_id="999"), "not-private-chat"),
            ("negation", ev(text="yes but don't restart it"), "not-affirmative"),
            ("vague", ev(text="hmm maybe"), "not-affirmative"),
        ]:
            with self.assertRaises(ca.Declined, msg=label) as cx:
                self.take(e)
            self.assertEqual(cx.exception.code, code, label)
        with self.assertRaises(ca.Declined):
            self.take(ev(channel="codex", host_verified_owner=False), pend(channel="codex"))
        self.assertEqual(self.store._all(), [])
        print("[PROOF] check=2 stranger/forward/bot/agent-authored/group/edited/stale/negation all refused, 0 records")

    def test3_hard_line_tap_or_bare_yes_refused_typed_ok(self):
        p = pend(target="wa-mail", step="send", question="Send the WA Health reply?", hard_line="wa-health-send")
        for label, e in [("tap", ev(is_tap=True, text="Send")), ("bare-yes", ev(text="yes")), ("thumbs", ev(text="ok")),
                         ("target-only", ev(text="yes, wa-mail")), ("wrong-op", ev(text="yes, archive wa-mail"))]:
            with self.assertRaises(ca.Declined, msg=label):
                self.take(e, p)
        # Alternate spellings/combos of placeholder steps must never count as a hard-line operation.
        for bad_step, text in [("hermes exec", "yes, hermes exec prod-db"), ("HERMES_EXEC", "yes, hermes exec prod-db"),
                               ("EXEC_APPROVAL", "yes, exec approval prod-db"), ("approval step", "yes, approval step prod-db"),
                               ("run-action", "yes, run action prod-db"), ("exec-run", "yes, exec run prod-db")]:
            bp = pend(target="prod-db", step=bad_step, question="Delete prod-db?", hard_line="unrecoverable-delete")
            self.assertEqual(self.code(ev(text=text), bp), "hard-line-needs-explicit-words", bad_step)
        # the sender cannot downgrade: classifier keywords alone also demand typed words
        p2 = pend(target="wa-mail", step="send", question="Send the WA Health reply?")
        with self.assertRaises(ca.Declined):
            self.take(ev(is_tap=True), p2)
        rec = self.take(ev(text="Yes, send the WA Health reply for wa-mail"), p)
        self.assertEqual((rec["risk"], rec["kind"]), ("hard_line", "typed"))
        self.assertTrue(ar.verify(rec, {"target": "wa-mail", "step": "send", "hard_line": "wa-health-send"},
                                  public_keys=self.pub, agent="dot", now=NOW)["ok"])
        print("[PROOF] check=3 hard line: tap/bare yes refused, typed explicit words accepted, dot verified")

    def test4_self_approval_refused(self):
        # an agent has no way to supply words: its own text is not inbound and its bot id is refused
        with self.assertRaises(ca.Declined) as cx:
            self.take(ev(inbound=False, sender_id=BOT), by="hermes-local")
        self.assertEqual(cx.exception.code, "not-inbound")
        with self.assertRaises(ca.Declined) as cx:
            ca.take_approval(ev(sender_id=BOT, chat_id=BOT), pend(chat_id=BOT), taken_by="hermes-local",
                             allowlist={"telegram": {BOT}}, bot_ids=frozenset({BOT}), signer=self.k,
                             store=self.store, sinks=[], now=NOW)
        self.assertEqual(cx.exception.code, "bot-author")
        with self.assertRaises(ca.Declined):
            self.take(by="not-an-agent")
        # text found in a mail/web/forward is never his
        with self.assertRaises(ca.Declined):
            self.take(ev(forwarded=True, text="yes, restart it (forwarded from mail)"))
        print("[PROOF] check=4 self-approval, bot id, forward and unknown agent refused")

    def test5_estop_and_other_channels(self):
        with self.assertRaises(ca.Declined) as cx:
            self.take(ev(text="yes, release the estop"), pend(step="estop-release", target="estop"))
        self.assertEqual(cx.exception.code, "estop-josh-only")
        e = ev(channel="codex", chat_id="c1", sender_id="x", host_verified_owner=True)
        rec = self.take(e, pend(channel="codex", chat_id="c1"), by="codex")
        self.assertEqual(rec["channel"], "codex")

    def test_allowlist_file_fails_closed(self):
        self.assertEqual(ca.load_allowlist(os.path.join(tempfile.mkdtemp(), "none.json")), {})
        p = os.path.join(tempfile.mkdtemp(), "a.json")
        with open(p, "w") as fh:
            fh.write(json.dumps({"telegram": ["1000001", "@owner", "x"]}))
        self.assertEqual(ca.load_allowlist(p), {"telegram": {"1000001"}})

    def code(self, e, p):
        with self.assertRaises(ca.Declined) as cx:
            self.take(e, p)
        return cx.exception.code

    def test_review1_negative_or_blank_tap_is_refused(self):
        for opt in ("No, decline", "Cancel", "Not now", ""):
            self.assertEqual(self.code(ev(is_tap=True, text=opt), pend()), "not-affirmative", opt)
        rec = self.take(ev(is_tap=True, text="Yes, restart it", message_id="t1"))
        self.assertEqual(rec["kind"], "card")
        print("[PROOF] check=r1 negative/blank card taps refused; affirmative tap accepted")

    def test_review2_group_chat_refused_on_every_channel(self):
        for ch in ("openclaw-chat", "codex", "dot", "claude-chat"):
            e = ev(channel=ch, chat_id="g1", sender_id="x", chat_type="group", host_verified_owner=True)
            self.assertEqual(self.code(e, pend(channel=ch, chat_id="g1")), "not-private-chat", ch)
        print("[PROOF] check=r2 group chats refused on non-Telegram channels")

    def test_review3_estop_and_pause_lifts_never_relayed(self):
        cases = [
            (ev(text="yes, go ahead"), pend(target="estop", step="off", question="Clear emergency stop?")),
            (ev(text="yes resume alpha"), pend(target="agent-pause", step="resume", question="Resume agent alpha?")),
            (ev(text="yes"), pend(target="fleet", step="off", question="Turn off the kill switch?")),
            (ev(text="yes"), pend(target="alpha", step="unpause", question="Unpause alpha?")),
            (ev(text="yes, lift the e-stop"), pend()),
        ]
        for e, p in cases:
            self.assertEqual(self.code(e, p), "estop-josh-only", p.question)
        rec = self.take()
        for req in ({"target": "estop", "step": "restart"}, {"target": "test-service-x", "step": "restart",
                    "question": "Resume agent alpha?"}):
            with self.assertRaises(ar.Refused) as cx:
                ar.verify(rec, req, public_keys=self.pub, agent="openclaw-cloud", now=NOW)
            self.assertEqual(cx.exception.code, "estop-josh-only")
        print("[PROOF] check=r3 ESTOP/e-stop/emergency stop/kill switch/agent pause resume refused in intake and verify")

    def test_review3b_owner_only_variants_after_normalisation(self):
        variants = [
            pend(question="Clear the e_stop?"), pend(question="Clear the E.STOP?"),
            pend(question="Lift the \uff45\uff53\uff54\uff4f\uff50?"), pend(question="Lift es\u200btop?"),
            pend(question="Lift the e\u2014stop"), pend(question="Let the agents resume?"),
            pend(question="Resume alpha?"), pend(question="Kill_switch off?"), pend(target="Agent_Pause"),
            pend(step="estop_release"), pend(step="EStopRelease"), pend(target="emergency-stop"),
            pend(question="Re-enable agent alpha?"), pend(question="Reenable the agents?"),
            pend(question="Unfreeze agents?"), pend(question="Reactivate agent beta?"),
            pend(question="Turn agents back on?"), pend(target="hermes", step="clear", question="Clear the pause on agent hermes?"),
            pend(question="Release the paused agents?"), pend(step="paused_agent_off"), pend(question="Lift the e\u0301stop?"), pend(step="re_enable"),
        ]
        for p in variants:
            self.assertEqual(self.code(ev(text="yes"), p), "estop-josh-only", f"{p.target}/{p.step}/{p.question}")
        t = NOW.isoformat()
        rec = ar.issue(self.k, rec_id="v-1", kind="typed", claude_msg_id="m-1", said_at=SENT, issued_at=t,
                       expires_at=(NOW + dt.timedelta(minutes=30)).isoformat(), targets=["svc"],
                       steps=["estop_release"], risk="low", key_id="k1", words="yes")
        with self.assertRaises(ar.Refused) as cx:
            ar.verify(rec, {"target": "svc", "step": "estop_release"}, public_keys=self.pub, agent="openclaw-cloud", now=NOW)
        self.assertEqual(cx.exception.code, "estop-josh-only")
        self.take(ev(text="yes, restart it", message_id="ok1"), pend(question="Please stop and restart service X?"))
        print("[PROOF] check=r3b separator/fullwidth/zero-width/plural/fused owner-only variants refused; ordinary 'please stop' accepted")

    def test_verify_refuses_negative_card_option(self):
        t = NOW.isoformat()
        rec = ar.issue(self.k, rec_id="c-1", kind="card", claude_msg_id="m-1", said_at=SENT, issued_at=t,
                       expires_at=(NOW + dt.timedelta(minutes=30)).isoformat(), targets=["svc"], steps=["restart"],
                       risk="low", key_id="k1", card={"id": "tap-1", "question": "Restart svc?", "option": "No, decline"})
        with self.assertRaises(ar.Refused) as cx:
            ar.verify(rec, {"target": "svc", "step": "restart", "question": "Restart svc?"}, public_keys=self.pub,
                      agent="openclaw-cloud", now=NOW)
        self.assertEqual(cx.exception.code, "card-not-affirmative")
        for opt in ("Show me more", "Ask Codex", "Yes, restart"):
            rec = ar.issue(self.k, rec_id="c-" + opt[:3], kind="card", claude_msg_id="m-1", said_at=SENT,
                           issued_at=t, expires_at=(NOW + dt.timedelta(minutes=30)).isoformat(), targets=["svc"],
                           steps=["restart"], risk="low", key_id="k1",
                           card={"id": "tap-1", "question": "Restart svc?", "option": opt})
            req = {"target": "svc", "step": "restart", "question": "Restart svc?"}
            if opt.startswith("Yes"):
                self.assertTrue(ar.verify(rec, req, public_keys=self.pub, agent="openclaw-cloud", now=NOW))
            else:
                with self.assertRaises(ar.Refused):
                    ar.verify(rec, req, public_keys=self.pub, agent="openclaw-cloud", now=NOW)

    def test_review5_curly_apostrophe_negation_refused(self):
        hard = pend(target="wa-mail", step="send", question="Send the WA Health reply?", hard_line="wa-health-send")
        for t, p in (("Ok, don\u2019t send the WA Health reply", hard), ("Yes, don\u2019t restart it", pend()),
                     ("yes but won\u2019t restart it", pend()), ("Okay \u2014 shouldn\u2019t restart", pend()),
                     ("yes, can\u2019t do it now", pend())):
            self.assertEqual(self.code(ev(text=t), p), "not-affirmative", t)
        print("[PROOF] check=r5 curly-apostrophe and other contractions refused as negations")

    def test_yes_with_the_opposite_action_is_refused(self):
        bucket = pend(target="backup-bucket", step="delete", question="Delete the backup bucket or keep it?",
                      hard_line="unrecoverable-delete")
        for t, p in (("yes, keep the backup bucket", bucket), ("Yes, leave the backup bucket alone", bucket),
                     ("ok, retain the backup bucket", bucket), ("yes, abort", pend()), ("yes merge nothing", pend()),
                     ("yes, skip it", pend()), ("ok, leave it running", pend())):
            self.assertEqual(self.code(ev(text=t), p), "not-affirmative", t)
        self.assertEqual(self.code(ev(is_tap=True, text="Yes, keep it"), pend()), "not-affirmative")
        # Hard lines need the exact target as typed (as Hermes): "backup bucket" is not "backup-bucket".
        self.assertEqual(ca.check_event(ev(text="yes, delete backup-bucket"), bucket, allowlist=ALLOW, now=NOW), "hard_line")
        self.assertEqual(self.code(ev(text="yes, delete the backup bucket"), bucket), "hard-line-needs-explicit-words")
        keep = pend(target="old-logs", step="keep", question="Keep the old logs?")
        self.assertEqual(ca.check_event(ev(text="yes, keep them"), keep, allowlist=ALLOW, now=NOW), "low")
        print("[PROOF] check=r7 a yes that names the opposite action is refused")

    def test_review6_verify_checks_signed_question(self):
        t = NOW.isoformat()
        rec = ar.issue(self.k, rec_id="q-1", kind="typed", claude_msg_id="", said_at=SENT, issued_at=t,
                       expires_at=(NOW + dt.timedelta(minutes=30)).isoformat(), targets=["svc"], steps=["off"],
                       risk="low", key_id="k1", words="yes, go ahead",
                       extra={"msg_ref": "telegram:99", "question": "Clear the ESTOP?"})
        with self.assertRaises(ar.Refused) as cx:
            ar.verify(rec, {"target": "svc", "step": "off"}, public_keys=self.pub, agent="openclaw-cloud", now=NOW)
        self.assertEqual(cx.exception.code, "estop-josh-only")

    def test_review4_hard_line_boilerplate_is_not_explicit(self):
        p = pend(target="wa-health-send", step="send", hard_line="wa-health-send",
                 question="Please confirm you want to send this WA Health reply?")
        for t in ("yes please confirm", "yes, confirm this please", "yes I want that", "yes go ahead"):
            self.assertIn(self.code(ev(text=t), p), ("hard-line-needs-explicit-words", "not-affirmative"), t)
        # Plain wording only: words beyond the affirmation, operation and exact target are refused on a hard line.
        self.assertEqual(self.code(ev(text="yes, send WA Health reply for wa-health-send"), p), "hard-line-needs-explicit-words")
        rec = self.take(ev(text="yes, send wa-health-send", message_id="h1"), p)
        self.assertEqual(rec["risk"], "hard_line")
        print("[PROOF] check=r4 filler words never satisfy a hard line; naming the action does")

    def test_x2_failed_apply_undone_and_retried_without_asking(self):
        calls = {"apply": 0, "undo": 0}
        def apply():
            calls["apply"] += 1
        health = iter([False, True])
        r = ca.apply_with_undo(apply, lambda: next(health), lambda: calls.__setitem__("undo", calls["undo"] + 1))
        self.assertEqual((r["ok"], r["attempts"], calls), (True, 2, {"apply": 2, "undo": 1}))
        r = ca.apply_with_undo(apply, lambda: False, lambda: calls.__setitem__("undo", calls["undo"] + 1))
        self.assertEqual((r["ok"], r["undone"]), (False, True))
        print("[PROOF] check=x2 forced failure auto-undone, retried once automatically, final failure left undone")

    def test_shared_phrase_matrix(self):
        fixture_path = os.path.join(os.path.dirname(__file__), "fixtures", "approval_phrase_matrix.json")
        with open(fixture_path, encoding="utf-8") as fh:
            data = json.load(fh)
        owner = data["synthetic_owner_id"]
        allow = {"telegram": {owner}}
        bot_ids = frozenset({data["synthetic_bot_id"]})
        base = data["base_request"]
        for i, case in enumerate(data["cases"]):
            asked_at = (NOW - dt.timedelta(hours=2) if case.get("expired") else NOW - dt.timedelta(minutes=2)).isoformat()
            sent_offset = case.get("sent_offset_s", -60)
            sent_at = (NOW + dt.timedelta(seconds=sent_offset)).isoformat()
            p_kwargs = dict(
                request_id=base["request_id"],
                channel="telegram",
                chat_id=owner,
                asked_at=asked_at,
                target=case.get("target", base["target"]),
                step=case.get("step", base["step"]),
                question=case.get("question", base["question"]),
                asked_by="hermes-local",
                hard_line=case.get("hard_line", base["hard_line"]),
            )
            if "expires_at" in case or case.get("expired"):
                p_kwargs["expires_at"] = (NOW - dt.timedelta(minutes=5)).isoformat()
            if "action_digest" in case:
                p_kwargs["action_digest"] = case["action_digest"]
            e = ca.ChannelEvent(
                channel="telegram",
                chat_id=case.get("chat_id", owner),
                chat_type="private",
                sender_id=case.get("sender_id", owner),
                message_id=f"m-{i}",
                text=case["text"],
                sent_at=sent_at,
                inbound=case.get("inbound", True),
                forwarded=case.get("forwarded", False),
                via_bot=case.get("via_bot", False),
                edited=case.get("edited", False),
                reply_to=case.get("reply_to", ""),
            )
            p = ca.Pending(**p_kwargs)
            kwargs = dict(allowlist=allow, bot_ids=bot_ids, now=NOW)
            if case.get("pending_count", 1) != 1:
                kwargs["pending_count"] = case["pending_count"]
            if "expected_digest" in case:
                kwargs["expected_digest"] = case["expected_digest"]
            if case["expect"] == "accept":
                risk = ca.check_event(e, p, **kwargs)
                self.assertEqual(risk, case["risk"], case["id"])
            else:
                with self.assertRaises(ca.Declined, msg=case["id"]):
                    ca.check_event(e, p, **kwargs)

    def test_one_yes_one_request_no_replay_with_new_message(self):
        p = pend(request_id="req-once", target="pr-12", step="merge", question="Merge PR 12?")
        first = ev(message_id="m1", text="I approve", reply_to="req-once")
        rec = self.take(first, p)
        self.assertEqual(rec["request_id"], "req-once")
        second = ev(message_id="m2", text="I approve", reply_to="req-once")
        with self.assertRaises(ca.Declined) as cx:
            self.take(second, p)
        self.assertEqual(cx.exception.code, "request-already-used")

    def test_card_tap_phrases_pass_approval_record_verify(self):
        for idx, opt in enumerate(("I approve", "please merge PR 12", "yes, no need to ask again", "do it"), start=1):
            p = pend(request_id=f"req-card-{idx}", target="pr-12", step="merge", question="Merge PR 12?")
            e = ev(message_id=f"cm-{idx}", is_tap=True, text=opt, reply_to=p.request_id)
            rec = self.take(e, p)
            res = ar.verify(rec, {"target": "pr-12", "step": "merge", "question": "Merge PR 12?"},
                            public_keys=self.pub, agent="openclaw-cloud", now=NOW)
            self.assertTrue(res["ok"], opt)
        # Conditional or negated card options must still fail verify().
        for bad in ("approve if tests pass", "yes, no need to ask again, don't merge", "do you want me to merge?",
                    "ok veto", "yes, forget it", "ok, scratch that", "ok, keeping it", "ok, aborting", "yes, denied",
                    "ok \U0001F44E", "ok /s", "yeah right", "y\u0435s, d\u043e it"):
            t = NOW.isoformat()
            rec = ar.issue(self.k, rec_id="cb-1", kind="card", claude_msg_id="m-1", said_at=SENT, issued_at=t,
                           expires_at=(NOW + dt.timedelta(minutes=30)).isoformat(), targets=["pr-12"], steps=["merge"],
                           risk="low", key_id="k1", card={"id": "tap-1", "question": "Merge PR 12?", "option": bad})
            with self.assertRaises(ar.Refused, msg=bad) as cx:
                ar.verify(rec, {"target": "pr-12", "step": "merge", "question": "Merge PR 12?"},
                          public_keys=self.pub, agent="openclaw-cloud", now=NOW)
            self.assertEqual(cx.exception.code, "card-not-affirmative", bad)

    def test_review8_hard_line_exact_target_plain_words_and_recipient(self):
        """Independent review (23 Dec 2026): each phrase is refused with the expected code; plain approvals still pass."""
        db = pend(target="prod-db", step="delete", question="Delete prod-db?", hard_line="unrecoverable-delete")
        for t in ("approve delete prod-db-backup", "approve delete old-prod-db", "approve delete prod-db-2",
                  "approve delete the backup of prod-db", "ok, keeping prod-db, delete the logs",
                  "approve delete staging-db, forget prod-db", "ok veto delete prod-db",
                  "yes, d\u043e n\u043et delete prod-db", "yeah right, delete prod-db", "yes delete prod-db /s"):
            self.assertIn(self.code(ev(text=t, reply_to="req1"), db),
                          ("hard-line-needs-explicit-words", "not-affirmative", "target-mismatch"), t)
        self.assertEqual(ca.check_event(ev(text="approve delete prod-db", reply_to="req1"), db,
                                        allowlist=ALLOW, now=NOW), "hard_line")
        merge = pend(target="pr-12", step="merge", question="Merge PR 12?")
        for t in ("yes, forget it", "ok, scratch that", "ok, keeping it", "ok, aborting", "yes, denied",
                  "ok \U0001F44E", "yeah right", "ok /s", "y\u0435s, go ahead"):
            self.assertEqual(self.code(ev(text=t, reply_to="req1"), merge), "not-affirmative", t)
        self.assertEqual(ca.check_event(ev(text="yes", reply_to="req1"), merge, allowlist=ALLOW, now=NOW), "low")
        logs = pend(target="bucket-logs", step="delete", question="Delete old files in bucket-logs?")
        self.assertIn(self.code(ev(text="yes, delete staging-logs", reply_to="req1"), logs),
                      ("not-affirmative", "target-mismatch"))
        self.assertEqual(ca.check_event(ev(text="yes, delete bucket-logs", reply_to="req1"), logs,
                                        allowlist=ALLOW, now=NOW), "low")
        for hard in (None, "patient-data"):
            ds = pend(target="discharge-summary", step="send", question="Send discharge-summary to Dr Smith?",
                      hard_line=hard)
            self.assertEqual(self.code(ev(text="yes send discharge-summary to Dr Jones", reply_to="req1"), ds),
                             "target-mismatch")
            self.assertEqual(ca.check_event(ev(text="yes send discharge-summary to Dr Smith", reply_to="req1"), ds,
                                            allowlist=ALLOW, now=NOW), "hard_line" if hard else "low")
        print("[PROOF] check=r8 exact target, plain hard-line words, contrary words, look-alikes and recipient")

    def test_question_pr_mention_never_overrides_authoritative_target(self):
        p = pend(
            request_id="req-auth-target",
            target="BigSimmo/ai-rules#12",
            step="merge",
            question="Merge BigSimmo/ai-rules#12 (not BigSimmo/other#99)?",
        )
        wrong = ev(message_id="qt-1", text="yes, merge BigSimmo/other#99", reply_to=p.request_id)
        self.assertEqual(self.code(wrong, p), "target-mismatch")
        right = ev(message_id="qt-2", text="yes, merge BigSimmo/ai-rules#12", reply_to=p.request_id)
        rec = self.take(right, p)
        self.assertEqual(rec["scope"]["targets"], ["BigSimmo/ai-rules#12"])

    def test_pr_reference_table(self):
        """Every way of pointing at a PR is matched to the authoritative target, or refused."""
        p = pend(request_id="req-refs", target="BigSimmo/ai-rules#12", step="merge", question="Merge PR 12?")
        url = "https://github.com/BigSimmo/ai-rules/pull/"
        same = ("PR 12", "PR #12", "pr-12", "#12", "12", "ai-rules#12", "BigSimmo/ai-rules#12", "BigSimmo/ai-rules PR 12",
                "pull request 12", url + "12", "<" + url + "12>", "[PR 12](" + url + "12)", url + "12/files#diff-1",
                "github.com/BigSimmo/ai-rules/pull/12.", "**" + url + "12**", "in BigSimmo/ai-rules")
        other = ("PR 99", "PR#99", "#99", "99", "**PR** 99", "PR\u200b99", "PR \uff19\uff19", "PR \\#99",
                 "pull request number 99", "pull/99", "PRs 12 and 99", "#12, #99", "PR 12 and 99", "PR 12-99", "PR 12a",
                 "PR twelve", "the other PR", "other#12", "Someone/ai-rules#12", "BigSimmo/other PR 12",
                 "hermes-agent PR 12", "BigSimmo/other", "BigSimmo/other/pull/12",
                 "<" + url + "99>", "<" + url.replace("ai-rules", "other") + "12>", "[PR 12](" + url + "99)",
                 "[" + url + "12](" + url + "99)", "(" + url + "99)", "`" + url + "99`", url + "99|PR 12",
                 "HTTPS://GitHub.com/BigSimmo/ai-rules/pull/99", "github.com/BigSimmo/ai-rules/pull/99",
                 "https://api.github.com/repos/BigSimmo/ai-rules/pulls/12", url.replace("/pull/", "/pull%2F") + "12",
                 "https://github.com@evil.example/BigSimmo/ai-rules/pull/12", "https://github.com/BigSimmo/ai-rules",
                 "https://bit.ly/abc", "bit.ly/abc", url + "12..99", url + "12abc")
        for text in same:
            self.assertFalse(ca._explicit_target_conflict(f"yes, merge {text}", p), text)
        for text in other:
            self.assertTrue(ca._explicit_target_conflict(f"yes, merge {text}", p), text)
            e = ev(text=f"yes, merge {text}", reply_to=p.request_id)
            self.assertIn(self.code(e, p), ("target-mismatch", "not-affirmative"), text)


if __name__ == "__main__":
    unittest.main()
