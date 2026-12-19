#!/usr/bin/env python3
"""Exclusion-aware check for the cloud dispatch label tripwires.

The dispatch filters that guard text sent to cloud agents (SENSITIVE_PATTERNS in
_dispatch-cloud-api.py, the fallback copy in sync_cloud_fast.py, and the PC's Paperclip
dispatch guard) block any plain mention of "UMRN" (the bare "WA Health" and "Medicare" labels were dropped on 13 Dec 2026). That also
blocked the rules that keep that material out, such as "No patient content, WA Health
mail or secrets in any report" (Paperclip JOSA-314, 12 Dec 2026).

This module lets a label mention through only when it is an exclusion rule: an exclusion
word comes shortly before it in the same clause and the clause carries no data. Every
other mention still blocks, and every other pattern (domains, secrets, IHI, patient
filter) is unchanged. The spec lives in sensitive-patterns.json ("cloud_dispatch_labels");
cloud-dispatch-labels.mjs is the Node twin. Any error falls back to the strict check.
"""

from __future__ import annotations

import json
import pathlib
import re
from typing import Iterable, Pattern

SPEC_PATH = pathlib.Path(__file__).resolve().parent / "sensitive-patterns.json"

# Josh, 13 Dec 2026 (batch A): wa_health_label and patient_medicare removed (WA Health content may go to cloud agents; only identifiers are vital).
# Must equal sensitive-patterns.json "cloud_dispatch_labels" (test-cloud-dispatch-labels.py checks it).
DEFAULT_SPEC: dict = {
    "patterns": {
        "patient_umrn": r"\bumrns?\b",
    },
    "pattern_flags": "i",
    "clause_boundary_regex": r"[.;:!?\n]",
    "max_clause_chars": 240,
    "cue_window_words": 8,
    "exclusion_cue_regex": r"\b(?:no|never|not|nor|without|exclud(?:e|es|ed|ing)|except|avoid(?:s|ing)?|don['’]t|do\s+not|must\s+not)\b",
    "exclusion_cue_flags": "i",
    "enforcement_predicate_regex": r"\b(?:is|are|be|gets?)\s+(?:masked|redacted|refused|blocked|filtered|scrubbed|stripped)\b",
    "enforcement_predicate_flags": "i",
    "data_veto_regex": r'\d{4,}|@|https?://|["“”]|\b(?:from|says|said|wrote|writes|subject|re|regarding|attached|dear)\b',
    "data_veto_flags": "i",
    "name_veto_regex": r"\b(?:Dr|Mr|Mrs|Ms|Miss|Prof)\.?\s+[A-Z]|\b[A-Z][A-Za-z'’-]*\s+[A-Z][A-Za-z'’-]*\b",
    "name_veto_flags": "",
}

_WORD_RE = re.compile(r"[\w'’-]+")


def _flags(text: str) -> int:
    return re.I if "i" in (text or "") else 0


def load_spec(path: pathlib.Path = SPEC_PATH) -> dict:
    """Spec from sensitive-patterns.json, else the built-in copy (identical by test)."""
    try:
        data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        spec = data.get("cloud_dispatch_labels")
        if isinstance(spec, dict) and isinstance(spec.get("patterns"), dict):
            merged = dict(DEFAULT_SPEC)
            merged.update(spec)
            return merged
    except Exception:
        pass
    return dict(DEFAULT_SPEC)


_NAME_WORD_RUN_RE = re.compile(r"[A-Za-z'\u2019-]+")
_WORD_CHAR_RE = re.compile(r"\w")
_WS_RE = re.compile(r"\s+")
_TITLE_VETO_RE = re.compile(r"\b(?:Dr|Mr|Mrs|Ms|Miss|Prof)\.?\s+[A-Z]")


def _is_word_at(text: str, i: int) -> bool:
    return 0 <= i < len(text) and _WORD_CHAR_RE.match(text, i) is not None


