"""F210 phase 2 (JOSA-993): take the owner's approval in ANY chat he is using, Telegram included.

One intake for every agent and every channel. It turns a verified owner message into ONE signed record
(`approval_record.issue`), written to Paperclip and the hub; every agent then honours it via `approval_record.verify`.
No per-bot paths. No ids, hosts or keys in this repo: the owner allowlist is read from a config file at run time.

Accepted only when ALL hold:
  1. sender is the owner's verified account: Telegram = numeric user id on the config allowlist (never a chat or
     display name); other channels = the host's own verified-owner flag;
  2. the message is inbound, written by him, not forwarded, not from a bot, in his private chat;
  3. it answers a request the agent asked, sent after the request was asked. In another of his own chats it must be typed and
     name the action in full, since the question was not in front of him there, and the record must hold a link to his message
     (see written_yes);
  4. it is a clear yes: no negation, every word a yes, a politeness or the ask's step or target, no question or quote; on Telegram
     it replies to the ask or names it. His own typed permission counts even when he does not say "approve" or "override",
     for example "I give explicit permission to merge PR 12" or "you have my explicit permission". In the chat where an ordinary
     ask was asked, everyday wording counts too, such as "yes merge it when green" (see EVERYDAY). A hard line needs typed
     words that name the step and the target, for example "yes, delete backup-bucket" (a disk command: "yes, wipe the disk",
     or the words that fit it); a tap, a bare "yes" or a thumbs-up never counts there. A tap counts only if its option is an
     affirmative; ESTOP release and resuming a paused agent are never relayable (any field, any wording).
An agent can never approve its own request: it has no way to supply words, only an inbound `ChannelEvent`.
"""
from __future__ import annotations

import base64
import copy
import datetime as dt
import hashlib
import json
import os
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any, Callable, Optional

import approval_record as ar

AWST = dt.timezone(dt.timedelta(hours=8))
LOW_TTL = dt.timedelta(hours=1)
HARD_TTL = dt.timedelta(minutes=30)
# His written yes counts for 24 hours from when he sent it, in any of his own chats, once it is recorded with a link to his
# message (Josh, 31 Dec 2026 20:23 AWST). That excludes the emergency stop and the patient filter: an ask that is marked or
# worded as either keeps the short life above and the same-chat rule, as do taps, emoji, emails, commands and a yes with no
# link. approval_record.MAX_TTL is the ceiling every agent enforces.
WRITTEN_TTL = ar.MAX_TTL
# Matched on the text with every space and sign removed, and wide on purpose: a match only means the earlier limits. It is a
# second line only: words can't catch every name, so an agent asking about either must also set Pending.protected.
STOP_OR_FILTER_RE = re.compile(r"stop|halt|brake|filter|mask|scrub|phi|patient|mrn|medicare|sensitive|uploadscan|guardproxy"
                               r"|memoryguard|redact|deidentif|anonymi|privacy")
PROTECTED = ("emergency-stop", "patient-filter")
# One particular chat, project or message, never a site's front page.
MESSAGE_LINK_RE = re.compile(r"(?!https://claude\.ai/code/project/[^#]*(?:\Z|#(?!cmsg_\w)))https://(?:claude\.ai/(?:chat|code|share)|chatgpt\.com/(?:(?:g/[\w-]{1,200}/)?c|share|codex))/"
                             r"(?:[\w-]{1,99}/){0,3}[\w-]{16,200}(?:[#?][^\s()<>]{0,200})?", re.A)
CHANNELS = ("claude-chat", "telegram", "codex", "dot", "hermes-cloud-chat", "openclaw-chat", "grok-chat", "antigravity-chat")
MAIL_QUESTION = "Send this exact email?"
ROUTINE_WA_MAIL_QUESTION = "Send this exact routine email to WA Health? Policy and access requests are excluded."

# What counts as a yes. An allow-list. First, any negation ("don't", "other than", "only") refuses it. Then the ask's step and
# target are taken out, never its free text (the agent wrote that), and EVERY word left must be on these lists.
# Anything else, and any other emoji, is not an approval, so he is asked again. Adding bad words
# to a block-list never ended ("ok hang on", "yes, delete everything apart from the backup bucket").
# The same rule and the same lists are in edge-platform src/notaryRules.ts and scripts/admin-broker/admin-core.mjs; the shared
# table fixtures/approval_wording_cases.json holds the lists and the replies, and each repo's tests compare them.
# Text is matched after ar._norm(), so "don\u2019t" reads "don t".
YES_PHRASES = tuple("""yes, yep, yeah, yup, yea, ok, okay, sure, sure thing, of course, absolutely, definitely, certainly,
by all means, go, go ahead, go for it, go on then, go with that, do it, do that, just do it, please do, make it so, let s
do it, lets do it, let s go, lets go, proceed, approve, approves, approved, i approve, i approved, i confirm, confirm,
confirmed, i agree, agreed, sounds good, sounds great, sounds fine, sounds good to me, looks good to me, lgtm, that s
fine, thats fine, that is fine, fine by me, fine with me, ok with me, ok by me, happy with that, i m happy with that, im
happy with that, i am happy with that, happy for you to, i m happy for you to, im happy for you to, good to go, yes to
that, yes to this, yes to it, you can, you may, thumbs up, that s ok, that s okay, that is ok, that is okay,
override, i override, override the blocker, override the blockers, i give explicit permission, i give you explicit permission, i give permission,
i give you permission, you have my explicit permission, you have my permission, explicit permission, permission granted,
i grant permission, i grant you permission, i grant explicit permission""".replace("\n", " ").split(", "))
FILLER_PHRASES = tuple("""thank you, thank you very much, thanks very much, thanks a lot, thanks so much, no worries, no
problem, no rush, no need to ask again, no need to ask me again, don t need to ask again, don t need to ask me again, don
t ask again, don t ask me again, dont ask again, dont ask me again, right now, right away, straight away, nice one, good
idea, good call, good stuff, that s the one, thats the one, that s right, that s correct, sounds perfect""".replace("\n", " ").split(", "))
FILLER_WORDS = frozenset("""please thanks ta cheers mate great good perfect excellent awesome brilliant nice cool lovely
fine now immediately asap then just actually oh ah it this that these those them recommended again""".split())
JOINING_WORDS = frozenset("""and to for on of in with at from""".split())
ARTICLES = frozenset("""a an the my our""".split())
PLAIN_THINGS = frozenset("""service server worker app bot job task container program file files folder bucket database
project repo command script message email mail reply""".split())
# Of those, the ones that are also steps: "reply" is only half of "reply-file".
ALSO_VERBS = frozenset("""file message email mail reply""".split())
NO_WORDS = frozenset("""no nope nah not dont wont cant cannot didnt doesnt shouldnt never stop wait hold hang cancel
decline reject refuse later maybe unsure undo abort nothing none neither nor avoid skip keep leave retain preserve except
without instead forget ignore disregard scrap disagree disapprove nevermind nvm wrong revoke withdraw isnt arent wasnt werent
hasnt havent hadnt wouldnt couldnt mustnt neednt aint""".split())
CONDITION_WORDS = frozenset("""if once when unless assuming provided pending after until before but only first apart
tomorrow tonight myself other others otherwise else than besides excluding exclude excludes minus barring rather unlike half rest
part partly some most few""".split())
# A negation that may itself be the ask's step ("Stop it?"), and the verbs of a shown command that he may repeat.
OPPOSITE_STEPS = frozenset("""stop cancel undo abort skip reject decline revoke withdraw keep hold leave retain""".split())
COMMAND_VERBS = frozenset("""restart start stop install uninstall update upgrade enable disable remove add copy move rename push
pull fetch merge deploy""".split())
NEGATIONS = NO_WORDS | CONDITION_WORDS
TYPOS = dict(x.replace("_", " ").split(":") for x in """yse:yes ues:yes yess:yes yees:yes yeh:yeah yeha:yeah yaeh:yeah
okey:ok oky:ok okya:ok k:ok kk:ok y:yes pls:please plz:please pleas:please plese:please pleae:please thx:thanks
thnx:thanks tks:thanks thnks:thanks thankyou:thanks aprove:approve approv:approve aprrove:approve aproved:approved
approvd:approved goahead:go_ahead ahed:ahead aheda:ahead procede:proceed proced:proceed confrim:confirm""".split())
ALL_PHRASES = sorted(YES_PHRASES + FILLER_PHRASES, key=lambda x: -len(x.split()))
# "Ok, don't. Ask again": the polite "don't ask again" counts only as written, with nothing between its words.
POLITE_NO_RE = re.compile(r"\b(?:" + "|".join(x.replace(" t ", "['\u2018\u2019]?t ").replace(" ", r"[^\S\n]+") for x in ALL_PHRASES
                                           if x.startswith(("no ", "don"))) + r")\b(?!\s+to\b)", re.I)
