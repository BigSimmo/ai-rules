#!/usr/bin/env python3
"""Temporary Emergency stop hold records, automatic expiry, and one-line manual release.

Operates strictly on explicit JSON hold-state and routine-registry files (or in-memory
registries in tests). Never discovers or modifies live Grok Bot, OpenClaw, Hermes, or PC
Task Scheduler state.

Expiry is enforced on every hold command (`create-hold`, `release-hold`, `list-holds`) and
by the explicit `expire-holds` sweep. There is no live scheduled job; a periodic sweep can
be turned on only with Josh's explicit OK.

Routines skipped at create time are split into `skipped_already_paused` (paused before any
hold, never resumed by this tool) and `skipped_held_by` (already paused by an earlier
active hold). On release or expiry, a still-covered routine is transferred into the later
hold's `paused_routines` and stays paused until the last covering hold is released.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    AWST = ZoneInfo("Australia/Perth")
except ZoneInfoNotFoundError:
    AWST = dt.timezone(dt.timedelta(hours=8), name="AWST")

HOLD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
VALID_STATES = {"enabled", "paused"}
MAX_HOLD_DAYS = 7
MAX_HOLD_DELTA = dt.timedelta(days=MAX_HOLD_DAYS)
REMINDER_INTERVAL_HOURS = 12
AGENT_ENV_MARKERS = (
    "CLAUDECODE",
    "CODEX_CI",
    "CODEX_SANDBOX",
    "ANTIGRAVITY_AGENT",
    "HERMES_AGENT",
    "OPENCLAW_AGENT",
    "PAPERCLIP_RUN_ID",
    "PAPERCLIP_WORKER_LEASE_ID",
)


class CorruptHoldStoreError(RuntimeError):
    """Raised when the hold store JSON is corrupt, unreadable, or fails integrity verification."""


def _detect_agent_caller(env: dict[str, str] | os._Environ[str] | None = None) -> str | None:
    source = os.environ if env is None else env
    for key in AGENT_ENV_MARKERS:
        val = str(source.get(key, "")).strip()
        if val and val.lower() not in {"0", "false", "no", "off"}:
            return key
    return None


def _compute_hold_digest(record: dict) -> str:
    tuple_payload = [
        record.get("schema_version"),
        record.get("id"),
        record.get("mode"),
        record.get("owner"),
        record.get("reason"),
        record.get("created_at"),
        record.get("expires_at"),
        record.get("hard_max_at"),
        record.get("reminder_interval_hours"),
        record.get("status"),
    ]
    encoded = json.dumps(tuple_payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class RoutineRegistry(Protocol):
    def list_routines(self) -> list[dict]: ...
    def get_state(self, routine_id: str) -> str: ...
    def pause_routine(self, routine_id: str) -> None: ...
    def resume_routine(self, routine_id: str) -> None: ...


def parse_awst(value: str) -> dt.datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timestamp must be a non-empty ISO-8601 string")
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        raise ValueError(f"timestamp must include a timezone offset: {value!r}")
    return parsed.astimezone(AWST)


def fmt_awst(value: dt.datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("datetime must be timezone-aware")
    return value.astimezone(AWST).isoformat(timespec="seconds")


def current_awst(now: dt.datetime | str | None = None) -> dt.datetime:
    if now is None:
        return dt.datetime.now(AWST).replace(microsecond=0)
    if isinstance(now, str):
        return parse_awst(now)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return now.astimezone(AWST)


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, indent=2, sort_keys=False)
            fh.write("\n")
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


class JsonFileRegistry:
    """Fixture/file-backed routine registry (`{\"routines\": [{\"id\": ..., \"state\": \"enabled\"|\"paused\"}]}`)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def _load(self) -> dict:
        if not self.path.is_file():
            raise FileNotFoundError(f"routine registry file not found: {self.path}")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        routines = data.get("routines")
        if not isinstance(routines, list):
            raise ValueError(f"invalid registry format in {self.path}: missing 'routines' list")
        return data

    def list_routines(self) -> list[dict]:
        return [dict(item) for item in self._load()["routines"]]

    def get_state(self, routine_id: str) -> str:
        for item in self._load()["routines"]:
            if item.get("id") == routine_id:
                state = item.get("state")
                if state not in VALID_STATES:
                    raise ValueError(f"invalid state {state!r} for routine {routine_id!r}")
                return state
        raise KeyError(f"routine not found in registry: {routine_id}")

    def _set_state(self, routine_id: str, target_state: str) -> None:
        if target_state not in VALID_STATES:
            raise ValueError(f"invalid target state: {target_state!r}")
        data = self._load()
        for item in data["routines"]:
            if item.get("id") == routine_id:
                item["state"] = target_state
                _atomic_write_json(self.path, data)
                return
        raise KeyError(f"routine not found in registry: {routine_id}")

    def pause_routine(self, routine_id: str) -> None:
        self._set_state(routine_id, "paused")

    def resume_routine(self, routine_id: str) -> None:
        self._set_state(routine_id, "enabled")


