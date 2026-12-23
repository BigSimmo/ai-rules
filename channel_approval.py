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

import datetime as dt
import hashlib
import json
import os
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Callable, Optional

import approval_record as ar

AWST = dt.timezone(dt.timedelta(hours=8))
LOW_TTL = dt.timedelta(hours=1)
HARD_TTL = dt.timedelta(minutes=30)
CHANNELS = ("claude-chat", "telegram", "codex", "dot", "hermes-cloud-chat", "openclaw-chat", "grok-chat", "antigravity-chat")

# Both run on ar._norm() text (NFKC/NFKD, casefolded, punctuation collapsed), so a curly apostrophe (don\u2019t) or
# other punctuation cannot hide a negation. "n t" catches every contraction: don't, won't, can't, shouldn't...
BARE_YES_RE = re.compile(r"^(?:yes|yep|yeah|y|ok|okay|sure)$")
YES_RE = re.compile(r"^(?:(?:i )?approve[ds]?|yes|yep|yeah|y|ok|okay|go ahead|go|do it|proceed|confirmed?|sure|please do"
                    r"|please (?:merge|approve|go ahead|proceed))\b")
SAFE_IDIOM_RE = re.compile(r"\bno need to ask(?: me)? again\b|\bdon t need to ask(?: me)? again\b")
NO_RE = re.compile(r"\b(no|nope|nah|not|dont|wont|cant|\w+n t|do not|never|stop|wait|hold|cancel|decline|reject|later"
                   r"|maybe|unsure|undo)\b")
# Words that turn a yes into its opposite ("yes, keep the backup bucket" answering "delete it?"). One counts as plain
# wording only when the asked target or step itself uses it (step "keep-logs"). The question is not enough: "Delete it or
# keep it?" names both. A refused answer just means the agent asks again.
CONTRARY_RE = re.compile(r"\b(abort|aborts|aborted|aborting|nothing|none|neither|nor|cannot|refuse|avoid|skip|keep|keeping|kept"
                         r"|leave|retain|preserve|except|without|instead|veto|vetoed|forget|scratch|deny|denies|denied"
                         r"|disregard|nevermind|revoke|retract|halt)\b")
# Read on the raw text, because _norm() drops them: thumbs-down and other "no" emoji, and sarcasm markers.
NEG_EMOJI_RE = re.compile("[\U0001F44E\U0001F645\u274C\u274E\u2716\U0001F6D1\u26D4\U0001F6AB\u270B\U0001F621\U0001F620"
                          "\U0001F92C\U0001F644\U0001F612\U0001F928]")
SARCASM_RE = re.compile(r"(?<!\S)/s(?![\w/])|\byeah,?\s+right\b|\byea,?\s+right\b", re.I)
CONDITIONAL_RE = re.compile(r"\b(if|once|when|unless|assuming|provided|pending|after|until|but not|not yet)\b")
QUESTION_LEAD_RE = re.compile(r"^(?:should|shall|could|would|can|may|is|are|do|does|did|will|what|which|when|where|why|how)\b")
QUOTE_RE = re.compile(
    r"^\s*(?:>|\"|\u201c|'|\u2018)"
    r"|\b(?:josh|he|she|they|owner|agent|user)\s+(?:said|wrote|replied|approved|quoted)\b"
    r"|\"[^\"]{2,}\"|\u201c[^\u201d]{2,}\u201d",
    re.I,
)
# PR references. The rule for this whole block is fail closed: whatever looks like it points at a PR, a repo or a link
# is either parsed exactly and compared with pending.target, or makes the reply ambiguous (refused).
PR_NUM_RE = re.compile(r"\bpr[\s#-]*(\d+)\b", re.I)
# A link-like run: has a scheme, starts www., or is host.tld/path. Markdown/autolink delimiters end it.
LINK_RE = re.compile(r"(?:[a-z][a-z0-9+.-]*://|www\.|(?<![\w.-])[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}/)[^\s<>()\[\]{}\"'`|,]*", re.I)
# The only link shape accepted: a github.com PR (or issue number) page.
PR_URL_RE = re.compile(r"(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+)/(?:pull|issues)/(\d+)"
                       r"(?:[/?#][A-Za-z0-9._/?#=&+-]*)?", re.I)