# Quoted text and comments in a command are the agent's words, not what it acts on.
COMMENT_RE = re.compile(r"\x22[^\x22\n]*\x22|\x27[^\x27\n]*\x27|<#.*?#>|#[^\n]*|(?:\brem\s|::)[^\n]*", re.I | re.S)
JOINED_RE = re.compile(r"\w+(?:[-_/:.#]\w+)+", re.A)
POLITE = FILLER_WORDS | JOINING_WORDS | {w for x in ALL_PHRASES for w in x.split()}
STRETCHED = ((re.compile(r"y+e+s+"), "yes"), (re.compile(r"y+e+a+h+"), "yeah"), (re.compile(r"y+e+p+"), "yep"), (re.compile(r"o+k+a*y*"), "ok"))
# "Turn on" never answers "turn off?". The words that carry the opposite are only joining words elsewhere ("on the server").
OPPOSITE_WORDS = (("on", "off"), ("in", "out"), ("up", "down"), ("to", "from"))
# A longer reply is never a plain yes, and reading one in full could hang the reader.
MAX_REPLY = 400
# His yes in everyday words (Josh, 31 Dec 2026 21:41 AWST): "yes merge it when green", "yes to all recommendations". Read by
# _everyday_yes only, for an ordinary ask answered in its own chat. Still an allow-list: the whole reply must be made of these
# pieces and nothing else. The same pieces are in edge-platform src/notaryRules.ts; both repos test them against
# fixtures/everyday_yes_cases.json.
EVERYDAY = {
    "assent": "yes|yep|yeah|yup|ok|okay|sure|absolutely|definitely|i approve|approved?|i agree|agreed|i confirm|confirmed?|sounds good|looks good|lgtm|go",
    "polite": "please|pls|thanks|thank you|cheers|ta|mate|great|perfect|fine|now|right now|right away|straight away|then",
    "all": "(?:all|both)(?: of)?(?: (?:it|this|these|those|them))?|the lot",
    "recommended": "(?:(?:all|both)(?: of)? )?(?:(?:the|your|these|those) )?recommend(?:ations?|ed (?:one|option)s?)"
                   "|(?:what|as) you recommend(?:ed)?|as recommended",
    "it": "(?:it|this|that|these|those|them)(?: all| both)?",
    # The only condition that counts, and only right after an action on a PR merge, which waits for its checks anyway.
    "green": "(?:when|once|after|as soon as) (?:(?:(?:it s|its|it is|they re|they are|everything s|everything is) )?(?:all )?green"
             "|(?:all )?(?:the )?(?:checks|tests|ci) (?:pass|passes|have passed|has passed|(?:are|is) (?:all )?green))",
}
# The only steps read this way, with the verbs he may use for each. Any other step, or one with more words, is not.
EVERYDAY_STEPS = {
    "merge": "merge land ship",
    "land": "merge land ship",
    "ship": "ship",
    "deploy": "deploy ship",
    "release": "release ship",
    "publish": "publish ship",
    "install": "install",
    "restart": "restart",
    "update": "update",
    "run": "run",
    "fix": "fix",
    "apply": "apply fix",
    "implement": "implement fix",
    "apply recommendations": "apply fix",
    "fix recommendations": "apply fix",
}
# An ask that mentions one of these keeps the stricter reader, which still takes a plain yes. Wide on purpose.
SENSITIVE_RE = re.compile(r"[$\u00a3\u20ac]|\b(?:buy|bought|pric|fees?\b|paid|pay|bill|charg|cost|spend|invoice|order(?:ing)?\b|plans?\b|dollar|aud\b|usd\b|dos(?:e|ing|age)|drug|treatment|diagnos|sign (?:in|on|up|off)|log (?:in|on)|sso\b|auth|access|role|key|token|cert|check(?:s|ing)? (?:optional|off)|rule|policy|public|shar(?:e|ing)|expos"
                          r"|loose|relax|weak|lower|ignor|skip|exempt|waiv|off\b|shut|kill|terminat|wip(?:e|ing)|eras|drop|purg|trash|reset|force|admin|mail)"
                          r"|purchas|subscri|billing|medic|guideline|prescri|clinic|patient|filter|guard|protect|signin|login|logon|permission|credential|secret|password|approv|bypass|overrid|disabl|deactivat|suspend|delet|remov|permanent|irreversib|destroy|truncat|overwrit|backup|back up|clean ?up")
MAX_EVERYDAY_WORDS = 20
UNSURE_RE = re.compile(r"\b(?:not sure|unsure|not certain|maybe|perhaps|no idea|don t know|dont know|don t think|don t understand)\b")
THUMBS = re.compile("[\U0001F44D\U0001F44C\u2705]")
FRIENDLY_SIGNS = re.compile("[\U0001F3FB-\U0001F3FF\U0001F64F\U0001F642\U0001F60A\U0001F389\u2018\u2019\u201c\u201d\u2010-\u2015\u2022\u00b7]")
FRIENDLY_YES = re.compile("[\U0001F44D\U0001F44C\u2705\U0001F64F\U0001F642\U0001F60A\U0001F389\U0001F3FB-\U0001F3FF\uFE0F]")
SAD_RE = re.compile(r"~~|(?<!\w)[:;]'?-?[(\[/|]")
QUOTE_RE = re.compile(
    r"^\s*(?:>|\"|\u201c|'|\u2018)"
    r"|\b(?:josh|he|she|they|owner|agent|user)\s+(?:said|wrote|replied|approved|quoted)\b"
    r"|\"[^\"]{2,}\"|\u201c[^\u201d]{2,}\u201d",
    re.I,
)
# PR references. The rule for this whole block is fail closed: whatever looks like it points at a PR, a repo or a link
# is either parsed exactly and compared with pending.target, or makes the reply ambiguous (refused).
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
# The admin helper's own requests. Their target is a long hash that nobody types, so for these the words are fixed here,
# never taken from the agent's text: "yes, wipe the disk", "yes, change boot settings", "yes, run the admin command".
HOME_OWNER = "bigsimmo"
PR_WORDS = frozenset({"pr", "pull", "request", "number"})
ADMIN_TARGET_RE = re.compile(r"admin-request:(?:[0-9a-f]{8}:)?[0-9a-f]{64}")
# A Hermes Cloud command: the step is a hash of the command, so he says "yes, run the command for JOSA-12".
# Deletes, spending, keys, clinical and patient matters, guards, stops and messages. Shared with edge-platform notaryRules.ts.
NEEDS_REPLY_RE = re.compile(
    r"\b(?:delet|purg|drop|wip(?:e|ing)|eras|empt(?:y|ie)|undone|destroy|spend|pay(?:s|ment|ing)?\b|buy|purchas|cost|billing|password|secret|"
    r"token|keys?\b|credential|clinical|patient|guards?\b|filter|estop|emergency|send|email|mail|publish|public\b)")
COMMAND_STEP_RE = re.compile(r"cmd:[0-9a-f]{64}")
# What a disk-class command does, and the words that name it. Boot, encryption and recovery wording counts only when every part
# of the command is that one kind of tool; anything mixed, unknown or odd needs the wipe wording.
DISK_KINDS = (
    ("boot", re.compile(r"bcdedit|bcdboot|bootsect|bootrec", re.I), "change changing edit editing", "boot"),
    ("encryption", re.compile(r"manage-bde|(?:enable|disable|suspend|resume|lock|unlock|clear|add|remove|backup)-bitlocker\w*", re.I),
     "change changing", "encryption bitlocker"),
    ("recovery", re.compile(r"reagentc|vssadmin|wbadmin|wmic\s+shadowcopy|restore-computer|(?:enable|disable)-computerrestore"
                            r"|remove-computerrestorepoint", re.I),
     "change changing", "recovery restore"),
)
WIPE_VERBS = "wipe wiping erase erasing format formatting clear clearing"
WIPE_THINGS = "disk disks drive drives partition partitions volume volumes"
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
    source_url: str = ""      # link to his message, from the host; without one a yes outside Telegram keeps the short life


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
    protected: str = ""       # one of PROTECTED when the ask touches either, whatever its wording says
    # The labels of the buttons that mean yes, set when the ask is made. Any other button of this ask is not an approval. Left
    # empty, a tap is read by its words alone: a plain yes, or "Approve once".
    approve_options: tuple[str, ...] = ()


def tap_mark(ev: "ChannelEvent", pending: "Pending") -> Optional[bool]:
    """What the ask itself says about the tapped button: True, False, or None when the ask marks none."""
    return ev.text in pending.approve_options if pending.approve_options else None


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
    # Step before target as well, so "target=backup-bucket step=delete" reads as "delete backup bucket".
    text = f"{pending.target} {pending.step} {pending.target} {pending.question}"
    for name, rx in HARD_HINTS:
        if rx.search(text) or rx.search(ar._norm(text)):
            return name
    return None


# Josh, 31 Dec 2026 21:41 AWST: "My yes to a PC admin command lasts 24 hours instead of 15 minutes, for the exact command I was
# shown, without disk and boot commands." An allowed list, because no list of bad words catches every disk or boot command: only
# starting, restarting or looking at one plainly named service, shown in the PC's own fixed layout. All else keeps the short life.
DAY_COMMAND_RE = re.compile(
    r"Run this admin command on the PC\?\n(?:Asked by [A-Za-z0-9 _.-]{1,60}\n)?"
    r"(?:(?:Start|Restart|Get)-Service(?: -Name)?|(?:sc|net)\.exe start) ([A-Za-z][A-Za-z0-9_-]{0,60}|\"[A-Za-z][A-Za-z0-9_ -]{0,60}\"|'[A-Za-z][A-Za-z0-9_ -]{0,60}')(?: -ErrorAction Stop)?"
    r"\nTo approve: swipe left on this message to reply, then type yes\.")
