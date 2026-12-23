"""F210 phase 2 (JOSA-993): take the owner's approval in ANY chat he is using, Telegram included.

One intake for every agent and every channel. It turns a verified owner message into ONE signed record
(`approval_record.issue`), written to Paperclip and the hub; every agent then honours it via `approval_record.verify`.
No per-bot paths. No ids, hosts or keys in this repo: the owner allowlist is read from a config file at run time.

Accepted only when ALL hold:
  1. sender is the owner's verified account: Telegram = numeric user id on the config allowlist (never a chat or
     display name); other channels = the host's own verified-owner flag;
  2. the message is inbound, written by him, not forwarded, not from a bot, in his private chat;
  3. it answers a request the agent asked in that same chat, sent after the request was asked;
  4. it is an affirmative and not a negation; a hard line needs explicit typed words that name the action
     (a tap, a bare "yes" or a thumbs-up never counts); a tap counts only if its option is an affirmative;
     ESTOP release and resuming a paused agent are never relayable (any field, any wording).
An agent can never approve its own request: it has no way to supply words, only an inbound `ChannelEvent`.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import re
from dataclasses import dataclass
from typing import Any, Callable, Optional

import approval_record as ar

AWST = dt.timezone(dt.timedelta(hours=8))
LOW_TTL = dt.timedelta(hours=1)
HARD_TTL = dt.timedelta(minutes=30)
CHANNELS = ("claude-chat", "telegram", "codex", "dot", "hermes-cloud-chat", "openclaw-chat", "grok-chat", "antigravity-chat")

# Both run on ar._norm() text (NFKC/NFKD, casefolded, punctuation collapsed), so a curly apostrophe (don\u2019t) or
# other punctuation cannot hide a negation. "n t" catches every contraction: don't, won't, can't, shouldn't...
YES_RE = re.compile(r"^(yes|yep|yeah|y|ok|okay|approve[ds]?|approved|go ahead|go|do it|proceed|confirmed?|sure|please do)\b")
NO_RE = re.compile(r"\b(no|nope|nah|not|dont|wont|cant|\w+n t|do not|never|stop|wait|hold|cancel|decline|reject|later"
                   r"|maybe|unsure|undo)\b")
# Words that turn a yes into its opposite ("yes, keep the backup bucket" answering "delete it?"). One counts as plain
# wording only when the asked target or step itself uses it (step "keep-logs"). The question is not enough: "Delete it or
# keep it?" names both. A refused answer just means the agent asks again.
CONTRARY_RE = re.compile(r"\b(abort|nothing|none|neither|nor|cannot|refuse|avoid|skip|keep|leave|retain|preserve|except"
                         r"|without|instead)\b")
# Second signal for hard lines, besides the agent's own classifier (either one is enough to demand typed words).
HARD_HINTS = (
    ("clinical-signoff", re.compile(r"sign.?off|clinical (note|letter|report)", re.I)),
    ("wa-health-send", re.compile(r"wa.?health.*(send|reply|forward)|(send|reply|forward).*wa.?health", re.I)),
    ("patient-data", re.compile(r"patient|umrn|\bmrn\b", re.I)),
    ("secrets", re.compile(r"secret|api.?key|password|token(?!s? count)", re.I)),
    ("new-spend", re.compile(r"spend|billing|top.?up|purchase|subscribe", re.I)),
    ("unrecoverable-delete", re.compile(r"\bdrop\b|truncate|purge|delete (the )?(service|volume|database|bucket|project|repo|backup)", re.I)),
)


class Declined(ar.Refused):
    """Channel intake refused the message (subclass of Refused so one handler covers both layers)."""


@dataclass(frozen=True)
class ChannelEvent:
    """What the channel adapter received. Built ONLY from the platform's inbound payload, never from agent text."""
    channel: str
    chat_id: str
    chat_type: str            # "private" required
    sender_id: str            # numeric platform user id as a string
    message_id: str
    text: str
    sent_at: str              # ISO8601 with timezone, from the platform
    inbound: bool = True
    forwarded: bool = False   # forward_origin / forward_from / "fwd" marker
    via_bot: bool = False     # sender is a bot, or message was sent via a bot
    is_tap: bool = False      # button / callback / card tap rather than typed text
    reply_to: str = ""        # pending request id this message replies to, if the platform says so
    host_verified_owner: bool = False   # non-Telegram channels: host attests the account is the owner's
    edited: bool = False


