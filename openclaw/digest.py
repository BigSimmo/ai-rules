"""Read-only project exception brief. No bodies, logs, owners or secrets requested."""
import argparse
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

REPOS = {"PsychSift": "BigSimmo/PsychSift", "Communication": "BigSimmo/Communication", "Caring Contacts": "BigSimmo/caring-contacts"}
QUERY = """query($owner:String!,$name:String!){repository(owner:$owner,name:$name){pullRequests(first:20,states:OPEN,orderBy:{field:UPDATED_AT,direction:DESC}){nodes{number url headRefOid updatedAt commits(last:1){nodes{commit{oid statusCheckRollup{contexts(first:100){pageInfo{hasNextPage} nodes{... on CheckRun{databaseId status conclusion startedAt completedAt detailsUrl} ... on StatusContext{id state createdAt targetUrl}}}}}}}} pageInfo{hasNextPage}}}}"""

def instant(value):
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None

def gh(args):
    try:
        result = subprocess.run(["gh", *args], capture_output=True, encoding="utf-8", timeout=60)
        if result.returncode:
            return None, "metadata_unavailable"
        return json.loads(result.stdout), None
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, UnicodeError):
        return None, "metadata_unavailable"

def read_repo(repo):
    owner, name = repo.split("/")
    data, error = gh(["api", "graphql", "-f", "query=" + QUERY, "-F", "owner=" + owner, "-F", "name=" + name])
    if error or not data or data.get("errors"):
        return {"error": "metadata_unavailable"}
    pulls = (data.get("data", {}).get("repository") or {}).get("pullRequests")
    if pulls is None:
        return {"error": "metadata_unavailable"}
    issues, issue_error = gh(["issue", "list", "--repo", repo, "--label", "daily-health-summary", "--state", "all", "--limit", "3", "--json", "number,state,updatedAt,url"])
    return {"pulls": pulls, "summaryIssues": issues if not issue_error else None, "summaryError": issue_error}