REPO_PR_RE = re.compile(r"(?<![A-Za-z0-9._/#-])(?:([A-Za-z0-9._-]+)/)?([A-Za-z0-9._-]+)#(\d+)(?![A-Za-z0-9_])", re.I)
_PR_WORD = r"(?:prs?|pull[\s-]*requests?|pulls?|issues?)"
# "PR 12", "PR #12", "pull request number 12", "PRs 12 and 13", "#12".
KEYWORD_PR_RE = re.compile(rf"(?:\b{_PR_WORD}(?![A-Za-z])[\s#:.-]*(?:(?:number|num|no\.?)[\s#]*)?|#)\d+(?![A-Za-z0-9_])"
                           r"(?:\s*(?:,|/|&|\+|\band\b|\bor\b)\s*#?\d+(?![A-Za-z0-9_]))*", re.I)
SLASH_RE = re.compile(r"(?<![A-Za-z0-9._/-])[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+")
# A hyphenated or underscored name right before a reference reads as a repo name ("other-repo PR 12").
REPO_NAME_BEFORE_RE = re.compile(rf"(?<![A-Za-z0-9._/-])([A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)+)[\s:]+(?=#\d|{_PR_WORD}(?![A-Za-z]))", re.I)
VAGUE_PR_RE = re.compile(rf"\b(?:other|another|different|next|previous|second)\s+{_PR_WORD}\b|\b{_PR_WORD}\s+(?:number\s+)?"
                         r"(?:zero|one\b(?!\s+(?:is|now))|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|"
                         r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)\b", re.I)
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
    expires_at: str = ""
    action_digest: str = ""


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


def _is_question(raw_text: str, norm_text: str) -> bool:
    if "?" in (raw_text or ""):
        return True
    if re.match(r"^do it\b", norm_text):
        return False
    return bool(QUESTION_LEAD_RE.match(norm_text))


def _is_bare(text: str) -> bool:
    t = (text or "").strip()
    if not t or "?" in t or QUOTE_RE.search(t):
        return False
    return bool(BARE_YES_RE.fullmatch(ar._norm(t)))


def _mixed_script(text: str) -> bool:
    """True when any word mixes Latin letters with look-alike letters of another script (a Cyrillic "о" in "dо")."""
    for word in re.findall(r"\w+", unicodedata.normalize("NFKC", text or "")):
        latin = other = False
        for ch in word:
            if ch.isalpha():
                if unicodedata.name(ch, "").startswith("LATIN"):
                    latin = True
                else:
                    other = True
        if latin and other:
            return True
    return False


def _non_ascii_letters(text: str) -> bool:
    """True when, after NFKC, any letter is outside ASCII (hard lines accept plain ASCII words only)."""
    return any(ch.isalpha() and not ch.isascii() for ch in unicodedata.normalize("NFKC", text or ""))


def _affirmative(text: str, action: str = "") -> bool:
    """`action` is the asked target and step; see CONTRARY_RE."""
    t = (text or "").strip()
    n = ar._norm(t)
    if not n or len(t) > 400 or _is_question(t, n) or QUOTE_RE.search(t):
        return False
    if _mixed_script(t) or NEG_EMOJI_RE.search(t) or SARCASM_RE.search(t):
        return False
    cleaned = " ".join(SAFE_IDIOM_RE.sub(" ", n).split())
    asked = set(ar._norm(action).split())
    return (bool(cleaned) and bool(YES_RE.match(cleaned)) and not NO_RE.search(cleaned)
            and not CONDITIONAL_RE.search(cleaned) and all(w in asked for w in CONTRARY_RE.findall(n)))


# Prompt filler that never names an action (so "yes please confirm" cannot pass as explicit words).
FILLER = frozenset("""please confirm confirmed this that these those want wants should would could with from your have
will okay sure approve approved approval about into them then than there here what which when ahead proceed just also
make need needs like right today thanks thank yes yeah agree agreed fine good great allow allowed you are
were been being does done doing able going happy request requested action step""".split())


def _pr_nums(text: str) -> set[str]:
    return {f"pr{m.group(1)}" for m in PR_NUM_RE.finditer(text or "")}


def _words(text: str) -> set[str]:
    base = {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) >= 4 and w not in FILLER}
    return base | _pr_nums(text)


def _clean(text: str) -> str:
    """Compatibility forms folded; invisible characters and markdown escapes/emphasis removed."""
    t = unicodedata.normalize("NFKC", text or "")
    t = "".join(c for c in t if unicodedata.category(c) != "Cf")
    return re.sub(r"\\(?=[#/_*.-])|\*+|~~|`", "", t)


