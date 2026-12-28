"""Standalone read-only pre_llm_call prompt-perfector plugin (v2).

Reads sibling ``gate.json`` once at import for 100% parity with ``hooks-src/prompt-perfector.mjs``.
Registers ONLY a ``pre_llm_call`` hook. Zero network calls, zero disk writes,
zero prompt-text logging. Fails open cleanly on any error.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Optional

_GATE_PATH = Path(__file__).resolve().with_name("gate.json")
_GATE = json.loads(_GATE_PATH.read_text(encoding="utf-8"))

_MAX_RAW_BYTES = int(_GATE.get("max_raw_bytes", 65536))
_THRESHOLD = int(_GATE.get("threshold", 4))
_SENTINEL = str(_GATE.get("sentinel", "<prompt-perfection-protocol"))
_LIMITS = _GATE.get("limits", {})
_WEIGHTS = _GATE.get("weights", {})
_GAP_LABELS = _GATE.get("gap_tags", {})

_PAT = _GATE["patterns"]


def _compile_gate(pattern: str, flags: int = 0) -> re.Pattern[str]:
    # JavaScript's shared patterns use ASCII word boundaries. Scope the mode
    # to `\b` only so Unicode spacing outside those boundaries is preserved.
    return re.compile(pattern.replace(r"\b", r"(?a:\b)"), flags)


_RE_COMMAND_PREFIX = _compile_gate(_PAT["command_prefix"])
_RE_OPT_OUT_PHRASE = _compile_gate(_PAT["opt_out_phrase"], re.I)
_RE_OPT_OUT_RAW_DIR = _compile_gate(_PAT["opt_out_raw_directive"], re.I)
_RE_FORCE_ON = _compile_gate(_PAT["force_on"], re.I)
_RE_FORCE_ON_STRIP = _compile_gate(_PAT["force_on_strip"], re.I)
_RE_ACK = _compile_gate(_PAT["ack"], re.I)
_RE_SIMPLE_Q_START = _compile_gate(_PAT["simple_q_start"], re.I)
_RE_COMPLEX_VERB = _compile_gate(_PAT["complex_verb"], re.I)
_RE_SUBSTANTIVE_VERB = _compile_gate(_PAT["substantive_verb"], re.I)
_RE_SEQUENCING = _compile_gate(_PAT["sequencing"], re.I)
_RE_ARCH_DESIGN = _compile_gate(_PAT["arch_design"], re.I)
_RE_SYSTEMS = _compile_gate(_PAT["systems"], re.I)
_RE_PATHS = _compile_gate(_PAT["paths"])
_RE_HIGH_RISK = _compile_gate(_PAT["high_risk"], re.I)
_RE_VAGUE_SCOPE = _compile_gate(_PAT["vague_scope"], re.I)
_RE_DELIVERABLE = _compile_gate(_PAT["deliverable"], re.I)
_RE_LIST_ITEM = _compile_gate(_PAT["list_item"], re.M)
_RE_SENTENCE_BREAK = _compile_gate(_PAT["sentence_break"])

_GAP_VERIF_VERB = re.compile(
    r"\b(?:build|create|add|fix|implement|change|update|deploy|refactor|migrate|consolidate|hook|feature|script)\b",
    re.I,
)
_GAP_HAS_VERIF = re.compile(r"\b(?:test|verify|check|prove|pass|assert)\b", re.I)
_GAP_CONST_VERB = re.compile(
    r"\b(?:build|change|config|hook|deploy|delete|remove|mail|email|clinical|patient|database|migration|shared|refactor)\b",
    re.I,
)
_GAP_HAS_CONST = re.compile(r"\b(?:backup|rollback|hard[- ]line|constraint|boundary|safe|edge[- ]case)\b", re.I)
_GAP_SHAPE_VERB = re.compile(
    r"\b(?:explain|draft|review|analy[sz]e(?:s)?|analys(?:is|es)|compare|summari[sz]e|report|audit|propose|design)\b",
    re.I,
)
_GAP_HAS_SHAPE = _compile_gate(_PAT["output_shape"], re.I)
_GAP_CLINICAL = re.compile(
    r"\b(?:patient|clinical|psychiatr\w*|medication|dose|dosing|ward|mental\s+health|triage|wa\s+health)\b",
    re.I,
)


def _skip(reason: str, score: int = 0, signals: Optional[list[str]] = None) -> dict[str, Any]:
    return {"trigger": False, "score": score, "reason": reason, "signals": signals or [], "body": ""}


def _recent_enhanced_hash(meta: Optional[dict[str, Any]] = None) -> str:
    ev = meta or {}
    if isinstance(ev.get("recent_enhanced_hash"), str) and ev["recent_enhanced_hash"]:
        return ev["recent_enhanced_hash"]
    try:
        hermes_home = os.environ.get("HERMES_HOME")
        if not hermes_home:
            win_local = Path(os.path.expanduser("~")) / "AppData" / "Local" / "hermes"
            hermes_home = str(win_local if win_local.is_dir() else (Path(os.path.expanduser("~")) / ".hermes"))
        marker = Path(hermes_home) / "plugin-data" / "prompt-enhancer" / "last_enhanced.json"
        if not marker.is_file():
            return ""
        data = json.loads(marker.read_text(encoding="utf-8"))
        ts = float(data.get("ts") or 0)
        if time.time() - ts <= 120.0 and isinstance(data.get("sha256_16"), str):
            return data["sha256_16"]
    except Exception:
        return ""
    return ""


def evaluate_gate(text: Any, meta: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Run deterministic 5-stage complexity gate."""
    ev = meta or {}
    if ev.get("parent_session_id") or ev.get("parentSessionId") or ev.get("is_subagent") or ev.get("isSubagent") or ev.get("is_background") or ev.get("isBackground"):
        return _skip("skip:subagent_or_background")
    platform = str(ev.get("platform") or "").strip().lower()
    task_id = str(ev.get("task_id") or ev.get("taskId") or "")
    cron_env = os.environ.get("HERMES_CRON_SESSION", "").strip().lower()
    if platform == "cron" or task_id.startswith("cron:") or cron_env not in ("", "0", "false", "no", "off"):
        return _skip("skip:cron_session")
    existing_ctx = str(ev.get("existing_context") or ev.get("existingContext") or "")
    if _SENTINEL in existing_ctx or (isinstance(text, str) and _SENTINEL in text):
        return _skip("skip:already_injected")
    if not isinstance(text, str) or len(text.encode("utf-8", errors="replace")) > _MAX_RAW_BYTES:
        return _skip("skip:invalid_or_oversized")
    trimmed = text.strip()
    if not trimmed:
        return _skip("skip:empty")

    recent_hash = _recent_enhanced_hash(ev)
    if recent_hash and hashlib.sha256(trimmed.encode("utf-8")).hexdigest()[:16] == recent_hash:
        return _skip("skip:recently_enhanced")

    # Stage 1: Explicit opt-out & command prefix
    if _RE_COMMAND_PREFIX.search(trimmed):
        return _skip("skip:command_prefix")
    if _RE_OPT_OUT_PHRASE.search(trimmed) or _RE_OPT_OUT_RAW_DIR.search(trimmed):
        return _skip("skip:explicit_opt_out")

    # Stage 2: Explicit force-on override
    if _RE_FORCE_ON.search(trimmed):
        body = _RE_FORCE_ON_STRIP.sub("", trimmed, count=1).strip()
        return {"trigger": True, "score": 100, "reason": "trigger:force_override", "signals": ["force_override"], "body": body}

    # Stage 3: Fast simple-prompt skips
    if _RE_ACK.match(trimmed):
        return _skip("skip:acknowledgement")
    words = [w for w in trimmed.split() if w]
    wc = len(words)
    lines = [ln for ln in trimmed.splitlines() if ln.strip()]
    lc = len(lines)

    if wc <= int(_LIMITS.get("short_utterance_max_words", 5)) and lc == 1:
        return _skip("skip:short_utterance")
    if (
        lc == 1
        and wc <= int(_LIMITS.get("simple_question_max_words", 14))
        and trimmed.endswith("?")
        and _RE_SIMPLE_Q_START.search(trimmed)
        and not _RE_COMPLEX_VERB.search(trimmed)
        and not _RE_SEQUENCING.search(trimmed)
    ):
        return _skip("skip:simple_question")

    # Stage 4: Weighted deterministic scorer
    score = 0
    signals: list[str] = []

    if wc >= int(_WEIGHTS.get("len_xl_min_words", 80)):
        score += int(_WEIGHTS.get("len_xl", 3))
        signals.append("len_xl")
    elif wc >= int(_WEIGHTS.get("len_long_min_words", 35)):
        score += int(_WEIGHTS.get("len_long", 2))
        signals.append("len_long")
    elif wc >= int(_WEIGHTS.get("len_med_min_words", 18)):
        score += int(_WEIGHTS.get("len_med", 1))
        signals.append("len_med")

    if lc >= 2 or len(_RE_LIST_ITEM.findall(trimmed)) >= 2 or len(_RE_SENTENCE_BREAK.findall(trimmed)) >= 2:
        score += int(_WEIGHTS.get("structured_multi", 2))
        signals.append("structured_multi")

    verbs = {m.lower() for m in _RE_SUBSTANTIVE_VERB.findall(trimmed)}
    if len(verbs) >= 2 or _RE_SEQUENCING.search(trimmed):
        score += int(_WEIGHTS.get("multi_clause", 2))
        signals.append("multi_clause")

    has_arch = bool(_RE_ARCH_DESIGN.search(trimmed))
    if has_arch:
        score += int(_WEIGHTS.get("arch_design", 2))
        signals.append("arch_design")

    sys_hits = {m.strip().lower().split()[0] for m in _RE_SYSTEMS.findall(trimmed)}
    path_hits = set(_RE_PATHS.findall(trimmed))
    if len(sys_hits) >= 2 or len(path_hits) >= 2:
        score += int(_WEIGHTS.get("multi_system", 2))
        signals.append("multi_system")

    if _RE_HIGH_RISK.search(trimmed):
        score += int(_WEIGHTS.get("high_risk", 2))
        signals.append("high_risk")

    if wc >= int(_LIMITS.get("vague_min_words", 8)) and _RE_VAGUE_SCOPE.search(trimmed):
        score += int(_WEIGHTS.get("vague_scope", 1))
        signals.append("vague_scope")

    if _RE_DELIVERABLE.search(trimmed):
        score += int(_WEIGHTS.get("deliverable", 1))
        signals.append("deliverable")

    if lc == 1 and trimmed.endswith("?") and wc <= int(_LIMITS.get("simple_question_penalty_max_words", 16)) and not has_arch and len(verbs) < 2:
        score += int(_WEIGHTS.get("simple_question_penalty", -3))
        signals.append("simple_q_penalty")

    if wc <= int(_LIMITS.get("short_tactical_penalty_max_words", 7)) and not has_arch and lc == 1:
        score += int(_WEIGHTS.get("short_tactical_penalty", -3))
        signals.append("short_tactical_penalty")

    if score >= _THRESHOLD:
        return {"trigger": True, "score": score, "reason": "trigger:complex", "signals": signals, "body": trimmed}
    return _skip("skip:below_threshold", score=score, signals=signals)