GUARD_NAME_RE = re.compile(r"guard|bitlocker|bde|vss|backup|recover|disk|boot|crypt|tpm|(?<!s)kill|fence|pii|defen|vds|wbengine|firewall|mpssvc|sense|antivirus|detector")


def _admin_step(pending: Pending) -> bool:
    return pending.step.split(":", 1)[0] == "admin-run"


def _short_life(pending: Pending) -> bool:
    """An ask whose yes keeps the short life: all that _short_rules names, but for the one exact admin command he was shown."""
    if not _admin_step(pending):
        return _short_rules(pending)
    shown = DAY_COMMAND_RE.fullmatch(pending.question)
    name = ar._norm(shown.group(1)).replace(" ", "") if shown else ""
    return (bool(pending.protected) or pending.step != "admin-run" or not ADMIN_TARGET_RE.fullmatch(pending.target) or not name
            or bool(hard_line_of(pending)) or bool(STOP_OR_FILTER_RE.search(name) or GUARD_NAME_RE.search(name)))


def _short_rules(pending: Pending) -> bool:
    """True for an ask the 24-hour, any-chat rule leaves out: the emergency stop, the patient filter, emails and commands."""
    text = re.sub(r"[^a-z0-9]", "", ar._norm(f"{pending.target} {pending.step} {pending.question}"))
    return (bool(pending.protected) or pending.step == "send-email" or _admin_step(pending) or bool(COMMAND_STEP_RE.fullmatch(pending.step))
            or hard_line_of(pending) in ("patient-data", "wa-health-send")
            or bool(STOP_OR_FILTER_RE.search(text)))


def message_link(ev: ChannelEvent) -> str:
    """Where his message can be found again: the message itself where the site gives each one an address (claude.ai projects),
    otherwise its chat. It helps someone look it up and proves nothing by itself. A private Telegram chat has no links, so there it is the message's number, kept
    with the agent whose chat it was. "" when the host gave nothing usable."""
    if ev.channel == "telegram":
        return f"telegram:{ev.message_id}" if re.fullmatch(r"[1-9]\d{0,18}", ev.message_id) else ""
    url = ev.source_url if isinstance(ev.source_url, str) and MESSAGE_LINK_RE.fullmatch(ev.source_url) else ""
    if url.startswith("https://claude.ai/code/project/") and url.rsplit("#", 1)[1].rsplit("/", 1)[-1] != ev.message_id:
        return ""   # the link of some other message, or no id to compare it with
    return url


def written_yes(ev: ChannelEvent, pending: Pending) -> bool:
    """Typed words, with a link, about something the 24-hour rule covers. In another chat they must also name it (check_event)."""
    if ev.is_tap or not re.search("[a-z]", ar._norm(ev.text)) or not message_link(ev) or _short_life(pending):
        return False
    # A thumbs-up beside only courtesy words is still an emoji yes: without it, his words must say yes by themselves.
    words = THUMBS.sub(" ", ev.text)
    return (words == ev.text or bool(_yes(words, pending.target, pending.step, pending.question, hard_line_of(pending)))
            or _everyday_yes(words, pending))


def life_of(ev: ChannelEvent, pending: Pending, risk: str) -> dt.timedelta:
    """How long the signed yes lasts."""
    if written_yes(ev, pending):
        return WRITTEN_TTL
    return HARD_TTL if risk == "hard_line" else LOW_TTL


def _forms(word: str) -> set[str]:
    """delete, deleting; send, sending; drop, dropping. Not "deleted": that says it is done."""
    return {word, word + "ing", re.sub("e$", "", word) + "ing", word + word[-1:] + "ing"}


def _command_of(question: str) -> str:
    """The command an admin ask shows: every line but the first, without the line that tells him what to type."""
    lines = (question or "").split("\n")
    return "\n".join(x for x in (lines[1:] or lines) if not x.startswith("To approve, reply"))


def disk_words(command: str) -> tuple[str, set[str], set[str]]:
    """(the words to show him, the verbs that count, the things that count) for a command that touches a disk."""
    parts = [x.strip() for x in re.split(r"[;&|\n]+", command) if x.strip()]
    for kind, tool, verbs, things in DISK_KINDS:
        only = re.compile(rf"(?:cmd(?:\.exe)?\s+/c\s+)?[\"']?(?:{tool.pattern})(?:\.exe)?(?=[\"'\s]|$)", re.I)
        if parts and not re.search(r"[(`>]", command) and all(only.match(x) for x in parts):
            v, t = set(verbs.split()), set(things.split())
            if kind == "recovery" and re.search(r"\bdelete\b|remove-", command, re.I):
                v |= {"delete", "deleting"}
                t |= set("shadow copy copies point points backup backups".split())
            if kind == "encryption" and re.search(r"-off\b|disable-", command, re.I):
                v |= {"disable", "disabling"}
            return f"yes, change {kind} settings", v, t | {"settings", "setting"}
    return "yes, wipe the disk", set(WIPE_VERBS.split()), set(WIPE_THINGS.split())


def _drives(text: str) -> str:
    """ "D:" and "-DriveLetter D" read as "drive d"."""
    return re.sub(r"\b([a-z]):", r" drive \1 ", re.sub(r"-driveletter[\s:'\"]+([a-z])\b", r" drive \1 ", (text or "").lower()))


def _said(text: str) -> str:
    """His words, tidied: known typos put right, a thumbs-up read as a word. "?" stands for a sign that is not on the list."""
    t = unicodedata.normalize("NFKC", text or "")
    t = FRIENDLY_SIGNS.sub(" ", THUMBS.sub(" thumbsup ", t.replace("\u2019", "'").replace("\u2018", "'")))
    folded = "".join(c for c in unicodedata.normalize("NFKD", t) if unicodedata.category(c) not in ("Cf", "Mn", "Me"))
    if re.search("[\u0334-\u0338\u20d0-\u20e2\u20e4-\u20f0]", unicodedata.normalize("NFKD", t)) or SAD_RE.search(folded) or any(ord(c) > 126 for c in folded):
        return "?"
    out = []
    for i, w in enumerate(ar._norm(folded).split()):
        w = next((plain for rx, plain in STRETCHED if rx.fullmatch(w)), w)
        out.append(TYPOS.get(w, w) if w not in ("y", "k") or i == 0 else w)
    return " ".join(out)


def _names_other_than_whole(line: str, target: str, steps: set[str]) -> bool:
    """He uses the target's words, but not as its whole name (already "@" in `line`), every name of a list, or "the service"."""
    refs, rest, _ = _pr_refs(target)
    things = {w for w in ar._norm(rest).split() if w not in JOINING_WORDS and w != "prref"} - steps
    if not things & set(line.split()):
        return False
    if refs:
        return True   # "deploy web" answering an ask about a PR and web
    names = [ar._norm(x) for x in re.split(r"[,;&+|\n]|\band\b", rest) if ar._norm(x)]
    if len(names) > 1:
        left = line
        for x in sorted(names, key=len, reverse=True):   # "api-2" before "api"
            if f" {x} " not in left:
                return True
            left = _swap(left, x, "@")
        return bool(things & set(left.split()))
    # Only a plain "the service" still means the whole of test-service-x.
    plain = re.findall(rf"(?<= )(?:the|this|that) ({'|'.join(sorted(PLAIN_THINGS))})(?= )", line)
    return bool(re.search(r"[/:\s]", target.strip())) or len(things & PLAIN_THINGS) > 1 or not things & set(line.split()) <= set(plain)


def _part_only(line: str, name: str, target: str, step: str, steps: set[str]) -> bool:
    """He names a part of the ask, or its opposite: "yes, just restart web" answering "restart web, worker"."""
    said, words = set(line.split()), ar._norm(step).split()
    if any(a in words and b in said - steps for x, y in OPPOSITE_WORDS for a, b in ((x, y), (y, x))):
        return True
    if _names_other_than_whole(line, target, steps):
        return True
    # The step's words in the step's order: "merge live into main" is not "merge main into live".
    at = [min(k for k, w in enumerate(line.split()) if w in _forms(x)) for x in dict.fromkeys(words) if _forms(x) & said]
    if at != sorted(at):
        return True
    # "stop it" answering "stop-and-delete": every word of the step, or none of them. "Send it" still answers "send-email".
    named = [w for w in words if w not in JOINING_WORDS]
    missed = [w for w in named if not _forms(w) & said]
    if not missed or len(missed) == len(named):
        return False
    two_steps = "and" in words or bool(re.search(r"[,;&+|/:>]", step)) or named[0] in ALSO_VERBS or named[0] in missed
    return any(two_steps or w not in PLAIN_THINGS | PR_WORDS for w in missed if w not in name.split() or two_steps)


def really_says_no(text: str, target: str = "", step: str = "") -> bool:
    """For the decision log: his no, and not a reply that only says he is unsure or asks something."""
    text = POLITE_NO_RE.sub(" ", text[:MAX_REPLY] if isinstance(text, str) else "")
    said = ar._norm(text)
    if re.match(r"(?:no|nope|nah|stop|cancel|don t|dont|do not)\b(?! (?:idea|know|think|understand)\b)", said):
        return True   # "no, maybe later"
    return says_no(text, target, step) and "?" not in text and not UNSURE_RE.search(said)