def _pr_refs(text: str) -> tuple[list[tuple[Optional[str], Optional[str], int]], str, bool]:
    """(references as (owner, repo, number), the text left once they are cut out, ambiguous)."""
    refs: list[tuple[Optional[str], Optional[str], int]] = []
    ambiguous = False

    def link(m: re.Match) -> str:
        nonlocal ambiguous
        url = PR_URL_RE.fullmatch(m.group(0).rstrip(".;:!?_"))
        if url:
            refs.append((url.group(1).lower(), url.group(2).lower(), int(url.group(3))))
        else:
            ambiguous = True
        return " "

    def qualified(m: re.Match) -> str:
        owner, repo = m.group(1), m.group(2).lower()
        if owner is None and re.fullmatch(_PR_WORD, repo):
            return m.group(0)   # "PR#12" names no repo
        refs.append((owner.lower() if owner else None, repo, int(m.group(3))))
        return " "

    def numbered(m: re.Match) -> str:
        refs.extend((None, None, int(n)) for n in re.findall(r"\d+", m.group(0)))
        return " "

    rest = LINK_RE.sub(link, _clean(text))
    rest = REPO_PR_RE.sub(qualified, rest)
    ambiguous = ambiguous or bool(VAGUE_PR_RE.search(rest))
    rest = KEYWORD_PR_RE.sub(numbered, rest)
    ambiguous = ambiguous or bool(re.search(rf"(?:\b{_PR_WORD}(?![A-Za-z])[\s#:.-]*|#)\d", rest, re.I))   # "PR 12a"
    return refs, rest, ambiguous


def _explicit_target_conflict(text: str, pending: Pending) -> bool:
    """True when the message names any PR, repo or link that is not (or cannot be shown to be) pending.target."""
    said, rest, ambiguous = _pr_refs(text)
    if ambiguous:
        return True
    known = _pr_refs(pending.target)[0]
    for s_owner, s_repo, s_num in said:
        if not any(s_num == k_num
                   and (s_repo is None or s_repo == k_repo)
                   and (s_owner is None or s_owner == k_owner)
                   for k_owner, k_repo, k_num in known):
            return True
    if not said and not known:
        return False
    # Anything repo-shaped or number-shaped that was not parsed above must still agree with the target.
    repos = {f"{o}/{r}" for o, r, _ in known if o and r}
    if any(m.group(0).rstrip(".").lower() not in repos for m in SLASH_RE.finditer(rest)):
        return True
    names = {r for _, r, _ in known if r}
    if any(m.group(1).lower() not in names for m in REPO_NAME_BEFORE_RE.finditer(_clean(text))):
        return True
    allowed = {k_num for _, _, k_num in known}
    allowed.update(int(n) for n in re.findall(r"\d+", pending.step))
    return bool(known) and any(int(n) not in allowed for n in re.findall(r"\d+", rest))


# Placeholders and bare verbs that any request could carry: naming one identifies nothing.
_GENERIC_NAMES = frozenset({
    "hermes-exec", "exec-approval", "exec", "approval", "action", "step", "run", "merge", "deploy",
    "send", "delete", "push", "release", "publish",
})
# Step placeholders that name no concrete operation on a hard line (fail closed if used as the sole step).
_PLACEHOLDER_STEPS = frozenset({"hermes-exec", "exec-approval", "exec", "approval", "action", "step", "run"})
_PLACEHOLDER_STEP_TOKENS = frozenset({"hermes", "exec", "approval", "action", "step", "run"})


def _names_the_operation(text: str, pending: Pending) -> bool:
    """True only when typed words name the requested non-placeholder step outside PR refs and target phrases."""
    step_raw = str(pending.step or "").strip().lower()
    step_parts = re.findall(r"[a-z0-9]+", step_raw)
    if (not step_parts or "-".join(step_parts) in _PLACEHOLDER_STEPS
            or all(p in _PLACEHOLDER_STEP_TOKENS for p in step_parts)):
        return False
    _, rest, _ = _pr_refs(text)
    rem = " " + " ".join(re.findall(r"[a-z0-9]+", rest.lower())) + " "
    target_parts = re.findall(r"[a-z0-9]+", (pending.target or "").lower())
    if target_parts:
        phrase = f" {' '.join(target_parts)} "
        while phrase in rem:
            rem = rem.replace(phrase, " ")
    return set(step_parts) <= set(rem.split())