def should_skip_prompt(text: Any, event: Optional[dict[str, Any]] = None) -> bool:
    """Return True when the message should skip prompt perfection."""
    return not evaluate_gate(text, event)["trigger"]


def analyze_prompt_gaps(text: str) -> list[str]:
    """Identify up to 3 concise gap tags via fast local pattern matching."""
    s = str(text or "")
    max_gaps = int(_LIMITS.get("max_gaps", 3))
    gaps: list[str] = []

    def push(tag: str) -> None:
        if tag not in gaps and len(gaps) < max_gaps:
            gaps.append(tag)

    if _RE_VAGUE_SCOPE.search(s):
        push("vague-scope")
    if _GAP_VERIF_VERB.search(s) and not _GAP_HAS_VERIF.search(s):
        push("missing-verification")
    if _GAP_CONST_VERB.search(s) and not _GAP_HAS_CONST.search(s):
        push("missing-constraints")
    if _GAP_SHAPE_VERB.search(s) and not _GAP_HAS_SHAPE.search(s):
        push("missing-output-shape")
    if _GAP_CLINICAL.search(s):
        push("domain-clinical")

    return gaps[:max_gaps]


def build_perfection_directive(gaps: list[str], _reason: str = "trigger:complex") -> str:
    """Build the compact v2 <prompt-perfection-protocol> guidance block."""
    max_gaps = int(_LIMITS.get("max_gaps", 3))
    clean_gaps = gaps[:max_gaps]
    gap_suffix = (
        " Focus: " + "; ".join(_GAP_LABELS.get(g, g) for g in clean_gaps) + "."
        if clean_gaps
        else ""
    )
    return (
        '<prompt-perfection-protocol v="2">\n'
        'Complex request detected. Before acting, silently clarify true goal, edge cases, hard lines, and verification. '
        'Show a 2-5 bullet "Perfected Brief" only when it adds material clarity and the requested output format permits it. Then act '
        '(pause only for hard lines or blocking ambiguity; if asked only to draft/review a prompt, return it without executing). '
        f"Advisory only; zero new permissions.{gap_suffix}\n"
        "</prompt-perfection-protocol>"
    )


def prompt_perfector_hook(**event: Any) -> Optional[dict[str, str]]:
    """Read-only pre_llm_call hook returning prompt-perfection context when applicable."""
    try:
        user_msg = event.get("user_message")
        gate = evaluate_gate(user_msg, event)
        if not gate["trigger"]:
            return None
        gaps = analyze_prompt_gaps(gate.get("body") or str(user_msg or ""))
        return {"context": build_perfection_directive(gaps, gate["reason"])}
    except Exception:
        return None


def register(ctx: Any) -> None:
    """Register ONLY the read-only pre_llm_call hook (zero writes, zero providers)."""
    ctx.register_hook("pre_llm_call", prompt_perfector_hook)