def says_no(text: str, target: str = "", step: str = "") -> bool:
    """He says no, wait or the opposite anywhere in it. Such a reply is an answer, so it is never asked again."""
    n = f" {ar._norm(text)} ".replace(f" {ar._norm(target)} ", " @ ")
    for x in FILLER_PHRASES:
        n = n.replace(f" {x} ", " ")
    return bool(re.search(r"\w+n t\b", n)) or bool(set(n.split()) & (NO_WORDS - set(ar._norm(step).split())))


def _swap(line: str, old: str, new: str) -> str:
    while f" {old} " in line:
        line = line.replace(f" {old} ", f" {new} ")
    return line


def _steps(step: str) -> set[str]:
    """The verbs he may repeat. A negation counts only as the step's own first word: "stop", never "do-not-restart"."""
    parts = ar._norm(step).split()
    return {f for i, w in enumerate(parts) if w not in NEGATIONS or (i == 0 and w in OPPOSITE_STEPS) for f in _forms(w)}


def _whole_name(target: str, text: str, line: str) -> str:
    """The target's name if he may use it. One holding a negation ("keep-logs") counts only as written, joined up."""
    name = ar._norm(target)
    if not set(name.split()) & NEGATIONS and not re.search(r"n t\b", name):
        return name
    if not JOINED_RE.fullmatch(target):
        return ""
    typed = len(re.findall(rf"(?<![\w/:#.-]){re.escape(target)}(?![\w/:#-])", text, re.I))
    return name if typed == _swap(line, name, "@").split().count("@") else ""


def _denies(text: str, name: str, steps: set[str]) -> bool:
    """A negation anywhere but in the whole target name, the step, or a fixed politeness such as "no worries"."""
    line = f" {_said(POLITE_NO_RE.sub(' ', text))} "
    line = _swap(line, name, "@") if name else line
    return bool(re.search(r"n t\b", line) or set(line.split()) & NEGATIONS - steps)


def _only_yes(text: str, steps: set[str], asked: set[str], *, hard: bool, names: tuple[str, ...], target: str = "",
              named: bool = False, question: str = "", step: str = "") -> str:
    """"yes" when every word is a yes, a politeness or the ask's step and target; "thumb" when only an emoji says yes; else "".
    `steps`/`asked`: the ask's verbs and other words. `names`: what a joined-up name must be part of. `target`: its whole name.
    `question`: the agent wrote it, so it lends only a plain noun beside the target's name ("the bucket keep-logs")."""
    said = _said(text)
    if "?" in said:
        return ""
    # A joined-up name must be the ask's own: "test-service-x-old" is something else.
    for x in re.findall(r"[^\W_]+(?:[-_/:.][^\W_]+)+", text):
        n = ar._norm(x)
        if not any(f" {n} " in f" {w} " for w in names) and not all(TYPOS.get(w, w) in POLITE for w in n.split()):
            return ""
    line = f" {said} "
    name = _whole_name(target, text, line)
    if _denies(text, name, steps):
        return ""
    if name and f" {name} " in line:
        line, named = _swap(line, name, "@"), True
        beside = _swap(f" {ar._norm(question)} ", name, "@")
        for x in (p for t in sorted(PLAIN_THINGS - steps) for p in (f"{t} @", f"@ {t}")):
            line = _swap(line, x, "@") if f" {x} " in beside else line
        # Which way round: "to prod" or "from prod" counts only where the question puts that word right before the name.
        his, asks = ({m for m in re.findall(r" (to|from)(?= (?:(?:a|an|the|my|our) )?@ )", x)} for x in (line, beside))
        if his - asks:
            return ""
    # "go ahead" is a yes to the whole of "go-live", not its first word.
    if step and _part_only(_swap(_swap(line, "go ahead", ","), "go for it", ","), name, target, step, steps):
        return ""
    stepped = bool(steps & set(line.split()))
    if target and not stepped:
        if named and set(name.split()) & NEGATIONS:
            return ""   # "yes, keep-logs"
        asked = asked & PR_WORDS if not named else asked
    for x in ALL_PHRASES:
        if x not in steps:
            line = _swap(line, x, "," if x in FILLER_PHRASES else ";")
    got = line.split()
    agreed = ";" in got
    first = next((w for w in got if w not in ("please", "just", "now", "then", ",", "@")), "")
    if not hard and first in steps - JOINING_WORDS and not first.endswith("ing") and first not in NO_WORDS:
        agreed = True   # "restart it" in answer to "Restart it?"
    for i, w in enumerate(got):
        after = next((x for x in got[i + 1:] if x not in ARTICLES), "")
        ours = after in ("@", "prref") or after in steps or after in asked
        if w in steps:
            # "yes, stop it" answers "Stop it?". A bare "yes, stop" could be either.
            if w in NO_WORDS | CONDITION_WORDS and not (agreed and (ours or after in ("it", "this", "that", "them"))):
                return ""
        elif w == "now" and i and got[i - 1] not in steps | asked | {";", ",", "@", "prref", "thumbsup", "it", "this", "that", "them", "please"}:
            return ""   # "yes, good now": it needs nothing any more
        elif w in asked or w in FILLER_WORDS or w in ("@", "prref", "thumbsup", ",", ";"):
            continue
        elif not (w in ARTICLES and ours or w in JOINING_WORDS and (ours or (w == "and" and after))):
            return ""
    return "yes" if agreed else "thumb" if "thumbsup" in got and not hard else ""


def _all_prs(text: str, target: str) -> bool:
    """He names every PR the ask is about, or none of them and nothing like one."""
    asked, rest, _ = _pr_refs(target)
    said, left, _ = _pr_refs(text)
    mixed = bool(set(ar._norm(rest).split()) - {"prref"} - JOINING_WORDS)
    if len(asked) == 1 and not mixed:
        return True   # a different number is refused by _explicit_target_conflict
    repos = {w for owner, repo, _ in asked for w in ar._norm(f"{owner or ''} {repo or ''}").split()}   # "merge psychsift", one of two
    if re.search(r"\d", left) or set(ar._norm(left).split()) & (PR_WORDS | repos - JOINING_WORDS) or (said and mixed):
        return False
    return not said or all(any(n == s_n and s_r in (None, repo) and s_o in (None, owner) for s_o, s_r, s_n in said) for owner, repo, n in asked)


def _yes(text: str, target: str = "", step: str = "", question: str = "", hard: Optional[str] = None) -> str:
    """Is this a clear yes to this ask? See _only_yes."""
    raw = (text or "").strip()
    if not raw or len(raw) > MAX_REPLY or "?" in raw or QUOTE_RE.search(raw) or SAD_RE.search(raw):
        return ""
    if step == "admin-run" and ADMIN_TARGET_RE.fullmatch(target):
        return _yes_to_command(raw, _command_of(question), hard == "unrecoverable-delete", bool(hard))
    known, rest, name = {n for _, _, n in _pr_refs(target)[0]}, _pr_refs(raw)[1], ar._norm(target)
    if known and not _all_prs(raw, target):
        return ""   # "yes, just PR 13" answering an ask about two
    if COMMAND_STEP_RE.fullmatch(step):   # the step is a hash, so he says "run the command", or repeats its verb ("push it")
        verbs, things = _command_words(_command_of(question))
        return _only_yes(rest, verbs, things, hard=bool(hard), target=target, named=True, names=(name,))
    words = set(name.split())
    pr = PR_WORDS if known or words & {"pr", "prs"} else set()
    return _only_yes(rest, _steps(step), (words - NEGATIONS) | pr, hard=bool(hard), target=target,
                     named=bool(known) and known <= {n for _, _, n in _pr_refs(raw)[0]}, names=(name, ar._norm(step)), question=question, step=step)


def _command_words(command: str) -> tuple[set[str], set[str]]:
    """(verbs, things) he may use for a shown command: fixed words, and those of them the command starts with (Restart-Service).
    A command that does more than one thing, or to more than one, takes only the fixed words."""
    if re.search(r"[;&|\n(){}`]", command.strip()) or "," in re.sub(r"\s#.*", "", command):   # a comment's comma is no list
        return {"run", "running"}, {"command"}
    start = set(ar._norm(command).split()[:2])
    return {"run", "running"} | (start & COMMAND_VERBS), {"command"} | (start & PLAIN_THINGS)


_DISK_ID = r"\b(?:(number|disk|drive|partition|volume)\W*(\d+)|(drive) ([a-z]))\b"


def _disk_ids(text: str) -> set[tuple[str, str]]:
    return {(a or c, b or d) for a, b, c, d in re.findall(_DISK_ID, text)}


# Lines of a disk script that name no disk of their own.
_NO_DISK_RE = re.compile(r"clean(?:\s+all)?|diskpart|list\s+\w+|rescan|exit", re.I)