class HoldStore:
    """JSON-backed store for Emergency stop temporary hold records."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self) -> dict:
        if not self.path.exists():
            return {"version": 1, "holds": []}
        try:
            raw = self.path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise CorruptHoldStoreError(f"corrupt or unreadable hold store {self.path}: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("holds"), list):
            raise CorruptHoldStoreError(f"invalid hold store format in {self.path}")
        for h in data["holds"]:
            if not isinstance(h, dict):
                raise CorruptHoldStoreError(f"invalid hold entry in {self.path}")
            if h.get("schema_version") != 2:
                raise CorruptHoldStoreError(
                    f"hold {h.get('id')!r} has unsupported schema_version {h.get('schema_version')!r} in {self.path}"
                )
            ig = h.get("integrity")
            if not isinstance(ig, dict) or ig.get("alg") != "sha256" or ig.get("value") != _compute_hold_digest(h):
                raise CorruptHoldStoreError(f"hold {h.get('id')!r} failed integrity verification in {self.path}")
        return data

    def save(self, data: dict) -> None:
        _atomic_write_json(self.path, {"version": 1, "holds": data["holds"]})

    def list_holds(self) -> list[dict]:
        return [dict(h) for h in self.load()["holds"]]


def _validate_hold_id(hold_id: str) -> str:
    if not isinstance(hold_id, str) or not HOLD_ID_RE.match(hold_id):
        raise ValueError(f"invalid hold id: {hold_id!r}")
    return hold_id


def _skipped_held_by(hold: dict) -> dict:
    raw = hold.get("skipped_held_by") or {}
    if not isinstance(raw, dict):
        raise ValueError(f"hold {hold.get('id')!r} has invalid skipped_held_by")
    return raw


def _covers_routine(hold: dict, routine_id: str) -> bool:
    """True if this hold currently owns or still claims the routine."""
    return routine_id in (hold.get("paused_routines") or []) or routine_id in _skipped_held_by(hold)


def _pause_owner_id(holds: list[dict], routine_id: str) -> str | None:
    """Return the active hold that currently owns the pause for routine_id, if any."""
    for hold in holds:
        if hold.get("status") != "active":
            continue
        if routine_id in (hold.get("paused_routines") or []):
            return hold["id"]
    return None


def _eligible_holders(
    holds: list[dict],
    *,
    current_id: str,
    eligible_holders: list[dict] | None = None,
) -> list[dict]:
    if eligible_holders is not None:
        return [h for h in eligible_holders if h.get("id") != current_id]
    return [h for h in holds if h.get("id") != current_id and h.get("status") == "active"]


def _transfer_routine_to_holders(routine_id: str, holders: list[dict]) -> list[str]:
    """Move a still-covered routine into later holds' paused_routines and keep it paused."""
    dest_ids: list[str] = []
    for other in holders:
        paused = other.setdefault("paused_routines", [])
        if routine_id not in paused:
            paused.append(routine_id)
        skipped = _skipped_held_by(other)
        if routine_id in skipped:
            del skipped[routine_id]
            other["skipped_held_by"] = skipped
        dest_ids.append(other["id"])
    return dest_ids


