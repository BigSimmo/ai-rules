"""F210 phase 1: one signed approval record for every agent (JOSA-965).

Josh approves once in Claude chat (typed words or a card tap). The Claude thread issues ONE Ed25519-signed
record; every agent verifies it with the public key only and acts inside its scope. No keys or hosts live here.

Record fields: v, id, kind (typed|card), words (typed) or card {id,question,option}, claude_msg_id, said_at,
issued_at, expires_at, scope {targets[],steps[]}, risk (low|hard_line), key_id, sig.
A yes with a condition is refused as condition-not-met-yet until the caller records how it was met; a relayed yes needs `relay`.
Rules: a card covers only its exact question and scope; a hard line needs typed words; ESTOP release is never
relayable; tampered, expired, out-of-scope or replayed records are refused. Stdlib + `cryptography`.
"""
from __future__ import annotations

import base64
import collections
import contextlib
import datetime as dt
import json
import logging
import os
import re
import sys
import tempfile
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Sequence

if os.name == "nt":
    import msvcrt
else:
    import fcntl

logger = logging.getLogger(__name__)
AWST = dt.timezone(dt.timedelta(hours=8))
_REPO_ROOT = Path(__file__).resolve().parent
_DECISION_VALUES = frozenset({"yes", "no"})
_SECRET_SHAPE_RE = re.compile(r"(-----BEGIN|\bsk-[A-Za-z0-9]{12,}|\bgh[pousr]_[A-Za-z0-9]{12,}|\bop://)")
_NUMERIC_ID_RE = re.compile(r"^\d{6,20}$")
_STRUCTURED_ID_RE = re.compile(r"^[A-Za-z0-9._:/-]+$")
_PR_ACTION_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+#\d+@[0-9a-fA-F]{12,40}$")
_PR_STEP_ACTION_RE = re.compile(r"^(?:[A-Za-z0-9._-]+/)?[A-Za-z0-9._-]+#\d+:[A-Za-z0-9._-]+$")
_SCOPED_ACTION_RE = re.compile(r"^[A-Za-z0-9._/-]+:[A-Za-z0-9._/-]+$")
_ACTION_FORBIDDEN_RE = re.compile(r"(?:\b(?:umrn|mrn|tfn|medicare|passport|dob|patient|ssn)\b|@|\d{6,20})", re.I)
_MAX_PENDING_DECISIONS = 500
_LOCK_TIMEOUT_S = 5.0   # the log lock must never hold up an approval indefinitely
_LOG_WAIT_S = 2.0       # how long an approval waits for its (already delivered) log row before returning anyway
_WARN_WAIT_S = 0.25     # the part of that wait kept back for showing a warning
_MAX_HELD_WARNINGS = 100

VERSION = 1
AGENTS = ("hermes-local", "hermes-cloud", "openclaw-local", "openclaw-cloud", "codex",
          "claude-cli", "dot", "grok-bot", "antigravity")
MAX_TTL = dt.timedelta(hours=24)
SKEW = dt.timedelta(minutes=5)
ESTOP_RE = re.compile(r"\b(release|clear|lift)\b.{0,20}\bestop\b|\bestop\b.{0,20}\b(release|clear|lift)\b", re.I)
# Owner-only switches: clearing an ESTOP and resuming a paused agent are never relayable, whatever the wording or field.
# Matched on normalised text (see _norm): NFKC, casefolded, format/zero-width chars dropped, every non-alphanumeric
# run collapsed to one space. OWNER_ONLY_RE always refuses. RESUME_RE ("resume", "re-enable", "lift the pause") refuses
# too, unless every use names an ordinary thing from ORDINARY_NOUN and nothing nearby could mean an agent or a stop
# (josh, 31 Dec 2026, 9:41 pm). An unknown name ("resume alpha") may be an agent, so it stays refused.
OWNER_ONLY_RE = re.compile(
    r"\be ?stops?\b|\bemergency ?stops?\b|\bkill ?switch|\bstop all agents\b|\bagents? ?paus|\bun ?paus|\bpaused? agents?\b")
RESUME_RE = re.compile(
    r"\bresum(e|es|ed|ing)\b|\bre ?enabl|\bunfreez|\breactivat|\bturn (?:(?:\w+ ){1,12}back on\b|back on \w)"
    r"|\b(clear|lift|end|remove|release|cancel|drop)\b(?: \w+){0,4} paus")
# Identifiers (targets, steps) are also checked with separators removed, so estop_release or agent-pause cannot hide.
OWNER_ONLY_FUSED = ("estop", "emergencystop", "killswitch", "stopallagents", "agentpause", "agentspause", "unpause",
                    "pausedagent")
RESUME_FUSED = ("resume", "reenabl", "unfreez", "reactivat")
# Mirrored word for word in agent-estate (owner-approval.mjs, paperclip-owner-approval-v2.mjs) and edge-platform (notaryRules.ts).
_ORDINARY_WORD = (r"(?:the|my|this|that|a|our|your|paused|failed|unfinished|dark|light|mode|night|library|file|photo|video|audio"
                  r"|music|data|drive|cloud|web|search|daily|nightly|weekly|large|last|colour|color|keyboard|page)")
_ORDINARY_NOUN = (r"(?:downloads?|downloading|uploads?|uploading|syncs?|syncing|backups?|copy|copying|imports?|importing|exports?"
                  r"|exporting|index|indexing|build|playback|toggle|button|theme|animations?|reports?|transcription|autosave"
                  r"|spellcheck|autocomplete|(?:dark|light|night) mode)")
_ORDINARY_THING = rf"(?:(?:{_ORDINARY_WORD}|{_ORDINARY_NOUN}) ){{0,5}}{_ORDINARY_NOUN}(?: (?:job|toggle|button|setting|option))?"
ORDINARY_THING_RE = re.compile(rf"^{_ORDINARY_THING}$")
ORDINARY_RESUME_RE = re.compile(
    rf"(?:(?:resum(?:e|es|ed|ing)|re ?enabl(?:e|es|ed|ing)|unfreez(?:e|es|ing)|reactivat(?:e|es|ed|ing)) {_ORDINARY_THING}"
    rf"|turn {_ORDINARY_THING} back on|(?:clear|lift|end|remove|release|cancel|drop) (?:the |that |this )?pause (?:on|for|of) {_ORDINARY_THING})")
# Only these small words may stand around it. Anything else ("tonight; alpha next", "back on for alpha") could name an agent.
_LEAD_WORD = (r"(?:yes|yep|yeah|ok|okay|sure|please|just|you|can|could|may|i|we|approve|approved|confirm|confirmed|go|ahead|to|let|us|now"
              r"|question|merge|install|deploy|rebuild|publish|the|this|that|which|my|change|fix|pull|request)")
_TAIL_WORD = r"(?:now|please|again|tonight|today|tomorrow)"
SMALL_WORDS_RE = re.compile(rf"(?:(?:{_LEAD_WORD}|{_TAIL_WORD})(?: |$))*")
ORDINARY_TEXT_RE = re.compile(
    rf"(?:{_LEAD_WORD} )*{ORDINARY_RESUME_RE.pattern}(?: {_TAIL_WORD})*(?: option (?:yes|yep|ok|okay|approve|approved|confirm|confirmed))?")
# As typed, each text is one plain sentence, after at most a leading yes: a mark, spaced dash or line break inside it ("resume the backup; Sync
# tomorrow") could start a second target, and so could the colon in "cloud:sync".
PLAIN_RAW_RE = re.compile(r"[ \t\r\n]*(?:(?:yes|yep|yeah|ok|okay|sure|please)[,.!]? )?(?:[A-Za-z0-9]| (?! )|(?<=[A-Za-z0-9])-(?=[A-Za-z0-9]))*[.!?]?[ \t\r\n]*", re.I | re.A)
CARD_RAW_RE = re.compile(r'\{"question": ?"([^"]*)", ?"option": ?"([^"]*)"\}')
PLAIN_IDENT_RE = re.compile(r"(?:[A-Za-z0-9 ]|(?<=[A-Za-z0-9])[-_](?=[A-Za-z0-9]))*")
# Any of these words anywhere switches the ordinary reading off: it could be an agent, a stop, or a second thing to resume.
NOT_ORDINARY_RE = re.compile(
    r"\b(?:and|plus|also|too|then|with|along|or|well|but|agents?|bots?|fleet|workers?|runners?|every\w*|all|them|both|others?|teams?"
    r"|systems?|estate|services?|guards?|filters?|hooks?|approvals?|permissions?|access|stop\w*|halt\w*|freeze|frozen|heartbeats?"
    r"|schedul\w*|queues?|dispatch\w*|automations?|autonomy|local|paperclip|switchboard|hermes|openclaw|codex|claude|dot|grok\w*"
    r"|antigravity|gemini|duet|chatgpt)\b")
_AGENT_FUSED_RE = re.compile(r"agent|fleet|worker|paperclip|switchboard|hermes|openclaw|codex|claude|grok|antigravity|gemini|duet")
# Known limit: look-alike letters from other scripts and digit swaps are not mapped. The owner-only lift is also
# enforced by the stop and pause mechanisms themselves, which accept a lift only from the owner, never from a record.


