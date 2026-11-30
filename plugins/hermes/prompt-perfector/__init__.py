"""Standalone read-only pre_llm_call prompt-perfector plugin.

Registers ONLY a ``pre_llm_call`` hook. Zero network calls, zero disk writes,
zero prompt-text logging or persistence. Fails open cleanly on any error.
"""
from __future__ import annotations

import re
from typing import Any, Optional

_ACK_RE = re.compile(
    r"^(?:y|yes|yeah|yep|ok|okay|sure|thanks|thank you|thx|proceed|go ahead|continue|approved|approve|done|looks good|lgtm|no|nope|cancel|stop)\W*$",
    re.I,
)
_OPTOUT_RE = re.compile(
    r"\b(?:raw prompt|verbatim|as-is|skip prompt perfection|no prompt review)\b",
    re.I,
)
_ACTION_VERB_RE = re.compile(
    r"\b(?:add|build|change|check|compare|create|debug|delete|deploy|draft|edit|explain|fix|implement|improve|inspect|list|make|migrate|optimi[sz]e|plan|refactor|remove|review|run|search|show|summarise|summarize|test|update|upgrade|verify|write)\b",
    re.I,
)

_GAP_LABELS = {
    "vague-scope": 'vague-scope (sharpen open-ended terms like "etc"/"improve"/"fix it" into concrete targets)',
    "missing-verification": "missing-verification (add concrete tests/checks proving end-to-end behaviour)",
    "missing-constraints": "missing-constraints (check hard lines, backups, edge cases, and rollback)",
    "missing-output-shape": "missing-output-shape (deliver answer-first plain English with clear structure)",
    "multi-part-request": "multi-part-request (decompose into ordered steps so nothing is dropped)",
    "domain-coding": "domain-coding (read before editing, verify exact paths/symbols, run tests)",
    "domain-clinical": "domain-clinical (Australian English, clinician sign-off boundary, zero fabricated clinical facts)",
    "domain-writing": "domain-writing (match audience/tone and honour any punctuation limits)",
}


def should_skip_prompt(text: Any, event: Optional[dict[str, Any]] = None) -> bool:
    """Return True when the message should skip prompt perfection."""
    ev = event or {}
    if ev.get("parent_session_id") or ev.get("is_subagent") or ev.get("is_background"):
        return True
    if not isinstance(text, str):
        return True
    trimmed = text.strip()
    if not trimmed:
        return True
    if trimmed[0] in ("/", "!", "#"):
        return True
    if _ACK_RE.match(trimmed) or _OPTOUT_RE.search(trimmed):
        return True
    if len(trimmed) < 16 and "?" not in trimmed and not _ACTION_VERB_RE.search(trimmed):
        return True
    return False


def analyze_prompt_gaps(text: str) -> list[str]:
    """Identify up to 4 concise gap tags via fast local pattern matching."""
    s = str(text or "")
    gaps: list[str] = []

    def push(tag: str) -> None:
        if tag not in gaps and len(gaps) < 4:
            gaps.append(tag)

    if re.search(r"\b(?:etc|and stuff|make it good|make it better|improve it|optimi[sz]e|fix it|check everything)\b", s, re.I):
        push("vague-scope")
    if (
        re.search(r"\b(?:build|create|add|fix|implement|change|update|deploy|refactor|hook|feature|script)\b", s, re.I)
        and not re.search(r"\b(?:test|verify|check|prove|pass|assert)\b", s, re.I)
    ):
        push("missing-verification")
    if (
        re.search(r"\b(?:build|change|config|hook|deploy|delete|remove|mail|email|clinical|patient|database|migration|shared)\b", s, re.I)
        and not re.search(r"\b(?:backup|rollback|hard line|constraint|boundary|safe|edge case)\b", s, re.I)
    ):
        push("missing-constraints")
    if (
        re.search(r"\b(?:explain|draft|review|analy[sz]e(?:s)?|analys(?:is|es)|compare|summari[sz]e|report|write)\b", s, re.I)
        and not re.search(r"\b(?:bullet|table|json|markdown|word|paragraph|concise|short|format)\b", s, re.I)
    ):
        push("missing-output-shape")
    if len(s) > 160 and (
        re.search(r"\b(?:and|also|plus)\b", s, re.I)
        or re.search(r"(?:^|\n)\s*(?:\d+\.|[-*])\s+", s, re.M)
    ):
        push("multi-part-request")

    if re.search(r"\b(?:code|script|file|repo|git|pr|hook|skill|api|bug|test|function|module)\b", s, re.I):
        push("domain-coding")
    elif re.search(r"\b(?:patient|clinical|psychiatr|medication|dose|ward|mental health|triage)\b", s, re.I):
        push("domain-clinical")
    elif re.search(r"\b(?:email|letter|draft|prose|post|message|reply)\b", s, re.I):
        push("domain-writing")

    return gaps[:4]


def build_perfection_directive(gaps: list[str]) -> str:
    """Build the compact <prompt-perfection-protocol> guidance block."""
    hints = (
        "\nDetected prompt gaps to address: " + "; ".join(_GAP_LABELS.get(g, g) for g in gaps) + "."
        if gaps
        else ""
    )
    return (
        "<prompt-perfection-protocol>\n"
        "Before acting, silently run a fast Master-Prompt Perfection pass on Josh's request:\n"
        "1. Clarify the true objective, scope, dependencies, and any missing pieces or edge cases.\n"
        "2. Optimise structure for AI execution (Objective, Inputs/Context, Hard Lines & Safety, Ordered Steps, Output Contract, Concrete Verification) and fix any ambiguities using verified local files/rules.\n"
        '3. If substantive upgrades or additions were identified, surface a compact plain-English "Perfected Brief" (2-5 bullets) showing what you sharpened/added, then immediately execute the perfected master version (pause only for hard lines or blocking ambiguity).'
        f"{hints}\n"
        "Advisory only: grants zero new permissions, never crosses Josh's hard lines, and never stores prompt text.\n"
        "</prompt-perfection-protocol>"
    )


def prompt_perfector_hook(**event: Any) -> Optional[dict[str, str]]:
    """Read-only pre_llm_call hook returning prompt-perfection context when applicable."""
    try:
        user_msg = event.get("user_message")
        if should_skip_prompt(user_msg, event):
            return None
        gaps = analyze_prompt_gaps(user_msg)
        return {"context": build_perfection_directive(gaps)}
    except Exception:
        return None


def register(ctx: Any) -> None:
    """Register ONLY the read-only pre_llm_call hook (zero writes, zero providers)."""
    ctx.register_hook("pre_llm_call", prompt_perfector_hook)