def _release_record(
    hold: dict,
    *,
    holds: list[dict],
    registry: RoutineRegistry,
    now_dt: dt.datetime,
    new_status: str,
    release_reason: str,
    eligible_holders: list[dict] | None = None,
) -> dict:
    """Release one hold, transferring still-covered routines instead of resuming them early.

    A routine is still covered when another eligible (active, unexpired) hold lists it in
    `paused_routines` or in `skipped_held_by` (requested after an earlier hold paused it).
    Those routines are transferred into the later hold's `paused_routines` and stay paused.
    Truly pre-paused routines are never in this hold's `paused_routines` and are never resumed.
    """
    holders = _eligible_holders(holds, current_id=hold["id"], eligible_holders=eligible_holders)
    known_ids = {r["id"] for r in registry.list_routines()}
    resumed: list[str] = []
    skipped_other_hold: list[str] = []
    skipped_already_enabled: list[str] = []
    missing: list[str] = []
    transferred: dict[str, list[str]] = {}

    for rid in hold.get("paused_routines", []):
        covering = [other for other in holders if _covers_routine(other, rid)]
        if covering:
            transferred[rid] = _transfer_routine_to_holders(rid, covering)
            skipped_other_hold.append(rid)
            continue
        if rid not in known_ids:
            missing.append(rid)
            continue
        if registry.get_state(rid) == "paused":
            registry.resume_routine(rid)
            resumed.append(rid)
        else:
            skipped_already_enabled.append(rid)

    hold["status"] = new_status
    hold["released_at"] = fmt_awst(now_dt)
    hold["release_reason"] = release_reason
    hold["integrity"] = {"alg": "sha256", "value": _compute_hold_digest(hold)}
    return {
        "id": hold["id"],
        "status": new_status,
        "release_reason": release_reason,
        "released_at": hold["released_at"],
        "resumed_routines": resumed,
        "transferred_routines": transferred,
        "skipped_held_by_other_hold": skipped_other_hold,
        "skipped_already_enabled": skipped_already_enabled,
        "missing_routines": missing,
    }


def expire_holds(
    store: HoldStore,
    registry: RoutineRegistry,
    *,
    now: dt.datetime | str | None = None,
) -> list[dict]:
    """Automatically expire and release all active holds whose expiry_at <= now."""
    now_dt = current_awst(now)
    data = store.load()
    holds = data["holds"]

    due_ids: set[str] = set()
    unexpired: list[dict] = []
    for h in holds:
        if h.get("status") != "active":
            continue
        # An until_cleared hold never expires. Older ones carry a 7-day end, which is ignored.
        if h.get("mode") != "until_cleared" and parse_awst(h["expires_at"]) <= now_dt:
            due_ids.add(h["id"])
        else:
            unexpired.append(h)

    receipts: list[dict] = []
    if not due_ids:
        return receipts

    for h in holds:
        if h["id"] not in due_ids:
            continue
        receipt = _release_record(
            h,
            holds=holds,
            registry=registry,
            now_dt=now_dt,
            new_status="expired",
            release_reason="auto-expired",
            eligible_holders=unexpired,
        )
        receipts.append(receipt)

    store.save(data)
    return receipts