@dataclass(frozen=True)
class Pending:
    """A request an agent asked of the owner in one chat."""
    request_id: str
    channel: str
    chat_id: str
    asked_at: str
    target: str
    step: str
    question: str
    asked_by: str             # agent that asked; may also be the agent taking the answer
    hard_line: Optional[str] = None


def load_allowlist(path: str) -> dict[str, set[str]]:
    """{"telegram": ["<numeric id>", ...]} from a config file outside the repo. Missing or malformed = refuse all."""
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return {}
    out: dict[str, set[str]] = {}
    for ch, ids in (raw or {}).items():
        if isinstance(ids, list):
            out[ch] = {str(i) for i in ids if re.fullmatch(r"\d{3,20}", str(i))}
    return out


def awst(t: dt.datetime) -> str:
    return t.astimezone(AWST).strftime("%Y-%m-%d %H:%M AWST")


def hard_line_of(pending: Pending) -> Optional[str]:
    if pending.hard_line:
        return pending.hard_line
    text = f"{pending.target} {pending.step} {pending.question}"
    for name, rx in HARD_HINTS:
        if rx.search(text):
            return name
    return None


def _affirmative(text: str, action: str = "") -> bool:
    """`action` is the asked target and step; see CONTRARY_RE."""
    t = (text or "").strip()
    n = ar._norm(t)
    asked = set(ar._norm(action).split())
    return (bool(n) and len(t) <= 400 and bool(YES_RE.match(n)) and not NO_RE.search(n)
            and all(w in asked for w in CONTRARY_RE.findall(n)))


# Prompt filler that never names an action (so "yes please confirm" cannot pass as explicit words).
FILLER = frozenset("""please confirm confirmed this that these those want wants should would could with from your have
will okay sure approve approved approval about into them then than there here what which when ahead proceed just also
make need needs like right today thanks thank yes yeah agree agreed fine good great allow allowed you are
were been being does done doing able going happy request requested action step""".split())


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) >= 4 and w not in FILLER}


def _names_the_action(text: str, pending: Pending) -> bool:
    """Typed words must name the action: the whole target or step, or two distinct content words of the question."""
    said = _words(text)
    for whole in (pending.target, pending.step):
        parts = _words(whole)
        if parts and parts <= said:
            return True
    return len(_words(pending.question) & said) >= 2