def _norm(text: Any) -> str:
    t = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", str(text or ""))).casefold()
    t = "".join(ch for ch in t if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    return " ".join(re.sub(r"[^0-9a-z]+", " ", t).split())


PLAIN_STEPS = ("merge", "install", "deploy", "rebuild", "publish")
PR_REF_RE = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+#[0-9]+")


def _ordinary_resume(texts: list, idents: list, raw_texts: list, raw: list) -> bool:
    """True only when every "resume"-type wording plainly concerns an ordinary thing such as a download."""
    if any(NOT_ORDINARY_RE.search(t) for t in (*texts, *idents)) or any(_AGENT_FUSED_RE.search(i.replace(" ", "")) for i in idents):
        return False
    cards = [CARD_RAW_RE.fullmatch(t) for t in raw_texts]
    parts = [p for t, c in zip(raw_texts, cards) for p in (c.groups() if c else (t,))]
    if not all(PLAIN_RAW_RE.fullmatch(p) for p in parts) or not all(PLAIN_IDENT_RE.fullmatch(r) or PR_REF_RE.fullmatch(r) for r in raw):
        return False
    # Every text must be such a sentence from end to end, or a plain yes in small words.
    if not all(ORDINARY_TEXT_RE.fullmatch(t) or SMALL_WORDS_RE.fullmatch(t) for t in texts):
        return False
    # Whatever the words say, every identifier must itself be ordinary: the target is what would really be resumed. A merge,
    # install or build of a named pull request that only mentions such a thing ("the change that re-enables the toggle")
    # is no resume either, as long as no identifier has resume wording itself.
    named = [(i, r) for i, r in zip(idents, raw) if i and not re.fullmatch(r"(?:resume|re ?enable|unfreeze|reactivate)", i)]
    resumes = any(RESUME_RE.search(i) or any(f in i.replace(" ", "") for f in RESUME_FUSED) for i in idents)
    return bool(named or not any(idents)) and all(
        ORDINARY_THING_RE.match(i) or ORDINARY_RESUME_RE.fullmatch(i)
        or (not resumes and (i in PLAIN_STEPS or bool(PR_REF_RE.fullmatch(r)))) for i, r in named)


def owner_only(*texts: Any, idents: tuple = ()) -> bool:
    """True if any text or identifier touches an owner-only switch (ESTOP, kill switch, agent pause/resume)."""
    ts, ids = [_norm(t) for t in texts], [_norm(i) for i in idents]
    fused = [i.replace(" ", "") for i in ids]
    if any(OWNER_ONLY_RE.search(t) for t in (*ts, *ids)) or any(f in i for i in fused for f in OWNER_ONLY_FUSED):
        return True
    if any(RESUME_RE.search(t) for t in (*ts, *ids)) or any(f in i for i in fused for f in RESUME_FUSED):
        return not _ordinary_resume(ts, ids, [str(t or "") for t in texts], [str(i or "") for i in idents])
    return False


# "go" counts alone, or as "go ahead", "go for it", "go now", "go with it"; not "go back".
CARD_YES_RE = re.compile(r"^(?:(?:i )?approve[ds]?|i confirm|yes|yep|yeah|y|ok|okay|go(?=$| (?:ahead|for it|now|with (?:it|this|that)|please)\b)|do it|proceed"
                          r"|confirm|confirmed|sure|please do|please (?:merge|approve|go ahead|proceed))\b")
CARD_SAFE_IDIOM_RE = re.compile(r"\bno need to ask(?: me)? again\b|\bdon t need to ask(?: me)? again\b")
MARKED_IDIOM_RE = re.compile(r"\bno longer (?:needed|used|required)\b|\bwithout asking(?: me)?(?: again)?\b")
CARD_NO_RE = re.compile(r"\b(no|nope|nah|not|dont|don t|wont|cant|\w+n t|do not|never|stop|wait|hold|cancel|decline|reject|later|maybe|unsure|undo)\b")
# Josh, 31 Dec 2026 22:04 AWST: "my tap on an approval button counts whatever its length, including "Approve once"; my yes with a
# condition counts once that condition is met; and my yes passed on by an agent counts once it's traced to my original
# message. Hard lines still need my typed words." The same patterns are in scripts/admin-broker/owner-record.mjs and in
# agent-estate pc/adapters/owner-approval.mjs; fixtures/owner_yes_cases.json is the shared test table.
# What a tap means comes from the card first: its signed `approves` says whether the button is an approving one. The words can
# only take that away (a refusal, a condition). A card without the mark is read by its words alone, much more narrowly.
_DAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
COND_RE = re.compile(r"\b(?:if|when|whenever|unless|assuming|provided|providing|pending|after|until|before|as soon as|as long as|so long as"
                     r"|subject to|on condition|conditional|contingent|depending|depends|in case|given(?! to\b)(?= \w)|tomorrow|tonight"
                     r"|this (?:evening|afternoon|weekend)|next (?:week|month|year|time|" + _DAY + r")|(?:on |by )?" + _DAY +
                     r"|in (?:the (?:morning|afternoon|evening)$|(?:an?|one|two|three|\d+) (?:minute|hour|day|week)s?)"
                     r"|on (?:green|pass|passing|success|approval)|the (?:moment|minute|second|instant) (?=\w)|at (?:\d{1,2}(?: \d\d)? ?(?:am|pm)|\d{1,2} \d\d|noon|midnight)|following (?:\w+ ){0,3}(?:reviews?|checks?|tests?|approval|ci|merge)"
                     r"|once(?! (?:only|now|please)$)(?= \w)|except|excluding|minus|apart from|other than|instead|but only"
                     r"|only (?:if|when|then|with|after|once(?= \w))|(?:ask|check|confirm|review|test)\b.* first)\b")
ONCE_RE = re.compile(r"^(?:yes )?(?:(?:i )?approve (?:it |this )?)?(?:(?:just|only) )?(?:this )?once(?: only)?$")
REFUSE_RE = re.compile(r"\b(?:abort|nothing|none|neither|nor|cannot|refuse|avoid|skip|forget|ignore|disregard|scrap|without|postpone|defer|delay"
                       r"|park|shelve|drop it|go back|(?:other|another|different|alternative) (?:option|one|choice|plan|way))\b")
KEEP_RE = re.compile(r"\b(?:keep|leave|retain|preserve)\b((?: \w+)*)")
KEEP_SAFE_RE = re.compile(r"\b(?:keep|retain) (?:the |a |my |our |all )?(?:old )?(?:backup|snapshot|log)s?$")
# "keep it off", "leave things as they are", "keep the old one": he wants no change.
KEEP_AS_IS_RE = re.compile(r"^(?: (?:the|a|all|of|my|our))*(?:$| (?:it|this|that|them|these|those|things?|everything)\b"
                           r"|(?: (?:old|current|existing|same))+(?! (?:backup|snapshot|log|copy|copies)))"
                           r"| (?:as|off|out|alone|paused|stopped|disabled|unchanged|closed|same)\b")
RELAY_RE = re.compile(r"\b(?:relayed|forwarded|fwd|on behalf|for josh|(?:josh|he|owner) (?:said|says|wrote|approved|tapped))\b")
TAP_WORDS_RE = re.compile(r"\b(?:tapped|clicked|pressed)\b")
# Never by tap: read in the button, the question, the step and the target, besides the agent's own classifier.
TAP_NEVER_RE = re.compile(r"\bguard|\bhard ?stop|\b(?:stop(?:s|ped|ping)?|estop|emergency|patients?|u?mrn|phi|medicare|clinical(?:ly)?|wa ?health|sign(?:s|ed|ing)? ?off|dos(?:e|es|age|ages)|prescri(?:be|bes|ption|ptions)|medications?"
                          r"|secrets?|passwords?|credentials?|tokens?|(?:api ?)?keys?|billing|bill|buy(?:s|ing)?|spend(?:s|ing)?|pay(?:s|ing|ments?)?"
                          r"|purchas(?:e|es|ing)|credits?|subscri(?:be|ption|ptions)|top ?up|purg(?:e|es|ing)|truncat(?:e|es|ing)"
                          r"|format(?:s|ting)?|reset(?:s|ting)?|wip(?:e|es|ing)|eras(?:e|es|ing)|remov(?:e|es|ing|al)|delet(?:e|es|ing|ion)|drop(?:s|ping)?|destroy(?:s|ing)?)\b")


# Josh, 1 Jan 2027: thinking it over, asking for more, a question or "I saw this" is no yes, on a button or typed. Word lists can't know every
# phrase, so a button without the card's mark must also be a yes and nothing else, or a yes followed by what to do.
OPENERS_RE = re.compile(r"^(?:(?:yes|yep|yeah|yup|y|ok|okay|sure|alright|right|fine|well|please|sorry|actually|but|and|so) )+")
REPORT_BACK_RE = re.compile(r" (?:(?:and|then|please) ){0,3}(?:(?:let me know|tell me) (?:how (?:it|this|that|they) (?:goes?|went|works? out)|(?:when|once) (?:it|this|that|they|both) (?:s |is |are |has |have )?(?:done|finished|live|merged|in|lands?|landed|finish(?:es|ed)?|works?|worked)|what happened|the (?:result|outcome))\b|(?:send|show|tell|give) me (?:about (?:it|this|that|them)\b|(?:the|a) (?:short )?(?:summary|results?|outcome|link|proof)\b))")
HEDGE_RE = re.compile(r"\b(?:let (?:me|us|s) (?:just |first |quickly )?(?:think|see|look|check|read|review|consider|ponder|sleep|decide|discuss|talk|chat|know|ask|get|find|have|wait|hold|pause|double|reconsider)|(?<!you )think(?:ing)?|ponder\w*|mull\w*|sleep on|considering|reconsider\w*|revisit|deciding|undecided|unsure|unclear|uncertain|perhaps|probably|possibly|hmm+|worried|hesita(?:nt|te|ting)|confused|(?<!no )(?:concerns?|doubts?)(?! (?:removed|fixed))|i (?:guess|suppose|might|wonder)|i m wondering|second thoughts?|hang on|hold (?:on|off)|bear with|stand by|i (?:d|would) rather|(?:don t|do not|dunno) know|no idea|it depends|i hear you|when i (?:get|have|ve got) (?:a |some )?(?:chance|time|minute|moment)|approval (?:is )?pending|(?:^| )will (?:read|look|check|review|have a look)|(?:i|we) (?:\w+ )?(?:need|want|require|d like|would like|have) (?:to (?:\w+ )?(?:think|see|look|check|read|review|know|understand|ask|talk|discuss|consider|decide|speak)|(?:some |a (?:bit|little|few) )?(?:more|further|extra) (?:\w+ )?(?:info\w*|details?|context|time|questions?)|more\b(?! of)|info\w*|details|time|clarif\w*|(?:a |some |any )?(?:questions?|concerns?|doubts?))|(?:i|we) (?:ll|will|can|could|may|d|m going to|am going to|should|must)(?: \w+)? (?:look|see|check|read|review|consider|get back|decide|ask|come back|have a|take a|let you know|discuss|talk)|(?:still|just|m|am|re) (?:\w+ )?(?:looking|checking|reading|reviewing|asking|waiting)|looking (?:at|into) (?:it|this|that)|(?:more|further|extra|additional) (?:info|information|details?|context|explanation)|(?:send|show|give|tell|forward|email|message|ping|call|remind) (?:(?:it|this|that|them) to )?me|(?:can|could|should|shall) we|discuss(?:ing)? (?:it|this|that|first)|talk (?:about|it|first|to|with)|approved? by (?:nobody|no one|none)|explain\w*|but no$|(?:once|after|when|until) i (?:look|check|read|see|review|think|decide)|for later|on my list|put (?:it|this|that|them) on hold|keep me posted|for me to (?:read|see|look|check|review)|(?:summary|list|note) for me|share (?:the |some )?(?:more|details?|info\w*)|(?:a|time for a) (?:chat|call|meeting)|time to talk|(?:bring|raise) (?:it|this|that) up)\b")
ASKS_RE = re.compile(r"^(?:(?:yes|yep|yeah|yup|y|ok|okay|sure|alright|right|fine|well|please|sorry|actually|but|and|so) )*(?:what|whats|why|how|who|where|which|when (?:is|will|do|does)|is (?:it|this|that|there)|are (?:you|they|there|we)|was|does|do (?:you|we|i)|did|has|have you|would|will (?:it|this|that)|should|can (?:i|it|we|this)|could (?:i|it|we|this)|approved by (?!me\b|josh\b)|(?:just )?(?:one|a) (?:sec|secs|second|moment|minute|tick)$|need (?:to|more|info\w*|details?|time)|(?:thanks? |thank you )?(?:understood|seen|received|looking|checking|reading|go on|a? ?question for you|soon|shortly|in a (?:bit|while))$)\b")
SEEN_RE = re.compile(r"\b(?:i (?:ve |have |just |already |had )*(?:saw|seen|see|read|got|noted|understand|understood|know|heard|received|noticed)|noted|got it|will do|thanks for|thank you for|good to know|makes sense|acknowledged?|interesting|fyi)\b")
GRANT_RE = re.compile(r"^(?:(?:yes|yep|yeah|yup|y|ok|okay|sure|alright|right|fine|well|please|sorry|actually|but|and|so) )*(?:i )?(?:approve|agree|confirm)\b|\b(?:i (?:\w+ )?(?:approve|agree|confirm)|i m happy for|go ahead|proceed|do it|(?:merge|run|restart|install|deploy|start|publish|close) (?:it|them|this|both|all))\b")
TYPED_NO_START_RE = re.compile(r"^(?:(?:yes|yep|yeah|yup|y|ok|okay|sure|alright|right|fine|well|please|sorry|actually|but|and|so) )*(?:nope|nah|no(?! (?:worries|problems?|objections?|need|issues?|concerns?|doubts?|more questions|questions|changes)\b)|maybe|unsure|later|wait|leave it|skip it|never(?! mind\b)|never mind|not(?! (?:a problem|an issue|only)\b)|(?:stop|cancel|hold|abort|forget|drop|skip|leave)(?: (?:it|that|this|everything))?$|(?:disapproved?|reject(?:ed)?|declined?|denied|refused?)\b)\b")
TYPED_DONT_RE = re.compile(r"^((?:(?:yes|yep|yeah|yup|y|ok|okay|sure|alright|right|fine|well|please|sorry|actually|but|and|so) )*)(?:don t|dont|do not)(?! (?:wait|stop|worry|hesitate|bother|ask|hold)\b)(.*)$")
TYPED_REFUSE_RE = re.compile(r"^(?:yes|yep|yeah|ok|okay|sure) \d+ (?:min(?:ute)?s?|hours?|days?|weeks?)$|\bi (?:\w+ )?(?:don t|do not|can t|cannot|won t|will not|wouldn t|m not|am not|didn t|haven t|have not|never) (?:\w+ )?(?:approv\w*|agree\w*|consent\w*|authori\w*|want (?:this|that|it)|sure|ready|happy|comfortable|convinced|think|decided)\b|\bi (?:\w+ )?(?:reject|decline|refuse|object|disapprove|oppose|revoke|withdraw)\b|\b(?:isn t|is not|wasn t|was not|not been|hasn t been) (?:\w+ )?approved\b|\b(?:but|and) not (?:yet|now|today|sure|ready)\b")
# A button without the card's mark: a yes, small words, then nothing, something to do, or a plain choice.
BUTTON_SAY_RE = re.compile(r"^(?:(?:yes|yep|yeah|y|ok|okay|sure|please|(?:i )?approve|approved|(?:i )?confirm|confirmed|i agree|agreed|go ahead|go for it|go(?! live\b)|do it|proceed)(?: |$))+(?:(?:(?:that s |that is |it s |it is |all |looks |sounds )(?:fine|good|great|perfect|right|correct)|fine|good|great|perfect|right|correct|it|this|that|these|those|both|them|all|everything|now|thanks|thank you|of (?:it|them|these|those)|one|ones|time|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|(?:for )?\d+ (?:minutes?|hours?|days?|weeks?)|on (?:the|my) (?:pc|server|phone)|in the cloud|online|with (?:codex|claude|hermes|openclaw)|for this (?:week|month)|same as (?:last time|before)|with (?:an?|the|one) (?:undo|backup|restart|snapshot)|with (?:it|this|that)|for (?:it|this|that|all|both|now)|as (?:asked|recommended|suggested|planned|proposed|usual)|to (?:all|both|this|that|everything|it)(?: recommendations?)?|absolutely|definitely|certainly|of course|(?:just |only )?(?:this )?once(?: only)?)(?: |$))*(?:(?:(?:yes|yep|yeah|y|ok|okay|sure|please|(?:i )?approve|approved|(?:i )?confirm|confirmed|i agree|agreed|go ahead|go for it|go(?! live\b)|do it|proceed)|(?:(?:that s |that is |it s |it is |all |looks |sounds )(?:fine|good|great|perfect|right|correct)|fine|good|great|perfect|right|correct|it|this|that|these|those|both|them|all|everything|now|thanks|thank you|of (?:it|them|these|those)|one|ones|time|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|(?:for )?\d+ (?:minutes?|hours?|days?|weeks?)|on (?:the|my) (?:pc|server|phone)|in the cloud|online|with (?:codex|claude|hermes|openclaw)|for this (?:week|month)|same as (?:last time|before)|with (?:an?|the|one) (?:undo|backup|restart|snapshot)|with (?:it|this|that)|for (?:it|this|that|all|both|now)|as (?:asked|recommended|suggested|planned|proposed|usual)|to (?:all|both|this|that|everything|it)(?: recommendations?)?|absolutely|definitely|certainly|of course|(?:just |only )?(?:this )?once(?: only)?))(?: |$))*")
BUTTON_TAIL_RE = re.compile(r"^(?:(?:but|and|then|so|just|only|also|you (?:can|may)|now|first) )*(?:(?:(?:merge|rerun|restart|install|reinstall|deploy|enable|disable|upgrade|publish|push|reopen|rebuild|add|apply|create|continue|carry on|keep|retain|reload|upload|download|rename|archive|migrate|replace|restore|revert|import|allow|grant|accept|include|submit|retry|repeat|register|refresh|lower|increase|reduce|commit|configure|adjust|edit|resolve|unblock|assign|convert|generate|prepare|email|wipe|delete|remove|erase|drop|rotate|finish|switch|turn|tidy|fix|send|buy)|(?:run|start|set|update|post|pull|close|open|clean|copy|move|use|make|build|change|write|save|complete|load|sync|index|scan|test|release|launch|ship|schedule|export|connect|link|put|mark|record|extend|raise|limit|stage|tag|label|patch|swap|queue|print|draft|try|bring|pause|format|reset|sign|clear|hide|show|lift) (?:it|them|this|that|these|those|the|a|an|all|any|both|each|every\w*|my|our|your|old|new|only|just|prs?|pull|agent|agents|tests?|backups?|up|on|off|out|down the|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|and|then|live|again|now|josa|colab|codex|claude|hermes|openclaw|paperclip|docker|github|cloudflare|railway|supabase|cloud|server|worker|guard|production|staging|main|edge|emails?|boot|recovery|encryption|settings|[c-h]|disks?|drives?|caches?|ai rules|ward|psychsift|\w*\d\w*)(?!\w)|(?:run|start|update|post|build|ship|release|launch|sync|test|close)$|back (?:it|them|this|that|up|everything|all)\b|do (?:it|this|that|these|those|them|both|all|the|everything|so|as)\b|go(?= live\b))\b(?! (?:me|of|to you|my mind|questions?)\b)|read only\b|permission (?:given|granted)\b|you have my (?:permission|approval|ok|okay)\b|(?:the |option |choice |number )?(?:first|second|third|last|recommended|a|b|c|d|\d+)(?: (?:one|option|choice))?$|(?:option|choice|number) \w+$|(?:the )?(?!(?:an)?other\b|bad\b|good\b|wrong\b|no\b|tough\b|hard\b|tricky\b)\w+ (?:option|one)$|(?:the )?cheapest$|start with (?:the |option )?(?:first|second|[a-d]|\d+)$|(?:ahead )?with (?:the )?(?:[a-d]$|recommended\b|option|choice|plan|number|(?:(?:merge|rerun|restart|install|reinstall|deploy|enable|disable|upgrade|publish|push|reopen|rebuild|add|apply|create|continue|carry on|keep|retain|reload|upload|download|rename|archive|migrate|replace|restore|revert|import|allow|grant|accept|include|submit|retry|repeat|register|refresh|lower|increase|reduce|commit|configure|adjust|edit|resolve|unblock|assign|convert|generate|prepare|email|wipe|delete|remove|erase|drop|rotate|finish|switch|turn|tidy|fix|send|buy)|(?:run|start|set|update|post|pull|close|open|clean|copy|move|use|make|build|change|write|save|complete|load|sync|index|scan|test|release|launch|ship|schedule|export|connect|link|put|mark|record|extend|raise|limit|stage|tag|label|patch|swap|queue|print|draft|try|bring|pause|format|reset|sign|clear|hide|show|lift) (?:it|them|this|that|these|those|the|a|an|all|any|both|each|every\w*|my|our|your|old|new|only|just|prs?|pull|agent|agents|tests?|backups?|up|on|off|out|down the|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|and|then|live|again|now|josa|colab|codex|claude|hermes|openclaw|paperclip|docker|github|cloudflare|railway|supabase|cloud|server|worker|guard|production|staging|main|edge|emails?|boot|recovery|encryption|settings|[c-h]|disks?|drives?|caches?|ai rules|ward|psychsift|\w*\d\w*)(?!\w)|(?:run|start|update|post|build|ship|release|launch|sync|test|close)$|back (?:it|them|this|that|up|everything|all)\b|do (?:it|this|that|these|those|them|both|all|the|everything|so|as)\b|go(?= live\b)))\b|(?:check|review|test|read|verify)(?: (?:it|this|that|them|both))?(?: and| then)+ (?:(?:merge|rerun|restart|install|reinstall|deploy|enable|disable|upgrade|publish|push|reopen|rebuild|add|apply|create|continue|carry on|keep|retain|reload|upload|download|rename|archive|migrate|replace|restore|revert|import|allow|grant|accept|include|submit|retry|repeat|register|refresh|lower|increase|reduce|commit|configure|adjust|edit|resolve|unblock|assign|convert|generate|prepare|email|wipe|delete|remove|erase|drop|rotate|finish|switch|turn|tidy|fix|send|buy)|(?:run|start|set|update|post|pull|close|open|clean|copy|move|use|make|build|change|write|save|complete|load|sync|index|scan|test|release|launch|ship|schedule|export|connect|link|put|mark|record|extend|raise|limit|stage|tag|label|patch|swap|queue|print|draft|try|bring|pause|format|reset|sign|clear|hide|show|lift) (?:it|them|this|that|these|those|the|a|an|all|any|both|each|every\w*|my|our|your|old|new|only|just|prs?|pull|agent|agents|tests?|backups?|up|on|off|out|down the|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|and|then|live|again|now|josa|colab|codex|claude|hermes|openclaw|paperclip|docker|github|cloudflare|railway|supabase|cloud|server|worker|guard|production|staging|main|edge|emails?|boot|recovery|encryption|settings|[c-h]|disks?|drives?|caches?|ai rules|ward|psychsift|\w*\d\w*)(?!\w)|(?:run|start|update|post|build|ship|release|launch|sync|test|close)$|back (?:it|them|this|that|up|everything|all)\b|do (?:it|this|that|these|those|them|both|all|the|everything|so|as)\b|go(?= live\b))\b(?! me\b))|^(?:just|only|but only) (?:the|this|these|those|for|on|in) (?!(?:details?|info\w*|plan|reasons?|context|question|answer|idea|point|summary)\b)\w")
BUTTON_APPROVE_RE = re.compile(r"^(?:(?:yes|yep|yeah|ok|okay|sure|please) )*(?:i )?(?:approve|confirm)\b")
BUTTON_OBJECT_RE = re.compile(r"^(?!(?:by|of|from|or|nor|nothing|nobody|none|yesterday|with|an?|my|your|some|i|we|you|he|she|they|is|was|but|and|what|why|how)\b|(?:the |these |those |this |that )?(?:details?|info\w*|reasons?|context|question|answer|idea|point)\b)\w")
I_OTHER_RE = re.compile(r"\b(?:i(?! (?:\w+ )?(?:approve|agree|confirm)\b)|we)\b")
TYPED_DO_RE = re.compile(r"^(?:(?:also|now|just|only|then|first|kindly|go ahead and|go and|feel free to) )*(?:(?:(?:merge|rerun|restart|install|reinstall|deploy|enable|disable|upgrade|publish|push|reopen|rebuild|add|apply|create|continue|carry on|keep|retain|reload|upload|download|rename|archive|migrate|replace|restore|revert|import|allow|grant|accept|include|submit|retry|repeat|register|refresh|lower|increase|reduce|commit|configure|adjust|edit|resolve|unblock|assign|convert|generate|prepare|email|wipe|delete|remove|erase|drop|rotate|finish|switch|turn|tidy|fix|send|buy|approve|land|permit|authorise|authorize|reinstate|uninstall|discard|dismiss|undo|destroy|overwrite|shrink|finalise|finalize|renew|leave|override)|(?:run|start|set|update|post|pull|close|open|clean|copy|move|use|make|build|change|write|save|complete|load|sync|index|scan|test|release|launch|ship|schedule|export|connect|link|put|mark|record|extend|raise|limit|stage|tag|label|patch|swap|queue|print|draft|try|bring|pause|format|reset|sign|clear|hide|show|lift|stop|cancel|trash|purge|mail|share|order|pay|charge|reply|forward|boot) (?:it|them|this|that|these|those|the|a|an|all|any|both|each|every\w*|my|our|your|old|new|only|just|prs?|pull|agent|agents|tests?|backups?|up|on|off|out|down the|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|and|then|live|again|now|josa|colab|codex|claude|hermes|openclaw|paperclip|docker|github|cloudflare|railway|supabase|cloud|server|worker|guard|production|staging|main|edge|emails?|boot|recovery|encryption|settings|[c-h]|disks?|drives?|caches?|ai rules|ward|psychsift|\w*\d\w*)(?!\w)|(?:run|start|update|post|build|ship|release|launch|sync|test|close)$|back (?:it|them|this|that|up|everything|all)\b|do (?:it|this|that|these|those|them|both|all|the|everything|so|as)\b|go(?= live\b))(?! (?:me|of|my mind|questions?|is|are|was|were|looks?|seems?|has|will|call|enough)\b)\b|go(?:$| (?:ahead|for it|now|live|with)\b)|proceed\b|(?:check|review|test|verify)(?: \w+)?(?: and| then)+ (?:(?:merge|rerun|restart|install|reinstall|deploy|enable|disable|upgrade|publish|push|reopen|rebuild|add|apply|create|continue|carry on|keep|retain|reload|upload|download|rename|archive|migrate|replace|restore|revert|import|allow|grant|accept|include|submit|retry|repeat|register|refresh|lower|increase|reduce|commit|configure|adjust|edit|resolve|unblock|assign|convert|generate|prepare|email|wipe|delete|remove|erase|drop|rotate|finish|switch|turn|tidy|fix|send|buy|approve|land|permit|authorise|authorize|reinstate|uninstall|discard|dismiss|undo|destroy|overwrite|shrink|finalise|finalize|renew|leave|override)|(?:run|start|set|update|post|pull|close|open|clean|copy|move|use|make|build|change|write|save|complete|load|sync|index|scan|test|release|launch|ship|schedule|export|connect|link|put|mark|record|extend|raise|limit|stage|tag|label|patch|swap|queue|print|draft|try|bring|pause|format|reset|sign|clear|hide|show|lift|stop|cancel|trash|purge|mail|share|order|pay|charge|reply|forward|boot) (?:it|them|this|that|these|those|the|a|an|all|any|both|each|every\w*|my|our|your|old|new|only|just|prs?|pull|agent|agents|tests?|backups?|up|on|off|out|down the|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|and|then|live|again|now|josa|colab|codex|claude|hermes|openclaw|paperclip|docker|github|cloudflare|railway|supabase|cloud|server|worker|guard|production|staging|main|edge|emails?|boot|recovery|encryption|settings|[c-h]|disks?|drives?|caches?|ai rules|ward|psychsift|\w*\d\w*)(?!\w)|(?:run|start|update|post|build|ship|release|launch|sync|test|close)$|back (?:it|them|this|that|up|everything|all)\b|do (?:it|this|that|these|those|them|both|all|the|everything|so|as)\b|go(?= live\b))\b)")
TYPED_GRANT_RE = re.compile(r"\b(?:(?<!if )(?<!before )(?<!until )(?<!unless )(?<!whether )(?<!when )(?<!once )(?<!after )(?<!say )(?<!think )(?<!said )i (?:(?:do|hereby|also|now|fully|happily|just|formally|explicitly|therefore|still|only) )*(?:(?:approve|authori[sz]e|consent|permit)(?! (?:of|in)\b)|confirm(?=$| (?:it|this|that|the|yes|you|my|both|all|\w+ing)\b(?! (?:is|was|looks|seems)\b))|agree(?=$| (?:to|and|please|it|this|that|you|they|we)\b(?! (?:is|was|looks|seems)\b))|allow(?! that\b))|i (?:have|ve) (?:already |now )?approved|i (?:\w+ )?give (?:you )?(?:my |full |explicit )*(?:permission|approval|consent)|you have my (?:\w+ )?(?:permission|approval|consent|ok|okay)|permission (?:is )?(?:given|granted)|(?<!said )(?<!says )(?<!say )(?<!saying )(?<!should we )(?<!should i )go ahead|(?:is|are) (?:also |hereby )?(?:approved|authori[sz]ed)(?! by\b)|i (?:want|would like|d like) (?:you|it|this|them) (?:to )?(?:(?:merge|rerun|restart|install|reinstall|deploy|enable|disable|upgrade|publish|push|reopen|rebuild|add|apply|create|continue|carry on|keep|retain|reload|upload|download|rename|archive|migrate|replace|restore|revert|import|allow|grant|accept|include|submit|retry|repeat|register|refresh|lower|increase|reduce|commit|configure|adjust|edit|resolve|unblock|assign|convert|generate|prepare|email|wipe|delete|remove|erase|drop|rotate|finish|switch|turn|tidy|fix|send|buy|approve|land|permit|authorise|authorize|reinstate|uninstall|discard|dismiss|undo|destroy|overwrite|shrink|finalise|finalize|renew|leave|override)|(?:run|start|set|update|post|pull|close|open|clean|copy|move|use|make|build|change|write|save|complete|load|sync|index|scan|test|release|launch|ship|schedule|export|connect|link|put|mark|record|extend|raise|limit|stage|tag|label|patch|swap|queue|print|draft|try|bring|pause|format|reset|sign|clear|hide|show|lift|stop|cancel|trash|purge|mail|share|order|pay|charge|reply|forward|boot) (?:it|them|this|that|these|those|the|a|an|all|any|both|each|every\w*|my|our|your|old|new|only|just|prs?|pull|agent|agents|tests?|backups?|up|on|off|out|down the|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|and|then|live|again|now|josa|colab|codex|claude|hermes|openclaw|paperclip|docker|github|cloudflare|railway|supabase|cloud|server|worker|guard|production|staging|main|edge|emails?|boot|recovery|encryption|settings|[c-h]|disks?|drives?|caches?|ai rules|ward|psychsift|\w*\d\w*)(?!\w)|(?:run|start|update|post|build|ship|release|launch|sync|test|close)$|back (?:it|them|this|that|up|everything|all)\b|do (?:it|this|that|these|those|them|both|all|the|everything|so|as)\b|go(?= live\b))|happy for (?:you|it|this|them) to (?:(?:merge|rerun|restart|install|reinstall|deploy|enable|disable|upgrade|publish|push|reopen|rebuild|add|apply|create|continue|carry on|keep|retain|reload|upload|download|rename|archive|migrate|replace|restore|revert|import|allow|grant|accept|include|submit|retry|repeat|register|refresh|lower|increase|reduce|commit|configure|adjust|edit|resolve|unblock|assign|convert|generate|prepare|email|wipe|delete|remove|erase|drop|rotate|finish|switch|turn|tidy|fix|send|buy|approve|land|permit|authorise|authorize|reinstate|uninstall|discard|dismiss|undo|destroy|overwrite|shrink|finalise|finalize|renew|leave|override)|(?:run|start|set|update|post|pull|close|open|clean|copy|move|use|make|build|change|write|save|complete|load|sync|index|scan|test|release|launch|ship|schedule|export|connect|link|put|mark|record|extend|raise|limit|stage|tag|label|patch|swap|queue|print|draft|try|bring|pause|format|reset|sign|clear|hide|show|lift|stop|cancel|trash|purge|mail|share|order|pay|charge|reply|forward|boot) (?:it|them|this|that|these|those|the|a|an|all|any|both|each|every\w*|my|our|your|old|new|only|just|prs?|pull|agent|agents|tests?|backups?|up|on|off|out|down the|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|and|then|live|again|now|josa|colab|codex|claude|hermes|openclaw|paperclip|docker|github|cloudflare|railway|supabase|cloud|server|worker|guard|production|staging|main|edge|emails?|boot|recovery|encryption|settings|[c-h]|disks?|drives?|caches?|ai rules|ward|psychsift|\w*\d\w*)(?!\w)|(?:run|start|update|post|build|ship|release|launch|sync|test|close)$|back (?:it|them|this|that|up|everything|all)\b|do (?:it|this|that|these|those|them|both|all|the|everything|so|as)\b|go(?= live\b))|(?:you|claude|codex|hermes|openclaw|the agents?|agents|an agent) (?:can|may) (?:now |also |please |just )*(?:(?:merge|rerun|restart|install|reinstall|deploy|enable|disable|upgrade|publish|push|reopen|rebuild|add|apply|create|continue|carry on|keep|retain|reload|upload|download|rename|archive|migrate|replace|restore|revert|import|allow|grant|accept|include|submit|retry|repeat|register|refresh|lower|increase|reduce|commit|configure|adjust|edit|resolve|unblock|assign|convert|generate|prepare|email|wipe|delete|remove|erase|drop|rotate|finish|switch|turn|tidy|fix|send|buy|approve|land|permit|authorise|authorize|reinstate|uninstall|discard|dismiss|undo|destroy|overwrite|shrink|finalise|finalize|renew|leave|override)|(?:run|start|set|update|post|pull|close|open|clean|copy|move|use|make|build|change|write|save|complete|load|sync|index|scan|test|release|launch|ship|schedule|export|connect|link|put|mark|record|extend|raise|limit|stage|tag|label|patch|swap|queue|print|draft|try|bring|pause|format|reset|sign|clear|hide|show|lift|stop|cancel|trash|purge|mail|share|order|pay|charge|reply|forward|boot) (?:it|them|this|that|these|those|the|a|an|all|any|both|each|every\w*|my|our|your|old|new|only|just|prs?|pull|agent|agents|tests?|backups?|up|on|off|out|down the|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|and|then|live|again|now|josa|colab|codex|claude|hermes|openclaw|paperclip|docker|github|cloudflare|railway|supabase|cloud|server|worker|guard|production|staging|main|edge|emails?|boot|recovery|encryption|settings|[c-h]|disks?|drives?|caches?|ai rules|ward|psychsift|\w*\d\w*)(?!\w)|(?:run|start|update|post|build|ship|release|launch|sync|test|close)$|back (?:it|them|this|that|up|everything|all)\b|do (?:it|this|that|these|those|them|both|all|the|everything|so|as)\b|go(?= live\b)))\b|^approved?(?! by\b)\b")
TYPED_RULE_RE = re.compile(r"(?<!\bit )(?<!\bthis )(?<!\bthat )(?<!\bthey )(?<!\bwe )(?<!\bi )\b(?:(?:may|can) (?:also |now |only )*(?:go live|run|count|open|be (?:merged|installed|run|read|used|removed|deleted|kept|put|posted|opened|closed|moved|copied|restarted|shown|hidden|published|updated|added|uploaded))|must (?:also |always |only )*(?:need|be (?:cancelled|kept|hidden|removed|refused)))\b")
VAGUE_RE = re.compile(r"\b(?:(?<!no )(?<!not )worr(?:y|ies|ied|ying)|scar(?:y|es|ed)|(?:some|more) thought|(?:change|mind) my mind|my (?:list|words)|your (?:head|brain)|the discussion|(?:in|for) (?:principle|theory|discussion|later)|for (?:my|your|a|the) (?:review|discussion|opinion)|rubbish|scratch that|run (?:it|this|that|them) (?:by|past)|(?:raise|discuss|check|bring) (?:\w+ ){0,2}with(?! me\b)|(?:continue|keep|carry on) (?:looking|thinking|reading|checking|discussing|talking|the \w+sion)|move on(?! with)|(?:pull|try) the other one|(?:ask|email|call|ring|text|message|speak to|talk to|consult) (?!me\b|again\b|it\b|them\b|the\b|for\b|first\b|permission\b|codex\b|claude\b|hermes\b|openclaw\b)\w+(?: first)?$|(?:test|check|read|review|ask|look)(?! with me\b)(?: \w+){0,2} first$)\b|\b(?:is|are|looks?|seems?|feels?) (?:very |too |a bit |quite |so |rather )?(?:risky|scary|odd|weird|wrong|strange|unclear|bad|dangerous|unsafe)\b")
SOFT_RE = re.compile(r"^(?:(?:also|now|just|only|then|first|kindly) )*(create|continue|carry on|prepare|generate|assign|email|schedule|mark(?! [\w ]{1,60}\b(?:done|complete[d]?|closed|resolved|ready|merged)\b)|record|raise|write|make|draft|print|queue|use|change|load|try|test|share|reply|forward|bring|repeat|apply|build)\b(?!$| (?:again|now|please|to all)$| (?:it|them|this|that|these|those|both|all|everything)(?:$| (?:now|today|tonight|again|please|once|live|then|and)\b)| (?:the |an? )?(?:fix|patch|change|update|setting|label|option)s?\b| (?:the )?(?:\w+ )?(?:settings?|option|one)\b| (?:codex|claude|hermes|openclaw|colab)$| (?:it |them |this )?(?:to (?:a )?\d|and (?:merge|install|deploy|run|restart)\b))")
TYPED_YES_RE = re.compile(r"^(?=.*\b(?:y(?:es+|ep|eah?|up|se)?|k|ok|okay|sure|alright|please|pls|plz|absolutely|definitely|certainly|of course|fine|lgtm|looks good|sounds good|let s do it|lets do it|go ahe?d|do)\b)(?:(?:y(?:es+|ep|eah?|up|se)?|k|ok|okay|sure|alright|please|pls|plz|absolutely|definitely|certainly|of course|(?:that s |thats |that is )?fine(?: by me)?|lgtm|(?:looks|sounds) good(?: to me)?|let s do it|lets do it|go ahe?d|(?:please |pls |plz )?do(?= ?$)|you can(?= ?$)|oh|then|actually|thanks|thank you|thx|ta|cheers|asap|immediately|now) ?)+$")
TYPED_NAMES_RE = re.compile(r"^(?:but (?=just|only))?(?:(?:just|only|the|this|and|prs?|number|disks?|drives?|tasks?|https|github|com|pull) )*(?:prs?|disks?|drives?|tasks?)(?: please)?$")
TYPED_ASIDE_RE = re.compile(r"^(?:(?:no|not a|not an) (?:worries|problems?|objections?|issues?|concerns?|doubts?|need|changes)\b|(?:don t|do not|never|delete nothing|change nothing|nothing else|no (?:other|restarts?|more)|(?:with|without) (?:an?|the|any|one|two|no) (?:undo|backup|snapshot|restarts?))\b|(?:sure )?thing$|(?:cheers|thanks|thank you|of course|hi|hello|hey|claude|mate|josh)(?: \w+)?$)")
TYPED_LEAD_RE = re.compile(r"^(?:with|without|for|on|in|as|after|once|by|to|from|at|within|except|using)\b")
# A tap never covers sending, nor (in a task's own title and description) these further ways to delete or pay.
SEND_NEVER_RE = re.compile(r"\be ?mail(?:s|ed|ing)?\b|\bsend(?:s|ing)?\b(?! (?:(?:it|them|this|that) to )?me\b)|(?<!going )(?<!carry )(?<!straight )(?<!port )(?<!fast )\bforward(?:s|ing)? (?:it|this|that|them|the|a|an|my|all|to)\b|\b(?:sms|whatsapp)\b|\b(?:message|text|call|phone|ring|contact|notify|invite) (?:him|her|them|dr|mr|ms|mrs|mum|dad|my|everyone|(?:the |a )?(?:patients?|hospital|ward|team|clinic|family|doctors?|nurses?|pharmac\w*|gp|suppliers?|vendors?|sellers?|customers?|clients?|owner|landlord|bank|staff))\b|\brepl(?:y|ies|ying) to (?!me\b|josh\b|(?:this|the|that) (?:task|issue|comment|thread)\b)")
TASK_NEVER_RE = re.compile(r"\b(?:delet\w*|remov(?:ed|als)|eras(?:ed|ure)|wiped|purged|dropped|destroy\w*|rm|rmdir|unlink|uninstall\w*|overwrit\w*|shred\w*|empt(?:y|ies|ied|ying)|discard\w*|trash\w*|bins?|binned|binning|scrap(?:s|ped|ping)?|nuk(?:e|es|ed|ing)|expung\w*|obliterat\w*|prun(?:e|es|ed|ing)|rid of|(?:throw|thrown|throwing|toss|tossing|chuck|chucking) (?:\w+ ){0,4}(?:out|away)|clear(?:s|ed|ing)? (?:out|away|down|off|up|it|them|this|that|these|those|the|a|an|all|any|every\w*|my|our|old|unused|stale|some|another|new|more|to|from|\d+)|clean(?:s|ed|ing)? out|clean(?:s|ed|ing)? up (?:old|unused|stale|disk|space|files)|archiv(?:e|es|ing) (?:it|them|this|that|these|those|the|a|an|all|any|every\w*|my|our|old|unused|stale|some|another|new|more|to|from|\d+)|(?:turn|turns|turned|turning|switch|switches|switching) off|disabl\w*|kill\w*|terminat\w*|halt\w*|shut(?:s|ting)? down|force(?:d|s)? ?push\w*|push\w* (?:\w+ ){0,5}(?:force|f)|force with lease|rebas\w*|(?:rewrit|squash)\w* (?:\w+ )?history|(?<!\bin )(?<!same )order(?:s|ed|ing)? (?:it|them|this|that|these|those|the|a|an|all|any|every\w*|my|our|old|unused|stale|some|another|new|more|to|from|\d+)|renew\w*|charg(?:e|es|ed|ing)|bought|paid|purchased|refund\w*|invoices?|donat\w*|deposit\w*|subscrib\w*|upgrade (?:the |our |my )?(?:plan|subscription|account)|book(?:s|ed|ing)? (?:a|an|the|my)|hir(?:e|es|ing)|rent(?:s|ing)?|credit card|debit card|bank|transfer (?:money|funds)|dollars?|euros?|bucks|cents|mail(?:s|ed|ing)? (?:it|them|this|that|these|those|the|a|an|all|any|every\w*|my|our|old|unused|stale|some|another|new|more|to|from|\d+)|posts?(?:ed|ing)? (?!(?:\w+ ){0,8}(?:on|to|in) (?:this|the) (?:task|issue|ticket|thread)\b)(?:it|them|this|that|these|those|the|a|an|all|any|every\w*|my|our|old|unused|stale|some|another|new|more|to|from|\d+)|publish\w*|publication|shar(?:e|es|ed|ing) (?:it|them|this|that|these|those|the|a|an|all|any|every\w*|my|our|old|unused|stale|some|another|new|more|to|from|\d+)|shar(?:e|es|ed|ing) with|upload(?:s|ed|ing)?|submit(?:s|ted|ting)? (?:it|them|this|that|these|those|the|a|an|all|any|every\w*|my|our|old|unused|stale|some|another|new|more|to|from|\d+)|tweet\w*|broadcast\w*|announc\w*|fax\w*|dm)\b|haloperidol|valpro|epilim|lamotrigine|sertraline|agomelatine|bupropion|moclobemide|phenelzine|tranylcypromine|naltrexone|naloxone|methadone|buprenorphine|ketamine|methylphenidate|am(?:f|ph)etamine|modafinil|guanfacine|clonidine|benz?a?tropine|zopiclone|zolpidem|melatonin|promethazine|topiramate|gabapentin|pregabalin|acamprosate|disulfiram|thyroxine|donepezil|memantine|galantamine|rivastigmine|amisulpride|prazosin|morphine|codeine|oxycodone|fentanyl|paracetamol|ibuprofen|aspirin|warfarin|metformin|clozaril|clopine|acuphase|abilify|invega|seroquel|insulin|lithium|medic|drug|prescri|(?:apine|epine|epin|idone|prazine|azepam|zolam|oxetine|faxine|oxamine|citalopram|triptyline|ipramine|dosulepin|promazine|penthixol|pentixol|olol|sartan|statin|cillin|mycin|floxacin|prazole|oxaban|[a-z]{2}pril)\b|\bcharts?\b")
MONEY_RE = re.compile(r"[$\u20ac\u00a3\u00a5\u20b9]\s*\d|\b(?:a|au|us|nz|ca)\$|\b\d[\d,.]*\s?(?:dollars?|aud|usd|nzd|eur|gbp|inr|quid|pounds?|euros?)\b|\b(?:aud|usd|nzd|eur|gbp)\s?\d")


def _tap_readings(t: Any) -> Optional[list]:
    """The ways one text can be read: as it is, and with markdown, tags, links and joining marks taken out ("**Del**ete", "de-lete").
    None when letters outside a to z remain once accents are off, or letters are coded or spaced out: a look-alike could hide a word."""
    plain = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", str(t or "")))
    plain = "".join(c for c in plain if unicodedata.category(c) not in ("Cf", "Mn", "Me"))
    if (any((unicodedata.category(c)[0] == "L" and not c.isascii()) or "\U0001F110" <= c <= "\U0001F1FF" for c in plain)
            or re.search(r"&(?:#\w+|shy|zwj|zwnj|zerowidthspace);", plain, re.I | re.A) or re.search(r"(?:^| )(?:[a-z] ){3,}[a-z](?: |$)", _norm(plain))):
        return None
    bare = re.sub(r"[*_`~\\[\]]", "", re.sub(r"\]\([^)]*\)", "", re.sub(r"<[^>]*>", "", plain)))
    return [_norm(plain), _norm(bare), _norm(re.sub(r"(?<=[a-zA-Z])[-.\u00b7/](?=[a-zA-Z])", "", bare))]


def tap_never(*texts: Any) -> bool:
    readings = [_tap_readings(t) for t in texts if t]
    return any(r is None or any(TAP_NEVER_RE.search(x) or SEND_NEVER_RE.search(x) for x in r) for r in readings)


def tap_task_problem(issue: Any) -> str:
    """Why a tap can't cover this task ("" when it can). Its title and description say what the work will do; the card's own question may
    not. Text that was not loaded refuses. An empty description must be None or ""."""
    if (not isinstance(issue, dict) or not isinstance(issue.get("title"), str) or not _norm(issue["title"]) or "description" not in issue
            or not (issue["description"] is None or isinstance(issue["description"], str))):
        return "task text missing"
    text = (issue["title"], issue["description"] or "")
    return "the task itself needs his typed words" if (tap_never(*text) or any(
        MONEY_RE.search(unicodedata.normalize("NFKC", t).lower()) or any(TASK_NEVER_RE.search(r) for r in _tap_readings(t)) for t in text) or owner_only(*text)) else ""


def _no_report_back(said: str) -> str:
    """Asking to hear back after a real go-ahead is fine, so that part is left out."""
    def keep(m: "re.Match[str]") -> str:
        before = said[:m.start()]
        return "" if re.search(r" (?:how|when|once) ", m.group()) or not re.fullmatch(r"(?:(?:yes|yep|yeah|ok|okay|sure|please|and|then)(?: |$))+", before) else m.group()
    return REPORT_BACK_RE.sub(keep, said)


def _unsure(said: str) -> bool:
    """Hesitation, a question, or only "I have seen it". `said` is normalised text."""
    label = _no_report_back(said)
    return bool(HEDGE_RE.search(label) or ASKS_RE.search(label) or (SEEN_RE.search(label) and not GRANT_RE.search(label)))


def _plain_button(said: str, steps: list) -> bool:
    """A button the card does not mark as approving. `label` is what comes before any condition."""
    label = _no_report_back(said)
    rest = BUTTON_SAY_RE.sub("", label).strip()
    if rest == label or I_OTHER_RE.search(rest):
        return False
    if not rest or BUTTON_TAIL_RE.search(rest):
        return True
    word = re.sub(r"^(?:(?:but|and|then|so|just|only|also|the|you can|you may) )+", "", rest).split(" ")[0]
    before = BUTTON_APPROVE_RE.search(label)
    return (len(word) > 2 and word in steps) or bool(
        before and BUTTON_OBJECT_RE.search(rest)
        and (not before.group().endswith("confirm") or any(len(x) > 2 and x in rest.split(" ") for x in steps)))


def _names_ask(body: str, steps: list) -> bool:
    """After a yes: only the name of what was asked ("just PR 13", "the disk"), or the asked step as "restarting"."""
    left = " ".join(w for w in body.split(" ") if w not in steps)
    ing = re.match(r"(?!review|check|look|read|think|test)([a-z]{3,}?)ing\b", body)
    return left == "" or bool(TYPED_NAMES_RE.search(left) or TYPED_NAMES_RE.search(left.removesuffix(" please") + " pr")) or bool(ing and ing[1] in steps)


def _typed_grant(words: Any, steps: list) -> bool:
    """His typed words count only when they grant something: a bare yes, or a clause that approves or says what to do. Clauses are read in
    order. Courtesy, conditions and limits are passed over; the first clause with anything else in it must be the grant. A first sentence
    with no yes before it may hold the grant further on ("After the test, add it")."""
    yes = False
    words = re.sub("[\U0001F44D\U0001F44C\u2705]", " yes ", str(words))
    for n, sentence in enumerate(re.split(r"[.;!?\n]+(?=\s|$)|\n|\s[-\u2013\u2014]+\s|\u2014", str(words))):
        for part in re.split(r"[,:](?=\s|$)|[()]", sentence):
            clause = " ".join(CARD_SAFE_IDIOM_RE.sub(" ", _norm(part)).split())
            if not clause:
                continue
            if TYPED_YES_RE.search(f"yes {clause}" if yes else clause):
                yes = True
                continue
            body = OPENERS_RE.sub("", clause)
            first = body.split(" ")[0]
            if body != clause and re.search(r"^(?:y|yes|yep|yeah|yup|ok|okay|sure|alright)\b", clause):
                yes = True
            granted, soft = bool(TYPED_GRANT_RE.search(clause)), SOFT_RE.search(body)
            if not granted and (VAGUE_RE.search(clause) or (soft and soft[1] not in steps)):
                return False
            if yes and _names_ask(body, steps):
                return True
            if TYPED_DO_RE.search(body) or (len(first) > 2 and not TYPED_ASIDE_RE.search(body) and first in steps) or granted or (
                    not yes and n == 0 and re.search(r"^(?:hide|show|move|copy|close|open)$", clause) and _norm(sentence) != clause):
                return True
            whole = _no_report_back(f"yes {body}" if yes else clause)
            rest = BUTTON_SAY_RE.sub("", whole).strip()
            if not rest or (rest != whole and (BUTTON_TAIL_RE.search(rest) or TYPED_DO_RE.search(OPENERS_RE.sub("", rest)) or TYPED_ASIDE_RE.search(rest) or COND_RE.match(rest))):
                yes = True
                continue
            if _no_report_back(" " + clause).strip() == "" or TYPED_ASIDE_RE.search(body) or COND_RE.match(body) or (not yes and TYPED_LEAD_RE.search(body)):
                continue
            return not yes and n == 0 and bool(TYPED_GRANT_RE.search(_norm(sentence)) or TYPED_RULE_RE.search(_norm(sentence)))
    return yes


def typed_refused(words: Any, step: Any = "") -> bool:
    """True when his own typed words hesitate, ask or refuse, or grant nothing. Much narrower than the button rules: a long, ordinary approval may say
    "stop", "without" or "delete nothing"."""
    said, steps = " ".join(CARD_SAFE_IDIOM_RE.sub(" ", _norm(words)).split()), _norm(step).split()
    if not said:
        return False
    if _unsure(said) or TYPED_REFUSE_RE.search(said):
        return True
    if re.search(r"\?\s*$", str(words)) and not re.search(r"\b(?:i approve|approved|i confirm|go ahead|please)\b", said):
        return True
    start = TYPED_NO_START_RE.search(said)
    if start and OPENERS_RE.sub("", start.group()).split(" ")[0] not in steps:
        return True
    if not _typed_grant(words, steps):
        return True
    dont = TYPED_DONT_RE.search(said)
    if not dont:
        return False
    what = dont.group(2).strip().split(" ")[0]   # "yes, don't merge it" refuses; "yes, but don't touch X" and "yes, don't delete anything" are a yes with a limit
    limit = re.search(r"\b(?:but|and) $", dont.group(1)) or re.search(r"\b(?:anything|anyone)\b", dont.group(2))
    return not dont.group(1) or not limit or not what or what in ("do", "approve", "merge", "run", "proceed", "go", "start") or what in steps


def read_yes(text: Any, step: Any = "", approves: bool = False, typed: bool = False) -> tuple[str, str]:
    """(reading, condition): "yes", "conditional" or "no". The condition, in his words, is given even beside a "no", so a caller
    that doesn't judge the words can still hold for it. `step` may also name the target. `approves`: the card marks this button
    as an approving one, so it need not open with a yes; a refusal or a condition in it still counts. `typed`: his typed words,
    not a button."""
    raw = str(text or "")
    for name in str(step or "").split():   # a joined-up name such as restart-after-update is not a condition
        if re.search(r"\w[-_/:.#]\w", name, re.A):
            raw = re.sub(rf"(?<![\w-]){re.escape(name)}(?![\w-])", " it ", raw, flags=re.I | re.A)
    label = CARD_SAFE_IDIOM_RE.sub(" ", _norm(raw))
    label = " ".join((MARKED_IDIOM_RE.sub(" ", label) if approves else label).split())
    steps = _norm(step).split()
    # "Tell me once it is done" in his typed words asks to hear back; it is not a condition. Any other condition still is.
    asked = _no_report_back(label).strip() if typed else label
    found = COND_RE.search(asked)
    condition = asked[found.start():] if found else ""
    if "?" in raw or not re.search(r"[a-z]", label) or CARD_NO_RE.search(label) or not (approves or CARD_YES_RE.match(label)):
        return "no", condition
    if _unsure(label) or (typed_refused(raw, step) if typed else re.search(r"\byet\b", label) or VAGUE_RE.search(label)):
        return "no", condition
    if not approves and not typed and not _plain_button(label[:found.start()].strip() if found else label, steps):
        return "no", condition
    if any(not set(w.split()) <= set(steps) for w in REFUSE_RE.findall(label)):
        return "no", condition
    if not approves and not condition and "once" in asked.split() and not ONCE_RE.match(label):
        return "no", condition
    kept = [r for r in KEEP_RE.findall(label)]
    if kept and not approves and not (len(kept) == 1 and KEEP_SAFE_RE.search(label)):
        return "no", condition
    for rest in kept:   # "keep it off" is a no; "keep the backup" is a yes unless the step is about the backup
        if KEEP_AS_IS_RE.search(rest) or any(len(w) > 3 and w.rstrip("s") in x for w in rest.split() for x in steps):
            return "no", condition
    return ("conditional" if condition else "yes"), condition


def card_says_yes(option: Any, step: Any = "", approves: Optional[bool] = None) -> bool:
    """A tapped button counts by itself, whatever its length, only when it is an approving one with no condition. `approves` is
    the card's own mark: True, False, or None when the card carries none (then its words must be a plain yes)."""
    return approves in (None, True) and read_yes(option, step, approves is True)[0] == "yes" and not RELAY_RE.search(_norm(option))


# How a condition was seen to be met. A fixed list: free text such as "CI failed" is never read as proof. Details go in `ref`.
CONDITION_HOW = ("checks-passed", "review-approved", "time-reached", "step-done", "owner-confirmed")


def condition_met(condition: str, met: Any, said: dt.datetime, now: dt.datetime) -> bool:
    """`met` = {condition, met: True, how, at, ref?}: all of his condition word for word, that it is met, how (CONDITION_HOW)
    and when, after his yes. Anything less is "not yet"."""
    if (not isinstance(met, dict) or met.get("met") is not True or not isinstance(met.get("condition"), str)
            or _norm(met["condition"]) != condition or met.get("how") not in CONDITION_HOW):
        return False
    try:
        at = _t(met.get("at"), "condition_met.at")
    except Refused:
        return False
    return said < at <= now + SKEW


def check_relay(rec: dict[str, Any], owner_accounts: Iterable[str]) -> bool:
    """False when the record is not a relay, True when it is traced; raises Refused when it can't be traced. `relay` (inside the
    signature) = {message_id, place, account, words, kind: typed|tap}. The record's own words must be his exact words, so every
    other check reads what he said and not what an agent wrote about it."""
    said = rec.get("words") if rec["kind"] == "typed" else (rec.get("card") or {}).get("option")
    if "relay" not in rec and not RELAY_RE.search(_norm(said)):
        return False
    r = rec.get("relay")
    if (not isinstance(r, dict) or not all(isinstance(r.get(k), str) and r[k].strip() for k in ("message_id", "place", "account", "words"))
            or r.get("kind") != ("typed" if rec["kind"] == "typed" else "tap") or r["account"] not in set(owner_accounts)
            or r["words"] != said or RELAY_RE.search(_norm(said)) or len(r["message_id"].strip()) < 4):
        raise Refused("relay-not-traced", "needs his message id, its place, his verified account and his exact words as the record's own words")
    return True


HARD_LINES = {"clinical-signoff", "wa-health-send", "patient-data", "secrets", "new-spend", "unrecoverable-delete"}
CARD_ID_RE = re.compile(r"^[\w.:-]{3,128}$")


class Refused(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def canonical(rec: dict[str, Any]) -> bytes:
    body = {k: v for k, v in rec.items() if k != "sig"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _t(value: Any, what: str) -> dt.datetime:
    try:
        t = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise Refused("bad-time", what)
    if t.tzinfo is None:
        raise Refused("bad-time", what + " has no timezone")
    return t


def issue(private_key, *, rec_id: str, kind: str, claude_msg_id: str, said_at: str, expires_at: str,
          targets: list[str], steps: list[str], risk: str = "low", words: str = "",
          card: Optional[dict] = None, key_id: str = "k1", issued_at: Optional[str] = None,
          extra: Optional[dict] = None) -> dict[str, Any]:
    rec: dict[str, Any] = {"v": VERSION, "id": rec_id, "kind": kind, "claude_msg_id": claude_msg_id,
                           "said_at": said_at, "issued_at": issued_at or dt.datetime.now(dt.timezone.utc).isoformat(),
                           "expires_at": expires_at, "scope": {"targets": sorted(targets), "steps": sorted(steps)},
                           "risk": risk, "key_id": key_id}
    if kind == "typed":
        rec["words"] = words
    elif kind == "card":
        rec["card"] = card
    else:
        raise Refused("bad-kind")
    for k, v in (extra or {}).items():  # phase 2: channel, chat, msg_ref, taken_by (all inside the signature)
        if k in rec or k == "sig":
            raise Refused("bad-extra", k)
        rec[k] = v
    rec["sig"] = base64.b64encode(private_key.sign(canonical(rec))).decode()
    return rec


def _shape(rec: dict[str, Any]) -> None:
    if not isinstance(rec, dict) or rec.get("v") != VERSION:
        raise Refused("bad-version")
    if not (rec.get("claude_msg_id") or rec.get("msg_ref")):
        raise Refused("missing-field", "claude_msg_id|msg_ref")
    for f in ("id", "kind", "said_at", "expires_at", "scope", "risk", "key_id", "sig"):
        if not rec.get(f):
            raise Refused("missing-field", f)
    sc = rec["scope"]
    if not (isinstance(sc, dict) and isinstance(sc.get("targets"), list) and isinstance(sc.get("steps"), list)
            and sc["targets"] and sc["steps"]):
        raise Refused("bad-scope")
    if rec["kind"] == "typed":
        if not str(rec.get("words") or "").strip():
            raise Refused("missing-field", "words")
    elif rec["kind"] == "card":
        c = rec.get("card")
        if not (isinstance(c, dict) and CARD_ID_RE.match(str(c.get("id", ""))) and c.get("question") and c.get("option")):
            raise Refused("bad-card")
    else:
        raise Refused("bad-kind")
    if rec["risk"] not in ("low", "hard_line"):
        raise Refused("bad-risk")


def verify(rec: dict[str, Any], request: dict[str, Any], *, public_keys: dict[str, Any], agent: str,
           now: Optional[dt.datetime] = None, acted: Optional[set] = None, owner_accounts: Iterable[str] = ()) -> dict[str, Any]:
    """Raise Refused unless `rec` validly authorises `request` ({target, step, hard_line?, question?, condition_met?}) for `agent`.

    The agent's own classifier supplies request['hard_line'] (a class name or None); the record's `risk` is
    only a second signal, never the sole one, so a card cannot be downgraded to low risk by the sender."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if agent not in AGENTS:
        raise Refused("unknown-agent", agent)
    _shape(rec)
    pub = public_keys.get(rec["key_id"])
    if pub is None:
        raise Refused("unknown-key")
    try:
        pub.verify(base64.b64decode(rec["sig"], validate=True), canonical(rec))
    except Exception:
        raise Refused("bad-signature")
    said, exp = _t(rec["said_at"], "said_at"), _t(rec["expires_at"], "expires_at")
    if exp <= now:
        raise Refused("expired")
    if said > now + SKEW:
        raise Refused("bad-time", "said_at in the future")
    if exp - said > MAX_TTL:
        raise Refused("ttl-too-long")
    text = rec.get("words") or json.dumps(rec.get("card"), ensure_ascii=False)
    if (ESTOP_RE.search(text) or request.get("step") == "estop-release"
            or owner_only(text, request.get("question"), rec.get("question"),
                          idents=(*rec["scope"]["steps"], *rec["scope"]["targets"], request.get("target"),
                                  request.get("step")))):
        raise Refused("estop-josh-only")
    hard = request.get("hard_line")
    if hard is not None and hard not in HARD_LINES:
        raise Refused("unknown-hard-line", str(hard))
    tapped = rec["kind"] == "card" or (isinstance(rec.get("relay"), dict) and rec["relay"].get("kind") != "typed")
    card = rec["card"] if rec["kind"] == "card" else {}
    if (tapped and (hard or rec["risk"] == "hard_line" or tap_never(card.get("option"), card.get("question"), rec.get("words"), rec.get("question"),
                                                                    request.get("question"), request.get("target"), request.get("step"))
                    or ((request.get("step") == "openclaw-run" or "issue" in request) and tap_task_problem(request.get("issue"))))
            or (hard and TAP_WORDS_RE.search(_norm(rec.get("words"))))):
        raise Refused("hard-line-needs-typed-words")
    if hard and rec["risk"] != "hard_line":
        # A record signed as low risk never covers a request the agent classes as a hard line: the signer checked
        # it against the low-risk rules only (e.g. a bare yes), so it cannot be used for something heavier.
        raise Refused("hard-line-needs-hard-line-record")
    if request.get("target") not in rec["scope"]["targets"] or request.get("step") not in rec["scope"]["steps"]:
        raise Refused("scope-mismatch")
    relayed = check_relay(rec, owner_accounts)
    reading, condition = read_yes(rec["words"] if rec["kind"] == "typed" else card.get("option"), f"{request.get('step')} {request.get('target')}",
                                  card.get("approves") is True, rec["kind"] == "typed")
    if card.get("approves", True) is not True or (reading == "no" and (rec["kind"] == "card" or relayed)):
        raise Refused("card-not-affirmative" if rec["kind"] == "card" else "relay-not-affirmative")
    if rec["kind"] == "typed" and typed_refused(rec["words"], f"{request.get('step')} {request.get('target')}"):
        raise Refused("words-not-affirmative")
    if rec["kind"] == "card" and request.get("question") != rec["card"]["question"]:
        raise Refused("card-question-mismatch")
    if condition and not condition_met(condition, request.get("condition_met"), said, now):
        raise Refused("condition-not-met-yet", condition)
    if acted is not None and (rec["id"], request["target"], request["step"]) in acted:
        raise Refused("already-used")
    return {"ok": True, "agent": agent, "record_id": rec["id"], "kind": rec["kind"],
            "target": request["target"], "step": request["step"], "claude_msg_id": rec.get("claude_msg_id") or rec.get("msg_ref"),
            **({"condition_met": dict(request["condition_met"])} if condition else {})}


def load_public_keys(obj: dict[str, str]) -> dict[str, Any]:
    from cryptography.hazmat.primitives.serialization import load_pem_public_key
    return {k: load_pem_public_key(v.encode()) for k, v in obj.items()}


def default_decision_log_path() -> Path:
    """Private host path outside public repositories for the append-only approval decision log."""
    env_path = os.environ.get("APPROVAL_DECISION_LOG_PATH", "").strip()
    if env_path:
        return Path(env_path).expanduser()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA", "").strip()
        root = Path(base) if base else (Path.home() / "AppData" / "Local")
        return root / "ai-rules" / "approval-decisions.jsonl"
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    root = Path(xdg) if xdg else (Path.home() / ".local" / "state")
    return root / "ai-rules" / "approval-decisions.jsonl"


def _clean_decision_field(name: str, value: Any, *, max_len: int = 160, block_numeric_id: bool = False) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"decision log field {name!r} is empty")
    if len(text) > max_len:
        raise ValueError(f"decision log field {name!r} exceeds {max_len} chars")
    if _SECRET_SHAPE_RE.search(text):
        raise ValueError(f"decision log field {name!r} looks like a secret")
    if block_numeric_id and _NUMERIC_ID_RE.fullmatch(text):
        raise ValueError(f"decision log field {name!r} must not be a raw numeric account ID")
    if not _STRUCTURED_ID_RE.fullmatch(text) or _ACTION_FORBIDDEN_RE.search(text):
        raise ValueError(f"decision log field {name!r} must be a canonical identifier with no free text, PHI hints, or embedded account IDs")
    return text


def _clean_decision_action(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError("decision log field 'action' is empty")
    if len(text) > 200:
        raise ValueError("decision log field 'action' exceeds 200 chars")
    if _SECRET_SHAPE_RE.search(text):
        raise ValueError("decision log field 'action' looks like a secret")
    if _PR_ACTION_RE.fullmatch(text):
        return text
    if (_SCOPED_ACTION_RE.fullmatch(text) or _PR_STEP_ACTION_RE.fullmatch(text)) and not _ACTION_FORBIDDEN_RE.search(text):
        return text
    raise ValueError("decision log field 'action' must be a structured identifier (repo#pr@sha or target:step) with no free text or IDs")


_ROW_FIELDS = ("at_awst", "request_id", "action", "decision", "decider", "channel", "recorded_by")


def _clean_decision_row(at_awst: str, request_id: Any, action: Any, decision: Any, decider: Any, channel: Any,
                        recorded_by: Any) -> dict[str, str]:
    """The one gate for every logged row, new or retried. Raises ValueError."""
    dec = str(decision or "").strip().lower()
    if dec not in _DECISION_VALUES:
        raise ValueError(f"decision must be yes or no, got {decision!r}")
    return {
        "at_awst": at_awst,
        "request_id": _clean_decision_field("request_id", request_id, max_len=128, block_numeric_id=True),
        "action": _clean_decision_action(action),
        "decision": dec,
        "decider": _clean_decision_field("decider", decider, max_len=80, block_numeric_id=True),
        "channel": _clean_decision_field("channel", channel, max_len=64, block_numeric_id=True),
        "recorded_by": _clean_decision_field("recorded_by", recorded_by, max_len=80, block_numeric_id=True),
    }


def _parse_spool_row(line: bytes) -> dict[str, str]:
    """Re-check a retry row exactly like a new one; unknown fields are dropped."""
    item = json.loads(line.decode("utf-8"))
    if not isinstance(item, dict) or not all(isinstance(item.get(f), str) for f in _ROW_FIELDS):
        raise ValueError("retry row does not have the seven text fields")
    at = dt.datetime.fromisoformat(item["at_awst"].replace("Z", "+00:00"))
    if at.tzinfo is None:
        raise ValueError("retry row time has no timezone")
    return _clean_decision_row(**{**{f: item[f] for f in _ROW_FIELDS},
                                  "at_awst": at.astimezone(AWST).isoformat(timespec="seconds")})


def _parse_lines(path: Path, parse: Callable[[bytes], Any], what: str) -> tuple[list[Any], list[bytes]]:
    """Parse each line on its own, so one bad line never hides the rest. Returns (parsed, bad raw lines)."""
    good: list[Any] = []
    bad: list[bytes] = []
    errs: set[str] = set()
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return good, bad
    for line in filter(None, (x.strip() for x in data.split(b"\n"))):
        try:
            good.append(parse(line))
        except (ValueError, OverflowError, RecursionError) as exc:
            bad.append(line)
            errs.add(type(exc).__name__)
    if bad:
        logger.warning("approval decision log: %d bad %s row(s) set aside (err=%s)", len(bad), what, ",".join(sorted(errs)))
    return good, bad


def _cap_pending(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    if len(rows) > _MAX_PENDING_DECISIONS:
        logger.warning("approval decision log retry queue full; %d row(s) NOT logged", len(rows) - _MAX_PENDING_DECISIONS)
    return rows[:_MAX_PENDING_DECISIONS]


class _DaemonQueue:
    """Runs jobs in order on one short-lived daemon thread, so a stalled job holds up neither the caller nor process
    exit, and never piles up threads."""

    def __init__(self, name: str, on_error: Callable[[BaseException], Any]):
        self._name, self._on_error = name, on_error
        self._jobs: "collections.deque[tuple[Callable[[], Any], threading.Event]]" = collections.deque()
        self._cv = threading.Condition()
        self._busy = False

    def put(self, job: Callable[[], Any], cap: int) -> Optional[threading.Event]:
        """Queue one job; None if full. RuntimeError if no thread can start: the job is kept for the next call."""
        done = threading.Event()
        with self._cv:
            if len(self._jobs) >= cap:
                return None
            self._jobs.append((job, done))
            start, self._busy = not self._busy, True
        if start:
            try:
                threading.Thread(target=self._drain, name=self._name, daemon=True).start()
            except RuntimeError:
                with self._cv:
                    self._busy = False
                raise
        return done

    def _drain(self) -> None:
        while True:
            with self._cv:
                if not self._jobs:
                    self._busy = False
                    self._cv.notify_all()
                    return
                job, done = self._jobs.popleft()
            try:
                job()
            except BaseException as exc:  # noqa: BLE001 - no log fault may reach the approval path or stop later rows
                self._on_error(exc)
            finally:
                done.set()

    def wait_idle(self, timeout: float) -> bool:
        with self._cv:
            return self._cv.wait_for(lambda: not self._busy and not self._jobs, timeout)


_writes = _DaemonQueue("approval-decision-log",
                       lambda exc: logger.warning("approval decision not logged (err=%s)", type(exc).__name__))
# Warnings raised on the approval's own thread go through a second queue: a logging handler can stall like a disk can.
_warnings = _DaemonQueue("approval-decision-warning", lambda exc: None)


def write_decision_bounded(write: Callable[[], Any]) -> None:
    """Run one log write in order, holding the caller at most `_LOG_WAIT_S`, warnings included. Never raises for a log
    fault; always warns."""
    deadline = time.monotonic() + _LOG_WAIT_S
    warn_wait = min(_WARN_WAIT_S, _LOG_WAIT_S / 2)   # kept back so a one-shot process still shows its warning
    try:
        done = _writes.put(write, _MAX_PENDING_DECISIONS)
    except RuntimeError as exc:
        err = type(exc).__name__
        with contextlib.suppress(RuntimeError):   # no thread to warn from either: the warning waits with the row
            _writes.put(lambda: logger.warning("approval decision not logged yet (err=%s); kept for the next decision",
                                               err), _MAX_PENDING_DECISIONS + 1)
        return
    if done is None:
        message = "approval decision log backlog full; 1 row NOT logged"
    elif done.wait(deadline - warn_wait - time.monotonic()):
        return
    else:
        message = ("approval decision log write is stalled (err=TimeoutError); if this process exits first, an approval "
                   "is logged by a later run from the signed store, any other row is lost")
    with contextlib.suppress(RuntimeError):
        shown = _warnings.put(lambda: logger.warning(message), _MAX_HELD_WARNINGS)
        if shown is not None:
            shown.wait(min(warn_wait, max(0.0, deadline - time.monotonic())))


def wait_for_decision_writes(timeout: float) -> bool:
    """True once every queued log write has finished (for a host that is about to shut down)."""
    return _writes.wait_idle(timeout)


@contextlib.contextmanager
def _file_lock(lock_path: Path):
    """Cross-process exclusive file lock for atomic dedup+append. Raises TimeoutError (an OSError), never hangs."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+b") as fh:
        fh.seek(0, os.SEEK_END)
        if fh.tell() == 0:
            fh.write(b"\0")
            fh.flush()
        deadline = time.monotonic() + _LOCK_TIMEOUT_S
        while True:
            fh.seek(0)
            try:
                if os.name == "nt":
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (BlockingIOError, PermissionError):   # held by another writer (Windows reports EACCES)
                if time.monotonic() >= deadline:
                    raise TimeoutError("decision-log-lock-timeout") from None
                time.sleep(0.02)
        try:
            yield
        finally:
            try:
                fh.seek(0)
                if os.name == "nt":
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass


class DecisionLog:
    """Append-only private decision log (one JSON line per decision; zero message text, PHI, keys, or Telegram IDs).

    Idempotent on ``(request_id, action, decision, decider, channel)`` with an exclusive sidecar file lock for
    atomic cross-writer deduplication. Write failures log one warning and persist the row to a sibling
    ``.pending.jsonl`` retry spool so failed entries survive process restarts without losing or inventing an approval.
    Retry rows are re-checked like new ones; a bad one is skipped and left where it is in the spool.
    """

    def __init__(self, path: Optional[os.PathLike[str] | str] = None):
        target = Path(path).expanduser() if path is not None else default_decision_log_path()
        resolved = target.resolve()
        if resolved.is_relative_to(_REPO_ROOT):
            raise ValueError("decision-log-inside-repo")
        self.path = target
        self.pending_path = target.with_name(target.name + ".pending.jsonl")
        self.lock_path = target.with_name(target.name + ".lock")
        self._pending: list[dict[str, str]] = []
        self._pending_mutex = threading.Lock()   # guards the list only, never held during file work
        self._rebuilt: set[str] = set()   # signed stores already checked for missing rows by this instance

    @staticmethod
    def _key(row: dict[str, str]) -> tuple[str, str, str, str, str]:
        return (row["request_id"], row["action"], row["decision"], row["decider"], row["channel"])

    def _load_seen(self) -> set[tuple[str, str, str, str, str]]:
        try:
            rows, _ = _parse_lines(self.path, lambda line: json.loads(line.decode("utf-8")), "log")
        except OSError as exc:
            logger.warning("approval decision log read failed (err=%s)", type(exc).__name__)
            return set()
        return self._keys(rows)

    def _keys(self, rows: Iterable[Any]) -> set[tuple[str, str, str, str, str]]:
        return {self._key({f: str(row.get(f, "")) for f in _ROW_FIELDS}) for row in rows if isinstance(row, dict)}

    def _write_pending_spool(self, rows: list[dict[str, str]], bad: Sequence[bytes] = ()) -> bool:
        tmp_path: Optional[str] = None
        try:
            if not rows and not bad and not self.pending_path.exists():
                return True
            self.pending_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=str(self.pending_path.parent),
                prefix=self.pending_path.name + ".",
                suffix=".tmp",
                delete=False,
            ) as fh:
                tmp_path = fh.name
                for line in bad:   # set-aside rows stay in this same file, unchanged
                    fh.write(line + b"\n")
                for row in _cap_pending(rows):
                    fh.write(json.dumps(row, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode() + b"\n")
                fh.flush()
                os.fsync(fh.fileno())
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
            os.replace(tmp_path, self.pending_path)
            tmp_path = None
            return True
        except OSError as exc:
            logger.warning("approval decision log spool write failed (err=%s)", type(exc).__name__)
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            return False

    def _append_row(self, row: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        existed = self.path.exists()
        cut_off = False   # a write cut short earlier must not swallow this row
        if existed and self.path.stat().st_size:
            with open(self.path, "rb") as fh:
                fh.seek(-1, os.SEEK_END)
                cut_off = fh.read(1) != b"\n"
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(("\n" if cut_off else "") + json.dumps(row, sort_keys=True, ensure_ascii=True, separators=(",", ":")) + "\n")
        if not existed:
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass

    def _remember(self, row: dict[str, str]) -> None:
        with self._pending_mutex:
            self._pending = _cap_pending([*self._pending, row])

    def _store_pending(self, rows: list[dict[str, str]], bad: Optional[list[bytes]], taken: list[dict[str, str]]) -> None:
        """Keep `rows` for retry: in the spool, else in memory. `taken` are the in-memory rows this pass dealt with."""
        if bad is not None and self._write_pending_spool(rows, bad):
            rows = []
        with self._pending_mutex:   # keep anything another thread queued meanwhile
            self._pending = _cap_pending([*rows, *(r for r in self._pending if not any(r is t for t in taken))])

    def flush_retries(self) -> int:
        """Attempt to persist any queued retry entries (from disk spool or memory). Returns count newly persisted."""
        with _file_lock(self.lock_path):
            return self._flush_retries_locked()[0]

    def _flush_retries_locked(self) -> tuple[int, set[tuple[str, str, str, str, str]], list[dict[str, str]], Optional[list[bytes]]]:
        """Returns (count written, keys in the log, rows still waiting, set-aside spool lines or None if unreadable)."""
        with self._pending_mutex:
            taken = list(self._pending)
        bad: Optional[list[bytes]]
        try:
            spooled, bad = _parse_lines(self.pending_path, _parse_spool_row, "retry")
        except OSError as exc:   # never overwrite a spool we could not read
            logger.warning("approval decision log spool read failed (err=%s)", type(exc).__name__)
            spooled, bad = [], None
        seen = self._load_seen()
        unique: dict[tuple[str, str, str, str, str], dict[str, str]] = {}
        for r in [*spooled, *taken]:
            unique.setdefault(self._key(r), r)
        pending = list(unique.values())
        written = 0
        remaining: list[dict[str, str]] = []
        for idx, row in enumerate(pending):
            k = self._key(row)
            if k in seen:
                continue
            try:
                self._append_row(row)
                seen.add(k)
                written += 1
            except OSError as exc:
                logger.warning("approval decision log retry failed (err=%s)", type(exc).__name__)
                remaining = pending[idx:]
                break
        if pending:
            self._store_pending(remaining, bad, taken)
        return written, seen, remaining, bad

    def rebuild_missing(self, source: str, stored: Callable[[], Iterable[tuple[dict[str, Any], Callable[[], bool]]]]) -> int:
        """Add rows an earlier process saved in its signed store but never got into this log; returns the count.

        Checks each `source` once per instance. `stored` yields (record() fields, genuine check); the check runs only
        for a missing row. Raises OSError, writing nothing, if the log cannot be read: a row is then not proven missing.
        """
        if source in self._rebuilt:
            return 0
        rows, skipped, written = [], 0, 0
        for fields, genuine in stored():
            try:
                at = fields["at"].astimezone(AWST).isoformat(timespec="seconds")
                rows.append((_clean_decision_row(at, *(fields[f] for f in _ROW_FIELDS[1:])), genuine))
            except ValueError:
                skipped += 1
        with _file_lock(self.lock_path):
            if self._flush_retries_locked()[2]:   # the log is refusing older rows: try again at the next decision
                return 0
            log_rows, _ = _parse_lines(self.path, lambda line: json.loads(line.decode("utf-8")), "log")
            seen = self._keys(log_rows)
            for row, genuine in rows:
                if self._key(row) in seen:
                    continue
                if not genuine():
                    skipped += 1
                    continue
                self._append_row(row)
                seen.add(self._key(row))
                written += 1
        self._rebuilt.add(source)
        if skipped:
            logger.warning("approval decision log: %d stored approval(s) could not be checked or logged", skipped)
        return written

    def record(self, *, request_id: str, action: str, decision: str, decider: str,
               channel: str, recorded_by: str, at: Optional[dt.datetime] = None) -> dict[str, Any]:
        ts = (at or dt.datetime.now(dt.timezone.utc)).astimezone(AWST).isoformat(timespec="seconds")
        row = _clean_decision_row(ts, request_id, action, decision, decider, channel, recorded_by)
        try:
            return self._record_locked(row)
        except OSError as exc:   # lock or path unusable: the spool is not safe to touch, so keep the row in memory
            logger.warning("approval decision log unavailable (err=%s); queued in memory", type(exc).__name__)
            self._remember(row)
            return {"written": False, "duplicate": False, "queued_retry": True}

    def _record_locked(self, row: dict[str, str]) -> dict[str, Any]:
        with _file_lock(self.lock_path):
            _, seen, remaining, bad = self._flush_retries_locked()
            k = self._key(row)
            if k in seen or any(self._key(p) == k for p in remaining):
                return {"written": False, "duplicate": True, "queued_retry": False}
            if not remaining:   # otherwise the log just refused an older row: queue behind it to keep the order
                try:
                    self._append_row(row)
                    return {"written": True, "duplicate": False, "queued_retry": False}
                except OSError as exc:
                    logger.warning("approval decision log write failed (err=%s); queued retry", type(exc).__name__)
            self._store_pending([*remaining, row], bad, remaining)
            return {"written": False, "duplicate": False, "queued_retry": True}


class AgentLedger:
    """Per-agent JSONL log of records acted on and refused. The agent logs the record id on every action."""

    def __init__(self, agent: str, path: str):
        self.agent, self.path = agent, path

    def _read(self) -> list[dict]:
        if not os.path.exists(self.path):
            return []
        with open(self.path, encoding="utf-8") as fh:
            return [json.loads(x) for x in fh if x.strip()]

    def acted(self) -> set:
        return {(r["record_id"], r["target"], r["step"]) for r in self._read() if r["event"] == "acted"}

    def log(self, event: str, **kw: Any) -> None:
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"event": event, "agent": self.agent,
                                 "at": dt.datetime.now(dt.timezone.utc).isoformat(), **kw}) + "\n")

    def refusals(self) -> list[dict]:
        return [r for r in self._read() if r["event"] == "refused"]