def _names_the_action(text: str, pending: Pending, *, allow_step_only: bool = True) -> bool:
    """True only when typed words identify this request: its PR number(s), its whole non-generic target,
    or (one request waiting, not a hard line) its non-generic step. Hard lines must also name the requested
    operation outside the target/PR ref. Question words never identify."""
    if not isinstance(text, str) or _explicit_target_conflict(text, pending):
        return False
    hard = bool(hard_line_of(pending))
    if hard and not _names_the_operation(text, pending):
        return False
    known = {n for _, _, n in _pr_refs(pending.target)[0]}
    if known and known <= {n for _, _, n in _pr_refs(text)[0]}:
        return True
    target = (pending.target or "").strip()
    if target and target.lower() not in _GENERIC_NAMES and _exact_target_re(target).search(_clean(text)):
        return True
    said = " " + " ".join(re.findall(r"[a-z0-9]+", text.lower())) + " "
    wholes = []
    if allow_step_only and not hard:
        wholes.append(pending.step)
    for whole in wholes:
        parts = re.findall(r"[a-z0-9]+", (whole or "").lower())
        if parts and str(whole).strip().lower() not in _GENERIC_NAMES and f" {' '.join(parts)} " in said:
            return True
    return False


def _exact_target_re(target: str) -> re.Pattern:
    """The whole target as typed: never a piece of a longer name such as ``prod-db-backup`` (as Hermes)."""
    body = r"\s+".join(re.escape(part) for part in target.split())
    # Delimited only by space or ordinary punctuation, so U+2011 and other look-alike joiners never split a name.
    return re.compile(rf"""(?<![^\s(\[<`'",:;!]){body}(?![./:]\w)(?![^\s,.!?:;)\]>`'"])""", re.IGNORECASE)


# A named recipient: a titled name ("Dr Smith") or an email address. One named in the reply must be one the request named.
_TITLES = {"dr": "dr", "doctor": "dr", "prof": "prof", "professor": "prof", "mr": "mr", "mrs": "mrs", "ms": "ms",
           "mx": "mx", "miss": "miss"}
RECIPIENT_RE = re.compile(r"\b(doctor|professor|dr|prof|mrs|mr|ms|mx|miss)\.?\s+([a-z][a-z'-]*)", re.I)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _recipients(text: str) -> set[str]:
    t = _clean(text).lower()
    out = {f"{_TITLES[m.group(1)]} {m.group(2)}" for m in RECIPIENT_RE.finditer(t)}
    return out | {m.group(0).rstrip(".") for m in EMAIL_RE.finditer(t)}


def _recipient_conflict(text: str, pending: Pending) -> bool:
    """True when the reply names a recipient the request did not ask about ("to Dr Jones" for "to Dr Smith?")."""
    return bool(_recipients(text) - _recipients(f"{pending.question} {pending.target}"))


_NO_ASK_AGAIN_RE = re.compile(r"\b(?:no need to|don['\u2019]?t need to) ask(?: me)? again\b", re.IGNORECASE)
_STRICT_FILLER = frozenset(
    "yes yeah yep yup y ok okay sure i approve approved confirm confirmed go ahead do it please proceed "
    "the a an this that these those it them for to of now".split()
)


def _is_plain_approval(text: str, pending: Pending, *, require_target: bool = False) -> bool:
    """Affirmation, operation and exact target, with nothing else of substance (ported from Hermes, every step).
    A named recipient is dropped only when it is the asked one."""
    rest = _NO_ASK_AGAIN_RE.sub(" ", _clean(text)).lower()
    target = (pending.target or "").strip()
    known = {n for _, _, n in _pr_refs(target)[0]}
    named = bool(target) and bool(_exact_target_re(target).search(rest))
    if named:
        rest = _exact_target_re(target).sub(" ", rest)
    if known and known <= {n for _, _, n in _pr_refs(rest)[0]}:
        named, rest = True, re.sub(r"<\s*>|\(\s*\)", " ", _pr_refs(rest)[1])
    if require_target and not named:
        return False
    # The question's own words are allowed only when repeated whole and in order.
    asked = re.findall(r"[a-z0-9]+", _exact_target_re(target).sub(" ", (pending.question or "").lower())) if target else \
        re.findall(r"[a-z0-9]+", (pending.question or "").lower())
    if len(asked) >= 2:
        rest = re.sub(r"(?<![\w-])" + r"\s+".join(asked) + r"(?![\w-])", " ", rest)
    allowed = _recipients(f"{pending.question} {target}")

    def recipient(m: re.Match) -> str:
        return " " if f"{_TITLES[m.group(2)]} {m.group(3)}" in allowed else m.group(0)

    rest = re.sub(r"\bto\s+((doctor|professor|dr|prof|mrs|mr|ms|mx|miss)\.?\s+([a-z][a-z'-]*))", recipient, rest)
    step = re.findall(r"[a-z0-9]+", (pending.step or "").lower())
    words = [w.strip(",.!:;") for w in rest.split()]
    return all(not w or w in _STRICT_FILLER or w in step or (len(step) > 1 and w == "-".join(step)) for w in words)