def check_event(ev: ChannelEvent, pending: Pending, *, allowlist: dict[str, set[str]],
                bot_ids: frozenset[str] = frozenset(), now: Optional[dt.datetime] = None) -> str:
    """Return the risk class ('low'|'hard_line') or raise Declined. Pure function; no side effects."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if ev.channel not in CHANNELS:
        raise Declined("unknown-channel", ev.channel)
    if not ev.inbound:
        raise Declined("not-inbound", "agent-authored text is never an approval")
    if ev.forwarded:
        raise Declined("forwarded", "a forwarded message is not his approval")
    if ev.via_bot or ev.sender_id in bot_ids:
        raise Declined("bot-author")
    if ev.edited:
        raise Declined("edited", "an edited message is not accepted; he sends a fresh one")
    if ev.chat_type != "private":
        raise Declined("not-private-chat", "only his own private chat with the agent counts, on every channel")
    if ev.channel == "telegram":
        if not re.fullmatch(r"\d{3,20}", ev.sender_id or "") or ev.sender_id not in allowlist.get("telegram", set()):
            raise Declined("sender-not-allowlisted")
        if ev.chat_id != ev.sender_id:
            raise Declined("not-private-chat")
    elif not ev.host_verified_owner:
        raise Declined("sender-not-verified")
    if (ev.channel, ev.chat_id) != (pending.channel, pending.chat_id):
        raise Declined("wrong-chat", "answer must come in the chat where it was asked")
    if ev.reply_to and ev.reply_to != pending.request_id:
        raise Declined("reply-to-mismatch")
    try:
        sent, asked = ar._t(ev.sent_at, "sent_at"), ar._t(pending.asked_at, "asked_at")
    except ar.Refused as e:
        raise Declined(e.code, "time")
    if sent < asked:
        raise Declined("before-request", "message predates the request")
    if sent > now + ar.SKEW:
        raise Declined("bad-time", "sent in the future")
    if (ar.ESTOP_RE.search(ev.text) or ar.owner_only(ev.text, pending.question, idents=(pending.target, pending.step))
            or pending.step == "estop-release"):
        raise Declined("estop-josh-only")
    hard = hard_line_of(pending)
    if hard and hard not in ar.HARD_LINES:
        raise Declined("unknown-hard-line", hard)
    if not _affirmative(ev.text, f"{pending.target} {pending.step}"):   # a tap counts only when its option label is itself a plain yes
        raise Declined("not-affirmative")
    if ev.is_tap and hard:
        raise Declined("hard-line-needs-typed-words", "a tap never counts for a hard line")
    if hard and not _names_the_action(ev.text, pending):
        raise Declined("hard-line-needs-explicit-words", "a hard line must name the action")
    return "hard_line" if hard else "low"


class RecordStore:
    """Append-only JSONL of issued records; the idempotency key is the channel message, so one message = one record."""

    def __init__(self, path: str):
        self.path = path

    def _all(self) -> list[dict]:
        if not os.path.exists(self.path):
            return []
        with open(self.path, encoding="utf-8") as fh:
            return [json.loads(x) for x in fh if x.strip()]

    def find(self, rec_id: str) -> Optional[dict]:
        return next((r for r in self._all() if r["id"] == rec_id), None)

    def add(self, rec: dict) -> None:
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    @property
    def _dpath(self) -> str:
        return self.path + ".delivered"

    def delivered(self, rec_id: str) -> set[str]:
        """Sinks that already hold this record (receipts are append-only: one line per rec_id|sink)."""
        if not os.path.exists(self._dpath):
            return set()
        with open(self._dpath, encoding="utf-8") as fh:
            return {x.strip().split("|", 1)[1] for x in fh if x.startswith(rec_id + "|")}

    def mark_delivered(self, rec_id: str, sink: str) -> None:
        with open(self._dpath, "a", encoding="utf-8") as fh:
            fh.write(f"{rec_id}|{sink}\n")


class DeliveryFailed(Exception):
    """One or more sinks did not take the record. The signed record is kept; retry delivers only the missing sinks."""

    def __init__(self, record: dict, failed: dict[str, str]):
        super().__init__(f"delivery failed for {sorted(failed)}")
        self.record, self.failed = record, failed


_DEFAULT_DECISION_LOG: Optional[ar.DecisionLog] = None


def _get_default_decision_log() -> Optional[ar.DecisionLog]:
    global _DEFAULT_DECISION_LOG
    try:
        want = ar.default_decision_log_path()
        if _DEFAULT_DECISION_LOG is None or _DEFAULT_DECISION_LOG.path != want:
            _DEFAULT_DECISION_LOG = ar.DecisionLog(want)
        return _DEFAULT_DECISION_LOG
    except Exception as exc:  # noqa: BLE001 - e.g. no home directory; the approval must still proceed
        ar.logger.warning("approval decision log unavailable (err=%s)", type(exc).__name__)
        return None


def _genuine(rec: dict, signer) -> bool:
    """True only for a record signed with this signer's key."""
    try:
        signer.public_key().verify(base64.b64decode(rec["sig"], validate=True), ar.canonical(rec))
        return True
    except Exception:  # noqa: BLE001 - forged, damaged, or signed with another key: never logged
        return False