def create_hold(
    store: HoldStore,
    registry: RoutineRegistry,
    *,
    owner: str,
    reason: str,
    expires_at: dt.datetime | str | None = None,
    duration_minutes: int | None = None,
    mode: str | None = None,
    routine_ids: list[str] | None = None,
    hold_id: str | None = None,
    now: dt.datetime | str | None = None,
) -> dict:
    """Create an Emergency stop hold (timed, at most 7 days, or until_cleared), pausing only enabled target routines.

    Already-paused targets are recorded in `skipped_held_by` (routine -> earlier hold id)
    when an active hold owns the pause, or in `skipped_already_paused` when the routine
    was paused before any hold.
    """
    if not isinstance(owner, str) or not owner.strip():
        raise ValueError("owner is required")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("reason is required")

    now_dt = current_awst(now)
    hard_max_dt = now_dt + MAX_HOLD_DELTA
    if expires_at is not None and duration_minutes is not None:
        raise ValueError("specify either expires_at or duration_minutes, not both")
    if expires_at is not None:
        exp_dt = current_awst(expires_at)
        resolved_mode = mode or "timed"
    elif duration_minutes is not None:
        if duration_minutes <= 0:
            raise ValueError("duration_minutes must be positive")
        exp_dt = now_dt + dt.timedelta(minutes=duration_minutes)
        resolved_mode = mode or "timed"
    elif mode == "until_cleared":
        exp_dt = None
        resolved_mode = "until_cleared"
    else:
        raise ValueError("temporary hold requires expires_at, duration_minutes, or mode='until_cleared'")

    if exp_dt is not None and exp_dt <= now_dt:
        raise ValueError("expires_at must be strictly after created_at")
    if exp_dt is not None and exp_dt > hard_max_dt:
        raise ValueError("timed hold duration exceeds 7-day hard maximum")

    # Sweep any already-expired holds before recording a new hold.
    expire_holds(store, registry, now=now_dt)

    data = store.load()
    holds = data["holds"]

    if hold_id is None:
        hold_id = f"hold-{now_dt.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    else:
        hold_id = _validate_hold_id(hold_id)

    if any(h.get("id") == hold_id for h in holds):
        raise ValueError(f"hold id already exists: {hold_id}")

    available = {r["id"]: r for r in registry.list_routines()}
    if routine_ids is None:
        targets = [r["id"] for r in registry.list_routines()]
    else:
        seen: set[str] = set()
        targets = []
        for rid in routine_ids:
            if rid not in available:
                raise KeyError(f"unknown routine id: {rid}")
            if rid not in seen:
                seen.add(rid)
                targets.append(rid)

    paused_by_this_hold: list[str] = []
    skipped_already_paused: list[str] = []
    skipped_held_by: dict[str, str] = {}
    for rid in targets:
        if registry.get_state(rid) == "enabled":
            registry.pause_routine(rid)
            paused_by_this_hold.append(rid)
            continue
        owner_id = _pause_owner_id(holds, rid)
        if owner_id:
            # Already paused by an earlier active hold — later release must transfer, not resume.
            skipped_held_by[rid] = owner_id
        else:
            # Paused before any hold (user / pre-paused). Never resume on release.
            skipped_already_paused.append(rid)

    record = {
        "schema_version": 2,
        "id": hold_id,
        "mode": resolved_mode,
        "owner": owner.strip(),
        "reason": reason.strip(),
        "created_at": fmt_awst(now_dt),
        "expires_at": None if exp_dt is None else fmt_awst(exp_dt),
        "hard_max_at": fmt_awst(hard_max_dt),
        "reminder_interval_hours": REMINDER_INTERVAL_HOURS,
        "last_reminded_at": None,
        "paused_routines": paused_by_this_hold,
        "skipped_already_paused": skipped_already_paused,
        "skipped_held_by": skipped_held_by,
        "status": "active",
        "released_at": None,
        "release_reason": None,
    }
    record["integrity"] = {"alg": "sha256", "value": _compute_hold_digest(record)}
    holds.append(record)
    store.save(data)
    return dict(record)


def release_hold(
    store: HoldStore,
    registry: RoutineRegistry,
    hold_id: str,
    *,
    now: dt.datetime | str | None = None,
    auto_expire_first: bool = True,
    caller_is_agent: bool | None = None,
) -> dict:
    """Manually release one hold by ID, resuming ONLY routines this hold paused."""
    is_agent = (_detect_agent_caller() is not None) if caller_is_agent is None else bool(caller_is_agent)
    if is_agent:
        raise PermissionError("BLOCKED: agents cannot release emergency stop holds; only Josh may release.")
    hold_id = _validate_hold_id(hold_id)
    now_dt = current_awst(now)

    if auto_expire_first:
        expire_holds(store, registry, now=now_dt)

    data = store.load()
    holds = data["holds"]
    target = next((h for h in holds if h.get("id") == hold_id), None)
    if target is None:
        raise KeyError(f"hold not found: {hold_id}")

    if target.get("status") != "active":
        return {
            "id": hold_id,
            "status": target.get("status"),
            "release_reason": target.get("release_reason"),
            "released_at": target.get("released_at"),
            "resumed_routines": [],
            "already_inactive": True,
        }

    receipt = _release_record(
        target,
        holds=holds,
        registry=registry,
        now_dt=now_dt,
        new_status="released",
        release_reason="manual-release",
    )
    receipt["already_inactive"] = False
    store.save(data)
    return receipt


