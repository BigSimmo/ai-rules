#!/usr/bin/env python3
"""Offline check of a proposed memory save: exactly one valid lane line plus a source line.

Usage: memory_lane_check.py [FILE]   (reads stdin when FILE is omitted or "-")
Exit codes: 0 ok, 1 problems found, 2 unreadable input. Stdlib only; no network.
Expected tag lines (case-insensitive key, one per line):
    lane:<personal|work|projects|system>
    source:<chat, file path, URL or PR>
This checks shape only. It does not replace the patient filter or the Remember exclusions.
"""
from __future__ import annotations

import re
import sys

LANES = ('personal', 'work', 'projects', 'system')
MAX_BYTES = 4096
_LANE = re.compile(r'^\s*lane\s*:\s*(.*?)\s*$', re.I)
_SOURCE = re.compile(r'^\s*source\s*:\s*(.*?)\s*$', re.I)


def check_save(text: str) -> list[str]:
    """Return a list of problems; empty means the save text is acceptable."""
    problems: list[str] = []
    if not isinstance(text, str) or not text.strip():
        return ['empty save text']
    if len(text.encode('utf-8')) > MAX_BYTES:
        problems.append(f'save text over {MAX_BYTES} UTF-8 bytes')
    lanes, sources = [], []
    for line in text.splitlines():
        m = _LANE.match(line)
        if m:
            lanes.append(m.group(1))
            continue
        m = _SOURCE.match(line)
        if m:
            sources.append(m.group(1))
    if not lanes:
        problems.append('missing lane line (lane:<personal|work|projects|system>)')
    elif len(lanes) > 1:
        problems.append(f'exactly one lane line required, found {len(lanes)}')
    elif lanes[0].lower() not in LANES:
        problems.append(f'invalid lane {lanes[0]!r}; use one of {", ".join(LANES)}')
    elif lanes[0] != lanes[0].lower():
        problems.append(f'lane must be lower case, got {lanes[0]!r}')
    if not sources:
        problems.append('missing source line (source:<chat, file path, URL or PR>)')
    elif len(sources) > 1:
        problems.append(f'exactly one source line required, found {len(sources)}')
    elif not sources[0]:
        problems.append('source line is empty')
    return problems


def main(argv: list[str]) -> int:
    path = argv[1] if len(argv) > 1 else '-'
    try:
        text = sys.stdin.read() if path == '-' else open(path, encoding='utf-8').read()
    except (OSError, UnicodeDecodeError) as exc:
        print(f'unreadable input: {exc.__class__.__name__}', file=sys.stderr)
        return 2
    problems = check_save(text)
    for p in problems:
        print(f'FAIL: {p}')
    if not problems:
        print('OK: one lane and a source line')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