def _stored_approvals(store: RecordStore, signer) -> "list[tuple[dict[str, Any], Callable[[], bool]]]":
    """Each signed approval as decision-log fields plus a signature check, for `DecisionLog.rebuild_missing`."""
    def genuine(rec: dict) -> bool:
        return _genuine(rec, signer)

    return [({"request_id": rec.get("request_id"),
              "action": f"{rec['scope']['targets'][0]}:{rec['scope']['steps'][0]}",
              "decision": "yes", "decider": "josh", "channel": rec.get("channel"), "recorded_by": rec.get("taken_by"),
              "at": ar._t(rec["issued_at"], "issued_at")}, lambda rec=rec: genuine(rec)) for rec in store._all()]


def _log_decision(log: Optional[ar.DecisionLog], store: RecordStore, signer, **fields: Any) -> None:
    """Best-effort side record. The signed RecordStore entry is the approval; a log fault or stall is reported (error
    type only, never its text) and must not block, change or invent a decision."""
    def write() -> None:
        target = log if log is not None else _get_default_decision_log()
        if target is None:
            return
        try:   # first, rows a process that exited mid-write never logged
            target.rebuild_missing(os.path.abspath(store.path), lambda: _stored_approvals(store, signer))
        except Exception as exc:  # noqa: BLE001 - tried again at the next decision; this row must still be written
            ar.logger.warning("approval decision log not checked against the signed store (err=%s)", type(exc).__name__)
        target.record(**fields)

    ar.write_decision_bounded(write)


def take_approval(ev: ChannelEvent, pending: Pending, *, taken_by: str, allowlist: dict[str, set[str]],
                  signer, store: RecordStore, sinks: "list[Callable[[dict], None]] | dict[str, Callable[[dict], None]]",
                  key_id: str = "k1", bot_ids: frozenset[str] = frozenset(),
                  now: Optional[dt.datetime] = None,
                  decision_log: Optional[ar.DecisionLog] = None) -> dict[str, Any]:
    """The one call an agent makes when the owner replies. Returns the signed record (new or the existing one).

    `taken_by` is the agent in the chat; it can equal `pending.asked_by` (he answers the agent that asked), but it
    never supplies the words: they come from `ev`. `sinks` write the record to Paperclip and the hub."""
    if taken_by not in ar.AGENTS:
        raise Declined("unknown-agent", taken_by)
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        risk = check_event(ev, pending, allowlist=allowlist, bot_ids=bot_ids, now=now)
    except Declined as exc:
        is_owner = (
            (ev.channel == "telegram" and ev.sender_id in allowlist.get("telegram", set()))
            or (ev.channel != "telegram" and ev.host_verified_owner)
        )
        owner_said_no = (
            is_owner
            and ev.inbound
            and not ev.forwarded
            and not ev.via_bot
            and not ev.edited
            and exc.code == "not-affirmative"
            and bool(NO_RE.search(ar._norm(ev.text)))
        )
        _log_decision(
            decision_log,
            store,
            signer,
            request_id=pending.request_id,
            action=f"{pending.target}:{pending.step}",
            decision="no",
            decider="josh" if owner_said_no else "system",
            channel=ev.channel if ev.channel in CHANNELS else "unknown",
            recorded_by=taken_by,
            at=now,
        )
        raise
    rec_id = "ch-" + hashlib.sha256(f"{ev.channel}|{ev.chat_id}|{ev.message_id}".encode()).hexdigest()[:20]
    named = sinks if isinstance(sinks, dict) else {f"sink{i}": f for i, f in enumerate(sinks)}
    existing = store.find(rec_id)
    if existing:
        try:
            _deliver(existing, named, store)   # same signed record, only the sinks that never got it
        finally:   # logged after delivery, and also when delivery raises
            # Only a genuinely signed record is logged, and every field comes from that record: a replay under
            # another pending must never borrow its action, request id, channel or taker.
            if _genuine(existing, signer):
                try:
                    fields = dict(request_id=existing.get("request_id") or "",
                                  action=f"{existing['scope']['targets'][0]}:{existing['scope']['steps'][0]}",
                                  channel=existing.get("channel") or "", recorded_by=existing.get("taken_by") or "")
                except Exception as exc:  # noqa: BLE001 - malformed stored scope: nothing to log
                    ar.logger.warning("approval decision log skipped a malformed replay (err=%s)", type(exc).__name__)
                else:
                    _log_decision(decision_log, store, signer, decision="yes", decider="josh", at=now, **fields)
            else:
                ar.logger.warning("approval decision log skipped a replay whose signature does not verify")
        return existing
    sent = ar._t(ev.sent_at, "sent_at")
    ttl = HARD_TTL if risk == "hard_line" else LOW_TTL
    kind = "card" if ev.is_tap else "typed"
    rec = ar.issue(
        signer, rec_id=rec_id, kind=kind, claude_msg_id="", said_at=sent.isoformat(),
        issued_at=now.isoformat(), expires_at=(now + ttl).isoformat(), targets=[pending.target],
        steps=[pending.step], risk=risk, key_id=key_id,
        words=ev.text if kind == "typed" else "",
        card={"id": f"tap-{pending.request_id}", "question": pending.question, "option": ev.text or "tap"} if kind == "card" else None,
        extra={"channel": ev.channel, "chat": f"{ev.channel}:private", "msg_ref": f"{ev.channel}:{ev.message_id}",
               "request_id": pending.request_id, "taken_by": taken_by, "asked_by": pending.asked_by,
               "said_at_awst": awst(sent), "expires_at_awst": awst(now + ttl), "question": pending.question})
    store.add(rec)
    try:
        _deliver(rec, named, store)
    finally:   # logged after delivery, and also when delivery raises
        _log_decision(
            decision_log,
            store,
            signer,
            request_id=pending.request_id,
            action=f"{pending.target}:{pending.step}",
            decision="yes",
            decider="josh",
            channel=ev.channel,
            recorded_by=taken_by,
            at=now,
        )
    return rec


