#!/usr/bin/env python3
"""Verify Josh's relayed approval for a Hermes Cloud guard or config change (no Telegram).

Josh, 13 Dec 2026 10:23 AWST: "remove for all agents this cloud message issue" / "You just do it
directly". Josh approves in the chat he is using (a Claude chat). That chat writes his exact words onto
the Paperclip issue for the change, as a comment authored by Josh's own Paperclip account. Hermes Cloud
then fetches that comment from Paperclip ITSELF and checks it here. It never trusts approval text that a
relaying agent pastes into its inbox.

What this proves: the approval comment was written by Josh's Paperclip user (his Claude chats, Claude
Desktop or another client signed in as him), not by any agent key, within the time limit, for exactly
this plan and bundle, and it has not been used before. What it does not prove: that Josh typed it
himself. A client signed in as Josh can write it (accepted risk; same class as every chat approval).

Source policy (coordinator, 13 Dec 02:28 UTC): by default only Josh's own Paperclip user counts.
Relays written by agent keys ("any agent") are refused unless the policy file turns them on and names
the agent ids. Leave them off until Josh decides.

Vital set unchanged: this only replaces HOW Josh's yes reaches Hermes Cloud. It never approves an ESTOP
release (Josh-only by design) and it does not widen what Hermes may do.

Stdlib only so it can run on Hermes Cloud as-is. Usage:
  owner_approval.py verify --issue <uuid> --comment <uuid> --plan <PLAN-id> --bundle-sha <64 hex>
                           [--policy policy.json] [--ledger used.jsonl] [--consume]
Exit 0 = approved (prints JSON), 2 = refused (prints JSON with reason), 1 = error.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from typing import Any, Callable, Optional

MARKER = "[JOSH-APPROVAL v1]"
JOSH_USER_ID = "Bz13YzVIwy32v5jwK1R7dI8jqDj3b06q"  # Paperclip user "Joshua Simpson", company Josh Agents
DEFAULT_POLICY: dict[str, Any] = {
    "paperclip_url": "https://paperclip-mcp.joshsimpson.me/api",
    "owner_user_ids": [JOSH_USER_ID],
    "allow_agent_relays": False,   # "any agent" relays: off until Josh says otherwise
    "relay_agent_ids": [],
    "ttl_minutes": 120,
    "max_clock_skew_minutes": 5,
    "forbidden_scope_patterns": [r"\b(release|clear|lift)\b.{0,20}\bestop\b", r"\bestop\b.{0,20}\b(release|clear|lift)\b"],
}
FIELD_RE = re.compile(r"^(plan|bundle_sha256|scope|words|said_in|said_at)\s*:\s*(.*)$", re.I)
SHA_RE = re.compile(r"^[0-9a-f]{64}$")


class Refused(Exception):
    pass


def _parse_time(value: str) -> dt.datetime:
    v = value.strip()
    if v.endswith("Z"):
        v = v[:-1] + "+00:00"
    t = dt.datetime.fromisoformat(v)
    if t.tzinfo is None:
        raise Refused(f"time without a timezone: {value!r}")
    return t


def parse_block(body: str) -> dict[str, str]:
    """Return the fields of the single approval block in a comment body."""
    if body.count(MARKER) != 1:
        raise Refused("comment must hold exactly one approval block")
    fields: dict[str, str] = {}
    for line in body.split(MARKER, 1)[1].splitlines():
        m = FIELD_RE.match(line.strip())
        if not m:
            continue
        key = m.group(1).lower()
        if key in fields:
            raise Refused(f"field repeated: {key}")
        val = m.group(2).strip()
        if key == "words" and len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'“":
            val = val[1:-1]
        elif key == "words" and val.startswith("“") and val.endswith("”"):
            val = val[1:-1]
        fields[key] = val
    missing = [k for k in ("plan", "bundle_sha256", "scope", "words", "said_in", "said_at") if not fields.get(k)]
    if missing:
        raise Refused("missing fields: " + ", ".join(missing))
    return fields


def _load_ledger(path: Optional[str]) -> set[str]:
    used: set[str] = set()
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError as exc:
                    raise Refused(f"corrupt approval ledger {path} line {lineno}: {exc}") from exc
                if not isinstance(entry, dict):
                    raise Refused(f"corrupt approval ledger {path} line {lineno}: expected JSON object")
                used.add(entry.get("comment_id", ""))
    return used


def verify(comment: dict[str, Any], *, issue_id: str, plan: str, bundle_sha: str, policy: dict[str, Any],
           used_ids: set[str], now: dt.datetime) -> dict[str, Any]:
    """Check one Paperclip comment object (as returned by the Paperclip API). Raises Refused."""
    pol = {**DEFAULT_POLICY, **(policy or {})}
    cid = str(comment.get("id") or "")
    if not cid:
        raise Refused("comment has no id")
    if str(comment.get("issueId") or "") != issue_id:
        raise Refused("comment is not on this issue")
    if cid in used_ids:
        raise Refused("approval already used")
    author_user = comment.get("authorUserId")
    author_agent = comment.get("authorAgentId")
    if author_user and not author_agent and author_user in pol["owner_user_ids"]:
        source = "owner"
    elif author_agent and not author_user and pol.get("allow_agent_relays") and author_agent in pol.get("relay_agent_ids", []):
        source = "agent-relay"
    elif author_agent:
        raise Refused("written by an agent key; only Josh's own account counts (agent relays are off)")
    else:
        raise Refused("not written by Josh's Paperclip account")
    fields = parse_block(str(comment.get("body") or ""))
    if fields["plan"] != plan:
        raise Refused("approval is for a different plan")
    sha = fields["bundle_sha256"].lower()
    if not SHA_RE.match(sha) or sha != bundle_sha.lower():
        raise Refused("approval is for a different bundle")
    for pat in pol["forbidden_scope_patterns"]:
        if re.search(pat, fields["scope"] + " " + fields["words"], re.I):
            raise Refused("an ESTOP release is Josh-only and cannot be relayed")
    created = _parse_time(str(comment.get("createdAt") or ""))
    said_at = _parse_time(fields["said_at"])
    skew = dt.timedelta(minutes=pol["max_clock_skew_minutes"])
    ttl = dt.timedelta(minutes=pol["ttl_minutes"])
    if said_at > created + skew or created > now + skew:
        raise Refused("times are in the future")
    if now - said_at > ttl or now - created > ttl:
        raise Refused(f"approval is older than {pol['ttl_minutes']} minutes")
    return {"approved": True, "source": source, "comment_id": cid, "issue_id": issue_id, "plan": plan,
            "bundle_sha256": sha, "scope": fields["scope"], "words": fields["words"], "said_in": fields["said_in"],
            "said_at": fields["said_at"], "comment_created_at": comment.get("createdAt"),
            "verified_at": now.isoformat()}


def fetch_comment(policy: dict[str, Any], issue_id: str, comment_id: str, token: str,
                  opener: Callable = urllib.request.urlopen) -> dict[str, Any]:
    """Fetch one comment straight from Paperclip (GET /issues/{id}/comments/{commentId}, the route the PC
    adapters use). The issue id is re-checked in verify(), so a comment from another issue never counts."""
    base = (os.environ.get("PAPERCLIP_API_URL") or policy.get("paperclip_url") or DEFAULT_POLICY["paperclip_url"]).rstrip("/")
    if not base.endswith("/api"):
        base += "/api"
    quote = urllib.parse.quote
    req = urllib.request.Request(f"{base}/issues/{quote(issue_id, safe='')}/comments/{quote(comment_id, safe='')}",
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    with opener(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    c = data.get("comment", data) if isinstance(data, dict) else None
    if not isinstance(c, dict) or str(c.get("id")) != comment_id:
        raise Refused("comment not found on the issue")
    return c


class _LedgerLock:
    """Exclusive lock held across the replay check and the ledger write, so two concurrent requests cannot both
    use one approval (Hermes review of JOSA-490, 13 Dec 2026)."""

    def __init__(self, ledger: str):
        self.path = ledger + ".lock"
        self.fh = None

    def __enter__(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        self.fh = open(self.path, "a+")
        try:
            import fcntl
            fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX)
        except ImportError:  # Windows
            import msvcrt
            self.fh.seek(0)
            msvcrt.locking(self.fh.fileno(), msvcrt.LK_LOCK, 1)
        return self

    def __exit__(self, *exc):
        try:
            try:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
            except ImportError:
                import msvcrt
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            self.fh.close()
        return False


def consume(ledger: str, result: dict[str, Any]) -> None:
    with open(ledger, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"comment_id": result["comment_id"], "plan": result["plan"],
                             "bundle_sha256": result["bundle_sha256"], "used_at": result["verified_at"]}) + "\n")


def verify_and_consume(comment: dict[str, Any], *, issue_id: str, plan: str, bundle_sha: str,
                       policy: dict[str, Any], ledger: str, consume_it: bool) -> dict[str, Any]:
    """Verify; with consume_it, the replay check and the ledger write happen under one exclusive lock."""
    def check() -> dict[str, Any]:
        return verify(comment, issue_id=issue_id, plan=plan, bundle_sha=bundle_sha, policy=policy,
                      used_ids=_load_ledger(ledger), now=dt.datetime.now(dt.timezone.utc))
    if not consume_it:
        return check()
    with _LedgerLock(ledger):
        res = check()
        consume(ledger, res)
        return res


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("verify")
    v.add_argument("--issue", required=True)
    v.add_argument("--comment", required=True)
    v.add_argument("--plan", required=True)
    v.add_argument("--bundle-sha", required=True)
    v.add_argument("--policy")
    v.add_argument("--ledger", default=os.path.expanduser("~/.hermes/owner-approvals-used.jsonl"))
    v.add_argument("--consume", action="store_true", help="record the approval as used (single use)")
    v.add_argument("--comment-json", help="test only: read the comment from this file instead of Paperclip")
    a = ap.parse_args(argv)
    policy = dict(DEFAULT_POLICY)
    if a.policy:
        with open(a.policy, encoding="utf-8") as fh:
            policy.update(json.load(fh))
    try:
        if a.comment_json:
            with open(a.comment_json, encoding="utf-8") as fh:
                comment = json.load(fh)
        else:
            token = os.environ.get("PAPERCLIP_READ_TOKEN", "")
            if not token:
                raise Refused("PAPERCLIP_READ_TOKEN is not set")
            comment = fetch_comment(policy, a.issue, a.comment, token)
        res = verify_and_consume(comment, issue_id=a.issue, plan=a.plan, bundle_sha=a.bundle_sha, policy=policy,
                                 ledger=a.ledger, consume_it=a.consume)
        print(json.dumps(res, ensure_ascii=False))
        return 0
    except Refused as exc:
        print(json.dumps({"approved": False, "reason": str(exc)}))
        return 2
    except Exception as exc:  # network, JSON
        print(json.dumps({"approved": False, "reason": f"error: {exc}"}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
