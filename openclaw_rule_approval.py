"""Preview or verify a Codex approval for staged OpenClaw managed rules without writing."""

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
SHORT_APPROVAL = re.compile(r"Approve OpenClaw rules PR #([1-9][0-9]{0,8}) ([a-f0-9]{64})(?:\r?\n)?")
PR_NUMBER = re.compile(r"[1-9][0-9]{0,8}")
APPROVAL_DOMAIN = "bigsimmo/openclaw-managed-rules/approval/v1"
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


def merged_commit(pr):
    query = subprocess.run(
        ["gh", "pr", "view", pr, "-R", REPO, "--json", "state,baseRefName,mergeCommit"],
        check=True, capture_output=True, timeout=20,
    )
    result = json.loads(query.stdout)
    if not isinstance(result, dict) or result.get("state") != "MERGED" or result.get("baseRefName") != "main":
        raise Blocked("PR must be merged into main")
    merge = result.get("mergeCommit")
    commit = merge.get("oid") if isinstance(merge, dict) else None
    if not isinstance(commit, str) or not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise Blocked("PR has no valid merge commit")
    return commit


def _release_core(pr, approved_commit=None):
    commit = merged_commit(pr)
    if approved_commit is not None and commit != approved_commit:
        raise Blocked("PR must be merged into main at the approved commit")
    core = subprocess.run(
        ["git", "--no-replace-objects", "show", f"{commit}:core.md"],
        cwd=Path(__file__).resolve().parent, check=True, capture_output=True, timeout=10,
    ).stdout
    return commit, core


def reviewed_core(pr, commit):
    """Return the core bytes from the explicitly selected merged PR revision."""
    if commit is None:
        raise Blocked("PR must be merged into main at the approved commit")
    _, core = _release_core(pr, commit)
    return core


def authoritative_core():
    """Return the current authoritative core.md bytes from upstream main."""
    query = subprocess.run(
        ["git", "ls-remote", f"https://github.com/{REPO}.git", "refs/heads/main"],
        cwd=Path(__file__).resolve().parent, check=True, capture_output=True, timeout=15,
    )
    tokens = query.stdout.decode("ascii").split()
    head = tokens[0] if tokens else ""
    if not re.fullmatch(r"[a-f0-9]{40}", head):
        raise Blocked("could not resolve current main commit")
    try:
        return subprocess.run(
            ["git", "--no-replace-objects", "show", f"{head}:core.md"],
            cwd=Path(__file__).resolve().parent, check=True, capture_output=True, timeout=10,
        ).stdout
    except subprocess.SubprocessError:
        return subprocess.run(
            ["gh", "api", f"repos/{REPO}/contents/core.md?ref={head}",
             "-H", "Accept: application/vnd.github.raw+json"],
            cwd=Path(__file__).resolve().parent, check=True, capture_output=True, timeout=20,
        ).stdout


def _verified_staged_core(pr, managed, approved_commit=None):
    commit, core = _release_core(pr, approved_commit)
    if not core.strip() or managed.replace(b"\r\n", b"\n") != core:
        raise Blocked("staged block differs from the merged core")
    return commit, core


def staged_scope(before_path, candidate_path):
    before, candidate = read_staged(before_path), read_staged(candidate_path)
    before_prefix, _, before_suffix = block(before)
    prefix, managed, suffix = block(candidate)
    if (prefix, suffix) != (before_prefix, before_suffix):
        raise Blocked("bytes outside the managed block differ")
    return sha256(before).hexdigest(), sha256(candidate).hexdigest(), managed


def check_merged_pr(pr, commit, before_path, candidate_path, *, for_apply=False):
    pr_text = str(pr)
    if not re.fullmatch(r"[1-9][0-9]{0,8}", pr_text):
        raise Blocked("invalid pull request number")
    if not isinstance(commit, str) or not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise Blocked("invalid merge commit SHA")
    before_hash, candidate_hash, managed = staged_scope(before_path, candidate_path)
    if for_apply and before_hash == candidate_hash:
        raise Blocked("the candidate is identical to the preimage")
    _, core = _verified_staged_core(pr_text, managed, commit)
    current = authoritative_core()
    if not current.strip() or core.replace(b"\r\n", b"\n") != current.replace(b"\r\n", b"\n"):
        raise Blocked("merged PR core is superseded by current main")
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


def approval_digest(pr, commit, before_hash, candidate_hash):
    scope = [APPROVAL_DOMAIN, REPO, pr, commit, TARGET, before_hash, candidate_hash]
    return sha256(json.dumps(scope, separators=(",", ":")).encode("ascii")).hexdigest()


def preview(pr, before_path, candidate_path):
    if not PR_NUMBER.fullmatch(pr):
        raise Blocked("expected a PR number")
    before_hash, candidate_hash, managed = staged_scope(before_path, candidate_path)
    if before_hash == candidate_hash:
        raise Blocked("the candidate is identical to the preimage")
    commit, _ = _verified_staged_core(pr, managed)
    return f"Approve OpenClaw rules PR #{pr} {approval_digest(pr, commit, before_hash, candidate_hash)}"


def check(reference, before_path, candidate_path, *, for_apply=False):
    source = verify(reference, allow_steered_turn=True, allow_openclaw_environment=True)
    legacy = APPROVAL.fullmatch(source.text)
    short = SHORT_APPROVAL.fullmatch(source.text)
    if (legacy is None and short is None) or not source.timestamp:
        raise Blocked("user turn must approve the exact PR, commit and OpenClaw managed block")
    approved_commit = approved_before = approved_candidate = None
    if legacy is not None:
        pr, approved_commit, approved_before, approved_candidate = legacy.groups()
        if for_apply and approved_before is None:
            raise Blocked("approval must name both file hashes for a live update")
    else:
        pr, digest = short.groups()

    before_hash, candidate_hash, managed = staged_scope(before_path, candidate_path)
    if approved_before is not None and (before_hash, candidate_hash) != (approved_before, approved_candidate):
        raise Blocked("staged file hashes differ from the approved hashes")
    if (for_apply or short is not None) and before_hash == candidate_hash:
        raise Blocked("the candidate is identical to the preimage")
    commit, core = _verified_staged_core(pr, managed, approved_commit)
    if short is not None and digest != approval_digest(pr, commit, before_hash, candidate_hash):
        raise Blocked("the approval digest does not match the merged PR and staged file hashes")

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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview-pr", metavar="PR_NUMBER")
    mode.add_argument("--for-apply", action="store_true")
    parser.add_argument("--pr")
    parser.add_argument("--commit")
    parser.add_argument("--session-id")
    parser.add_argument("--turn-id")
    parser.add_argument("--text-sha256")
    parser.add_argument("--before", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    args = parser.parse_args()
    pr_args = (args.pr, args.commit)
    legacy_args = (args.session_id, args.turn_id, args.text_sha256)
    has_pr = any(v is not None for v in pr_args)
    has_legacy = any(v is not None for v in legacy_args)
    if args.preview_pr is not None and (has_pr or has_legacy):
        parser.error("--preview-pr cannot be combined with --pr/--commit or legacy approval arguments")
    try:
        if args.preview_pr is not None:
            print(preview(args.preview_pr, args.before, args.candidate))
            return 0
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
