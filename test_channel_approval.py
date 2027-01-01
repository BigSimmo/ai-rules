"""F210 phase 2 pass/fail (JOSA-993). Run: python -m unittest test_channel_approval -v   (ids below are synthetic)"""
import datetime as dt, json, os, tempfile, unittest, unittest.mock
from dataclasses import replace
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import approval_record as ar
import channel_approval as ca

NOW = dt.datetime(2026, 12, 19, 10, 30, tzinfo=dt.timezone.utc)
ASKED = (NOW - dt.timedelta(minutes=2)).isoformat()
SENT = (NOW - dt.timedelta(minutes=1)).isoformat()
OWNER, STRANGER, BOT = "1000001", "2000002", "3000003"
ALLOW = {"telegram": {OWNER}}

LINK = "https://claude.ai/chat/0123456789abcdef0"   # that site gives a message no address
PROJECT = "https://claude.ai/code/project/chan_0123456789abcdef"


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


REAL_PLAIN_PR_RE = ca.PLAIN_PR_RE
# Every made-up target counts as listed here, so the word lists behind the list of targets are still tested.
ANY_TARGET_RE = ca.re.compile(r"(?s).*")


class Phase2(unittest.TestCase):
    def setUp(self):
        listed = unittest.mock.patch.object(ca, "PLAIN_PR_RE", ANY_TARGET_RE)
        listed.start()
        self.addCleanup(listed.stop)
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

    def test_a_tap_never_approves_a_hard_line_and_its_label_must_suit_the_record_reader(self):
        for hard in sorted(ar.HARD_LINES):
            p = pend(target="bucket-a", step="delete", question="Delete it?", hard_line=hard)
            with self.assertRaises(ca.Declined) as cx:
                self.take(ev(text="Yes, delete bucket-a", reply_to="req1", is_tap=True), p)
            self.assertEqual(cx.exception.code, "hard-line-needs-typed-words")
        for label in ("Sounds good", "\U0001F44D", "Restart it"):
            with self.assertRaises(ca.Declined):
                self.take(ev(text=label, reply_to="req1", is_tap=True))
        self.assertEqual(self.store._all(), [])
        rec = self.take(ev(text="Yes", reply_to="req1", is_tap=True))
        self.assertEqual(ar.agent_handle("openclaw-cloud", rec, {"target": "test-service-x", "step": "restart", "question": pend().question},
                                         public_keys=self.pub, ledger=self.led, act=lambda r: None, now=NOW)["ok"], True)

    def test_a_signed_yes_is_still_delivered_after_the_ask_expires_or_another_ask_arrives(self):
        got = []
        def down(r):
            raise OSError("down")
        def take(sink, now, e=None, **kw):
            return ca.take_approval(e or ev(), pend(expires_at=(NOW + dt.timedelta(minutes=5)).isoformat()), taken_by="hermes-local",
                                    allowlist=ALLOW, signer=self.k, store=self.store, sinks={"hub": sink}, now=now, **kw)
        late = NOW + dt.timedelta(minutes=10)
        with self.assertRaises(ca.DeliveryFailed) as cx:
            take(down, NOW)
        for e, code in ((ev(message_id="new"), "request-expired"), (ev(text="no"), "not-affirmative"), (ev(edited=True), "edited")):
            with self.assertRaises(ca.Declined) as dx:
                take(got.append, late, e)
            self.assertEqual(dx.exception.code, code)
        real = open(self.store.path, encoding="utf-8").read()
        with open(self.store.path, "w", encoding="utf-8") as fh:
            fh.write(real.replace("test-service-x", "test-service-y"))   # edited after signing
        with self.assertRaises(ca.Declined):
            take(got.append, late)
        with open(self.store.path, "w", encoding="utf-8") as fh:
            fh.write(real)
        self.assertEqual(take(got.append, late, pending_count=2), cx.exception.record)
        self.assertEqual(got, [cx.exception.record])

    def test_an_overlong_reply_is_refused_before_it_is_read(self):
        for text in ("yes #" + "1" * 5000, "yes " + "x" * 200000, None):
            with self.assertRaises(ca.Declined) as cx:
                self.take(ev(text=text, reply_to="req1"))
            self.assertEqual(cx.exception.code, "not-affirmative")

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

    def test_a_written_yes_lasts_24_hours_except_for_the_stop_the_filter_emails_and_taps(self):
        sent = NOW - dt.timedelta(minutes=1)
        def life(e=None, p=None):
            rec = self.take(e, p)
            return ar._t(rec["expires_at"], "x")
        self.assertEqual(life(), sent + dt.timedelta(hours=24))
        hard = pend(request_id="r2", target="bucket-a", step="delete", question="Delete it?", hard_line="unrecoverable-delete")
        rec = self.take(ev(message_id="43", text="yes, delete bucket-a"), hard)
        self.assertEqual((rec["risk"], ar._t(rec["expires_at"], "x")), ("hard_line", sent + dt.timedelta(hours=24)))
        want = {"target": "bucket-a", "step": "delete", "hard_line": "unrecoverable-delete"}
        ar.verify(rec, want, public_keys=self.pub, agent="codex", now=sent + dt.timedelta(hours=23, minutes=59))
        with self.assertRaises(ar.Refused) as cx:
            ar.verify(rec, want, public_keys=self.pub, agent="codex", now=sent + dt.timedelta(hours=24))
        self.assertEqual(cx.exception.code, "expired")
        for i, target in enumerate(("patient-filter", "patientFilter", "phi-guard", "sensitive-patterns", "hard-stops", "stop-page",
                                    "PHIFilter", "phifilter", "patientfilter", "paperclip-upload-scan", "mrn-mask", "guard-proxy")):
            p = pend(request_id=f"s{i}", target=target, step="deploy", question=f"Deploy {target}?")
            self.assertLessEqual(life(ev(message_id=f"5{i:02}", text=f"yes, deploy {target}", reply_to=f"s{i}"), p), NOW + dt.timedelta(hours=1), target)
        self.assertEqual(life(ev(message_id="60", text="Yes", reply_to="t1", is_tap=True), pend(request_id="t1")), NOW + dt.timedelta(hours=1))
        self.assertTrue(ca._short_rules(pend(step="send-email")))
        old = pend(request_id="o1", asked_at=(NOW - dt.timedelta(hours=30)).isoformat())
        with self.assertRaises(ca.Declined) as cx:
            self.take(ev(message_id="61", sent_at=(NOW - dt.timedelta(hours=25)).isoformat()), old)
        self.assertEqual(cx.exception.code, "answer-too-old")

    def test_a_yes_in_another_of_his_chats_counts_only_typed_and_naming_the_action(self):
        def other(**kw):
            return ev(**{**dict(channel="claude-chat", chat_id="c9", sender_id="acct", host_verified_owner=True, source_url=LINK), **kw})
        rec = self.take(other(text="yes, restart test-service-x"))
        self.assertEqual((rec["channel"], rec["scope"]["targets"], rec["msg_url"]), ("claude-chat", ["test-service-x"], LINK))
        ar.verify(rec, {"target": "test-service-x", "step": "restart"}, public_keys=self.pub, agent="codex", now=NOW)
        n = len(self.store._all())
        hard = pend(request_id="h", target="bucket-a", step="delete", question="Delete it?", hard_line="unrecoverable-delete")
        filt = pend(request_id="f", target="patient-filter", step="deploy", question="Deploy the filter?")
        admin = pend(request_id="a", target="admin-" + "a" * 64, step="admin-run", question="Run this?\nRestart-Service x")
        for label, e, p in [
            ("bare yes", other(text="yes"), pend(request_id="q")), ("step only", other(text="yes, restart it"), pend(request_id="q")),
            ("other target", other(text="yes, restart test-service-y"), pend(request_id="q")),
            ("target only", other(text="yes, test-service-x"), pend(request_id="q")),
            ("PR number only", other(text="yes, merge PR 12"), pend(request_id="q", target="BigSimmo/ai-rules#12", step="merge", question="Merge it?")),
            ("other repo", other(text="yes, merge yarn#12"), pend(request_id="q", target="BigSimmo/ai-rules#12", step="merge", question="Merge it?")),
            ("no step", other(text="yes, ai-rules#12"), pend(request_id="q", target="BigSimmo/ai-rules#12", step="merge", question="Merge it?")),
            ("tap", other(text="Yes", is_tap=True), pend(request_id="q")), ("no", other(text="no, don't restart test-service-x"), pend(request_id="q")),
            ("question", other(text="restart test-service-x?"), pend(request_id="q")),
            ("unverified account", other(text="yes, restart test-service-x", host_verified_owner=False), pend(request_id="q")),
            ("group", other(text="yes, restart test-service-x", chat_type="group"), pend(request_id="q")),
            ("forwarded", other(text="yes, restart test-service-x", forwarded=True), pend(request_id="q")),
            ("agent text", other(text="yes, restart test-service-x", inbound=False), pend(request_id="q")),
            ("no link", other(text="yes, restart test-service-x", source_url=""), pend(request_id="q")),
            ("front page", other(text="yes, restart test-service-x", source_url="https://claude.ai/new"), pend(request_id="q")),
            ("other site", other(text="yes, restart test-service-x", source_url="https://claude.ai.example.com/chat/0123456789abcdef0"), pend(request_id="q")),
            ("near name", other(text="yes, restart demo-api"), pend(request_id="q", target="demo_api")),
            ("longer name", other(text="yes, restart demo-api/old"), pend(request_id="q", target="demo-api")),
            ("someone else's repo", other(text="yes, merge ai-rules#12"), pend(request_id="q", target="someone/ai-rules#12", step="merge", question="Merge it?")),
            ("no owner in the ask", other(text="yes, merge ai-rules#12"), pend(request_id="q", target="ai-rules#12", step="merge", question="Merge it?")),
            ("marked as the filter", other(text="yes, restart test-service-x"), pend(request_id="q", protected="patient-filter")),
            ("a command", other(text="yes, run the command for JOSA-12"), pend(request_id="q", target="JOSA-12", step="cmd:" + "a" * 64, question="Run it?")),
            ("hard bare", other(text="yes, delete it"), hard), ("filter", other(text="yes, deploy patient-filter"), filt),
            ("admin command", other(text="yes, run the admin command"), admin),
        ]:
            with self.assertRaises(ca.Declined, msg=label):
                self.take(replace(e, message_id="77"), p)
        self.assertEqual(len(self.store._all()), n)
        pr = pend(request_id="pr", target="BigSimmo/ai-rules#12", step="merge", question="Merge it?")
        self.assertEqual(self.take(other(message_id="79", text="yes, merge ai-rules#12"), pr)["scope"]["steps"], ["merge"])
        self.assertEqual(self.take(other(message_id="78", text="yes, delete bucket-a"), hard)["risk"], "hard_line")
        theirs = pend(request_id="th", target="someone/ai-rules#12", step="merge", question="Merge it?")
        self.take(other(message_id="80", text="yes, merge someone/ai-rules#12"), theirs)
        # Tied to one exact version: fine as the only ask, unclear beside another; the record keeps the version.
        exact = pend(request_id="ex", target="demo-api", step="deploy", question="Deploy it?", action_digest="d1")
        said = other(message_id="81", text="yes, deploy demo-api")
        with self.assertRaises(ca.Declined) as cx:
            self.take(said, exact, expected_digest="d1", pending_count=2)
        self.assertEqual(cx.exception.code, "ambiguous-pending")
        with self.assertRaises(ca.Declined):
            self.take(said, exact, expected_digest="d2")
        self.assertEqual(self.take(said, exact, expected_digest="d1")["action_digest"], "d1")
        for again in (replace(exact, action_digest="d2"), replace(exact, action_digest="d2", request_id="ex2")):
            with self.assertRaises(ca.Declined) as cx:   # the same message never covers a changed version
                self.take(said, again, expected_digest="d2")
            self.assertEqual(cx.exception.code, "request-changed")
        self.assertEqual(self.take(said, exact, expected_digest="d1")["action_digest"], "d1")

    def test_an_email_yes_signed_before_the_digest_was_kept_can_still_be_delivered(self):
        d = "a" * 64
        mail = pend(request_id="m1", target="mail-" + d, step="send-email", hard_line="wa-health-send",
                    question=ca.MAIL_QUESTION, action_digest=d)
        old = {"scope": {"targets": [mail.target], "steps": ["send-email"]}, "question": mail.question}
        self.assertTrue(ca._same_action(old, mail))
        self.assertFalse(ca._same_action(old, replace(mail, target="mail-" + "b" * 64, action_digest="b" * 64)))
        self.assertFalse(ca._same_action(old, replace(mail, question=ca.ROUTINE_WA_MAIL_QUESTION, action_digest="routine-wa-" + d)))
        self.assertFalse(ca._same_action(dict(old, action_digest="x"), mail))
        self.assertFalse(ca._same_action(old, pend(action_digest="d1")))

    def test_a_no_in_another_chat_is_his_answer_only_if_it_names_the_ask(self):
        log = ar.DecisionLog(os.path.join(tempfile.mkdtemp(), "log.jsonl"))
        ask, got = pend(request_id="n1", target="demo-api", step="deploy", question="Deploy it?"), []
        log.record = lambda **kw: got.append((kw["decision"], kw["decider"]))
        for i, text in enumerate(("no, don't restart yarn", "no thanks", "no, don't deploy demo-api")):
            e = ev(channel="claude-chat", chat_id="c9", sender_id="acct", host_verified_owner=True, source_url=LINK, message_id=f"9{i}", text=text)
            with self.assertRaises(ca.Declined):
                self.take(e, ask, decision_log=log)
        self.assertEqual(got, [("no", "system"), ("no", "system"), ("no", "josh")])
        for text, url, who in (("No, don't deploy demo-api", "", "josh"), ("yes, deploy demo-api", "", "system"), ("no thanks", "", "system")):
            got.clear()
            with self.assertRaises(ca.Declined):
                self.take(ev(channel="claude-chat", chat_id="c9", sender_id="acct", host_verified_owner=True, source_url=url, message_id="98", text=text), ask, decision_log=log)
            self.assertEqual(got, [("no", who)], text)
        # Two asks alike are waiting: the "no" is claimed for neither, and neither gets an approval from it.
        for rid in ("n1", "n2"):
            got.clear()
            with self.assertRaises(ca.Declined):
                self.take(ev(channel="claude-chat", chat_id="c9", sender_id="acct", host_verified_owner=True, source_url="", message_id="97", text="no, don't deploy demo-api"),
                          replace(ask, request_id=rid), decision_log=log, pending_count=2)
            self.assertEqual((got, self.store._all()), ([("no", "system")], []))
            for reply_to, who in (("", "system"), (rid, "josh")):   # the same in the chat where both were asked
                got.clear()
                p = replace(ask, request_id=rid)
                with self.assertRaises(ca.Declined):
                    self.take(ev(message_id="96", reply_to=reply_to, text="no, don't deploy demo-api"), p, decision_log=log, pending_count=2)
                self.assertEqual((got, self.store._all()), ([("no", who)], []))
        e = ev(channel="claude-chat", chat_id="c9", sender_id="acct", host_verified_owner=True, source_url=LINK, message_id="99", text="no " + "a" * 40000)
        with unittest.mock.patch.object(ca, "_names_in_full", side_effect=AssertionError("read an over-long reply")):
            with self.assertRaises(ca.Declined):
                self.take(e, ask, decision_log=log)

    def test_without_a_link_or_for_emoji_commands_and_protected_asks_the_earlier_limits_stay(self):
        sent, n = NOW - dt.timedelta(minutes=1), iter(range(500, 600))
        def life(p=None, **kw):
            i = next(n)
            e = ev(**{**dict(channel="claude-chat", chat_id="c1", sender_id="acct", host_verified_owner=True, message_id=str(i)), **kw})
            rec = self.take(e, replace(p or pend(), request_id=f"n{i}", channel=e.channel, chat_id=e.chat_id))
            return ar._t(rec["expires_at"], "x"), rec
        hour, day = NOW + dt.timedelta(hours=1), sent + dt.timedelta(hours=24)
        self.assertEqual(life(source_url=LINK)[0], day)
        for bad in ("", "https://claude.ai/new", "https://claude.ai/chat/", "http://claude.ai/chat/0123456789abcdef0", LINK + " x", None,
                    "https://claude.ai/chat/?x=0123456789abcdef0", "https://claude.ai/chat/../../x/0123456789abcdef0", "https://claude.ai/project/0123456789abcdef0",
                    "https://claude.ai/code/project/chan_0123456789abcdef", "https://claude.ai/code/project/chan_0123456789abcdef#top"):
            at, rec = life(source_url=bad)
            self.assertEqual((at, "msg_url" in rec), (hour, False), bad)
        for url, mid, end in ((f"{PROJECT}#cmsg_a1", "cmsg_a1", day), (f"{PROJECT}#cmsg_t9/cmsg_a2", "cmsg_a2", day),
                              (f"{PROJECT}#cmsg_other", "cmsg_a3", hour), (f"{PROJECT}#cmsg_a4/cmsg_other", "cmsg_a4", hour), (f"{PROJECT}#cmsg_a", "17", hour)):
            at, rec = life(source_url=url, message_id=mid)
            self.assertEqual((at, "msg_url" in rec), (end, end == day), (url, mid))
        for text, end in (("\U0001F44D thanks", hour), ("thanks \u2705", hour), ("\U0001F44D please", hour), ("\U0001F44D yes", day), ("yes thanks \U0001F44D", day)):
            i = str(next(n))
            rec = self.take(ev(channel="claude-chat", chat_id="c1", sender_id="acct", host_verified_owner=True, message_id=i, source_url=LINK, text=text, reply_to=f"n{i}"),
                            pend(request_id=f"n{i}", channel="claude-chat", chat_id="c1"))
            self.assertEqual(ar._t(rec["expires_at"], "x"), end, text)
        self.assertEqual(life(source_url=LINK, p=pend(protected="emergency-stop"))[0], hour)
        for word in ("name mask", "halt switch", "scrubber", "emergency brake", "anonymiser"):
            self.assertEqual(life(source_url=LINK, p=pend(question=f"Restart test service X for the {word}?"))[0], hour, word)
        cmd = pend(target="JOSA-12", step="cmd:" + "a" * 64, question="Run the command?", hard_line="unrecoverable-delete")
        self.assertEqual(life(source_url=LINK, p=cmd, text="yes, run the command for JOSA-12")[0], NOW + dt.timedelta(minutes=30))
        thumb = self.take(ev(message_id="700", text="\U0001F44D", reply_to="th1"), pend(request_id="th1"))
        self.assertEqual(ar._t(thumb["expires_at"], "x"), hour)
        self.assertEqual(self.code(ev(message_id=" "), pend(request_id="b")), "no-message-id")
        self.assertEqual(self.code(ev(), pend(request_id="b", protected="filter")), "unknown-protected-class")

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
        rec = self.take(ev(text="Yes, send wa-mail"), p)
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
        self.take(ev(text="yes, restart it", message_id="ok1", reply_to="req1"), pend(question="Please stop and restart service X?"))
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
        self.assertEqual(ca.check_event(ev(text="yes, delete the backup bucket"), bucket, allowlist=ALLOW, now=NOW), "hard_line")
        keep = pend(target="old-logs", step="keep", question="Keep the old logs?")
        self.assertEqual(ca.check_event(ev(text="yes, keep them", reply_to="req1"), keep, allowlist=ALLOW, now=NOW), "low")
        print("[PROOF] check=r7 a yes that names the opposite action is refused")

    def test_i_approve_and_a_direct_thumbs_up_count_for_ordinary_asks(self):
        for t in ("I approve", "I approve.", "i confirm", "I approve, go ahead"):
            self.assertEqual(ca.check_event(ev(text=t, reply_to="req1"), pend(), allowlist=ALLOW, now=NOW), "low", t)
        for t in ("\U0001F44D", "\U0001F44D\U0001F3FD", " \U0001F44D\ufe0f "):
            self.assertEqual(ca.check_event(ev(text=t, reply_to="req1"), pend(), allowlist=ALLOW, now=NOW), "low", t)
            self.assertEqual(self.code(ev(text=t), pend()), "not-affirmative", "not a direct reply")
        for t in ("\U0001F44E", "\U0001F44D\U0001F44E", "\U0001F44D no"):
            self.assertEqual(self.code(ev(text=t, reply_to="req1"), pend()), "not-affirmative", t)
        rec = self.take(ev(text="\U0001F44D", reply_to="req1", message_id="t1"))
        self.assertEqual((rec["risk"], rec["words"]), ("low", "\U0001F44D"))
        for t in ("I approve none of these", "I approve nothing", "I approve, but not that one", "I approve?", "yes?"):
            self.assertEqual(self.code(ev(text=t), pend()), "not-affirmative", t)
        print("[PROOF] check=r8 I approve and a direct thumbs-up count for an ordinary ask")

    def test_hard_line_still_needs_words_naming_the_action(self):
        bucket = pend(target="backup-bucket", step="delete", question="Delete the backup bucket?",
                      hard_line="unrecoverable-delete")
        for t in ("I approve", "\U0001F44D", "approved"):
            self.assertIn(self.code(ev(text=t, reply_to="req1"), bucket), ("hard-line-needs-explicit-words", "not-affirmative"), t)
        for t in ("I approve deleting the backup bucket", "Yes, delete the backup bucket"):
            self.assertEqual(ca.check_event(ev(text=t), bucket, allowlist=ALLOW, now=NOW), "hard_line", t)
        for t in ("yes, delete the backup bucket if the copy worked", "yes, delete the backup bucket but check it first",
                  "yes, forget the backup bucket", "yes, only the old files in the backup bucket",
                  "yes, delete the backup bucket once I confirm", "yes, delete the backup bucket?"):
            self.assertEqual(self.code(ev(text=t), bucket), "not-affirmative", t)
        print("[PROOF] check=r9 hard line: named action only, no conditions")

    def test_a_target_named_keep_does_not_excuse_yes_keep_it(self):
        logs = pend(target="keep-logs", step="delete", question="Delete the bucket keep-logs?", hard_line="unrecoverable-delete")
        for t in ("yes, keep the logs", "yes, keep logs", "yes, keep keep-logs", "yes, keep it"):
            self.assertIn(self.code(ev(text=t), logs), ("not-affirmative", "hard-line-needs-explicit-words"), t)
        self.assertEqual(ca.check_event(ev(text="yes, delete keep-logs"), logs, allowlist=ALLOW, now=NOW), "hard_line")
        print("[PROOF] check=r10 a target named keep-... is no excuse for a yes that keeps it")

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
        for idx, opt in enumerate(("I approve", "please merge PR 12", "yes, no need to ask again", "do it", "Approve once",
                                   "Yes, merge PR 12, and tell me about it in the evening summary with the other finished work"), start=1):
            p = pend(request_id=f"req-card-{idx}", target="pr-12", step="merge", question="Merge PR 12?",
                     approve_options=(opt,) if len(opt) > 60 else ())
            e = ev(message_id=f"cm-{idx}", is_tap=True, text=opt, reply_to=p.request_id)
            rec = self.take(e, p)
            res = ar.verify(rec, {"target": "pr-12", "step": "merge", "question": "Merge PR 12?"},
                            public_keys=self.pub, agent="openclaw-cloud", now=NOW)
            self.assertTrue(res["ok"], opt)
        p = pend(request_id="req-card-no", target="pr-12", step="merge", question="Merge PR 12?")
        for n, opt in enumerate(("Not yet", "Don't", "Keep it off", "Yes, keep it off", "Yes, merge when green", "Yes, merge PR 13")):
            self.assertIn(self.code(ev(message_id=f"cn-{n}", is_tap=True, text=opt, reply_to=p.request_id), p), ("not-affirmative", "target-mismatch"), opt)
        # What a tap means comes from the ask: a button it doesn't mark is no yes, and one it marks may be worded freely.
        asks = pend(request_id="req-marked", target="pr-12", step="merge", question="Merge PR 12?", approve_options=("Merge it and tidy up", "Go without it", "Merge on green"))
        self.assertEqual(self.take(ev(message_id="cx-1", is_tap=True, text="Merge it and tidy up", reply_to="req-marked"), asks)["card"]["approves"], True)
        for n, opt in enumerate(("Yes", "Go without it", "Merge on green")):
            self.assertEqual(self.code(ev(message_id=f"cy-{n}", is_tap=True, text=opt, reply_to="req-marked"), asks), "not-affirmative", opt)
        # Hesitation is no yes, even on a button the ask marked.
        for n, opt in enumerate(("Okay, let me think about it", "Yes but I need more info", "Sure, I'll look at it", "Okay, send me the details", "yes I saw this")):
            ask = pend(request_id=f"req-u{n}", target="pr-12", step="merge", question="Merge PR 12?", approve_options=(opt,))
            self.assertEqual(self.code(ev(message_id=f"cu-{n}", is_tap=True, text=opt, reply_to=ask.request_id), ask), "not-affirmative", opt)
            self.assertEqual(self.code(ev(message_id=f"cv-{n}", text=opt, reply_to=ask.request_id), ask), "not-affirmative", opt)
        # Hard lines are read in the button, question, step and target, marked or not.
        for n, (opt, target, step) in enumerate((("Approve and also wipe the patient database", "pr-12", "merge"), ("Approve and turn off the patient filter", "pr-12", "merge"),
                                                 ("Approve and buy more credits", "pr-12", "merge"), ("Approve once", "credits", "buy"),
                                                 ("Approve once", "disk-2", "erase"), ("Approve once", "database-x", "remove"))):
            for marks in ((), (opt,)):
                ask = pend(request_id=f"req-h{n}", target=target, step=step, question="Do it?", approve_options=marks)
                self.assertIn(self.code(ev(message_id=f"ci-{n}", is_tap=True, text=opt, reply_to=ask.request_id), ask),
                              ("hard-line-needs-typed-words",) if marks or opt == "Approve once" else ("not-affirmative",), opt)
        hard = pend(request_id="req-card-hard", target="backup-bucket", step="delete", question="Delete backup-bucket?")
        self.assertEqual(self.code(ev(message_id="ch-1", is_tap=True, text="Approve once", reply_to=hard.request_id), hard), "hard-line-needs-typed-words")
        self.assertEqual(self.code(ev(message_id="ch-2", is_tap=True, text="Yes, delete backup-bucket", reply_to=hard.request_id), hard), "hard-line-needs-typed-words")
        # Conditional or negated card options must still fail verify().
        for bad in ("approve if tests pass", "Yes, keep it", "yes, no need to ask again, don't merge", "do you want me to merge?"):
            t = NOW.isoformat()
            rec = ar.issue(self.k, rec_id="cb-1", kind="card", claude_msg_id="m-1", said_at=SENT, issued_at=t,
                           expires_at=(NOW + dt.timedelta(minutes=30)).isoformat(), targets=["pr-12"], steps=["merge"],
                           risk="low", key_id="k1", card={"id": "tap-1", "question": "Merge PR 12?", "option": bad})
            with self.assertRaises(ar.Refused, msg=bad) as cx:
                ar.verify(rec, {"target": "pr-12", "step": "merge", "question": "Merge PR 12?"},
                          public_keys=self.pub, agent="openclaw-cloud", now=NOW)
            self.assertEqual(cx.exception.code, "condition-not-met-yet" if " if " in bad else "card-not-affirmative", bad)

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

    def test_a_yes_to_part_of_a_list_of_prs_approves_only_that_part(self):
        def two(n, target="BigSimmo/ai-rules#12, BigSimmo/ai-rules#13", **kw):
            return pend(**{**dict(request_id=f"part-{n}", target=target, step="merge", question="Merge PRs 12 and 13?"), **kw})
        yes = ("yes, just PR 13", "Yes, only PR 13", "yes but just #13 please", "yes, PR 13 only", "ok, merge PR 13", "yes, just BigSimmo/ai-rules#13",
               "yes, just https://github.com/BigSimmo/ai-rules/pull/13")
        for i, text in enumerate(yes):
            p = two(f"y{i}")
            e = ev(message_id=f"py{i}", text=text, reply_to=p.request_id)
            rec = self.take(e, p)
            self.assertEqual(rec["scope"], {"targets": ["BigSimmo/ai-rules#13"], "steps": ["merge"]}, text)
            self.assertEqual((rec["words"], rec["asked_target"], rec["risk"]), (text, p.target, "low"))
            self.assertEqual(self.take(e, p)["id"], rec["id"])
            ok = {"target": "BigSimmo/ai-rules#13", "step": "merge", "question": p.question}
            self.assertTrue(ar.verify(rec, ok, public_keys=self.pub, agent="openclaw-cloud", now=NOW)["ok"])
            for target in ("BigSimmo/ai-rules#12", p.target):
                with self.assertRaises(ar.Refused) as cx:
                    ar.verify(rec, {**ok, "target": target}, public_keys=self.pub, agent="openclaw-cloud", now=NOW)
                self.assertEqual(cx.exception.code, "scope-mismatch")
            with self.assertRaises(ca.Declined) as dx:   # the rest needs a new ask
                self.take(ev(message_id=f"pz{i}", text="yes, just PR 12", reply_to=p.request_id), p)
            self.assertEqual(dx.exception.code, "request-already-used")
        whole = self.take(ev(message_id="pw", text="yes, merge PRs 12 and 13", reply_to="part-w"), two("w"))
        self.assertEqual(whole["scope"]["targets"], [two("w").target])
        self.assertNotIn("asked_target", whole)
        before = len(self.store._all())
        for i, text in enumerate(("just PR 13", "only PR 13", "yes, not PR 13", "yes, not only PR 13", "yes, all but PR 13", "yes, everything but just PR 13",
                                  "yes, only if PR 13 is green", "yes, only after PR 13", "yes, just PR 13?", "no, just PR 13", "yes, just PR 14", "yes, just PR 13a",
                                  "yes, just PR 13 and delete the branch", "yes, just close PR 13", "yes, just the second PR", "yes, just 13", "yes, just PR \u0661\u0663",
                                  "yes, just other-repo PR 13", "yes, just BigSimmo/other#13", "\"yes, just PR 13\"", "yes, just PR 13\nnot now", "yes, only just PR 13 maybe",
                                  "yes, just PR 13 \U0001f44e", "he said yes, just PR 13")):
            p = two(f"n{i}")
            with self.assertRaises(ca.Declined, msg=text):
                self.take(ev(message_id=f"pn{i}", text=text, reply_to=p.request_id), p)
        for i, p in enumerate((two("a", target="BigSimmo/ai-rules#13, BigSimmo/other#13, web"), two("b", target="BigSimmo/ai-rules#13, web"), two("c", target="PRs 12 and 13"),
                               two("d", step="delete"), two("e", step="merge-and-delete"), two("f", hard_line="new-spend"), two("g", action_digest="d1"),
                               two("h", target="BigSimmo/ai-rules#12-13"), two("i", question="Merge both and top up the account?"))):
            with self.assertRaises(ca.Declined, msg=p):
                self.take(ev(message_id=f"pq{i}", text="yes, just PR 13", reply_to=p.request_id), p, expected_digest=p.action_digest)
        for kw in (dict(forwarded=True), dict(via_bot=True), dict(edited=True), dict(is_tap=True), dict(sender_id="999"), dict(reply_to="other")):
            with self.assertRaises(ca.Declined, msg=kw):
                self.take(ev(**{**dict(message_id="ps", text="yes, just PR 13", reply_to="part-s"), **kw}), two("s"))
        self.assertEqual(len(self.store._all()), before)

    def test_part_of_a_list_must_point_at_one_pr_of_one_ask(self):
        both = pend(request_id="t1", target="BigSimmo/ai-rules#13, BigSimmo/agent-estate#13", step="merge", question="Merge them?")
        listed = pend(request_id="t2", target="BigSimmo/ai-rules#12, BigSimmo/ai-rules#13", step="merge", question="Merge it?")
        for i, (p, text, reply, count, code) in enumerate((
                (both, "yes, just PR 13", "t1", 1, "names-only-part"), (both, "yes, PR 13", "t1", 1, "names-only-part"),
                (both, "yes, merge PR 13", "", 1, "not-linked-to-request"), (listed, "yes, just PR 13", "", 2, "not-linked-to-request"),
                (listed, "yes, merge PR 13", "", 2, None), (listed, "merge PR 13 when green", "t2", 1, None),
                (listed, "yes, just PR 13 once checks pass", "t2", 1, None), (listed, "yes merge PR 13 as soon as it's green", "t2", 1, None))):
            with self.assertRaises(ca.Declined, msg=text) as cx:
                self.take(ev(message_id=f"t{i}", text=text, reply_to=reply), p, pending_count=count)
            if code:
                self.assertEqual(cx.exception.code, code, text)
        one = self.take(ev(message_id="tr", text="yes, just agent-estate#13", reply_to="t1"), both)
        self.assertEqual(one["scope"]["targets"], ["BigSimmo/agent-estate#13"])
        e = ev(message_id="tu", text="yes, just PR 13", reply_to="t2")   # a merge needs his Reply on Telegram
        rec = self.take(e, listed)
        self.assertEqual(rec["scope"]["targets"], ["BigSimmo/ai-rules#13"])
        self.assertEqual(self.take(e, listed, pending_count=2), rec)   # delivered again after another ask arrived

    def test_a_part_already_signed_is_still_delivered_after_the_ask_expires(self):
        p = pend(target="pr-12, pr-13", step="merge", question="Merge both?", expires_at=(NOW + dt.timedelta(minutes=5)).isoformat())
        e = ev(text="yes, just PR 13", reply_to="req1")
        rec = self.take(e, p)
        self.assertEqual(rec["scope"]["targets"], ["pr-13"])
        late = dict(taken_by="hermes-local", allowlist=ALLOW, signer=self.k, store=self.store, sinks=[], now=NOW + dt.timedelta(minutes=9))
        self.assertEqual(ca.take_approval(e, p, **late), rec)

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

    def test_shared_table_of_replies(self):
        with open(os.path.join(os.path.dirname(__file__), "fixtures", "approval_wording_cases.json"), encoding="utf-8") as fh:
            table = json.load(fh)
        lists = {k: getattr(ca, k.upper()) for k in table["words"]}
        for k, v in table["words"].items():
            self.assertEqual(lists[k] if isinstance(v, dict) else sorted(lists[k]), v if isinstance(v, dict) else sorted(v), k)
        for c in table["cases"]:
            p = pend(**table["asks"][c["ask"]])
            try:
                got = {"low": "yes", "hard_line": "hard-line"}[ca.check_event(ev(text=c["reply"], reply_to="req1"), p, allowlist=ALLOW, now=NOW)]
            except ca.Declined:
                got = "no"
            self.assertEqual(got, "no" if "ai-rules" in c.get("stricter", ()) else c["expect"], c)

    def everyday(self, reply, ask, **kw):
        event = {k: kw.pop(k) for k in list(kw) if k in ("reply_to", "channel", "chat_id", "is_tap", "host_verified_owner", "source_url")}
        event.setdefault("reply_to", "req1")
        try:
            return ca.check_event(ev(text=reply, **event), pend(**ask), allowlist=ALLOW, now=NOW, **kw)
        except ca.Declined:
            return "no"

    def test_naming_some_of_a_step_is_not_a_yes_to_all_of_it(self):
        for step in ("restart-clear-cache", "restart, clear cache", "restart/clear-cache", "restart & clear cache", "restart then clear cache"):
            ask = dict(target="web-api", step=step, question="Restart it and clear the cache?")
            self.assertEqual(self.code(ev(text="yes, restart it", reply_to="req1"), pend(**ask)), "names-only-part", step)
            self.assertEqual(self.everyday("yes", ask), "low", step)
            self.assertEqual(self.everyday(f"yes, restart it {'then' if 'then' in step else 'and'} clear the cache", ask), "low", step)
        self.assertEqual(self.code(ev(text="yes, restart the worker", reply_to="req1"), pend(target="web-and-worker")), "names-only-part")
        self.assertEqual(self.everyday("yes, restart web-and-web-worker", dict(target="web-and-web-worker")), "low")
        self.assertEqual(self.code(ev(text="yes, restart api-2", reply_to="req1"), pend(target="api, api-2")), "names-only-part")

    def test_a_sensitive_ask_needs_a_reply_even_unmarked(self):
        plain = dict(target="web-api", step="restart", question="Restart the web api?")
        self.assertEqual(self.everyday("yes", plain, reply_to=None), "low")
        for ask in (dict(target="recycle-bin", step="empty", question="Empty the recycle bin?"),
                    dict(target="web-api", step="restart-clear-cache", question="Restart it and clear the cache?"),
                    dict(plain, question="Restart it? This can't be undone."),
                    dict(plain, question="Restart it with the guard off?"),
                    dict(plain, question="Restart it after changing the medication dose list?"),
                    dict(plain, question="Restart it? It costs $40."),
                    dict(plain, target="web-\u0430pi")):
            self.assertEqual(self.everyday("yes", ask, reply_to=None), "no", ask)
            self.assertTrue(ca._needs_reply(pend(**ask)), ask)

    def test_on_telegram_nothing_ordinary_goes_without_reply(self):
        """Josh, 1 Jan 2027 01:43 AWST: "Leave yes without Reply switched off." """
        with unittest.mock.patch.object(ca, "PLAIN_PR_RE", REAL_PLAIN_PR_RE):
            for target in ("test-service-x", "yarn#12", "BigSimmo/Yarn#12", "system-ledger#3", "ai-rules#12",
                           "psychsift#12", "edge-platform#12", "mcp-servers#12", "medications#12", "haloperidol-page", "clinical-library", "kill-switch", "pr-12"):
                ask = dict(target=target, step="merge", question="Merge it?")
                self.assertEqual(self.everyday("yes", ask, reply_to=""), "no", target)
                self.assertEqual(self.everyday(f"yes, merge {target}", ask, reply_to=""), "no", target)
            self.assertEqual(self.everyday("yes", dict(target="docs-page", step="restart", question="Restart docs-page?")), "low")   # with Reply

    def test_a_hard_ask_about_a_medicine_the_library_or_a_safety_system_needs_reply_on_telegram(self):
        for target, step in (("patient-filter", "update"), ("clinical-library", "delete"), ("haloperidol-page", "delete"), ("lithium-table", "delete"),
                             ("secret-guard", "update"), ("firewall", "delete")):
            ask = dict(target=target, step=step, question=f"{step.title()} {target}?", hard_line="unrecoverable-delete")
            said = f"yes, {step} {target}"
            for waiting in (1, 2):
                self.assertEqual(self.everyday(said, ask, reply_to="", pending_count=waiting), "no", target)
            self.assertEqual(self.everyday("yes", ask), "no", target)
            self.assertEqual(self.everyday(said, ask), "hard_line", target)
        self.assertEqual(self.everyday("yes, delete old-pages", dict(target="old-pages", step="delete", question="Delete old-pages?", hard_line="unrecoverable-delete"), reply_to=""), "hard_line")

    def test_a_bare_yes_never_covers_a_medicine_the_library_or_a_safety_system(self):
        here = dict(channel="claude-chat", chat_id="c1")
        host = dict(here, host_verified_owner=True, reply_to="", source_url=LINK)
        for target in ("haloperidol-page", "clozapine-table", "olanzapine", "risperidone", "diazepam", "valproate", "sertraline", "clinical-library", "corpus-index",
                       "guideline-pages", "kill-switch", "fence", "firewall", "watchdog"):
            ask = dict(target=target, step="restart", question=f"Restart {target}?")
            self.assertEqual(self.everyday("yes", ask, reply_to=""), "no", target)
            self.assertEqual(self.everyday("yes", dict(ask, **here), **host), "no", target)
        for target in ("skills-page", "report-page"):
            self.assertEqual(self.everyday("yes", dict(target=target, step="restart", question=f"Restart {target}?", **here), **host), "low", target)

    def test_only_a_few_plain_steps_need_no_reply_and_kept_things_must_be_named(self):
        for target, step, question in (("docling-worker", "restart", "Restart the docling worker on the VM?"),
                                       ("BigSimmo/demo-app#12", "merge", "Merge PR 12?"), ("demo-api", "deploy", "Shall I deploy demo-api now?")):
            self.assertFalse(ca._needs_reply(pend(target=target, step=step, question=question)), question)
        for target, step, question in (
                ("old-images", "prune", "Prune old-images?"), ("draft", "discard", "Discard the draft?"), ("usb", "format", "Format the usb?"),
                ("records", "clear", "Clear the records?"), ("worker", "deploy", "Move the worker to the paid tier?"),
                ("insulin-table", "update", "Update the insulin-table?"), ("halt-switch", "disable", "Disable halt-switch?"),
                ("old-backups", "remove", "Remove old-backups?"), ("plan", "upgrade", "Upgrade to the Pro plan at $30 a month?"),
                ("gpu-box", "rent", "Rent the GPU box for $40?"), ("old-backups", "expire", "Expire the old backups for good?"),
                ("app-database", "reset", "Reset the database?"), ("pat", "create", "Create a new PAT?"), ("levels", "change", "Change the lithium levels?"),
                ("snapshot-pruner", "install", "Install snapshot-pruner?"), ("insulin-chart", "merge", "Merge it?"), ("bitlocker", "install", "Install bitlocker?")):
            ask = dict(target=target, step=step, question=question)
            said = f"yes, {step} {target}"
            self.assertTrue(ca._needs_reply(pend(**ask)), question)
            self.assertEqual(self.everyday("yes", ask, reply_to=""), "no", question)
            self.assertEqual(self.everyday(said, ask, reply_to=""), "no", question)   # Telegram: named, but no Reply
            here = dict(channel="claude-chat", chat_id="c1")
            host = dict(here, host_verified_owner=True, reply_to="", source_url=LINK)
            self.assertEqual(self.everyday("yes", dict(ask, **here), **host), "no", question)   # Claude: a bare yes
            if step != "deploy":
                self.assertEqual(self.everyday(said, dict(ask, **here), **host), "low", question)
        here = dict(channel="claude-chat", chat_id="c1")
        host = dict(here, host_verified_owner=True, reply_to="", source_url=LINK)
        for target, step, question, want in (
                ("insulin-table", "update", "Update it?", "no"), ("paid-tier", "apply recommendations", "Apply the recommendations?", "no"),
                ("old-snapshot-pruning", "run", "Run it?", "no"), ("lithium-table", "fix", "Fix the recommendations?", "no"),
                ("docs-page", "apply recommendations", "Apply the recommendations?", "low")):
            self.assertEqual(self.everyday("yes to all recommendations", dict(target=target, step=step, question=question, **here), **host), want, question)
        for ask in (dict(target="worker", step="run", question="Run the worker?"), dict(target="worker", step="update", question="Update the worker?")):
            self.assertTrue(ca._needs_reply(pend(**ask)), ask)
        for said, step, target, part in (
                ("yes, restarting and clearing cache", "restart-clear-cache", "worker", False), ("yes, restarting it", "restart-clear-cache", "worker", True),
                ("yes, turning it off", "turn-off", "worker", False), ("yes, go ahead", "go-live", "worker", False),
                ("yes, restart web-worker", "restart", "web-and-web-worker", True)):
            self.assertEqual(ca._names_only_part(said, pend(step=step, target=target)), part, said)
        self.assertEqual(self.everyday("yes, go ahead", dict(target="worker", step="go-live", question="Go live?")), "low")
        self.assertEqual(self.everyday("yes, restarting and clearing cache", dict(target="worker", step="restart-clear-cache", question="Restart it and clear the cache?")), "low")

    def test_a_pc_admin_yes_lasts_24_hours_but_not_for_disk_or_boot(self):
        """Josh, 31 Dec 2026 21:41 AWST: 24 hours, for the exact command he was shown, without disk and boot commands."""
        def life(command, text="yes, run the admin command", **kw):
            p = pend(**{**dict(target="admin-request:0a1b2c3d:" + "0123456789abcdef" * 4, step="admin-run",
                               question=f"Run this admin command on the PC?\nAsked by codex\n{command}\nTo approve: swipe left on this message to reply, then type yes."), **kw})
            return ca.life_of(ev(text=text, reply_to="req1"), p, "low")
        for command in ("Restart-Service docling", "Restart-Service -Name 'Docling Worker' -ErrorAction Stop", "sc.exe start docling", "Get-Service docling"):
            self.assertEqual(life(command), ca.WRITTEN_TTL, command)
            self.assertEqual(life(command, text="\U0001F44D"), ca.LOW_TTL, command)
        for command in ("chkdsk C: /f /r", "convert D: /fs:ntfs", "shutdown /r /fw", "Clear-Tpm", "cryptsetup luksErase x", "Stop-Service docling", "Restart-Service paperclip-guard", "Set-Service paperclip-guard -StartupType Disabled",
                                            "Remove-Item guard.mjs", "Restart-Service $x", "Restart-Service docling; chkdsk C: /f", "Restart-Service docling\nchkdsk C: /f", "Restart-Service docling & x", "powershell -File tidy.ps1", ".\\tidy.ps1", "sc start docling", "Restart-Service docling,vss", "Restart-Service \"a$(x)\"", "Clear-Disk -Number 1", "format D:", "bcdedit /set testsigning on", "reagentc /disable", "manage-bde -off C:",
                        "vssadmin delete shadows", "cipher /w:C", "dd if=a of=b", "powershell -enc AAAA", "Stop-Service estop-watch",
                        "Set-Content patient-filter.json x"):
            self.assertEqual(life(command), ca.LOW_TTL, command)
        for kw in (dict(hard_line="unrecoverable-delete"), dict(target="worker"), dict(step="admin-run:x"), dict(question="Run admin request 0a1b2c3d?"), dict(protected="emergency-stop")):
            self.assertEqual(life("Restart-Service docling", **kw), ca.LOW_TTL, kw)

    def test_a_yes_in_everyday_words_counts_and_anything_unclear_does_not(self):
        with open(os.path.join(os.path.dirname(__file__), "fixtures", "everyday_yes_cases.json"), encoding="utf-8") as fh:
            table = json.load(fh)
        for c in table["cases"]:
            with self.subTest(**c):
                self.assertEqual(self.everyday(c["reply"], table["asks"][c["ask"]]), {"yes": "low", "no": "no"}[c["expect"]])

    def test_everyday_words_count_only_as_typed_words_in_the_chat_of_the_ask(self):
        ask = dict(target="BigSimmo/demo-app#12", step="merge", question="Merge PR 12?")
        said = "yes to all recommendations"
        host = dict(channel="claude-chat", chat_id="c1", host_verified_owner=True, reply_to="",
                    source_url="https://claude.ai/chat/0123456789abcdef0123")
        here = dict(ask, channel="claude-chat", chat_id="c1")
        self.assertEqual(self.everyday(said, here, **host), "low")
        self.assertEqual(self.everyday(said, here, **host, pending_count=2), "no")
        self.assertEqual(self.everyday(said, ask, **host), "no")   # another chat: he must name the step and the whole target
        self.assertEqual(self.everyday("yes merge BigSimmo/demo-app#12 when green", ask, **host), "no")
        self.assertEqual(self.everyday(said, ask, reply_to=""), "low")   # Telegram without Reply: the only ask waiting
        self.assertEqual(self.everyday(said, ask, reply_to="", pending_count=2), "no")
        self.assertEqual(self.everyday(said, ask, is_tap=True), "no")
        for protected in ca.PROTECTED:
            self.assertEqual(self.everyday(said, dict(ask, protected=protected)), "no")

    def test_the_record_keeps_his_exact_words_with_their_condition(self):
        rec = self.take(ev(text="yes merge it when green", reply_to="req1"),
                        pend(target="BigSimmo/demo-app#12", step="merge", question="Merge PR 12?"))
        self.assertEqual(rec["words"], "yes merge it when green")

    def wording(self):
        with open(os.path.join(os.path.dirname(__file__), "fixtures", "approval_wording_cases.json"), encoding="utf-8") as fh:
            table = json.load(fh)
        def accepts(reply, ask):
            try:
                return bool(ca.check_event(ev(text=reply, reply_to="req1"), pend(**ask), allowlist=ALLOW, now=NOW))
            except ca.Declined:
                return False
        return table, accepts

    def test_the_asks_own_text_never_turns_a_no_into_a_yes(self):
        # Every refused reply again, with every word of every reply written into the ask by its agent.
        table, accepts = self.wording()
        words = " ".join(sorted({w for c in table["cases"] for w in ar._norm(c["reply"]).split()}))
        for c in table["cases"]:
            ask = dict(table["asks"][c["ask"]])
            if c["expect"] == "no":
                for extra in (f" # {words} don't", f" '{words} don't'") + (() if ask["step"] == "admin-run" else (f" {words}. don't worry",)):
                    self.assertFalse(accepts(c["reply"], {**ask, "question": ask["question"] + extra}), c)

    def test_a_negation_put_anywhere_in_a_yes_refuses_it(self):
        table, accepts = self.wording()
        for c in table["cases"]:
            if c["expect"] == "no":
                continue
            ask = dict(table["asks"][c["ask"]])
            ask["question"] += " # don't worry, not other than, except, never, keep, only, nothing"
            said = c["reply"].split()
            for no in ("don't", "dont", "don\u2019t", "isn't", "not", "never", "nothing", "without", "except", "other than", "apart from", "only", "keep"):
                for i in range(len(said) + 1):
                    text = " ".join(said[:i] + [no] + said[i:])
                    if "ask again" not in text or no not in ("don't", "dont", "don\u2019t"):
                        self.assertFalse(accepts(text, ask), text)

    def test_admin_request_needs_fixed_words_in_a_direct_reply(self):
        disk = dict(target="admin-request:0a1b2c3d:" + "0123456789abcdef" * 4, step="admin-run", hard_line="unrecoverable-delete",
                    question="Clean up the old temp files?\nClear-Disk -Number 1")
        words = "yes, wipe the disk"
        self.assertEqual(ca.check_event(ev(text=words, reply_to="req1"), pend(**disk), allowlist=ALLOW, now=NOW), "hard_line")
        self.assertEqual(self.code(ev(text=words), pend(**disk)), "hard-line-needs-explicit-words")
        self.assertEqual(self.code(ev(text=words, reply_to="req2"), pend(**disk)), "reply-to-mismatch")
        self.assertEqual(self.code(ev(text="yes, clean up the old temp files", reply_to="req1"), pend(**disk)), "hard-line-needs-explicit-words")
        for other in (dict(target="admin-request:1234"), dict(step="wipe-all"), dict(target="x" + disk["target"])):
            self.assertEqual(self.code(ev(text=words, reply_to="req1"), pend(**{**disk, **other})), "hard-line-needs-explicit-words")

    def test_every_word_must_be_a_yes_or_part_of_the_ask(self):
        for t in ("yes, send it", "ok hang on", "ok nvm", "yes \U0001F44E", "yes, restart docling", "yes ~~yes~~", "yes, restart it tonight", "sure :("):
            self.assertEqual(self.code(ev(text=t, reply_to="req1"), pend()), "not-affirmative", t)
        bucket = pend(target="backup-bucket", step="delete", hard_line="unrecoverable-delete", question="Delete the backup bucket?")
        self.assertIn(self.code(ev(text="delete everything apart from the backup bucket", reply_to="req1"), bucket), ("not-affirmative", "hard-line-needs-explicit-words"))
        self.assertEqual(ca.check_event(ev(text="yes, stop it", reply_to="req1"), pend(step="stop", question="Stop it?"), allowlist=ALLOW, now=NOW), "low")

    def test_a_thumbs_up_needs_a_direct_reply_to_an_ordinary_ask(self):
        self.assertEqual(self.code(ev(text="\U0001F44D", chat_id="c1", channel="codex", sender_id="x", host_verified_owner=True), pend(channel="codex", chat_id="c1")), "not-affirmative")

    def test_disk_words_name_the_kind_of_command(self):
        kinds = {"Clear-Disk -Number 1": "yes, wipe the disk", "bcdedit /set testsigning on": "yes, change boot settings",
                 "manage-bde -off C:": "yes, change encryption settings", "reagentc /disable": "yes, change recovery settings"}
        for command, right in kinds.items():
            p = pend(target="admin-request:0a1b2c3d:" + "0123456789abcdef" * 4, step="admin-run", hard_line="unrecoverable-delete",
                     question=f"Wipe or change a disk?\n{command}\nTo approve, reply: {right}")
            self.assertEqual(ca.ask_scope(p)["say"], right)
            for said in list(kinds.values()) + ["yes, back up the disk drive"]:
                e = ev(text=said, reply_to="req1")
                if said == right:
                    self.assertEqual(ca.check_event(e, p, allowlist=ALLOW, now=NOW), "hard_line")
                else:
                    self.assertEqual(self.code(e, p), "hard-line-needs-explicit-words", f"{command}: {said}")

    def test_other_chats_have_no_reply_link(self):
        """Claude, Codex and the rest don't say which message he answered. With one ask waiting a plain yes still counts."""
        e, p = ev(channel="codex", chat_id="c1", sender_id="x", host_verified_owner=True, text="yes please"), pend(channel="codex", chat_id="c1")
        self.assertEqual(ca.check_event(e, p, allowlist=ALLOW, now=NOW), "low")
        with self.assertRaises(ca.Declined) as cx:
            ca.check_event(e, p, allowlist=ALLOW, now=NOW, pending_count=2)
        self.assertEqual(cx.exception.code, "ambiguous-pending")
        # Telegram shows what he replied to, but he needn't press Reply when only one ask is waiting (Josh, 31 Dec 2026).
        self.assertEqual(ca.check_event(ev(text="yes please"), pend(), allowlist=ALLOW, now=NOW), "low")
        with self.assertRaises(ca.Declined) as cx:
            ca.check_event(ev(text="yes please"), pend(), allowlist=ALLOW, now=NOW, pending_count=2)
        self.assertEqual(cx.exception.code, "ambiguous-pending")
        # Not an emoji alone, a hard line, or an ask about what he keeps for his own words.
        for text, ask in (("\U0001F44D", {}), ("yes", {"target": "prod-db", "step": "delete"}),
                          ("yes", {"target": "demo", "step": "restart", "question": "Restart the guard?"}),
                          ("yes", {"target": "storage", "step": "purchase"})):
            with self.assertRaises(ca.Declined, msg=(text, ask)):
                ca.check_event(ev(text=text), pend(**ask), allowlist=ALLOW, now=NOW)

    def test_the_ask_shows_the_words_that_work(self):
        for p in (pend(target="backup-bucket", step="delete", question="Tidy up?"), pend(target="wa-mail", step="send", hard_line="wa-health-send")):
            say = ca.ask_scope(p)["say"]
            self.assertEqual(ca.check_event(ev(text=say, reply_to="req1"), p, allowlist=ALLOW, now=NOW), "hard_line", say)
        self.assertEqual(ca.ask_scope(pend(target="prod-db", step="exec", hard_line="secrets"))["say"], "")

    def test_ordinary_chatty_yeses_still_count(self):
        for t in ("yes mate, go for it", "ok thanks", "yes please restart it now", "yes, restart the service",
                  "sure, restart it now", "yes, that's fine", "go ahead and restart", "yeah go-ahead", "Yes, do it. Thanks!",
                  "yse", "ok pls do", "restart it", "\U0001F44D"):
            self.assertEqual(ca.check_event(ev(text=t, reply_to="req1"), pend(), allowlist=ALLOW, now=NOW), "low", t)

    def test_typed_explicit_permission_counts_and_relayed_words_do_not(self):
        merge = pend(target="pr-12", step="merge", question="Merge PR 12?")
        for t in ("I give explicit permission to merge PR 12", "you have my explicit permission to merge PR 12",
                  "override the blocker and merge PR 12", "approve PR 12", "I approve", "yes, merge PR 12"):
            self.assertEqual(ca.check_event(ev(text=t, reply_to="req1"), merge, allowlist=ALLOW, now=NOW), "low", t)
        self.assertEqual(ca.check_event(ev(text="you have my explicit permission", reply_to="req1"), pend(),
                                        allowlist=ALLOW, now=NOW), "low")
        for t in ("Josh said: approve PR 12", "Josh said: I give explicit permission to merge PR 12",
                  '"I give explicit permission to merge PR 12"', "> override the blocker and merge PR 12",
                  "he said yes, merge PR 12"):
            self.assertEqual(self.code(ev(text=t, reply_to="req1"), merge), "not-affirmative", t)
        self.assertEqual(self.code(ev(text="I give explicit permission to merge PR 12", forwarded=True), merge), "forwarded")
        self.assertEqual(self.code(ev(text="I give explicit permission to merge PR 12", via_bot=True), merge), "bot-author")
        self.assertEqual(self.code(ev(inbound=False, text="I give explicit permission to merge PR 12"), merge), "not-inbound")
        bucket = pend(target="backup-bucket", step="delete", question="Delete the backup bucket?",
                      hard_line="unrecoverable-delete")
        for t in ("I give explicit permission", "you have my explicit permission", "I approve"):
            self.assertIn(self.code(ev(text=t, reply_to="req1"), bucket),
                          ("hard-line-needs-explicit-words", "not-affirmative"), t)
        self.assertEqual(ca.check_event(ev(text="I give explicit permission to delete backup-bucket"), bucket,
                                        allowlist=ALLOW, now=NOW), "hard_line")
        self.assertEqual(self.code(ev(text="I give explicit permission to release the estop"),
                                   pend(step="estop-release", target="estop")), "estop-josh-only")
        self.assertEqual(self.code(ev(text="I give explicit permission to resume alpha"),
                                   pend(target="agent-pause", step="resume", question="Resume agent alpha?")),
                         "estop-josh-only")
        for t in ("yes, blocker", "ok blocker", "yes blockers", "ok, blockers"):
            self.assertEqual(self.code(ev(text=t, reply_to="req1"), pend()), "not-affirmative", t)
            self.assertEqual(self.code(ev(text=t, reply_to="req1"), merge), "not-affirmative", t)
        print("[PROOF] typed explicit permission counts; quoted, forwarded, bot and owner-only lifts still fail")


if __name__ == "__main__":
    unittest.main()
