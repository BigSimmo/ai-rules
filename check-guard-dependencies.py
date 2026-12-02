#!/usr/bin/env python3
"""Check that the packages pinned in requirements-guards.txt are installed at the pinned version.

Exit 0 when all are present, 1 when any is missing or differs, 2 when the requirements file is unusable.
Changes nothing; it only reports what to install."""
from __future__ import annotations

import re
import sys
from importlib import metadata
from pathlib import Path

PIN_RE = re.compile(r"^([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+!-]+)$")


def read_pins(path: Path) -> list[tuple[str, str]]:
    pins: list[tuple[str, str]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        match = PIN_RE.match(line)
        if not match:
            raise ValueError(f"unsupported requirement line (use name==version): {line!r}")
        pins.append((match.group(1), match.group(2)))
    return pins


def check(path: Path) -> list[str]:
    problems: list[str] = []
    for name, want in read_pins(path):
        try:
            have = metadata.version(name)
        except metadata.PackageNotFoundError:
            problems.append(f"{name}=={want} is not installed")
            continue
        if have != want:
            problems.append(f"{name} {have} is installed but {want} is pinned")
    return problems


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parent / "requirements-guards.txt"
    try:
        problems = check(path)
    except (OSError, ValueError) as exc:
        print(f"check-guard-dependencies: {exc}", file=sys.stderr)
        return 2
    if problems:
        for problem in problems:
            print(f"MISSING  {problem}")
        print(f"Fix: {sys.executable} -m pip install -r {path.name}")
        return 1
    print(f"OK       guard dependencies match {path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
