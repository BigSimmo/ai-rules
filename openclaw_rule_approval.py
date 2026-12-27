"""Check a Codex approval and staged OpenClaw managed rules update without writing."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

from approval_provenance import verify


REPO = "BigSimmo/ai-rules"
TARGET = "/data/.openclaw/workspace/SOUL.md"
APPROVAL = re.compile(
    r"I approve applying PR #([1-9][0-9]{0,8}), commit ([a-f0-9]{40}), "
    rf"to the managed rules block only in {re.escape(TARGET)}"
    r"(?:, from SHA-256 ([a-f0-9]{64}) to ([a-f0-9]{64}))?\.(?:\r?\n)?"
)
BEGIN = b"<!-- BEGIN:josh-hermes-shared-core"
END = b"<!-- END:josh-hermes-shared-core"
BLOCK = re.compile(
    rb"^<!-- BEGIN:josh-hermes-shared-core -->\r?\n(.*?)"
    rb"^<!-- END:josh-hermes-shared-core -->(?=\r?\n|\Z)",
    re.MULTILINE | re.DOTALL,
)
MAX_SOUL_BYTES = 128 * 1024


class Blocked(ValueError):
    pass


def block(data):
    data.decode("utf-8")
    match = BLOCK.search(data)
    if match is None or data.count(BEGIN) != 1 or data.count(END) != 1:
        raise Blocked("expected one exact managed rules block")
    return data[:match.start(1)], match[1], data[match.end(1):]


def read_staged(path):
    if not path.is_file() or path.is_symlink():
        raise Blocked("expected a staged regular file")
    with path.open("rb") as stream:
        data = stream.read(MAX_SOUL_BYTES + 1)
    if len(data) > MAX_SOUL_BYTES:
        raise Blocked("staged file exceeds limit")
    return data


def reviewed_core(pr, commit):
    query = subprocess.run(
        ["gh", "pr", "view", pr, "-R", REPO, "--json", "state,baseRefName,mergeCommit"],
        check=True, capture_output=True, timeout=20,
    )
    result = json.loads(query.stdout)
    if result != {"state": "MERGED", "baseRefName": "main", "mergeCommit": {"oid": commit}}:
        raise Blocked("PR must be merged into main at the approved commit")
    return subprocess.run(
        ["git", "--no-replace-objects", "show", f"{commit}:core.md"],
        cwd=Path(__file__).resolve().parent, check=True, capture_output=True, timeout=10,
    ).stdout


def _verify_staged_managed_block(pr, commit, before_path, candidate_path, *, for_apply=False):
    before, candidate = read_staged(before_path), read_staged(candidate_path)
    before_prefix, _, before_suffix = block(before)
    prefix, managed, suffix = block(candidate)
    if (prefix, suffix) != (before_prefix, before_suffix):
        raise Blocked("bytes outside the managed block differ")
    before_hash = sha256(before).hexdigest()
    candidate_hash = sha256(candidate).hexdigest()
    if for_apply and before_hash == candidate_hash:
        raise Blocked("the candidate is identical to the preimage")
    core = reviewed_core(pr, commit)
    if not core.strip() or managed.replace(b"\r\n", b"\n") != core:
        raise Blocked("staged block differs from the merged core")
    return before_hash, candidate_hash, core


def check_merged_pr(pr, commit, before_path, candidate_path, *, for_apply=False):
    pr_text = str(pr)
    if not re.fullmatch(r"[1-9][0-9]{0,8}", pr_text):
        raise Blocked("invalid pull request number")
    if not isinstance(commit, str) or not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise Blocked("invalid merge commit SHA")
    before_hash, candidate_hash, core = _verify_staged_managed_block(
        pr_text, commit, before_path, candidate_path, for_apply=for_apply
    )
    return {
        "result": "write-scope-verified" if for_apply else "evidence-verified",
        "mode": "merged-pr",
        "target": TARGET,
        "repository": REPO,
        "pullRequest": int(pr_text),
        "mergeCommit": commit,
        "beforeSha256": before_hash,
        "candidateSha256": candidate_hash,
        "managedCoreSha256": sha256(core).hexdigest(),
    }


def check(reference, before_path, candidate_path, *, for_apply=False):
    source = verify(reference, allow_steered_turn=True, allow_openclaw_environment=True)
    approval = APPROVAL.fullmatch(source.text)
    if approval is None or not source.timestamp:
        raise Blocked("user turn must approve the exact PR, commit and OpenClaw managed block")
    pr, commit, approved_before, approved_candidate = approval.groups()
    if for_apply and approved_before is None:
        raise Blocked("approval must name both file hashes for a live update")

    before, candidate = read_staged(before_path), read_staged(candidate_path)
    before_prefix, _, before_suffix = block(before)
    prefix, managed, suffix = block(candidate)
    if (prefix, suffix) != (before_prefix, before_suffix):
        raise Blocked("bytes outside the managed block differ")
    before_hash = sha256(before).hexdigest()
    candidate_hash = sha256(candidate).hexdigest()
    if approved_before is not None and (before_hash, candidate_hash) != (approved_before, approved_candidate):
        raise Blocked("staged file hashes differ from the approved hashes")
    if for_apply and before_hash == candidate_hash:
        raise Blocked("the candidate is identical to the preimage")
    core = reviewed_core(pr, commit)
    if not core.strip() or managed.replace(b"\r\n", b"\n") != core:
        raise Blocked("staged block differs from the merged core")

    return {
        "result": "write-scope-verified" if for_apply else "evidence-verified",
        "target": TARGET,
        "repository": REPO,
        "pullRequest": int(pr),
        "mergeCommit": commit,
        "source": {**reference, "timestamp": source.timestamp},
        "beforeSha256": before_hash,
        "candidateSha256": candidate_hash,
        "managedCoreSha256": sha256(core).hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr")
    parser.add_argument("--commit")
    parser.add_argument("--session-id")
    parser.add_argument("--turn-id")
    parser.add_argument("--text-sha256")
    parser.add_argument("--before", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--for-apply", action="store_true")
    args = parser.parse_args()
    pr_args = (args.pr, args.commit)
    legacy_args = (args.session_id, args.turn_id, args.text_sha256)
    has_pr = any(v is not None for v in pr_args)
    has_legacy = any(v is not None for v in legacy_args)
    try:
        if has_pr and has_legacy:
            raise Blocked("do not mix --pr/--commit with legacy Codex turn flags")
        if has_pr:
            if not all(pr_args):
                raise Blocked("supply both --pr and --commit")
            receipt = check_merged_pr(args.pr, args.commit, args.before, args.candidate, for_apply=args.for_apply)
        elif has_legacy and all(legacy_args):
            reference = {"sessionId": args.session_id, "turnId": args.turn_id, "textSha256": args.text_sha256}
            if args.for_apply and args.session_id != os.environ.get("CODEX_THREAD_ID"):
                raise Blocked("run from the Codex chat where Josh approved this rollout")
            receipt = check(reference, args.before, args.candidate, for_apply=args.for_apply)
        else:
            raise Blocked("supply --pr/--commit or all legacy Codex turn flags")
    except Blocked as error:
        print(f"Blocked: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError):
        print("Blocked: could not verify the merged PR, staging files or native turn", file=sys.stderr)
        return 1
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
