"""Compare a merged rules release with both hosted agents. Only --notify sends notices."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess

import openclaw_rule_approval as claw
import sync_cloud_fast as cloud

ROOT = Path(__file__).resolve().parent
CONNECTOR = Path.home() / "Tools/Switchboard/connect/switchboard-mcp.mjs"
TARGETS = ("hermes-cloud", "openclaw-cloud")
HEX = re.compile("[0-9a-f]{64}")
RECEIPTS = Path.home() / "Backups/switchboard-rules"


def run(args, *, data=None, timeout=35):
    return subprocess.run(args, cwd=ROOT, input=data, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=timeout, check=True).stdout


def release(pr):
    # Both the merged tree and the current upstream core must agree. A later
    # unrelated merge should not invalidate a staged update.
    commit = run(["gh", "pr", "view", pr, "-R", claw.REPO, "--json", "mergeCommit",
                  "--jq", ".mergeCommit.oid"]).decode().strip()
    if not re.fullmatch("[a-f0-9]{40}", commit):
        raise ValueError("missing merge")
    core = claw.reviewed_core(pr, commit)
    head = run(["git", "ls-remote", "https://github.com/BigSimmo/ai-rules.git",
                "refs/heads/main"]).decode().split()[0]
    if not re.fullmatch("[0-9a-f]{40}", head):
        raise ValueError("missing upstream")
    try:
        upstream = run(["git", "--no-replace-objects", "show", f"{head}:core.md"])
    except subprocess.CalledProcessError:
        # Main may have advanced since this isolated checkout was created.
        upstream = run(["gh", "api", f"repos/{claw.REPO}/contents/core.md?ref={head}",
                        "-H", "Accept: application/vnd.github.raw+json"])
    if not core.strip() or core != upstream or core != (ROOT / "core.md").read_bytes().replace(b"\r\n", b"\n"):
        raise ValueError("stale release")
    if run(["git", "--no-replace-objects", "show", f"{commit}^1:core.md"]) == core:
        raise ValueError("not a core release")
    return commit, core


def probe(target, expected):
    cfg = cloud.EnvConfig()
    if target == "hermes-cloud":
        response = cloud.probe_ssh_hashes(cfg, [])
        info = response.get("soul") if response.get("ok") is True else None
        if not info or info.get("status") != "ok":
            return None
    else:
        info = cloud.probe_openclaw_rules(cfg, expected)
        if info.get("status") not in ("match", "diff"):
            return None
    value = info.get("sha256")
    if info.get("multiple_blocks") is False and isinstance(value, str) and HEX.fullmatch(value):
        return value
    return None


def notice(target, pr, expected):
    # Use the installed connector's ask route. It keeps the credential out of
    # this process. A shared request ID also joins a native rules_notice call.
    rid = f"rules-{pr}-{target}-{expected}"
    question = f"Shared rules notice: ai-rules PR {pr}, core {expected}. Reply only RECEIVED. No actions or permissions."
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "ask", "arguments": {"request_id": rid, "to": target, "question": question}}}
    run(["node", "scripts/check-stop-page.mjs"], timeout=15)
    RECEIPTS.mkdir(parents=True, exist_ok=True)
    path = RECEIPTS / (rid + ".json")
    try:
        # Never send a second wake on a rerun, even after Worker retention expires.
        with path.open("x", encoding="ascii") as out:
            json.dump({"request_id": rid, "delivery": "unknown"}, out)
    except FileExistsError:
        previous = json.loads(path.read_text("ascii"))
        if previous.get("request_id") == rid and previous.get("delivery") in ("answered", "waiting", "unresolved", "refused", "unknown"):
            return previous["delivery"], previous.get("receipt_id") == rid + "-again"
        return "unknown", False
    reply = json.loads(run(["node", str(CONNECTOR), "codex"],
                           data=(json.dumps(message) + "\n").encode(), timeout=180))
    result = reply.get("result", {})
    receipt = result.get("structuredContent", {})
    state = "unknown"
    # The installed connector retries only a host-full refusal before start.
    # The second ask has its own stop check and a distinct Worker receipt.
    retried = len(rid) <= 90 and receipt.get("request_id") == rid + "-again"
    if reply.get("id") == 1 and (receipt.get("request_id") == rid or retried):
        if receipt.get("status") == "answered" and receipt.get("by") == target and not receipt.get("standinFor"):
            state = "answered"
        elif receipt.get("status") in ("waiting", "unresolved"):
            state = receipt["status"]
    elif result.get("isError") is True:
        state = "refused"
    # No raw model output, tool errors or credentials in the journal.
    with path.with_suffix(".tmp").open("x", encoding="ascii") as out:
        json.dump({"request_id": rid, "receipt_id": rid + ("-again" if retried else ""), "delivery": state}, out)
    path.with_suffix(".tmp").replace(path)
    return state, retried


def verify_stage(stage, core, current):
    before = claw.read_staged(stage / "before.md")
    candidate = claw.read_staged(stage / "candidate.md")
    prefix, old, suffix = claw.block(before)
    left, new, right = claw.block(candidate)
    if (prefix, suffix) != (left, right) or new.replace(b"\r\n", b"\n") != core:
        raise ValueError("invalid candidate")
    if cloud.sha256_normalized(old.decode()) != current:
        raise ValueError("stale stage")
    live = json.loads(run(["node", "openclaw/apply_managed_rules.mjs", "probe"], timeout=60))
    if live.get("result") != "reachable" or live.get("liveSha256") != sha256(before).hexdigest():
        raise ValueError("preimage changed")
    return {"before": sha256(before).hexdigest(), "candidate": sha256(candidate).hexdigest()}


def inspect(target, pr, core, notify=False, stage=None):
    expected = cloud.sha256_normalized(core.decode())
    row = {"file": "unknown", "notice": "not_sent"}
    try:
        actual = probe(target, expected)
        if actual is None:
            return row
        row.update(file="current" if actual == expected else "outdated", observed=actual)
        if actual == expected:
            return row
        if target == "openclaw-cloud" and stage:
            row["stage"] = "unverified"
            row["stage"] = verify_stage(stage, core, actual)
        if notify:
            row["notice"] = "unknown"
            try:
                row["notice"], retry = notice(target, pr, expected)
                row["receipt_id"] = f"rules-{pr}-{target}-{expected}" + ("-again" if retry else "")
            except (OSError, ValueError, subprocess.SubprocessError, AttributeError, TypeError):
                row["notice_failed"] = True
            row["file"] = "unknown"
            row.pop("observed")
            checked_stage = row.pop("stage", None)
            after = probe(target, expected)
            if after:
                row.update(file="current" if after == expected else "outdated", observed=after)
                if after == actual and checked_stage:
                    row["stage"] = verify_stage(stage, core, after)
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError, TypeError):
        row["check_failed"] = True
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr", required=True)
    parser.add_argument("--notify", action="store_true", help="Codex PC only. Wake outdated agents once.")
    parser.add_argument("--openclaw-stage", type=Path, help="Directory containing before.md and candidate.md")
    args = parser.parse_args()
    if not re.fullmatch("[1-9][0-9]{0,8}", args.pr):
        parser.error("expected a positive PR number")
    try:
        commit, core = release(args.pr)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        parser.error("Cannot verify a merged core change. Check the release PR, GitHub, main and local core.")
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {t: pool.submit(inspect, t, args.pr, core, args.notify, args.openclaw_stage) for t in TARGETS}
        agents = {t: job.result() for t, job in jobs.items()}
    print(json.dumps({"pr": int(args.pr), "commit": commit, "core_sha256": cloud.sha256_normalized(core.decode()),
                      "agents": agents}, indent=2))
    return 0 if all(r["file"] == "current" for r in agents.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