def _names_every_disk(text: str, command: str) -> bool:
    """He names no disk at all, or exactly the ones the command touches, each as the kind of thing it is there. A command whose
    disks can't all be read off it ("-Number 1,2", a variable, a pipe) takes only the wording that names none."""
    his = _disk_ids(text)
    acts = COMMENT_RE.sub(" ", command)
    if any(re.search(rf"\b{x}s?\b", text) and (not re.search(x, acts, re.I) or
                                                 re.search(r"clear-disk|\bclean\b", acts, re.I) and not re.search(rf"\b{x}\W*\d", text))
           for x in ("partition", "volume")):
        return False
    if not his and not re.search(r"\d|\b[b-hj-z]\b", text):
        return True
    if re.search(r"\d|\b[b-hj-z]\b", re.sub(_DISK_ID, " ", text)):
        return False
    command = re.sub(r"\s#[^\n]*|-confirm:\$(?:false|true)\b", "", command, flags=re.I)   # what is left must be plain, quotes included
    seen = _drives(command)
    theirs = _disk_ids(seen)
    parts = [x.strip() for x in re.split(r"[;&|\n]+", seen) if x.strip()]
    if not all(_disk_ids(x) or _NO_DISK_RE.fullmatch(x) for x in parts) or re.search(r"[$(`{,<\"'\[]", command):
        return False
    if set(re.findall(r"\d+", seen)) != {v for _, v in theirs if v.isdigit()}:
        return False
    # "Clear-Disk -Number 1" is disk 1, never partition 1.
    numbered = {"number"} | ({"disk", "drive"} if "-disk" in seen else set()) | {x for x in ("partition", "volume") if f"-{x}" in seen}

    def fits(a: tuple[str, str], b: tuple[str, str]) -> bool:
        return a[1] == b[1] and (a[0] == b[0] or b[0] == "number" and a[0] in numbered)
    return all(any(fits(h, t) for t in theirs) for h in his) and all(any(fits(h, t) for h in his) for t in theirs)


def _yes_to_command(text: str, command: str, disk: bool, hard: bool) -> str:
    """A yes to an admin helper command he was shown. For a disk command only the fixed words, and the disk it names, count."""
    text = unicodedata.normalize("NFKC", text)
    if not disk:
        verbs, things = _command_words(command)
        # "Restart-Service test-service-x" and nothing more: he may name what it acts on.
        one = re.fullmatch(r"\s*([a-z]+)-[a-z]+\s+(?:-name\s+)?([\w.-]+)\s*", command, re.I | re.A)
        return _only_yes(text, verbs, things | {"admin"}, hard=hard, names=(ar._norm(command),),
                         target=one.group(2) if one and one.group(1).lower() in COMMAND_VERBS else "")
    seen = _drives(COMMENT_RE.sub(" ", command))
    _, verbs, things = disk_words(command)
    mine = set(re.findall(r"\b(?:number|disk|drive|partition|volume)\W*(\d+)\b", seen)) | set(re.findall(r"\bdrive ([a-z])\b", seen)) | {"pc"}
    if not _names_every_disk(re.sub(r"\b([b-hj-z]) drive\b", r"drive \1", _drives(text)), command):
        return ""
    return _only_yes(_drives(text), verbs, things | mine, hard=True, names=(ar._norm(seen),))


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
        return " prref "

    def qualified(m: re.Match) -> str:
        owner, repo = m.group(1), m.group(2).lower()
        if owner is None and re.fullmatch(_PR_WORD, repo):
            return m.group(0)   # "PR#12" names no repo
        refs.append((owner.lower() if owner else None, repo, int(m.group(3))))
        return " prref "

    def numbered(m: re.Match) -> str:
        refs.extend((None, None, int(n)) for n in re.findall(r"\d+", m.group(0)))
        return " prref "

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


def _starts_yes(text: str) -> bool:
    said = f"{_said(text)} "
    return any(said.startswith(f"{x} ") for x in YES_PHRASES)


def _is_admin_run(pending: Pending) -> bool:
    return pending.step == "admin-run" and bool(ADMIN_TARGET_RE.fullmatch(pending.target))


def _names_fixed_words(text: str, pending: Pending) -> bool:
    """A hard line whose step or target is a hash: he uses the fixed words instead."""
    said = set(ar._norm(text).split())
    if not _is_admin_run(pending):
        return {"run", "command"} <= said and f" {ar._norm(pending.target)} " in f" {ar._norm(text)} "
    if pending.hard_line != "unrecoverable-delete":
        return {"admin", "command"} <= said
    _, verbs, things = disk_words(_command_of(pending.question))
    return bool(said & verbs) and bool((said | set(_drives(text).split())) & (things - {"settings", "setting"}))


# Placeholders and bare verbs that any request could carry: naming one identifies nothing.
_GENERIC_NAMES = frozenset({
    "hermes-exec", "exec-approval", "exec", "approval", "action", "step", "run", "merge", "deploy",
    "send", "delete", "push", "release", "publish",
})
# Step placeholders that name no concrete operation on a hard line (fail closed if used as the sole step).
_PLACEHOLDER_STEPS = frozenset({"hermes-exec", "exec-approval", "exec", "approval", "action", "step", "run"})
_PLACEHOLDER_STEP_TOKENS = frozenset({"hermes", "exec", "approval", "action", "step", "run"})


def _names_the_operation(text: str, pending: Pending) -> bool:
    """True only when typed words name the requested step, and not just as part of the target's own name."""
    parts = ar._norm(pending.step).split()
    if not parts or "-".join(parts) in _PLACEHOLDER_STEPS or all(p in _PLACEHOLDER_STEP_TOKENS for p in parts):
        return False
    rest, name = f" {ar._norm(_pr_refs(text)[1])} ", ar._norm(pending.target)
    while name and f" {name} " in rest:
        rest = rest.replace(f" {name} ", " ")
    return all(_forms(p) & set(rest.split()) for p in parts)


def _names_the_action(text: str, pending: Pending, *, allow_step_only: bool = True) -> bool:
    """Typed words identify this ask: its PR number(s), its whole target, or (one ask waiting, not a hard line) its step.
    A hard line needs the step and the target. Words from the question never identify: the agent wrote them."""
    if _explicit_target_conflict(text, pending):
        return False
    hard = bool(hard_line_of(pending))
    if hard and not _names_the_operation(text, pending):
        return False
    known = {n for _, _, n in _pr_refs(pending.target)[0]}
    if known and known <= {n for _, _, n in _pr_refs(text)[0]}:
        return True
    said = f" {ar._norm(text)} "
    for whole in (pending.target,) if hard or not allow_step_only else (pending.target, pending.step):
        name = ar._norm(whole)
        if name and name.replace(" ", "-") not in _GENERIC_NAMES and f" {name} " in said:
            return True
    return False


SEVERAL_PARTS_RE = re.compile(r" (?:and|then|plus) ")


def _spoken(text: str) -> str:
    return ar._norm(re.sub(r"[,;&+|]", " and ", text))


def _step_words(pending: Pending) -> list[str]:
    """The words of a step that say what is done: "restart-clear-cache" to the worker is restart, clear and cache."""
    words = [w for w in ar._norm(pending.step).split() if w not in PR_WORDS]
    if " ".join(words) in EVERYDAY_STEPS:   # "apply recommendations" is one action
        return words[:1]
    other = {*ar._norm(pending.target).split(), "it", "the", "then", "and", "plus", "or", "to", "on", "in", "of", "for", "now"}
    return [w for w in words if w not in other]


# The only steps his yes can answer on Telegram without a Reply. "update", "run", "fix" and "apply" are left out: they can be anything.
NO_REPLY_STEPS = frozenset({"merge", "land", "ship", "deploy", "release", "install", "restart"})
PLAIN_ASK_WORDS = frozenset("shall should can i ok to the this it now please pr pull request number on vm server pc cloud".split())
# What he keeps for his own words, when the agent didn't mark it.
KEPT_RE = re.compile(r"\b(?:prun|discard|format|remov|disabl|halt|trash|overwrit|truncat|clear|reset|expir|rent\b|paid\b|pro\b|tier\b|subscri|dos(?:e|es|ing|age)\b|insulin|lithium|medic|drug|prescri|chart\b|snapshot|bitlocker|tpm\b|crypt|disk|partition|boot)")

KEPT_NAMES_RE = re.compile(r"librar|corpus|\brag\b|knowledge ?base|flowchart|guideline|\bocr\b"  # his library, medicines, safety systems
    r"|haloperidol|valpro|epilim|lamotrigine|sertraline|agomelatine|bupropion|moclobemide|phenelzine|tranylcypromine|naltrexone|naloxone|methadone|buprenorphine|ketamine|methylphenidate|am(?:f|ph)etamine|modafinil|guanfacine|clonidine|benz?a?tropine"
    r"|zopiclone|zolpidem|melatonin|promethazine|topiramate|gabapentin|pregabalin|acamprosate|disulfiram|thyroxine|donepezil|memantine|galantamine|rivastigmine|amisulpride|prazosin|morphine|codeine|oxycodone|fentanyl|paracetamol|ibuprofen|aspirin|warfarin|metformin"
    r"|clozaril|clopine|acuphase|abilify|invega|seroquel|(?:apine|epine|epin|idone|prazine|azepam|zolam|oxetine|faxine|oxamine|citalopram|triptyline|ipramine|dosulepin|promazine|penthixol|pentixol|olol|sartan|statin|cillin|mycin|floxacin|prazole|oxaban|[a-z]{2}pril)\b"
    r"|(?<!s)kill|fence|\bpii|defen[cd]|firewall|antivirus|watchdog|dead ?man|sandbox|notary")
