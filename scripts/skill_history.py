"""Suggest previous skill hashes for private review. No installs or contract writes.

Run from the repo root with a full, independently reviewed earlier commit ID
and one or more exact contract names. Both snapshots come from Git objects.
A matching source is not proof of delivery, authorship or approval.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path


def git(repo, *args):
    return subprocess.run(
        ["git", "--no-replace-objects", "--literal-pathspecs", *args],
        cwd=repo, env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True,
    ).stdout


def validate(path):
    if not isinstance(path, str) or not path or any(part in ("", ".", "..") for part in path.split("/")) or any(
        ch in path for ch in ("\\", ":", "\0")
    ):
        raise ValueError("Invalid source path")


def blob(repo, revision, path):
    validate(path)
    record = git(repo, "ls-tree", "-z", revision, "--", path)
    info, _, name = record.partition(b"\t")
    if name != path.encode() + b"\0" or info.split()[:2] not in (
        [b"100644", b"blob"], [b"100755", b"blob"]
    ):
        raise ValueError("Expected a tracked regular file")
    return git(repo, "cat-file", "blob", info.split()[2].decode("ascii"))


def entries(repo, revision):
    data = json.loads(blob(repo, revision, "skills-contract.json"))
    if data["version"] != 1 or not isinstance(data["skills"], list):
        raise ValueError("Unsupported contract")
    rows = {row["name"]: row for row in data["skills"]}
    if len(rows) != len(data["skills"]):
        raise ValueError("Duplicate skill")
    files = git(repo, "ls-tree", "-rz", "--name-only", revision, "--", "features")
    for filename in files.decode().split(chr(0)):
        if not re.fullmatch(r"features/[^/]+/feature.json", filename):
            continue
        feature = json.loads(blob(repo, revision, filename))
        skill = feature.get("skill")
        if skill and skill["name"] in rows:
            row = rows[skill["name"]]
            if any(skill[key] != row[key] for key in ("source", "targets")):
                del rows[skill["name"]]
    return rows


def digest(repo, revision, path):
    data = blob(repo, revision, path).replace(b"\r\n", b"\n").rstrip(b"\n")
    if not data.strip():
        raise ValueError("Empty source")
    return hashlib.sha256(data).hexdigest()


def suggest(repo, previous, names):
    head = git(repo, "rev-parse", "--verify", "HEAD").decode().strip()
    if not re.fullmatch(r"[0-9a-f]{40}", previous) or previous == head or (
        previous.encode() != git(repo, "rev-parse", "--verify", head + "^1").strip()
    ):
        raise ValueError("Expected an immediate first parent")
    before, after = (entries(repo, rev) for rev in (previous, head))
    suggestions = []
    for name in sorted(set(names)):
        old, new = before[name], after[name]
        path = new["source"]
        validate(path)
        if not path.startswith("skills/") or old["source"] != path or not new["targets"] or (
            old["targets"] != new["targets"] or not isinstance(new["targets"], list)
        ):
            raise ValueError("Mapping changed or unsupported")
        for target in new["targets"]:
            validate(target)
        if len(set(t.casefold() for t in new["targets"])) != len(new["targets"]):
            raise ValueError("Duplicate target")
        known = new["known_previous_sha256"]
        if not isinstance(known, list) or not all(re.fullmatch(r"[0-9a-f]{64}", h) for h in known):
            raise ValueError("Malformed history")
        prior = digest(repo, previous, path)
        current = digest(repo, head, path)
        if prior != current and prior not in known:
            suggestions.append({"name": name, "previous_sha256": prior, "current_sha256": current})
    return {"review_only": True, "previous": previous, "head": head, "candidates": suggestions}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous")
    parser.add_argument("names", nargs="+")
    args = parser.parse_args()
    try:
        print(json.dumps(suggest(Path.cwd(), args.previous, args.names), indent=2))
    except (AttributeError, OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError):
        parser.error("Unable to verify the selected history and mappings. No suggestions produced.")
