#!/usr/bin/env python3
"""Read-only audit of open pull requests with armed GitHub auto-merge (L6-02 / Q253).

Scans the L6-01 estate repositories via `gh pr list` and reports:
  - Armed auto-merge PRs (number, repo, policy tier, author, enabledAt, mergeMethod)
  - Per-repo open / failing / armed PR counts for the morning digest (--digest)

Strictly read-only: never disarms, merges, or mutates any PR or repository setting.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import asdict, dataclass
from typing import Any, Callable, Sequence

DEFAULT_REPOS: tuple[tuple[str, str], ...] = (
    ("BigSimmo/Ward-Flow", "deploying"),
    ("BigSimmo/Communication", "deploying"),
    ("BigSimmo/Medications", "deploying"),
    ("BigSimmo/caring-contacts", "deploying"),
    ("BigSimmo/PsychSift", "deploying"),
    ("BigSimmo/ai-rules", "mixed-gated"),
    ("BigSimmo/hermes-agent", "non-deploying"),
    ("BigSimmo/agent-estate", "non-deploying"),
    ("BigSimmo/openclaw-pc-integrations", "non-deploying"),
    ("BigSimmo/openclaw-hermes-config-backups", "non-deploying"),
    ("BigSimmo/openclaw-backups-enc", "non-deploying"),
)

GH_FIELDS = "number,title,url,headRefName,isDraft,author,autoMergeRequest,statusCheckRollup"
PR_LIST_LIMIT = 1000
FAILING_CONCLUSIONS = {"FAILURE", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED", "CANCELLED"}
FAILING_STATES = {"FAILURE", "ERROR"}


@dataclass
class ArmedPR:
    repo: str
    policy: str
    number: int
    title: str
    url: str
    head_ref: str
    author: str
    enabled_at: str
    enabled_by: str
    merge_method: str
    is_draft: bool


@dataclass
class RepoSummary:
    repo: str
    policy: str
    open_count: int
    failing_count: int
    armed_count: int
    error: str | None = None


def _pr_has_failing_check(pr: dict[str, Any]) -> bool:
    rollup = pr.get("statusCheckRollup") or []
    for item in rollup:
        if not isinstance(item, dict):
            continue
        conclusion = str(item.get("conclusion") or "").upper()
        state = str(item.get("state") or "").upper()
        if conclusion in FAILING_CONCLUSIONS or state in FAILING_STATES:
            return True
    return False


def _default_runner(cmd: list[str], timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def audit_repos(
    repos: Sequence[tuple[str, str]] = DEFAULT_REPOS,
    runner: Callable[[list[str]], subprocess.CompletedProcess[str]] = _default_runner,
) -> dict[str, Any]:
    armed: list[ArmedPR] = []
    summaries: list[RepoSummary] = []

    for repo, policy in repos:
        cmd = [
            "gh",
            "pr",
            "list",
            "-R",
            repo,
            "--state",
            "open",
            "--limit",
            str(PR_LIST_LIMIT),
            "--json",
            GH_FIELDS,
        ]
        try:
            proc = runner(cmd)
        except Exception as exc:  # pragma: no cover - defensive fallback
            summaries.append(RepoSummary(repo=repo, policy=policy, open_count=0, failing_count=0, armed_count=0, error=str(exc)))
            continue

        if proc.returncode != 0:
            raw_err = (proc.stderr or proc.stdout or "").strip()
            err = raw_err.splitlines()[0] if raw_err else f"gh exited {proc.returncode}"
            summaries.append(RepoSummary(repo=repo, policy=policy, open_count=0, failing_count=0, armed_count=0, error=err))
            continue

        try:
            prs = json.loads(proc.stdout or "[]")
        except json.JSONDecodeError as exc:
            summaries.append(RepoSummary(repo=repo, policy=policy, open_count=0, failing_count=0, armed_count=0, error=f"invalid JSON: {exc}"))
            continue

        truncated_err = (
            f"incomplete audit: returned {len(prs)} open PRs matching limit {PR_LIST_LIMIT}"
            if len(prs) >= PR_LIST_LIMIT
            else None
        )

        open_count = len(prs)
        failing_count = 0
        armed_count = 0

        for pr in prs:
            if not isinstance(pr, dict):
                continue
            if _pr_has_failing_check(pr):
                failing_count += 1
            amr = pr.get("autoMergeRequest")
            if isinstance(amr, dict) and amr:
                armed_count += 1
                author = ""
                if isinstance(pr.get("author"), dict):
                    author = str(pr["author"].get("login") or "")
                enabled_by = ""
                if isinstance(amr.get("enabledBy"), dict):
                    enabled_by = str(amr["enabledBy"].get("login") or "")
                armed.append(
                    ArmedPR(
                        repo=repo,
                        policy=policy,
                        number=int(pr.get("number") or 0),
                        title=str(pr.get("title") or ""),
                        url=str(pr.get("url") or ""),
                        head_ref=str(pr.get("headRefName") or ""),
                        author=author,
                        enabled_at=str(amr.get("enabledAt") or ""),
                        enabled_by=enabled_by,
                        merge_method=str(amr.get("mergeMethod") or ""),
                        is_draft=bool(pr.get("isDraft")),
                    )
                )

        summaries.append(
            RepoSummary(
                repo=repo,
                policy=policy,
                open_count=open_count,
                failing_count=failing_count,
                armed_count=armed_count,
                error=truncated_err,
            )
        )

    return {
        "armed_count": len(armed),
        "armed_prs": [asdict(a) for a in armed],
        "repos": [asdict(s) for s in summaries],
        "errors": [s.repo for s in summaries if s.error],
    }


def format_digest(report: dict[str, Any]) -> str:
    armed_prs = report["armed_prs"]
    armed_refs = ", ".join(f"{p['repo'].split('/')[-1]}#{p['number']}" for p in armed_prs)
    header = f"armed PRs: {report['armed_count']}" + (f" ({armed_refs})" if armed_refs else "")
    lines = [header]
    for r in report["repos"]:
        short = r["repo"].split("/")[-1]
        if r.get("error"):
            lines.append(f"  {short}: ERROR ({r['error']})")
        elif r["open_count"] > 0 or r["armed_count"] > 0:
            lines.append(
                f"  {short} [{r['policy']}]: open={r['open_count']} failing={r['failing_count']} armed={r['armed_count']}"
            )
    return "\n".join(lines)


def format_human(report: dict[str, Any]) -> str:
    lines = [f"Armed auto-merge PRs: {report['armed_count']}"]
    for p in report["armed_prs"]:
        lines.append(
            f"  - {p['repo']}#{p['number']} [{p['policy']}] ({p['head_ref']}) "
            f"author={p['author']} method={p['merge_method']} enabledAt={p['enabled_at']} :: {p['title']}"
        )
    lines.append("")
    lines.append("Per-repo summary:")
    for r in report["repos"]:
        if r.get("error"):
            lines.append(f"  - {r['repo']} [{r['policy']}]: ERROR: {r['error']}")
        else:
            lines.append(
                f"  - {r['repo']} [{r['policy']}]: open={r['open_count']} failing={r['failing_count']} armed={r['armed_count']}"
            )
    return "\n".join(lines)


def parse_repos_arg(raw: str | None) -> list[tuple[str, str]]:
    if not raw:
        return list(DEFAULT_REPOS)
    known = dict(DEFAULT_REPOS)
    result: list[tuple[str, str]] = []
    for item in raw.split(","):
        repo = item.strip()
        if repo:
            result.append((repo, known.get(repo, "custom")))
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only audit of armed auto-merge PRs across estate repos.")
    parser.add_argument("--repos", help="Comma-separated list of owner/repo to scan (defaults to L6-01 estate repos).")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON report.")
    parser.add_argument("--digest", action="store_true", help="Emit compact morning-digest format.")
    parser.add_argument("--fail-on-armed", action="store_true", help="Exit 2 if any armed auto-merge PRs are found.")
    args = parser.parse_args(argv)

    repos = parse_repos_arg(args.repos)
    report = audit_repos(repos)

    if args.as_json:
        print(json.dumps(report, indent=2))
    elif args.digest:
        print(format_digest(report))
    else:
        print(format_human(report))

    has_errors = bool(report["errors"])
    has_armed = bool(args.fail_on_armed and report["armed_count"] > 0)
    if has_errors and has_armed:
        return 3
    if has_armed:
        return 2
    if has_errors:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
