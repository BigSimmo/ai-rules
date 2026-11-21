#!/usr/bin/env python3
"""List and resolve GitHub PR review threads using gh GraphQL."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any


THREADS_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviewThreads(first: 100, after: $cursor) {
        pageInfo {
          hasNextPage
          endCursor
        }
        nodes {
          id
          isResolved
          isOutdated
          path
          line
          startLine
          comments(first: 50) {
            nodes {
              id
              author {
                login
              }
              body
              createdAt
              url
              diffHunk
              outdated
            }
          }
        }
      }
    }
  }
}
"""


RESOLVE_MUTATION = """
mutation($threadId: ID!) {
  resolveReviewThread(input: {threadId: $threadId}) {
    thread {
      id
      isResolved
    }
  }
}
"""


def run_gh_graphql(query: str, variables: dict[str, Any]) -> dict[str, Any]:
    cmd = ["gh", "api", "graphql", "-f", f"query={query}"]
    for key, value in variables.items():
        if value is None:
            continue
        flag = "-F" if isinstance(value, int) else "-f"
        cmd.extend([flag, f"{key}={value}"])

    try:
        result = subprocess.run(
            cmd,
            check=True,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except FileNotFoundError:
        raise SystemExit("gh CLI was not found. Install GitHub CLI and authenticate with `gh auth login`.")
    except subprocess.CalledProcessError as exc:
        sys.stderr.write(exc.stderr)
        raise SystemExit(exc.returncode)

    return json.loads(result.stdout)


def split_repo(repo: str) -> tuple[str, str]:
    parts = repo.strip().split("/")
    if len(parts) != 2 or not all(parts):
        raise SystemExit("--repo must use OWNER/REPO format")
    return parts[0], parts[1]


def fetch_threads(repo: str, pr: int) -> list[dict[str, Any]]:
    owner, name = split_repo(repo)
    cursor = None
    threads: list[dict[str, Any]] = []

    while True:
        payload = run_gh_graphql(
            THREADS_QUERY,
            {"owner": owner, "name": name, "number": pr, "cursor": cursor},
        )
        pr_data = payload.get("data", {}).get("repository", {}).get("pullRequest")
        if not pr_data:
            raise SystemExit(f"Could not find PR {repo}#{pr}")

        connection = pr_data["reviewThreads"]
        threads.extend(connection["nodes"])
        page_info = connection["pageInfo"]
        if not page_info["hasNextPage"]:
            break
        cursor = page_info["endCursor"]

    return threads


def resolve_threads(thread_ids: list[str]) -> list[dict[str, Any]]:
    resolved = []
    for thread_id in thread_ids:
        payload = run_gh_graphql(RESOLVE_MUTATION, {"threadId": thread_id})
        thread = payload["data"]["resolveReviewThread"]["thread"]
        resolved.append(thread)
    return resolved


def summarize_thread(thread: dict[str, Any]) -> dict[str, Any]:
    comments = thread.get("comments", {}).get("nodes", [])
    first = comments[0] if comments else {}
    last = comments[-1] if comments else {}
    return {
        "id": thread.get("id"),
        "path": thread.get("path"),
        "line": thread.get("line"),
        "startLine": thread.get("startLine"),
        "isResolved": thread.get("isResolved"),
        "isOutdated": thread.get("isOutdated"),
        "commentCount": len(comments),
        "firstAuthor": (first.get("author") or {}).get("login"),
        "lastAuthor": (last.get("author") or {}).get("login"),
        "url": last.get("url") or first.get("url"),
        "body": (last.get("body") or first.get("body") or "").strip(),
    }


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="List or resolve GitHub PR review threads.")
    parser.add_argument("--repo", required=True, help="Repository in OWNER/REPO format.")
    parser.add_argument("--pr", required=True, type=int, help="Pull request number.")
    parser.add_argument("--include-resolved", action="store_true", help="Include resolved threads in list output.")
    parser.add_argument("--json-out", type=Path, help="Write full thread JSON to this path.")
    parser.add_argument("--resolve", nargs="+", metavar="THREAD_ID", help="Resolve explicit review thread IDs.")
    args = parser.parse_args()

    if args.resolve:
        resolved = resolve_threads(args.resolve)
        print(json.dumps({"resolved": resolved}, indent=2))
        return 0

    threads = fetch_threads(args.repo, args.pr)
    if not args.include_resolved:
        threads = [thread for thread in threads if not thread.get("isResolved")]

    if args.json_out:
        write_json(args.json_out, threads)

    summary = [summarize_thread(thread) for thread in threads]
    print(json.dumps({"count": len(summary), "threads": summary}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