def _deliver(rec: dict, named: dict[str, Callable[[dict], None]], store: RecordStore) -> None:
    done, failed = store.delivered(rec["id"]), {}
    for name, sink in named.items():
        if name in done:
            continue
        try:
            sink(rec)
            store.mark_delivered(rec["id"], name)
        except Exception as e:  # noqa: BLE001 - keep delivering to the other sinks
            failed[name] = type(e).__name__
    if failed:
        raise DeliveryFailed(rec, failed)


# ---- X2: plain yes applies a bundle; hub signs it, auto-undo stays, a failed apply retries without asking again ----

def apply_with_undo(apply: Callable[[], None], healthy: Callable[[], bool], undo: Callable[[], None],
                    *, retries: int = 1, log: Optional[Callable[[str], None]] = None) -> dict[str, Any]:
    """Apply, health-check, auto-undo on failure, retry automatically up to `retries` times. Never re-asks the owner."""
    say = log or (lambda m: None)
    attempts = 0
    while True:
        attempts += 1
        try:
            apply()
            ok = healthy()
        except Exception as e:  # noqa: BLE001 - any apply fault must trigger the undo
            say(f"apply fault: {type(e).__name__}")
            ok = False
        if ok:
            return {"ok": True, "attempts": attempts, "undone": False}
        undo()
        say(f"attempt {attempts} failed; undone")
        if attempts > retries:
            return {"ok": False, "attempts": attempts, "undone": True}


def ask_scope(pending: Pending) -> dict[str, Any]:
    """The line shown to the owner, so the record's scope is exactly what he saw."""
    return {"question": pending.question, "target": pending.target, "step": pending.step,
            "hard_line": hard_line_of(pending)}


if __name__ == "__main__":
    raise SystemExit("library; see test_channel_approval.py")