class _NameVeto:
    """name_veto_regex, searched without re-reading a long run of name characters from every capital.

    For the built-in regex (a title and a capital, or two capitalised words) the second alternative,
    r"\\b[A-Z][A-Za-z'’-]*\\s+[A-Z][A-Za-z'’-]*\\b", is checked by code in one pass over the text: the first word
    must run to the end of its run of name characters (only whitespace may follow it), so each run is checked once
    (B3 ReDoS fix, JOSA-1166: the regex was quadratic on a long run such as "Ab'Ab'Ab'..."). Any other regex or flags
    from a spec are compiled and searched as they are. search() returns a truthy value when the veto applies.
    """

    def __init__(self, regex: str, flags_text: str) -> None:
        self._rx = re.compile(regex, _flags(flags_text))
        self._fast = regex == DEFAULT_SPEC["name_veto_regex"] and not flags_text

    def search(self, text: str):
        if not self._fast:
            return self._rx.search(text)
        if _TITLE_VETO_RE.search(text):
            return True
        pos = 0
        while True:
            run = _NAME_WORD_RUN_RE.search(text, pos)
            if run is None:
                return None
            r, e = run.start(), run.end()
            pos = e
            ws = _WS_RE.match(text, e)
            if ws is None:
                continue
            j = ws.end()
            if j >= len(text) or not ("A" <= text[j] <= "Z"):
                continue
            if not self._second_word_ends(text, j):
                continue
            # The first word starts at a capital with a word boundary before it.
            for i in range(r, e):
                if "A" <= text[i] <= "Z" and not _is_word_at(text, i - 1):
                    return True

    @staticmethod
    def _second_word_ends(text: str, j: int) -> bool:
        # [A-Z][A-Za-z'’-]* then \b: some end q after the capital, inside the run of name characters, with a boundary.
        run_end = _NAME_WORD_RUN_RE.match(text, j + 1)
        last = run_end.end() if run_end else j + 1
        for q in range(j + 1, last + 1):
            if _is_word_at(text, q - 1) != _is_word_at(text, q):
                return True
        return False


class LabelContext:
    def __init__(self, spec: dict | None = None) -> None:
        spec = spec or load_spec()
        self.names = frozenset(spec["patterns"].keys())
        self.patterns = {
            name: re.compile(src, _flags(spec.get("pattern_flags", "i")))
            for name, src in spec["patterns"].items()
        }
        self.boundary = re.compile(spec["clause_boundary_regex"])
        self.max_clause = int(spec["max_clause_chars"])
        self.window = int(spec["cue_window_words"])
        self.cue = re.compile(spec["exclusion_cue_regex"], _flags(spec.get("exclusion_cue_flags", "i")))
        self.enforcement = re.compile(
            spec.get("enforcement_predicate_regex", DEFAULT_SPEC["enforcement_predicate_regex"]),
            _flags(spec.get("enforcement_predicate_flags", DEFAULT_SPEC["enforcement_predicate_flags"])),
        )
        self.data_veto = re.compile(spec["data_veto_regex"], _flags(spec.get("data_veto_flags", "i")))
        self.name_veto = _NameVeto(spec["name_veto_regex"], spec.get("name_veto_flags", ""))

    def _clause(self, text: str, start: int, end: int) -> tuple[str, int]:
        left = 0
        for m in self.boundary.finditer(text, 0, start):
            left = m.end()
        right_m = self.boundary.search(text, end)
        right = right_m.start() if right_m else len(text)
        return text[left:right], left

    def is_exclusion_mention(self, text: str, start: int, end: int) -> bool:
        """True only when the label at text[start:end] is part of a rule keeping it out."""
        clause, offset = self._clause(text, start, end)
        if not clause.strip() or len(clause) > self.max_clause:
            return False
        rel_start, rel_end = start - offset, end - offset
        # Remove every label mention before looking for data, so "WA Health" itself never vetoes.
        stripped = clause
        for rx in self.patterns.values():
            stripped = rx.sub(" ", stripped)
        if self.data_veto.search(stripped) or self.name_veto.search(stripped):
            return False
        lead_words = _WORD_RE.findall(clause[:rel_start])
        if lead_words and self.cue.search(" ".join(lead_words[-self.window:])):
            return True
        trail_words = _WORD_RE.findall(clause[rel_end:])
        if not trail_words:
            return False
        if self.cue.search(" ".join(trail_words[:self.window])):
            return True
        return bool(self.enforcement.search(" ".join(trail_words[:self.window + 4])))

    def blocking_hit(self, name: str, rx: Pattern[str], text: str) -> bool:
        """True when rx matches text anywhere that is not an allowed exclusion mention."""
        for m in rx.finditer(text or ""):
            if name in self.names and self.is_exclusion_mention(text, m.start(), m.end()):
                continue
            return True
        return False

    def first_blocking(self, text: str, patterns: Iterable[tuple[str, Pattern[str]]]) -> str | None:
        for name, rx in patterns:
            if self.blocking_hit(name, rx, text):
                return name
        return None


_DEFAULT: LabelContext | None = None


def default_context() -> LabelContext:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = LabelContext()
    return _DEFAULT


def first_blocking(text: str, patterns: Iterable[tuple[str, Pattern[str]]]) -> str | None:
    """Name of the first pattern that blocks text, or None. Strict search on any internal error."""
    patterns = list(patterns)
    try:
        return default_context().first_blocking(text, patterns)
    except Exception:
        for name, rx in patterns:
            if rx.search(text or ""):
                return name
        return None