def _resolve_path(cli_value: str | None, env_name: str, label: str) -> Path:
    val = cli_value or os.environ.get(env_name)
    if not val:
        raise SystemExit(f"missing {label}: pass flag or set {env_name} (refusing to guess live paths)")
    return Path(val)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Manage temporary Emergency stop holds on a JSON routine registry.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add_paths(p: argparse.ArgumentParser) -> None:
        p.add_argument("--state", help="Path to holds JSON file (or EMERGENCY_HOLD_STATE)")
        p.add_argument("--registry", help="Path to routine registry JSON file (or EMERGENCY_HOLD_REGISTRY)")
        p.add_argument("--now", help="Override current AWST/ISO-8601 time (for fixtures)")

    p_create = sub.add_parser("create-hold", help="Create a temporary hold")
    add_paths(p_create)
    p_create.add_argument("--id", dest="hold_id", help="Explicit hold ID")
    p_create.add_argument("--owner", required=True, help="Hold owner")
    p_create.add_argument("--reason", required=True, help="Hold reason")
    p_create.add_argument("--expires-at", help="ISO-8601 expiry timestamp with offset")
    p_create.add_argument("--duration-minutes", type=int, help="Expiry duration in minutes")
    p_create.add_argument("--until-cleared", action="store_true", help="Hold until Josh releases it")
    p_create.add_argument("--routines", help="Comma-separated routine IDs (default: all enabled routines)")

    p_rel = sub.add_parser("release-hold", help="One-line manual release of a hold by ID")
    p_rel.add_argument("hold_id", help="Hold ID to release")
    add_paths(p_rel)

    p_exp = sub.add_parser("expire-holds", help="Automatically release all expired holds")
    add_paths(p_exp)

    p_list = sub.add_parser("list-holds", help="Expire due holds and list hold records")
    add_paths(p_list)
    p_list.add_argument("--no-auto-expire", action="store_true", help="Do not sweep expired holds before listing")

    args = ap.parse_args(argv)
    store = HoldStore(_resolve_path(args.state, "EMERGENCY_HOLD_STATE", "--state"))
    registry = JsonFileRegistry(_resolve_path(args.registry, "EMERGENCY_HOLD_REGISTRY", "--registry"))

    try:
        if args.cmd == "create-hold":
            rids = [x.strip() for x in args.routines.split(",") if x.strip()] if args.routines else None
            out = create_hold(
                store,
                registry,
                owner=args.owner,
                reason=args.reason,
                expires_at=args.expires_at,
                duration_minutes=args.duration_minutes,
                mode="until_cleared" if args.until_cleared else None,
                routine_ids=rids,
                hold_id=args.hold_id,
                now=args.now,
            )
        elif args.cmd == "release-hold":
            out = release_hold(store, registry, args.hold_id, now=args.now)
        elif args.cmd == "expire-holds":
            out = {"expired": expire_holds(store, registry, now=args.now)}
        elif args.cmd == "list-holds":
            expired = [] if args.no_auto_expire else expire_holds(store, registry, now=args.now)
            out = {"expired": expired, "holds": store.list_holds()}
        else:
            raise AssertionError(f"unhandled command: {args.cmd}")
    except CorruptHoldStoreError as exc:
        err_payload = {"status": "STOP", "corrupt": True, "error": str(exc)}
        print(json.dumps(err_payload))
        print(f"STOP (corrupt hold store): {exc}", file=sys.stderr)
        return 3
    except PermissionError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 4
    except (KeyError, ValueError, FileNotFoundError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
