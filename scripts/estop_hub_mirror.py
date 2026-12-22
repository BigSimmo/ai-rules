#!/usr/bin/env python3
"""Copies the hub's public emergency-stop status to this PC, so apps opened here obey a stop set there.

usage: estop_hub_mirror.py <https address of the hub's public stop status>
Run once a minute by the scheduled task "Josh ESTOP hub mirror" (scripts/install-estop-hub-mirror.ps1).
Writes one file, <hermes>/scripts/state/estop-edge-cache.json, which protect-ward-flow.mjs, hardstops.mjs and hardstops.py read.

It never touches the ESTOP file or stop-all-agents.json, so it cannot clear a stop set on this PC. The copied stop is dropped
only when the hub itself gives a fresh, complete "not stopped" answer, which happens after Josh resumes or when a timed stop ends.
If the hub cannot be reached or its answer is not trusted, the last copy stays exactly as it was.
No credentials are sent and none are needed.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import sys
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import hardstops  # noqa: E402

TIMEOUT_S = 10
MAX_BYTES = 64 * 1024
MAX_SKEW_MS = 120_000  # same window as the server relay
HARD_MAX = dt.timedelta(days=7)
AWST = dt.timezone(dt.timedelta(hours=8))
REASON = "stopped at the hub; only Josh resumes it"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def fetch(url: str) -> object:
    if not url.startswith("https://"):
        raise ValueError("the hub address must be https")
    request = urllib.request.Request(url, headers={"accept": "application/json", "user-agent": "estop-hub-mirror/1"})
    with urllib.request.build_opener(_NoRedirect).open(request, timeout=TIMEOUT_S) as response:
        body = response.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError("answer too large")
    return json.loads(body.decode("utf-8"))


def _iso(moment: dt.datetime) -> str:
    return moment.astimezone(AWST).isoformat(timespec="seconds")


def build_cache(body: object, now: dt.datetime) -> dict:
    """Returns the file content for one hub answer. Raises ValueError when the answer cannot be trusted."""
    if not isinstance(body, dict):
        raise ValueError("answer is not an object")
    stopped = body.get("stopped") is True or body.get("corrupt") is True
    if not stopped:
        if body.get("stopped") is not False or body.get("corrupt") is not False:
            raise ValueError("answer is incomplete")
        server_ms = hardstops._parse_estop_timestamp_ms(body.get("server_time"))
        if server_ms is None or abs(now.timestamp() * 1000 - server_ms) > MAX_SKEW_MS:
            raise ValueError("answer is not fresh")
        return {"last_success_at": _iso(now), "estop": None}
    # created_at moves with every poll, so the 7-day maximum counts from the last time the hub said "stopped" and cannot
    # lapse while it still does. A timed stop keeps the hub's own end time, as on the server, so it still ends if the hub is down.
    expiry_ms = hardstops._parse_estop_timestamp_ms(body.get("effective_expiry"))
    timed = expiry_ms is not None and expiry_ms > now.timestamp() * 1000 and body.get("corrupt") is not True
    expires_at = _iso(dt.datetime.fromtimestamp(expiry_ms / 1000, dt.timezone.utc)) if timed else None
    record = {
        "schema_version": 2, "active": True, "mode": "until_cleared", "stop_id": "hub-mirror", "reason": REASON,
        "source": "telegram", "set_by": "hub-mirror", "created_at": _iso(now), "expires_at": expires_at,
        "hard_max_at": _iso(now + HARD_MAX), "reminder_interval_hours": 12,
    }
    record["integrity"] = {"alg": "sha256", "value": hardstops.compute_estop_digest(record)}
    return {"last_success_at": _iso(now), "estop": record}


def cache_path() -> pathlib.Path:
    return hardstops.default_estop_path().parent / "scripts" / "state" / "estop-edge-cache.json"


def write_cache(target: pathlib.Path, cache: dict) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.tmp-{os.getpid()}")
    try:
        tmp.write_text(json.dumps(cache), encoding="utf-8")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def main(url: str, target: pathlib.Path | None = None, fetcher=fetch, now: dt.datetime | None = None) -> int:
    try:
        cache = build_cache(fetcher(url), now or dt.datetime.now(dt.timezone.utc))
        write_cache(target or cache_path(), cache)
    except Exception as exc:  # the last copy stays in place
        print(f"estop-hub-mirror: no change ({type(exc).__name__})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: estop_hub_mirror.py <https address of the hub's public stop status>")
    sys.exit(main(sys.argv[1]))
