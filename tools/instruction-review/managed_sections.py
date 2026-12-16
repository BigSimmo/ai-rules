"""Plan updates to installed managed sections without writing to disk."""

import re
from collections import defaultdict


_MARKER = re.compile(
    r"^(?:\A\ufeff)?<!-- (BEGIN|END):([A-Za-z0-9_.-]+)(?: [^\r\n]*)? -->[ \t]*\r?$",
    re.MULTILINE,
)


def _render_body(source: str) -> str:
    """Render a released source in the installed format, with LF for comparison."""
    body = source.replace("\r\n", "\n").rstrip("\n")
    return body + "\n" if body else ""


def _safe_inner_markers(body: str, blocks: dict[str, tuple[str, list[str]]]) -> bool:
    """A released body may embed independent, properly paired sections."""
    opened = []
    seen = set()
    for match in _MARKER.finditer(body):
        kind, name = match.groups()
        if name in blocks:
            return False
        if kind == "BEGIN":
            if name in seen:
                return False
            seen.add(name)
            opened.append(name)
        elif not opened or opened.pop() != name:
            return False
    return not opened


def plan(text: str, blocks: dict[str, tuple[str, list[str]]]) -> tuple[str, dict[str, str]]:
    """Replace only standalone sections whose body matches a released version.

    Both markers absent is missing. Partial, repeated or overlapping markers
    conflict. A released body may contain paired markers for sections outside
    this plan. Compare line endings equivalently, preserving local
    blank lines and whitespace as possible edits. Keep the opening marker's
    newline style for a replacement and leave both marker lines untouched.
    """
    markers = defaultdict(list)
    openings = defaultdict(list)
    paired = []
    for index, match in enumerate(_MARKER.finditer(text)):
        kind, name = match.groups()
        markers[name].append((index, match))
        if kind == "BEGIN":
            openings[name].append(index)
        elif openings[name]:
            paired.append((openings[name].pop(), index))

    statuses = {}
    edits = []
    for name, (source, previous_sources) in blocks.items():
        matches = markers.get(name, [])
        if not matches:
            statuses[name] = "missing"
            continue
        statuses[name] = "conflict"
        if len(matches) != 2:
            continue
        (first, opening), (_, closing) = matches
        if opening[1] != "BEGIN" or closing[1] != "END":
            continue
        # ponytail: these instruction files have few marker pairs. Scan for an
        # enclosing pair so a valid section after an unrelated bad one can pass.
        if any(left < first < right for left, right in paired):
            continue

        start = opening.end() + 1  # The opening marker is followed by LF.
        end = closing.start()
        actual = text[start:end].replace("\r\n", "\n")
        desired = _render_body(source)
        if not _safe_inner_markers(actual, blocks) or not _safe_inner_markers(desired, blocks):
            continue
        if actual == desired:
            statuses[name] = "current"
        elif any(actual == _render_body(previous) for previous in previous_sources):
            newline = "\r\n" if opening[0].endswith("\r") else "\n"
            edits.append((start, end, desired.replace("\n", newline)))
            statuses[name] = "updated"

    parts = []
    cursor = 0
    for start, end, body in sorted(edits):
        parts.extend((text[cursor:start], body))
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts), statuses
