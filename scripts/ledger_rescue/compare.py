"""Compare a ledger rescue with committed and working ledgers."""

import argparse
from difflib import SequenceMatcher
import json
import os
from pathlib import Path
import re
import subprocess
import sys


LEDGER = "ledger/estate-edits.jsonl"


def unique_object(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    return fields


def invalid_constant(_value):
    raise ValueError


def read_snapshot(data):
    rows = {}
    duplicate_rows = 0
    for number, line in enumerate(data.decode("utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line, object_pairs_hook=unique_object, parse_constant=invalid_constant)
        except ValueError:
            raise ValueError(f"Malformed JSON on line {number}") from None
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("id"), str)
            or not row["id"]
            or not isinstance(row.get("summary"), str)
        ):
            raise ValueError(f"Invalid record on line {number}")
        if row["id"] in rows:
            duplicate_rows += 1
            continue
        rows[row["id"]] = row
    return rows, duplicate_rows


def git_show_environment(environ):
    env = environ.copy()
    env["GIT_NO_LAZY_FETCH"] = "1"
    count_text = env.get("GIT_CONFIG_COUNT", "0")
    if not count_text.isascii() or not count_text.isdecimal():
        raise ValueError("Invalid inherited Git configuration count")
    try:
        count = int(count_text)
    except ValueError:
        raise ValueError("Invalid inherited Git configuration count") from None
    indexed_keys = {
        name for name in env if re.fullmatch(r"GIT_CONFIG_KEY_[0-9]+", name)
    }
    if count and not indexed_keys:
        for name in tuple(env):
            if name == "GIT_CONFIG_COUNT" or re.fullmatch(r"GIT_CONFIG_VALUE_[0-9]+", name):
                del env[name]
    elif count:
        if len(indexed_keys) < count or any(
            not env.get(f"GIT_CONFIG_KEY_{index}") or f"GIT_CONFIG_VALUE_{index}" not in env
            for index in range(count)
        ):
            raise ValueError("Incomplete inherited Git configuration")
    return env


def read_commit(repo, revision):
    result = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(repo), "show", f"{revision}:{LEDGER}"],
        capture_output=True,
        env=git_show_environment(os.environ),
        timeout=45,
    )
    if result.returncode:
        raise ValueError("Could not read a committed ledger using Git")
    return read_snapshot(result.stdout)


def normalized_summary(row):
    return re.sub(r"\W+", " ", row["summary"].casefold()).strip()


def same_record(left, right):
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def semantic_overlap(additions, target):
    """Count rescue records with a candidate at a different record ID."""
    target_summaries = {
        row_id: normalized_summary(row) for row_id, row in target.items()
    }
    exact = set()
    similar = set()
    matching_metadata = set()
    for row_id, row in additions.items():
        left = normalized_summary(row)
        if not left:
            continue
        for other_id, right in target_summaries.items():
            if row_id == other_id or not right:
                continue
            if left == right:
                exact.add(row_id)
            else:
                matcher = SequenceMatcher(None, left, right)
                if matcher.quick_ratio() < 0.80 or matcher.ratio() < 0.80:
                    continue
                similar.add(row_id)
            metadata = {key: value for key, value in row.items() if key not in {"id", "summary"}}
            other_metadata = {
                key: value for key, value in target[other_id].items() if key not in {"id", "summary"}
            }
            if metadata and same_record(metadata, other_metadata):
                matching_metadata.add(row_id)
    return {
        "exact_summary": len(exact),
        "similar_summary_80": len(similar),
        "summary_match_with_identical_metadata": len(matching_metadata),
    }


def base_prefix_intact(base, target):
    return list(target)[:len(base)] == list(base) and all(
        same_record(row, target[key]) for key, row in base.items()
    )


def compare_target(base, rescue, additions, target):
    shared_additions = additions.keys() & target.keys()
    missing = additions.keys() - target.keys()
    exact = sum(same_record(additions[row_id], target[row_id]) for row_id in shared_additions)
    target_supersessions = {
        row["supersedes_id"]
        for row in target.values()
        if isinstance(row.get("supersedes_id"), str)
    }
    rescue_supersessions = {
        row["supersedes_id"]
        for row in rescue.values()
        if isinstance(row.get("supersedes_id"), str)
    }
    target_additions = {row_id: target[row_id] for row_id in target.keys() - base.keys()}
    return {
        "records": len(target),
        "base_prefix_intact": base_prefix_intact(base, target),
        "base_missing": len(base.keys() - target.keys()),
        "base_modified": sum(not same_record(base[i], target[i]) for i in base.keys() & target.keys()),
        "additions_missing": len(missing),
        "additions_exact_duplicates": exact,
        "additions_id_collisions": len(shared_additions) - exact,
        "missing_superseded_in_target": len(missing & target_supersessions),
        "missing_superseded_only_in_rescue": len(missing & (rescue_supersessions - target_supersessions)),
        "missing_applied": sum(additions[row_id].get("status") == "applied" for row_id in missing),
        "missing_verified": sum(additions[row_id].get("status") == "verified" for row_id in missing),
        "target_only_ids": len(target.keys() - rescue.keys()),
        "overlap_all_target": semantic_overlap(additions, target),
        "overlap_target_additions": semantic_overlap(additions, target_additions),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("rescue", help="Rescue commit object ID")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-fA-F]{7,64}", args.rescue):
        parser.error("provide a hexadecimal commit object ID")
    try:
        snapshots = {
            "base": read_commit(args.repo, f"{args.rescue}^"),
            "rescue": read_commit(args.repo, args.rescue),
            "head": read_commit(args.repo, "HEAD"),
            "working": read_snapshot((args.repo / LEDGER).read_bytes()),
        }
        duplicates = {name: count for name, (_, count) in snapshots.items()}
        if any(duplicates.values()):
            print(json.dumps({"duplicate_rows": duplicates}, indent=2))
            return 1
        base, rescue, head, working = (rows for rows, _ in snapshots.values())
        additions = {row_id: rescue[row_id] for row_id in rescue.keys() - base.keys()}
        output = {
            "duplicate_rows": duplicates,
            "base_records": len(base),
            "rescue_records": len(rescue),
            "rescue_base_prefix_intact": base_prefix_intact(base, rescue),
            "rescue_additions": len(additions),
            "rescue_removed": len(base.keys() - rescue.keys()),
            "rescue_modified": sum(not same_record(base[i], rescue[i]) for i in base.keys() & rescue.keys()),
            "head": compare_target(base, rescue, additions, head),
            "working": compare_target(base, rescue, additions, working),
        }
    except (UnicodeError, OSError, subprocess.TimeoutExpired):
        print("Could not read a ledger snapshot", file=sys.stderr)
        return 1
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps(output, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