# With the names above, what needs his Reply on Telegram even when he types the words of a hard line (same rule as below).
ALWAYS_REPLY_RE = re.compile(r"clinic|patient|filter|guard|\bstops?\b|estop|\bhalt|\bphi\b|mask|redact|medic|drug|prescri|insulin|lithium|\bdos(?:e|es|ing|age)\b")
# The targets a plain Telegram yes may reach without Reply: none. Josh, 1 Jan 2027 01:43 AWST: "Leave yes without Reply switched off".
# If he ever switches it on, list exact targets here, never words to refuse, which always miss a name; and never a repository with clinical
# content, guards or shared rules: "Any approval that names a medicine, my clinical library or a safety system must always need Reply" (01:24).
PLAIN_PR_RE = re.compile(r"(?!)")


def _kept(pending: Pending) -> bool:
    whole = ar._norm(f"{pending.target} {pending.step} {pending.target} {pending.question}")
    return bool(NEEDS_REPLY_RE.search(whole) or KEPT_RE.search(whole) or KEPT_NAMES_RE.search(whole))


def _always_reply(pending: Pending) -> bool:
    """It names a medicine, his clinical library or a safety system."""
    whole = ar._norm(f"{pending.target} {pending.step} {pending.target} {pending.question}")
    return bool(KEPT_NAMES_RE.search(whole) or ALWAYS_REPLY_RE.search(whole))


def _needs_reply(pending: Pending) -> bool:
    """An ask his yes answers on Telegram only by Reply: all but a few everyday steps, asked in words that only say the
    step and what it acts on ("Restart the worker?"), so nothing else can be in it. The word lists still apply to what it names, as the agent may not have marked it."""
    whole = f"{pending.target} {pending.step} {pending.target} {pending.question}"
    step = " ".join(w for w in ar._norm(pending.step).split() if w not in PR_WORDS)
    if step not in NO_REPLY_STEPS or set(ar._norm(pending.question).split()) - PLAIN_ASK_WORDS - {step, *ar._norm(pending.target).split()}:
        return True
    return bool(hard_line_of(pending) or _short_rules(pending) or len(_step_words(pending)) > 1
                or SEVERAL_PARTS_RE.search(f" {_spoken(pending.step)} | {_spoken(pending.target)} ")
                or _kept(pending) or SENSITIVE_RE.search(f"{whole} {ar._norm(whole)}".lower())
                or any(ord(c) > 127 and c.isalpha() for c in whole))   # look-alike letters could hide a word


def _names_only_part(text: str, pending: Pending) -> bool:
    """ "yes, restart it" to an ask to restart and clear the cache names part of the step. Josh, 31 Dec 2026: "a yes to part of a
    request approves only that part", and a record covers its whole step, so such a yes approves nothing here."""
    # "go ahead" is a yes to the whole of "go-live", not its first word.
    typed = re.sub(r"\bgo (?:ahead|for it)\b", " ", ar._norm(text)).split()
    words = set(_step_words(pending))
    # "restarting and clearing cache" names the same steps as "restart and clear cache".
    said = set(typed) | {w for w in words | set(_spoken(pending.step).split()) if _forms(w) & set(typed)}
    if words & said and not words <= said:
        return True
    # The step, and what it acts on ("web-and-worker"), alike.
    for whole in (pending.step, pending.target):
        parts = [set(p.split()) - {"it", "the", "then"} for p in SEVERAL_PARTS_RE.split(_spoken(whole))]
        every = Counter(w for w in SEVERAL_PARTS_RE.sub(" ", _spoken(whole)).split() if w not in ("it", "the", "then"))
        if not every - Counter(typed):   # said in full, each word as often: "api and api-2"
            continue
        # Fails closed: once he names any of it he must name every half, by a word the others don't share.
        named = sum(bool((p & said) - set().union(*parts[:i], *parts[i + 1:])) for i, p in enumerate(parts))
        if len(parts) > 1 and set().union(*parts) & said and named < len(parts):
            return True
    return False


def _names_two_repos_at_once(text: str, target: str) -> bool:
    """ "yes, just PR 13" to an ask that lists PR 13 of two repos could mean either, so it approves neither."""
    known = {(o or HOME_OWNER, r, n) for o, r, n in _pr_refs(target)[0] if r}
    return any(sum(num == n and repo in (None, r) and owner in (None, o) for o, r, n in known) > 1
               for owner, repo, num in _pr_refs(text)[0])


def _names_in_full(text: str, pending: Pending) -> bool:
    """For a yes in another chat: the step and the whole target exactly as written ("demo-api" is not "demo_api"), a PR with its
    repo, and its owner unless that is Josh's own account. "PR 12" could be another repo's."""
    if _explicit_target_conflict(text, pending) or not _names_the_operation(text, pending):
        return False
    (known, rest, unclear), said = _pr_refs(pending.target), _pr_refs(text)[0]
    if known:
        return not unclear and not set(ar._norm(rest).split()) - {"prref"} and all(
            owner and repo and any(s_repo == repo and s_num == num and (s_owner or HOME_OWNER) == owner for s_owner, s_repo, s_num in said)
            for owner, repo, num in known)
    target = pending.target.strip()
    return bool(target) and bool(re.search(rf"(?<![\w/:#.@+~-]){re.escape(target)}(?![\w/:#@+~-]|\.\w)", text))


def _exact_mail_preview(pending: Pending) -> bool:
    return (
        pending.step == "send-email"
        and pending.hard_line == "wa-health-send"
        and bool(re.fullmatch(r"mail-[0-9a-f]{64}", pending.target))
        and (
            (pending.question == MAIL_QUESTION and pending.action_digest == pending.target[5:])
            or (pending.question == ROUTINE_WA_MAIL_QUESTION
                and pending.action_digest == "routine-wa-" + pending.target[5:])
        )
    )


def _same_action(stored: dict, pending: Pending) -> bool:
    """The stored approval is for this exact version. An email approval signed before action_digest was kept is matched by its
    target, which is the email's own fingerprint, and its question."""
    if "action_digest" in stored or not _exact_mail_preview(pending):
        return stored.get("action_digest", "") == pending.action_digest
    return stored["scope"]["targets"] == [pending.target] and stored.get("question") == pending.question


def _plain_question(pending: Pending, verbs: list[str], real_pr: bool) -> bool:
    """The whole question is "Merge PR 12?", at most with "I recommend merging it." after it. Only then is it certain what "your
    recommendation" or "when green" is about."""
    target, refs = pending.target.strip(), _pr_refs(pending.target)[0]
    names = [re.escape(target.lower())] if real_pr or re.fullmatch(r"[\w./#-]+", target, re.A) else []
    if real_pr and len(refs) == 1:
        _, repo, n = refs[0]
        names += [rf"(?:{re.escape(repo)} )?(?:pr )?#?{n}" if repo else rf"(?:pr )?#?{n}", "(?:the|this) pr"] + ([re.escape(f"{repo}#{n}")] if repo else [])
    if "fix" in verbs:
        names.append(r"(?:all )?(?:the |these |my )?(?:recommendations|findings|issues|fixes)")
    thing = "|".join(names + ["it", "this"])
    doing = "|".join(re.sub("e$", "", v) + "[pn]?ing" for v in verbs)
    asked = re.sub(r"[ \n]+", " ", pending.question.lower()).strip(" ")
    return bool(re.fullmatch(rf"(?:(?:shall|should|can) i |ok to )?(?:{'|'.join(verbs)}) (?:{thing})(?: now)?\?"
                             rf"(?: (?:i recommend (?:it|yes|(?:{doing}) (?:{thing}))|recommended: yes)\.?)?", asked))


