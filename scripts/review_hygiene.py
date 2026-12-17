"""Report formatting changes and possible ledger duplicates from committed blobs without logging their text."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import PurePosixPath
import re
import subprocess

RULES = {"global-rules.md", "core.md", "working-rules.md", "public/shared-working-rules.md"}
LIMIT = 400


def endings(data):
    crlf = data.count(b"\r\n")
    lf = data.count(b"\n") - crlf
    return "mixed" if crlf and lf else "crlf" if crlf else "lf" if lf else None


def long_lines(data):
    for number, line in enumerate(data.decode("utf-8-sig").split("\n"), 1):
        line = line.removesuffix("\r")
        if len(line) > LIMIT:
            yield number, line


def ledger_overlaps(before, after):
    """Compare only new IDs with their nearest neighbours, without printing row data."""
    def rows(data):
        for number, line in enumerate(data.decode("utf-8-sig").split("\n"), 1):
            if line.strip():
                yield number, json.loads(line)

    known = {row["id"] for _, row in rows(before)}
    current = list(rows(after))
    retired = {row.get("supersedes_id") for _, row in current}
    groups = defaultdict(list)
    for number, row in current:
        # Explicit references have their own uniqueness check in the ledger validator.
        if row.get("event_ref") or row["id"] in retired or row["status"] not in ("applied", "verified"):
            continue
        files = frozenset(PurePosixPath(f.replace("\\", "/")) for f in row["files_touched"] if f.strip())
        if not files:
            continue
        try:
            when = datetime.fromisoformat(row["date_awst"].replace("Z", "+00:00"))
        except ValueError:
            continue
        if when.tzinfo is None:
            continue  # A date without an explicit instant cannot establish proximity.
        groups[row["machine"], files].append((when.astimezone(timezone.utc), number, row["id"] not in known))

    for group in groups.values():
        group.sort()
        for (start, a, added_a), (end, b, added_b) in zip(group, group[1:]):
            if (added_a or added_b) and end - start <= timedelta(minutes=10):
                yield f"Possible duplicate ledger entries on lines {min(a, b)} and {max(a, b)}"


def findings(path, before, after):
    if b"\0" in before or b"\0" in after:
        return
    old, new = endings(before), endings(after)
    if new == "mixed" and old != "mixed":
        yield "Introduces mixed LF and CRLF endings"
    elif {old, new} == {"lf", "crlf"}:
        yield "Changes line ending style throughout the file"
    if path == "ledger/estate-edits.jsonl":
        try:
            yield from ledger_overlaps(before, after)
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError, RecursionError):
            yield "Unable to compare ledger entries"
    if path in RULES:
        existing = Counter(line for _, line in long_lines(before))
        for number, line in long_lines(after):
            if existing[line]:
                existing[line] -= 1
            else:
                yield f"Line {number} exceeds {LIMIT} characters"


def git(*args):
    return subprocess.check_output(["git", "--no-replace-objects", *args])


def changes(base, head):
    for ref in (base, head):
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", ref):
            raise ValueError("Expected full commit IDs")
        if git("rev-parse", "--verify", ref + "^{commit}").strip().decode() != ref:
            raise ValueError("Expected full commit IDs")
    raw = git("diff-tree", "-r", "--no-commit-id", "--no-renames", "--raw", "-z",
              "--no-abbrev", "--no-ext-diff", "--no-textconv", base, head, "--")
    fields = raw.split(b"\0")[:-1]
    for meta, name in zip(fields[::2], fields[1::2]):
        old, new, left, right, _ = meta.decode().split()
        if not new.startswith("100") or left == right:
            continue
        before = git("cat-file", "blob", left) if old.startswith(":100") else b""
        after = git("cat-file", "blob", right)
        path = name.decode(errors="backslashreplace")
        # Escape legacy Actions command prefixes as well as control characters.
        label = ascii(path).replace("#", r"\x23")
        for issue in findings(path, before, after):
            yield f"{label} {issue}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("head")
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()
    count = 0
    for count, message in enumerate(changes(args.base, args.head), 1):
        print("Review", message)
    print(f"{count} item(s) for review")
    raise SystemExit(1 if count and not args.report_only else 0)