def agent_handle(agent: str, rec: dict, request: dict, *, public_keys: dict, ledger: AgentLedger,
                 act: Callable[[dict], None], now: Optional[dt.datetime] = None) -> dict[str, Any]:
    """What every agent's adapter does: verify, act only inside scope, log the record id."""
    try:
        res = verify(rec, request, public_keys=public_keys, agent=agent, now=now, acted=ledger.acted())
    except Refused as e:
        ledger.log("refused", record_id=(rec or {}).get("id"), code=e.code, request=request, record=rec)
        return {"ok": False, "agent": agent, "code": e.code}
    act(request)
    ledger.log("acted", record_id=rec["id"], target=request["target"], step=request["step"])
    return res


# ---- hub: a valid record that an agent refused is a fault ------------------------------------------------

def hub_scan(ledgers: list[AgentLedger], *, public_keys: dict, open_task: Callable[[str, str], str],
             known_faults: Optional[dict] = None, now: Optional[dt.datetime] = None,
             owner_accounts: Iterable[str] = ()) -> dict[str, str]:
    """Re-verify every refusal on the hub. If the hub finds the record VALID for that request, the agent is wrong:
    mark it red and open one Paperclip fix task per (agent, code). Genuinely invalid refusals stay green."""
    status: dict[str, str] = {}
    faults = known_faults if known_faults is not None else {}
    for lg in ledgers:
        status.setdefault(lg.agent, "green")
        for r in lg.refusals():
            rec = r.get("record")
            req = dict(r.get("request") or {})
            try:
                verify(rec, req, public_keys=public_keys, agent=lg.agent, owner_accounts=owner_accounts,
                       now=now or _t(r["at"], "at"))  # judge it as of the refusal, not later
            except Refused:
                continue  # the hub agrees it is invalid
            status[lg.agent] = "red"
            key = (lg.agent, r["code"])
            if key not in faults:
                faults[key] = open_task(
                    f"F210 fault: {lg.agent} refused a valid approval record ({r['code']})",
                    f"Record {rec['id']} (msg {rec.get('claude_msg_id') or rec.get('msg_ref')}) is valid for {req.get('target')}/{req.get('step')} "
                    f"but {lg.agent} refused it with '{r['code']}'. Fix the agent's guard; do not re-ask the owner.")
    return status


if __name__ == "__main__":
    sys.exit("library; see test_approval_record.py")