def check_event(ev: ChannelEvent, pending: Pending, *, allowlist: dict[str, set[str]],
                bot_ids: frozenset[str] = frozenset(), now: Optional[dt.datetime] = None,
                pending_count: int = 1, expected_digest: str = "") -> str:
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
    if pending.expires_at:
        try:
            exp = ar._t(pending.expires_at, "expires_at")
        except ar.Refused as e:
            raise Declined(e.code, "time")
        if now > exp:
            raise Declined("request-expired", "pending request expired")
    if (pending.action_digest or expected_digest) and pending.action_digest != expected_digest:
        raise Declined("request-changed", "action changed since request was asked")
    if (ar.ESTOP_RE.search(ev.text) or ar.owner_only(ev.text, pending.question, idents=(pending.target, pending.step))
            or pending.step == "estop-release"):
        raise Declined("estop-josh-only")
    hard = hard_line_of(pending)
    if hard and hard not in ar.HARD_LINES:
        raise Declined("unknown-hard-line", hard)
    if not _affirmative(ev.text, f"{pending.target} {pending.step}"):   # a tap counts only when its option label is itself a plain yes
        raise Declined("not-affirmative")
    if _explicit_target_conflict(ev.text, pending) or _recipient_conflict(ev.text, pending):
        raise Declined("target-mismatch", "message names a different request")
    if hard and _non_ascii_letters(ev.text):
        raise Declined("hard-line-needs-explicit-words", "a hard line accepts plain ASCII words only")
    if not _is_plain_approval(ev.text, pending, require_target=bool(hard)):
        raise Declined("hard-line-needs-explicit-words" if hard else "not-affirmative",
                       "only the affirmation, operation and exact target may be said")
    direct_reply = bool(ev.reply_to and ev.reply_to == pending.request_id)
    named = _names_the_action(ev.text, pending, allow_step_only=(pending_count == 1 and not hard))
    if ev.is_tap and hard:
        raise Declined("hard-line-needs-typed-words", "a tap never counts for a hard line")
    if hard and not named:
        raise Declined("hard-line-needs-explicit-words", "a hard line must name the exact operation and target")
    if pending_count > 1 and not direct_reply and not named:
        raise Declined("ambiguous-pending", "multiple requests waiting; reply directly or name the request")
    if _is_bare(ev.text) and not direct_reply:
        raise Declined("bare-without-reply", "bare ok/yes/sure requires a direct reply link")
    if not direct_reply and not named:
        raise Declined("not-linked-to-request", "reply directly to or name the request")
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

    def has_request(self, request_id: str) -> bool:
        return bool(request_id) and any(r.get("request_id") == request_id for r in self._all())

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


def take_approval(ev: ChannelEvent, pending: Pending, *, taken_by: str, allowlist: dict[str, set[str]],
                  signer, store: RecordStore, sinks: "list[Callable[[dict], None]] | dict[str, Callable[[dict], None]]",
                  key_id: str = "k1", bot_ids: frozenset[str] = frozenset(),
                  now: Optional[dt.datetime] = None, pending_count: int = 1,
                  expected_digest: str = "") -> dict[str, Any]:
    """The one call an agent makes when the owner replies. Returns the signed record (new or the existing one).

    `taken_by` is the agent in the chat; it can equal `pending.asked_by` (he answers the agent that asked), but it
    never supplies the words: they come from `ev`. `sinks` write the record to Paperclip and the hub."""
    if taken_by not in ar.AGENTS:
        raise Declined("unknown-agent", taken_by)
    risk = check_event(ev, pending, allowlist=allowlist, bot_ids=bot_ids, now=now,
                       pending_count=pending_count, expected_digest=expected_digest)
    now = now or dt.datetime.now(dt.timezone.utc)
    rec_id = "ch-" + hashlib.sha256(f"{ev.channel}|{ev.chat_id}|{ev.message_id}".encode()).hexdigest()[:20]
    named = sinks if isinstance(sinks, dict) else {f"sink{i}": f for i, f in enumerate(sinks)}
    existing = store.find(rec_id)
    if existing:
        _deliver(existing, named, store)   # same signed record, only the sinks that never got it
        return existing
    if store.has_request(pending.request_id):
        raise Declined("request-already-used", "one yes per request")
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
    _deliver(rec, named, store)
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