def _everyday_yes(text: str, pending: Pending) -> bool:
    """A yes in everyday words to an ordinary ask: every word belongs to an EVERYDAY piece, a verb of its step, or its one PR.
    The caller has checked that it answers this ask in its own chat."""
    whole_ask = f"{pending.target} {pending.step} {pending.target} {pending.question}"
    verbs = EVERYDAY_STEPS.get(" ".join(w for w in ar._norm(pending.step).split() if w not in PR_WORDS), "").split()
    if (not verbs or len(text) > MAX_REPLY or "@" in text or hard_line_of(pending) or _short_rules(pending)
            or SENSITIVE_RE.search(f"{whole_ask} {ar._norm(whole_ask)}".lower())
            or any(ord(c) > 127 and c.isalpha() for c in whole_ask)):   # look-alike letters could hide a word
        return False
    e = EVERYDAY
    refs, rest, unclear = _pr_refs(pending.target)
    real_pr = bool(refs) and not unclear and set(ar._norm(rest).split()) <= {"prref"}
    thing = f"(?:{e['recommended']}|{e['all']}|{e['it']})"
    # "Merge all of them" says more than an ask about one thing, so beside such a verb "all" stands only in "merge them all".
    ours = thing if "fix" in verbs else f"(?:{e['recommended']}|{e['it']})"
    clauses = [f"(?:go ahead|proceed)(?: with {thing})?", f"go (?:with|for) {thing}", f"do {thing}",
               f"(?:{'|'.join(verbs)})(?: (?:{ours}|@))?"]
    when = f"(?:(?: (?:{e['polite']}))*(?: (?:and )?{e['green']})+)?" if real_pr and "land" in verbs else ""
    begin = f"(?:{e['assent']})(?:(?: (?:{e['polite']}))* (?:to )?(?:{e['recommended']}|{e['all']}))?|(?:{'|'.join(clauses)}){when}"
    whole = re.compile(f"(?:(?:{e['polite']}) )*(?:{begin})"
                       f"(?: (?:and (?:then )?)?(?:{begin}|(?:carry on|continue)(?: with {thing})?)| (?:{e['polite']}))*")
    said = FRIENDLY_YES.sub(" ", text).replace("\u2019", "'").replace("\u2018", "'").replace("\u2013", "-").replace("\u2014", "-")
    if real_pr and len(refs) == 1:   # the only thing he may name: "PR 12", "#12" or "the PR"
        said = re.sub(rf"(?<![\w/#.-])(?:(?:PR )?#{refs[0][2]}|PR {refs[0][2]}|(?:the|this) PR)(?![\w/#-]|\.\w)", "@", said, flags=re.I | re.A)
    if QUOTE_RE.search(text) or re.search(r"(?<![A-Za-z])'|'(?![A-Za-z])", said):   # quoted words aren't his own yes; "that's" is fine
        return False
    if not re.fullmatch(r"[A-Za-z@\s,.!'-]+", said, re.A):   # a digit, "?", a quote mark or any other sign is not plain wording
        return False
    line = " ".join(re.sub(r"[^a-z@]+", " ", said.lower()).split())
    if len(line.split()) > MAX_EVERYDAY_WORDS or not whole.fullmatch(line):
        return False
    if "both" in line.split() and (len(refs) or len([x for x in re.split(r"[,;&+|\n]|\band\b", rest) if x.strip()])) != 2:
        return False
    return not ("recommend" in line or re.search(e["green"], line)) or _plain_question(pending, verbs, real_pr)


def hard_line_words(pending: Pending) -> str:
    """The words that approve a hard line, to show him in the ask. Empty when the ask names no real action."""
    if pending.step == "send-email":
        return "Send that" if _exact_mail_preview(pending) else ""
    if _is_admin_run(pending):
        return disk_words(_command_of(pending.question))[0] if pending.hard_line == "unrecoverable-delete" else "yes, run the admin command"
    if COMMAND_STEP_RE.fullmatch(pending.step):
        return f"yes, run the command for {pending.target}"
    said = f"yes, {pending.step} {pending.target}"
    return said if _yes(said, pending.target, pending.step, pending.question, "x") and _names_the_action(said, pending) else ""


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
    elsewhere = (ev.channel, ev.chat_id) != (pending.channel, pending.chat_id)
    if elsewhere and not ev.chat_id:
        raise Declined("not-private-chat", "no chat id")
    if not isinstance(ev.message_id, str) or not ev.message_id.strip():
        raise Declined("no-message-id", "a yes must be traceable to his message")
    if pending.protected and pending.protected not in PROTECTED:
        raise Declined("unknown-protected-class", pending.protected)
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
    if not isinstance(ev.text, str) or len(ev.text) > MAX_REPLY:   # before any reading of the words
        raise Declined("not-affirmative", "no text, or too long to be a plain yes")
    if elsewhere and (ev.reply_to or _admin_step(pending) or not written_yes(ev, pending)):
        raise Declined("wrong-chat", "answer must come in the chat where it was asked, or typed elsewhere with a link to it")
    if (ar.ESTOP_RE.search(ev.text) or ar.owner_only(ev.text, pending.question, idents=(pending.target, pending.step))
            or pending.step == "estop-release"):
        raise Declined("estop-josh-only")
    hard = hard_line_of(pending)
    if hard and hard not in ar.HARD_LINES:
        raise Declined("unknown-hard-line", hard)
    direct = bool(ev.reply_to and ev.reply_to == pending.request_id)
    no = says_no(ev.text, pending.target, pending.step)
    if _explicit_target_conflict(ev.text, pending):
        raise Declined("not-affirmative" if no else "target-mismatch", "the message names something this ask doesn't")
    # Josh, 31 Dec 2026: his yes counts without pressing Reply when only one request is waiting. On Telegram, which shows
    # what he replied to, a hard line, a two-part step, or an ask about what he keeps for his own words, still needs his Reply.
    # Other chats don't say what he replied to, so there a bare yes reaches only the same few plain asks; for the rest he types
    # what it is ("yes, update it"). Hard lines and commands have their own words. "Yes to all recommendations" says what it is.
    fixed = _is_admin_run(pending) or bool(COMMAND_STEP_RE.fullmatch(pending.step))
    needs = _needs_reply(pending) or ev.channel == "telegram" and not PLAIN_PR_RE.fullmatch(pending.target)
    linked = direct or (pending_count == 1 and not elsewhere and (not needs or ev.channel != "telegram" and (
        bool(hard) or fixed or pending.step == "send-email" or not _kept(pending) and "recommend" in ev.text.lower() and _everyday_yes(ev.text, pending))))
    if ev.channel == "telegram" and not direct and not no and (needs and not hard or _always_reply(pending)):
        raise Declined("not-linked-to-request", "he must press Reply on this one")
    if pending.step == "send-email":
        from mail_approval import is_send_permission

        if not _exact_mail_preview(pending):
            raise Declined("invalid-mail-preview")
        if ev.is_tap:
            raise Declined("hard-line-needs-typed-words")
        if no or not is_send_permission(ev.text):
            raise Declined("not-affirmative")
        if pending_count != 1:
            raise Declined("ambiguous-pending")
        if not linked:
            raise Declined("not-linked-to-request")
        return "hard_line"
    if not no and _names_two_repos_at_once(ev.text, pending.target):
        raise Declined("names-only-part", "that PR number is in more than one repo of this ask; he must say which")
    if not no and _names_only_part(ev.text, pending):
        if hard:
            raise Declined("hard-line-needs-explicit-words", f"he must say what and where: {hard_line_words(pending)}")
        raise Declined("names-only-part", "he named part of the step; ask again for that part alone")
    # A tap's label must itself be a plain yes.
    kind = _yes(ev.text, pending.target, pending.step, pending.question, pending.hard_line or (hard and "by-its-words"))
    if ev.is_tap:
        mark = tap_mark(ev, pending)
        if not (mark or (mark is None and (kind or ar.ONCE_RE.match(ar._norm(ev.text))))) or not ar.card_says_yes(
                ev.text or "tap", f"{pending.step} {pending.target}", mark):
            raise Declined("not-affirmative", "the button must be one the ask marks as a yes, or its label a plain yes")
        # The label may cover more than the ask, so everything he saw is read, not only the ask's own class.
        if hard or ar.tap_never(ev.text, pending.question, pending.step, pending.target):
            raise Declined("hard-line-needs-typed-words", "a tap never counts for a hard line")
        if (_pr_refs(ev.text)[0] and not _all_prs(ev.text, pending.target)) or _part_only(
                f" {_said(ev.text)} ", "", pending.target, pending.step, _steps(pending.step)):
            raise Declined("not-affirmative", "the button names only a part of the ask, or something else")
        kind = "yes"
    elif not kind and linked and _everyday_yes(ev.text, pending):
        kind = "yes"
    if not kind or (kind == "thumb" and not direct):   # an emoji says nothing by itself: only his direct reply counts
        if hard and _starts_yes(ev.text) and not no and not set(ar._norm(ev.text).split()) & CONDITION_WORDS and "?" not in ev.text:
            raise Declined("hard-line-needs-explicit-words", f"he must say what and where: {hard_line_words(pending)}")
        raise Declined("not-affirmative", "every word must be a yes, a politeness or part of the ask")
    if not ev.is_tap and ar.typed_refused(ev.text, f"{pending.step} {pending.target}"):   # so a record made here always verifies
        raise Declined("not-affirmative", "his words hesitate, ask or refuse")
    if elsewhere and pending.action_digest and pending_count != 1:
        raise Declined("ambiguous-pending", "more than one ask is waiting, and his words can't say which exact version he means")
    if elsewhere and not _names_in_full(ev.text, pending):
        raise Declined("not-linked-to-request", "in another chat he must name the step and the whole target")
    if hard and not (linked and _names_fixed_words(ev.text, pending) if fixed else _names_the_action(ev.text, pending)):
        raise Declined("hard-line-needs-explicit-words", f"he must say what and where: {hard_line_words(pending)}")
    if not linked and not hard and not _names_the_action(ev.text, pending, allow_step_only=pending_count == 1):
        raise Declined("not-linked-to-request" if pending_count == 1 else "ambiguous-pending", "reply to the ask, or name it")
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


_DEFAULT_DECISION_LOG: Optional[ar.DecisionLog] = None


def _logged_action(target, step):
    # A hexadecimal fingerprint can contain long runs of digits. Use a reversible
    # letters-only encoding for mail audit rows without changing signed scope.
    if step == "send-email" and re.fullmatch(r"mail-[0-9a-f]{64}", target):
        target = "mail-" + target[5:].translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop"))
    return f"{target}:{step}"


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
    except Exception:  # noqa: BLE001 - forged, damaged, or signed with another key
        return False


