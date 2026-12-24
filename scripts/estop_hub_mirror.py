#!/usr/bin/env python3
"""Copies the hub's public emergency-stop status to this PC, so apps opened here obey a stop set there.

usage: estop_hub_mirror.py <https address of the hub's public stop status>
Run once a minute by the scheduled task "Josh ESTOP hub mirror" (scripts/install-estop-hub-mirror.ps1).
Writes one file, <hermes>/scripts/state/estop-edge-cache.json, which protect-ward-flow.mjs, hardstops.mjs and hardstops.py read.

It never touches the ESTOP file or stop-all-agents.json, so it cannot clear a stop set on this PC. The copied stop is dropped
only when the hub itself gives a fresh, complete "not stopped" answer, which happens after Josh resumes or when a timed stop ends.
That answer must also carry a hub time at least 90 seconds after the last answer that said "stopped", so a delayed or
out-of-date answer cannot drop a newer stop. The last stop time stays in the copy after a clear. If the hub cannot be reached or its answer is not trusted, the last copy stays
exactly as it was.
No credentials are sent and none are needed.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import re
import sys
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import hardstops  # noqa: E402

TIMEOUT_S = 10
MAX_BYTES = 64 * 1024
MAX_SKEW_MS = 120_000  # same window as the server relay
CLEAR_AFTER_STOP_MS = 90_000  # the hub's own store can give an old answer for about a minute after a change
HARD_MAX = dt.timedelta(days=7)
AWST = dt.timezone(dt.timedelta(hours=8))
REASON = "stopped at the hub; only Josh resumes it"
# The hub writes its time as UTC with a Z. Any other form is not a time.
_HUB_TIME_RE = re.compile(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def _unique(pairs: list) -> dict:
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError("answer repeats a field")
    return dict(pairs)


def fetch(url: str) -> object:
    if not url.startswith("https://"):
        raise ValueError("the hub address must be https")
    request = urllib.request.Request(url, headers={"accept": "application/json", "user-agent": "estop-hub-mirror/1"})
    with urllib.request.build_opener(_NoRedirect).open(request, timeout=TIMEOUT_S) as response:
        body = response.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError("answer too large")
    return json.loads(body.decode("utf-8"), object_pairs_hook=_unique, parse_constant=hardstops._reject_constant)


def _iso(moment: dt.datetime) -> str:
    return moment.astimezone(AWST).isoformat(timespec="seconds")


def _hub_iso(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _time_ms(value: object) -> int | None:
    if not isinstance(value, str) or not _HUB_TIME_RE.fullmatch(value):
        return None
    return hardstops._parse_estop_timestamp_ms(value)


def last_stop_ms(target: pathlib.Path, now: dt.datetime) -> int | None:
    """Hub time of the last stop this PC saw, kept in the copy even after a clear; None when it has seen none.

    A copy the readers treat as damaged blocks work and may have held a stop, so the time it was written is used.
    """
    now_ms = int(now.timestamp() * 1000)
    found = None
    try:
        copy = hardstops._read_hub_copy(target)
        verdict = hardstops._check_estop_mirror(target, now_ms)
        if not verdict["blocked"] or verdict["reason"].startswith("BLOCKED: ESTOP active"):
            if copy is None or (copy["estop"] is None and copy.get("hub_time") is None):
                return None
            found = _time_ms(copy.get("hub_time"))
    except (OSError, ValueError, RecursionError):
        pass
    if found is not None and found > now_ms + MAX_SKEW_MS:
        found = None  # a time in the future can't be right, and would hold the stop for good
    if found is None and target.lstat().st_mtime * 1000 > now_ms + MAX_SKEW_MS:
        os.utime(target, (now.timestamp(), now.timestamp()))
    return int(target.lstat().st_mtime * 1000) if found is None else found


def build_cache(body: object, now: dt.datetime, stop_ms: int | None = None) -> dict:
    """Returns the file content for one hub answer. Raises ValueError when the answer cannot be trusted.

    stop_ms is the hub time of the last stop seen, if there was one.
    """
    if not isinstance(body, dict):
        raise ValueError("answer is not an object")
    stopped = body.get("stopped") is True or body.get("corrupt") is True
    now_ms = int(now.timestamp() * 1000)
    server_ms = _time_ms(body.get("server_time"))
    if not stopped:
        if body.get("stopped") is not False or body.get("corrupt") is not False:
            raise ValueError("answer is incomplete")
        if server_ms is None or abs(now_ms - server_ms) > MAX_SKEW_MS:
            raise ValueError("answer is not fresh")
        if stop_ms is not None and server_ms < stop_ms + CLEAR_AFTER_STOP_MS:
            raise ValueError("answer is too close to the last stop")
        return {"last_success_at": _iso(now), **({} if stop_ms is None else {"hub_time": _hub_iso(stop_ms)}), "estop": None}
    # No end time is copied, even for a timed stop: the hub ends its own stops, and the readers keep an active copy until the
    # hub's next good answer. hard_max_at is there only because the record format requires it; the readers ignore it here.
    record = {
        "schema_version": 2, "active": True, "mode": "until_cleared", "stop_id": "hub-mirror", "reason": REASON,
        "source": "telegram", "set_by": "hub-mirror", "created_at": _iso(now), "expires_at": None,
        "hard_max_at": _iso(now + HARD_MAX), "reminder_interval_hours": 12,
    }
    record["integrity"] = {"alg": "sha256", "value": hardstops.compute_estop_digest(record)}
    # The newest hub time this stop was seen at. A stop without a usable time counts from this PC's clock.
    seen_ms = max(now_ms if server_ms is None else min(server_ms, now_ms + MAX_SKEW_MS), stop_ms or 0)
    return {"last_success_at": _iso(now), "hub_time": _hub_iso(seen_ms), "estop": record}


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
        target = target or cache_path()
        body = fetcher(url)
        now = now or dt.datetime.now(dt.timezone.utc)
        write_cache(target, build_cache(body, now, last_stop_ms(target, now)))
    except Exception as exc:  # the last copy stays in place
        print(f"estop-hub-mirror: no change ({type(exc).__name__})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: estop_hub_mirror.py <https address of the hub's public stop status>")
    sys.exit(main(sys.argv[1]))
