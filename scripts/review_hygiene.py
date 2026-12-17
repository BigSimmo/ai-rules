"""Report formatting changes from committed blobs without logging their text."""
import argparse
from collections import Counter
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


def findings(path, before, after):
    if b"\0" in before or b"\0" in after:
        return
    old, new = endings(before), endings(after)
    if new == "mixed" and old != "mixed":
        yield "Introduces mixed LF and CRLF endings"
    elif {old, new} == {"lf", "crlf"}:
        yield "Changes line ending style throughout the file"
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
    print(f"{count} formatting item(s) for review")
    raise SystemExit(1 if count and not args.report_only else 0)