def _stored_approvals(store: RecordStore, signer) -> "list[tuple[dict[str, Any], Callable[[], bool]]]":
    """Each signed approval as decision-log fields plus a signature check, for `DecisionLog.rebuild_missing`."""
    def genuine(rec: dict) -> bool:
        return _genuine(rec, signer)

    return [({"request_id": rec.get("request_id"),
              "action": _logged_action(rec['scope']['targets'][0], rec['scope']['steps'][0]),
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


def _record_id(ev: ChannelEvent) -> str:
    return "ch-" + hashlib.sha256(f"{ev.channel}|{ev.chat_id}|{ev.message_id}".encode()).hexdigest()[:20]


# "yes, just PR 13" to an ask about PRs 12 and 13 approves 13 alone (josh, 31 Dec 2026). Only for these steps, and only when the
# ask's target is nothing but a list of PRs, so the signed target is one item of that list exactly as it was written.
PART_STEPS = frozenset({"merge", "deploy", "review", "rebase", "release", "publish", "install"})
PART_ITEM_RE = re.compile(r"(?:https://github\.com/[\w.-]+/[\w.-]+/pull/|(?:[\w.-]+/)?[\w.-]+#|pr[- #]|#)\d+", re.I | re.A)


def part_he_named(ev: ChannelEvent, pending: Pending) -> Optional[tuple[ChannelEvent, Pending]]:
    """(his reply, the ask cut down to the one PR he named), or None when the ask can't be cut down exactly. check_event still judges both."""
    if (ev.is_tap or not isinstance(ev.text, str) or not ev.text.isascii() or len(ev.text) > MAX_REPLY
            or pending.action_digest or pending.step not in PART_STEPS or hard_line_of(pending)):
        return None
    items = re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+|(?<=\d)\s+", pending.target.strip())
    said, _, unclear = _pr_refs(ev.text)
    if set(ar._norm(ev.text).split()) & {"green", "checks", "tests", "ci"}:
        return None   # "merge PR 13 when green": the signed record has nowhere to keep that condition. Any other condition is refused below
    if len(items) < 2 or len(set(items)) != len(items) or len(said) != 1 or unclear or not all(PART_ITEM_RE.fullmatch(x) for x in items):
        return None
    refs = [_pr_refs(x)[0] for x in items]
    owner, repo, number = said[0]
    hits = [x for x, r in zip(items, refs) if len(r) == 1 and r[0][2] == number and owner in (None, r[0][0]) and repo in (None, r[0][1])]
    if len(hits) != 1:
        return None   # none of them, or the same number in two repos
    # "only" and "but just" cut the ask down, which has been done. Any other doubt or condition stays and is refused.
    text = re.sub(r"\b(?:but\s+)?only\b|\bbut\s+just\b", "just", ev.text, count=1, flags=re.I)
    return replace(ev, text=text), replace(pending, target=hits[0])


def take_approval(ev: ChannelEvent, pending: Pending, *, taken_by: str, allowlist: dict[str, set[str]],
                  signer, store: RecordStore, sinks: "list[Callable[[dict], None]] | dict[str, Callable[[dict], None]]",
                  key_id: str = "k1", bot_ids: frozenset[str] = frozenset(),
                  now: Optional[dt.datetime] = None, pending_count: int = 1, expected_digest: str = "",
                  decision_log: Optional[ar.DecisionLog] = None) -> dict[str, Any]:
    """The one call an agent makes when the owner replies. Returns the signed record (new or the existing one).

    `taken_by` is the agent in the chat; it can equal `pending.asked_by` (he answers the agent that asked), but it
    never supplies the words: they come from `ev`. `sinks` write the record to Paperclip and the hub."""
    if taken_by not in ar.AGENTS:
        raise Declined("unknown-agent", taken_by)
    now = now or dt.datetime.now(dt.timezone.utc)
    asked_target = pending.target

    def check(p: Pending, count: int) -> tuple[str, Pending]:
        """The risk, and the ask as he approved it: all of it, or the one part he named."""
        rules: dict[str, Any] = dict(allowlist=allowlist, bot_ids=bot_ids, now=now, pending_count=count, expected_digest=expected_digest)
        try:
            return check_event(ev, p, **rules), p
        except Declined as exc:
            part = part_he_named(ev, p) if exc.code in ("not-affirmative", "names-only-part") else None
            if part is None:
                raise
            if count != 1 and ev.reply_to != p.request_id:
                raise Declined("ambiguous-pending", "more than one ask is waiting: he must reply to the one he means") from None
            try:
                return check_event(*part, **rules), part[1]
            except Declined:
                raise exc from None

    try:
        try:
            risk, pending = check(pending, pending_count)
        except Declined as exc:
            # A yes already signed is only being delivered again: time passing, or a newer ask, doesn't undo it.
            signed = store.find(_record_id(ev)) if exc.code in ("request-expired", "ambiguous-pending") else None
            if not signed or signed.get("request_id") != pending.request_id or not _genuine(signed, signer):
                raise
            risk, pending = check(replace(pending, expires_at=""), 1)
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
            and exc.code in ("not-affirmative", "wrong-chat")   # a "no" needs no link
            and really_says_no(ev.text, pending.target, pending.step)
            # With another ask waiting, only a direct reply says which one his "no" answers; from another chat it must name the
            # ask too. Otherwise the row says "system": refused, and not claimed as his answer to this one.
            and (pending_count == 1 or bool(ev.reply_to and ev.reply_to == pending.request_id))
            and ((ev.channel, ev.chat_id) == (pending.channel, pending.chat_id)
                 or (len(ev.text) <= MAX_REPLY and _names_in_full(ev.text, pending)))
        )
        _log_decision(
            decision_log,
            store,
            signer,
            request_id=pending.request_id,
            action=_logged_action(pending.target, pending.step),
            decision="no",
            decider="josh" if owner_said_no else "system",
            channel=ev.channel if ev.channel in CHANNELS else "unknown",
            recorded_by=taken_by,
            at=now,
        )
        raise
    rec_id = _record_id(ev)
    named = sinks if isinstance(sinks, dict) else {f"sink{i}": f for i, f in enumerate(sinks)}
    existing = store.find(rec_id)
    if existing:
        if not _genuine(existing, signer):
            raise Declined("invalid-stored-approval", "stored approval signature does not verify")
        if not _same_action(existing, pending):
            raise Declined("request-changed", "his yes was for another version of this action")
        try:
            _deliver(existing, named, store)   # same signed record, only the sinks that never got it
        finally:   # logged after delivery, and also when delivery raises
            # Keep the original signed scope and provenance when logging redelivery.
            try:
                fields = dict(request_id=existing.get("request_id") or "",
                              action=_logged_action(existing['scope']['targets'][0], existing['scope']['steps'][0]),
                              channel=existing.get("channel") or "", recorded_by=existing.get("taken_by") or "")
            except Exception as exc:  # noqa: BLE001 - malformed stored scope: nothing to log
                ar.logger.warning("approval decision log skipped a malformed replay (err=%s)", type(exc).__name__)
            else:
                _log_decision(decision_log, store, signer, decision="yes", decider="josh", at=now, **fields)
        return existing
    if store.has_request(pending.request_id):
        raise Declined("request-already-used", "one yes per request")
    sent = ar._t(ev.sent_at, "sent_at")
    ttl = life_of(ev, pending, risk)
    # The 24 hours run from his message, not from when an agent got round to recording it.
    expires = (min(now, sent) if ttl == WRITTEN_TTL else now) + ttl
    if expires <= now:
        raise Declined("answer-too-old", "his yes is more than 24 hours old; ask again")
    kind = "card" if ev.is_tap else "typed"
    rec = ar.issue(
        signer, rec_id=rec_id, kind=kind, claude_msg_id="", said_at=sent.isoformat(),
        issued_at=now.isoformat(), expires_at=expires.isoformat(), targets=[pending.target],
        steps=[pending.step], risk=risk, key_id=key_id,
        words=ev.text if kind == "typed" else "",
        card={"id": f"tap-{pending.request_id}", "question": pending.question, "option": ev.text or "tap",
              **({"approves": True} if tap_mark(ev, pending) else {})} if kind == "card" else None,
        extra={"channel": ev.channel, "chat": f"{ev.channel}:private", "msg_ref": f"{ev.channel}:{ev.message_id}",
               **({"msg_url": ev.source_url} if ev.channel != "telegram" and message_link(ev) else {}),
               **({"action_digest": pending.action_digest} if pending.action_digest else {}),
               "request_id": pending.request_id, "taken_by": taken_by, "asked_by": pending.asked_by,
               "said_at_awst": awst(sent), "expires_at_awst": awst(expires), "question": pending.question,
               **({"asked_target": asked_target} if pending.target != asked_target else {})})
    store.add(rec)
    try:
        _deliver(rec, named, store)
    finally:   # logged after delivery, and also when delivery raises
        _log_decision(
            decision_log,
            store,
            signer,
            request_id=pending.request_id,
            action=_logged_action(pending.target, pending.step),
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
            sink(copy.deepcopy(rec))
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
            "hard_line": hard_line_of(pending), "say": hard_line_words(pending) if hard_line_of(pending) else "yes"}


if __name__ == "__main__":
    raise SystemExit("library; see test_channel_approval.py")