def check_state(check):
    status = (check.get("status") or check.get("state") or "").upper()
    conclusion = (check.get("conclusion") or "").upper()
    if status in {"QUEUED", "IN_PROGRESS", "PENDING", "WAITING", "REQUESTED", "EXPECTED"}:
        return "pending"
    verdict = conclusion or status
    if verdict in {"SUCCESS"}:
        return "success"
    if verdict in {"FAILURE", "ERROR", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE"}:
        return "failure"
    if verdict == "CANCELLED":
        return "cancelled"
    if verdict == "SKIPPED":
        return "skipped"
    return "unknown"

def summarize(raw, now, stale_hours=48):
    output = {"observedAt": now.isoformat(), "staleAfterHours": stale_hours, "coverage": "At most 20 open PRs and 100 checks per latest HEAD; summary issue metadata only", "projects": []}
    for label, repo in REPOS.items():
        source = raw.get(repo, {"error": "metadata_unavailable"})
        project = {"project": label, "repository": repo, "state": "unknown", "pullRequests": [], "summaryIssues": []}
        output["projects"].append(project)
        if source.get("error"):
            project["reason"] = "metadata_unavailable"
            continue
        pulls = source.get("pulls", {})
        project["state"] = "observed"
        project["truncated"] = bool(pulls.get("pageInfo", {}).get("hasNextPage"))
        seen = set()
        for pr in pulls.get("nodes", []):
            key = (repo, pr["number"], pr["headRefOid"])
            if key in seen:
                continue
            seen.add(key)
            item = {k: pr.get(k) for k in ("number", "url", "headRefOid", "updatedAt")}
            updated = instant(pr.get("updatedAt"))
            item["stale"] = None if updated is None else (now - updated).total_seconds() > stale_hours * 3600
            item["checks"] = []
            nodes = pr.get("commits", {}).get("nodes", [])
            commit = nodes[-1].get("commit", {}) if nodes else {}
            item["headVerified"] = bool(pr["headRefOid"]) and commit.get("oid") == pr["headRefOid"]
            if not item["headVerified"]:
                item["checksTruncated"] = False
                item["states"] = ["unknown"]
                project["pullRequests"].append(item)
                continue
            rollup = commit.get("statusCheckRollup") or {}
            contexts = rollup.get("contexts") or {}
            item["checksTruncated"] = bool(contexts.get("pageInfo", {}).get("hasNextPage"))
            check_seen = set()
            for check in contexts.get("nodes", []):
                ident = str(check.get("databaseId") or check.get("id") or "")
                if ident in check_seen:
                    continue
                check_seen.add(ident)
                item["checks"].append({"id": ident, "state": check_state(check), "status": check.get("status") or check.get("state"), "conclusion": check.get("conclusion"), "timestamp": check.get("completedAt") or check.get("startedAt") or check.get("createdAt"), "url": check.get("detailsUrl") or check.get("targetUrl")})
            states = {c["state"] for c in item["checks"]}
            item["states"] = sorted(states or {"unknown"})
            project["pullRequests"].append(item)
        project["summaryState"] = "unknown" if source.get("summaryError") else "observed"
        for issue in source.get("summaryIssues") or []:
            timestamp = instant(issue.get("updatedAt"))
            project["summaryIssues"].append({**{k: issue.get(k) for k in ("number", "state", "updatedAt", "url")}, "stale": None if timestamp is None else (now - timestamp).total_seconds() > stale_hours * 3600})
    output["projects"].append({"project": "Ward Flow", "state": "inaccessible", "reason": "Prior installed guard rejection; intentionally not requested"})
    return output

def markdown(report):
    lines = ["# Project exception brief", "", "Observed: " + report["observedAt"], "", report["coverage"], "", "Stale means metadata older than the stated threshold, not a new health verdict. No owners inferred."]
    for project in report["projects"]:
        lines += ["", "## " + project["project"], "", "State: " + project["state"]]
        if project["state"] != "observed":
            lines.append(project.get("reason", "unknown"))
            continue
        lines.append("PR sample truncated: " + str(project["truncated"]).lower())
        if not project["pullRequests"]:
            lines.append("No open PRs in the returned sample.")
        for pr in project["pullRequests"]:
            stale = "unknown" if pr["stale"] is None else str(pr["stale"]).lower()
            lines.append(f"- [PR {pr['number']}]({pr['url']}): {', '.join(pr['states'])}; HEAD {pr['headRefOid']}; stale={stale}; updated={pr['updatedAt']}; HEAD verified={pr['headVerified']}; checks truncated={pr['checksTruncated']}")
            exceptions = [c for c in pr["checks"] if c["state"] != "success"]
            priority = {"failure": 0, "pending": 1, "unknown": 2, "cancelled": 3, "skipped": 4}
            exceptions.sort(key=lambda c: (priority[c["state"]], c["id"]))
            for check in exceptions[:3]:
                lines.append(f"  - Check {check['id']}: {check['state']}; status={check['status']}; conclusion={check['conclusion']}; timestamp={check['timestamp']}; {check['url'] or 'URL unavailable'}")
            if len(exceptions) > 3:
                lines.append(f"  - {len(exceptions) - 3} further non-success checks omitted from brief; JSON includes all returned check metadata.")
        lines.append("Summary issue metadata: " + project["summaryState"])
        for issue in project["summaryIssues"]:
            lines.append(f"- [Issue {issue['number']}]({issue['url']}): {issue['state']}; updated={issue['updatedAt']}; stale={issue['stale']}")
    return "\n".join(lines) + "\n"

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--now", help="ISO timestamp for reproducible fixture checks")
    parser.add_argument("--stale-hours", type=int, default=48)
    parser.add_argument("--format", choices=["markdown", "json"], default="markdown")
    args = parser.parse_args()
    now = instant(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    if now is None or now.tzinfo is None or args.stale_hours < 1:
        parser.error("Use a timezone-aware timestamp and positive stale threshold")
    raw = json.loads(args.fixture.read_text(encoding="utf-8")) if args.fixture else {repo: read_repo(repo) for repo in REPOS.values()}
    report = summarize(raw, now, args.stale_hours)
    print(json.dumps(report, indent=2) if args.format == "json" else markdown(report), end="\n" if args.format == "json" else "")
    return 0 if all(p["state"] == "observed" and p.get("summaryState") == "observed" for p in report["projects"][:3]) else 2

if __name__ == "__main__":
    sys.exit(main())
