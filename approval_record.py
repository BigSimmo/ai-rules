"""F210 phase 1: one signed approval record for every agent (JOSA-965).

Josh approves once in Claude chat (typed words or a card tap). The Claude thread issues ONE Ed25519-signed
record; every agent verifies it with the public key only and acts inside its scope. No keys or hosts live here.

Record fields: v, id, kind (typed|card), words (typed) or card {id,question,option}, claude_msg_id, said_at,
issued_at, expires_at, scope {targets[],steps[]}, risk (low|hard_line), key_id, sig.
Rules: a card covers only its exact question and scope; a hard line needs typed words; ESTOP release is never
relayable; tampered, expired, out-of-scope or replayed records are refused. Stdlib + `cryptography`.
"""
from __future__ import annotations

import base64
import contextlib
import datetime as dt
import json
import logging
import os
import re
import sys
import tempfile
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable, Optional

if os.name == "nt":
    import msvcrt
else:
    import fcntl

logger = logging.getLogger(__name__)
AWST = dt.timezone(dt.timedelta(hours=8))
_REPO_ROOT = Path(__file__).resolve().parent
_DECISION_VALUES = frozenset({"yes", "no"})
_SECRET_SHAPE_RE = re.compile(r"(-----BEGIN|\bsk-[A-Za-z0-9]{12,}|\bgh[pousr]_[A-Za-z0-9]{12,}|\bop://)")
_NUMERIC_ID_RE = re.compile(r"^\d{6,20}$")
_STRUCTURED_ID_RE = re.compile(r"^[A-Za-z0-9._:/-]+$")
_PR_ACTION_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+#\d+@[0-9a-fA-F]{12,40}$")
_PR_STEP_ACTION_RE = re.compile(r"^(?:[A-Za-z0-9._-]+/)?[A-Za-z0-9._-]+#\d+:[A-Za-z0-9._-]+$")
_SCOPED_ACTION_RE = re.compile(r"^[A-Za-z0-9._/-]+:[A-Za-z0-9._/-]+$")
_ACTION_FORBIDDEN_RE = re.compile(r"(?:\b(?:umrn|mrn|tfn|medicare|passport|dob|patient|ssn)\b|@|\d{6,20})", re.I)
_MAX_PENDING_DECISIONS = 500
_LOCK_TIMEOUT_S = 5.0   # the log lock must never hold up an approval indefinitely

VERSION = 1
AGENTS = ("hermes-local", "hermes-cloud", "openclaw-local", "openclaw-cloud", "codex",
          "claude-cli", "dot", "grok-bot", "antigravity")
MAX_TTL = dt.timedelta(hours=24)
SKEW = dt.timedelta(minutes=5)
ESTOP_RE = re.compile(r"\b(release|clear|lift)\b.{0,20}\bestop\b|\bestop\b.{0,20}\b(release|clear|lift)\b", re.I)
# Owner-only switches: clearing an ESTOP and resuming a paused agent are never relayable, whatever the wording or field.
# Matched on normalised text (see _norm): NFKC, casefolded, format/zero-width chars dropped, every non-alphanumeric
# run collapsed to one space. Any "resume" or "unpause" is refused for relay: a paused agent is resumed by him only.
OWNER_ONLY_RE = re.compile(
    r"\be ?stops?\b|\bemergency ?stops?\b|\bkill ?switch|\bstop all agents\b|\bagents? ?paus|\bun ?paus"
    r"|\bresum(e|es|ed|ing)\b|\bre ?enabl|\bunfreez|\breactivat|\bturn \w+(?: \w+)? back on\b"
    r"|\bpaused? agents?\b|\b(clear|lift|end|remove|release|cancel|drop)\b(?: \w+){0,4} paus")
# Identifiers (targets, steps) are also checked with separators removed, so estop_release or agent-pause cannot hide.
OWNER_ONLY_FUSED = ("estop", "emergencystop", "killswitch", "stopallagents", "agentpause", "agentspause", "unpause",
                    "resume", "reenabl", "unfreez", "reactivat", "pausedagent")
# Known limit: look-alike letters from other scripts and digit swaps are not mapped. The owner-only lift is also
# enforced by the stop and pause mechanisms themselves, which accept a lift only from the owner, never from a record.


def _norm(text: Any) -> str:
    t = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", str(text or ""))).casefold()
    t = "".join(ch for ch in t if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    return " ".join(re.sub(r"[^0-9a-z]+", " ", t).split())


def owner_only(*texts: Any, idents: tuple = ()) -> bool:
    """True if any text or identifier touches an owner-only switch (ESTOP, kill switch, agent pause/resume)."""
    if any(OWNER_ONLY_RE.search(_norm(t)) for t in (*texts, *idents)):
        return True
    return any(f in _norm(i).replace(" ", "") for i in idents for f in OWNER_ONLY_FUSED)


CARD_YES_RE = re.compile(r"^(yes|yep|yeah|y|ok|okay|approve|approved|go|go ahead|do it|proceed|confirm|confirmed|sure|please do)\b")
CARD_NO_RE = re.compile(r"\b(no|not|dont|don t|never|stop|wait|hold|cancel|decline|reject|later|maybe|undo)\b")


HARD_LINES = {"clinical-signoff", "wa-health-send", "patient-data", "secrets", "new-spend", "unrecoverable-delete"}
CARD_ID_RE = re.compile(r"^[\w.:-]{3,128}$")


class Refused(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def canonical(rec: dict[str, Any]) -> bytes:
    body = {k: v for k, v in rec.items() if k != "sig"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _t(value: Any, what: str) -> dt.datetime:
    try:
        t = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise Refused("bad-time", what)
    if t.tzinfo is None:
        raise Refused("bad-time", what + " has no timezone")
    return t


def issue(private_key, *, rec_id: str, kind: str, claude_msg_id: str, said_at: str, expires_at: str,
          targets: list[str], steps: list[str], risk: str = "low", words: str = "",
          card: Optional[dict] = None, key_id: str = "k1", issued_at: Optional[str] = None,
          extra: Optional[dict] = None) -> dict[str, Any]:
    rec: dict[str, Any] = {"v": VERSION, "id": rec_id, "kind": kind, "claude_msg_id": claude_msg_id,
                           "said_at": said_at, "issued_at": issued_at or dt.datetime.now(dt.timezone.utc).isoformat(),
                           "expires_at": expires_at, "scope": {"targets": sorted(targets), "steps": sorted(steps)},
                           "risk": risk, "key_id": key_id}
    if kind == "typed":
        rec["words"] = words
    elif kind == "card":
        rec["card"] = card
    else:
        raise Refused("bad-kind")
    for k, v in (extra or {}).items():  # phase 2: channel, chat, msg_ref, taken_by (all inside the signature)
        if k in rec or k == "sig":
            raise Refused("bad-extra", k)
        rec[k] = v
    rec["sig"] = base64.b64encode(private_key.sign(canonical(rec))).decode()
    return rec


def _shape(rec: dict[str, Any]) -> None:
    if not isinstance(rec, dict) or rec.get("v") != VERSION:
        raise Refused("bad-version")
    if not (rec.get("claude_msg_id") or rec.get("msg_ref")):
        raise Refused("missing-field", "claude_msg_id|msg_ref")
    for f in ("id", "kind", "said_at", "expires_at", "scope", "risk", "key_id", "sig"):
        if not rec.get(f):
            raise Refused("missing-field", f)
    sc = rec["scope"]
    if not (isinstance(sc, dict) and isinstance(sc.get("targets"), list) and isinstance(sc.get("steps"), list)
            and sc["targets"] and sc["steps"]):
        raise Refused("bad-scope")
    if rec["kind"] == "typed":
        if not str(rec.get("words") or "").strip():
            raise Refused("missing-field", "words")
    elif rec["kind"] == "card":
        c = rec.get("card")
        if not (isinstance(c, dict) and CARD_ID_RE.match(str(c.get("id", ""))) and c.get("question") and c.get("option")):
            raise Refused("bad-card")
    else:
        raise Refused("bad-kind")
    if rec["risk"] not in ("low", "hard_line"):
        raise Refused("bad-risk")


def verify(rec: dict[str, Any], request: dict[str, Any], *, public_keys: dict[str, Any], agent: str,
           now: Optional[dt.datetime] = None, acted: Optional[set] = None) -> dict[str, Any]:
    """Raise Refused unless `rec` validly authorises `request` ({target, step, hard_line?, question?}) for `agent`.

    The agent's own classifier supplies request['hard_line'] (a class name or None); the record's `risk` is
    only a second signal, never the sole one, so a card cannot be downgraded to low risk by the sender."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if agent not in AGENTS:
        raise Refused("unknown-agent", agent)
    _shape(rec)
    pub = public_keys.get(rec["key_id"])
    if pub is None:
        raise Refused("unknown-key")
    try:
        pub.verify(base64.b64decode(rec["sig"], validate=True), canonical(rec))
    except Exception:
        raise Refused("bad-signature")
    said, exp = _t(rec["said_at"], "said_at"), _t(rec["expires_at"], "expires_at")
    if exp <= now:
        raise Refused("expired")
    if said > now + SKEW:
        raise Refused("bad-time", "said_at in the future")
    if exp - said > MAX_TTL:
        raise Refused("ttl-too-long")
    text = rec.get("words") or json.dumps(rec.get("card"), ensure_ascii=False)
    if (ESTOP_RE.search(text) or request.get("step") == "estop-release"
            or owner_only(text, request.get("question"), rec.get("question"),
                          idents=(*rec["scope"]["steps"], *rec["scope"]["targets"], request.get("target"),
                                  request.get("step")))):
        raise Refused("estop-josh-only")
    hard = request.get("hard_line")
    if hard is not None and hard not in HARD_LINES:
        raise Refused("unknown-hard-line", str(hard))
    if (hard or rec["risk"] == "hard_line") and rec["kind"] != "typed":
        raise Refused("hard-line-needs-typed-words")
    if hard and rec["risk"] != "hard_line":
        # A record signed as low risk never covers a request the agent classes as a hard line: the signer checked
        # it against the low-risk rules only (e.g. a bare yes), so it cannot be used for something heavier.
        raise Refused("hard-line-needs-hard-line-record")
    if request.get("target") not in rec["scope"]["targets"] or request.get("step") not in rec["scope"]["steps"]:
        raise Refused("scope-mismatch")
    if rec["kind"] == "card" and (not CARD_YES_RE.match(_norm(rec["card"].get("option"))) or CARD_NO_RE.search(_norm(rec["card"].get("option")))):
        raise Refused("card-not-affirmative")
    if rec["kind"] == "card" and request.get("question") != rec["card"]["question"]:
        raise Refused("card-question-mismatch")
    if acted is not None and (rec["id"], request["target"], request["step"]) in acted:
        raise Refused("already-used")
    return {"ok": True, "agent": agent, "record_id": rec["id"], "kind": rec["kind"],
            "target": request["target"], "step": request["step"], "claude_msg_id": rec.get("claude_msg_id") or rec.get("msg_ref")}


def load_public_keys(obj: dict[str, str]) -> dict[str, Any]:
    from cryptography.hazmat.primitives.serialization import load_pem_public_key
    return {k: load_pem_public_key(v.encode()) for k, v in obj.items()}


def default_decision_log_path() -> Path:
    """Private host path outside public repositories for the append-only approval decision log."""
    env_path = os.environ.get("APPROVAL_DECISION_LOG_PATH", "").strip()
    if env_path:
        return Path(env_path).expanduser()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA", "").strip()
        root = Path(base) if base else (Path.home() / "AppData" / "Local")
        return root / "ai-rules" / "approval-decisions.jsonl"
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    root = Path(xdg) if xdg else (Path.home() / ".local" / "state")
    return root / "ai-rules" / "approval-decisions.jsonl"


def _clean_decision_field(name: str, value: Any, *, max_len: int = 160, block_numeric_id: bool = False) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"decision log field {name!r} is empty")
    if len(text) > max_len:
        raise ValueError(f"decision log field {name!r} exceeds {max_len} chars")
    if _SECRET_SHAPE_RE.search(text):
        raise ValueError(f"decision log field {name!r} looks like a secret")
    if block_numeric_id and _NUMERIC_ID_RE.fullmatch(text):
        raise ValueError(f"decision log field {name!r} must not be a raw numeric account ID")
    if not _STRUCTURED_ID_RE.fullmatch(text) or _ACTION_FORBIDDEN_RE.search(text):
        raise ValueError(f"decision log field {name!r} must be a canonical identifier with no free text, PHI hints, or embedded account IDs")
    return text


def _clean_decision_action(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError("decision log field 'action' is empty")
    if len(text) > 200:
        raise ValueError("decision log field 'action' exceeds 200 chars")
    if _SECRET_SHAPE_RE.search(text):
        raise ValueError("decision log field 'action' looks like a secret")
    if _PR_ACTION_RE.fullmatch(text):
        return text
    if (_SCOPED_ACTION_RE.fullmatch(text) or _PR_STEP_ACTION_RE.fullmatch(text)) and not _ACTION_FORBIDDEN_RE.search(text):
        return text
    raise ValueError("decision log field 'action' must be a structured identifier (repo#pr@sha or target:step) with no free text or IDs")


@contextlib.contextmanager
def _file_lock(lock_path: Path):
    """Cross-process exclusive file lock for atomic dedup+append. Raises TimeoutError (an OSError), never hangs."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+b") as fh:
        fh.seek(0, os.SEEK_END)
        if fh.tell() == 0:
            fh.write(b"\0")
            fh.flush()
        deadline = time.monotonic() + _LOCK_TIMEOUT_S
        while True:
            fh.seek(0)
            try:
                if os.name == "nt":
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (BlockingIOError, PermissionError):   # held by another writer (Windows reports EACCES)
                if time.monotonic() >= deadline:
                    raise TimeoutError("decision-log-lock-timeout") from None
                time.sleep(0.02)
        try:
            yield
        finally:
            try:
                fh.seek(0)
                if os.name == "nt":
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass


class DecisionLog:
    """Append-only private decision log (one JSON line per decision; zero message text, PHI, keys, or Telegram IDs).

    Idempotent on ``(request_id, action, decision, decider, channel)`` with an exclusive sidecar file lock for
    atomic cross-writer deduplication. Write failures log one warning and persist the row to a sibling
    ``.pending.jsonl`` retry spool so failed entries survive process restarts without losing or inventing an approval.
    """

    def __init__(self, path: Optional[os.PathLike[str] | str] = None):
        target = Path(path).expanduser() if path is not None else default_decision_log_path()
        resolved = target.resolve()
        if resolved.is_relative_to(_REPO_ROOT):
            raise ValueError("decision-log-inside-repo")
        self.path = target
        self.pending_path = target.with_name(target.name + ".pending.jsonl")
        self.lock_path = target.with_name(target.name + ".lock")
        self._pending: list[dict[str, str]] = []
        self._seen: Optional[set[tuple[str, str, str, str, str]]] = None

    @staticmethod
    def _key(row: dict[str, str]) -> tuple[str, str, str, str, str]:
        return (row["request_id"], row["action"], row["decision"], row["decider"], row["channel"])

    def _load_seen(self) -> set[tuple[str, str, str, str, str]]:
        seen: set[tuple[str, str, str, str, str]] = set()
        if self.path.exists():
            try:
                with open(self.path, encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        row = json.loads(line)
                        if isinstance(row, dict):
                            seen.add((
                                str(row.get("request_id", "")),
                                str(row.get("action", "")),
                                str(row.get("decision", "")),
                                str(row.get("decider", "")),
                                str(row.get("channel", "")),
                            ))
            except (OSError, ValueError) as exc:
                logger.warning("approval decision log read failed (err=%s)", type(exc).__name__)
        return seen

    def _load_pending_spool(self) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        if self.pending_path.exists():
            try:
                with open(self.pending_path, encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        item = json.loads(line)
                        if isinstance(item, dict):
                            rows.append({str(k): str(v) for k, v in item.items()})
            except (OSError, ValueError) as exc:
                logger.warning("approval decision log spool read failed (err=%s)", type(exc).__name__)
        return rows

    def _write_pending_spool(self, rows: list[dict[str, str]]) -> bool:
        tmp_path: Optional[str] = None
        try:
            if not rows and not self.pending_path.exists():
                return True
            self.pending_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=str(self.pending_path.parent),
                prefix=self.pending_path.name + ".",
                suffix=".tmp",
                delete=False,
            ) as fh:
                tmp_path = fh.name
                for row in rows[:_MAX_PENDING_DECISIONS]:
                    fh.write(json.dumps(row, sort_keys=True, ensure_ascii=True, separators=(",", ":")) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
            os.replace(tmp_path, self.pending_path)
            tmp_path = None
            return True
        except OSError as exc:
            logger.warning("approval decision log spool write failed (err=%s)", type(exc).__name__)
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            return False

    def _append_row(self, row: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        existed = self.path.exists()
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, sort_keys=True, ensure_ascii=True, separators=(",", ":")) + "\n")
        if not existed:
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass

    def _combined_pending(self) -> list[dict[str, str]]:
        merged: list[dict[str, str]] = []
        keys: set[tuple[str, str, str, str, str]] = set()
        for row in [*self._load_pending_spool(), *self._pending]:
            k = self._key(row)
            if k not in keys:
                keys.add(k)
                merged.append(row)
        return merged[:_MAX_PENDING_DECISIONS]

    def flush_retries(self) -> int:
        """Attempt to persist any queued retry entries (from disk spool or memory). Returns count newly persisted."""
        with _file_lock(self.lock_path):
            return self._flush_retries_locked()

    def _flush_retries_locked(self) -> int:
        pending = self._combined_pending()
        if not pending:
            return 0
        seen = self._load_seen()
        written = 0
        remaining: list[dict[str, str]] = []
        for idx, row in enumerate(pending):
            k = self._key(row)
            if k in seen:
                continue
            try:
                self._append_row(row)
                seen.add(k)
                written += 1
            except OSError as exc:
                logger.warning("approval decision log retry failed (err=%s)", type(exc).__name__)
                remaining.extend(pending[idx:])
                break
        if self._write_pending_spool(remaining):
            self._pending = []
        else:
            self._pending = remaining[:_MAX_PENDING_DECISIONS]
        self._seen = seen
        return written

    def record(self, *, request_id: str, action: str, decision: str, decider: str,
               channel: str, recorded_by: str, at: Optional[dt.datetime] = None) -> dict[str, Any]:
        dec = str(decision or "").strip().lower()
        if dec not in _DECISION_VALUES:
            raise ValueError(f"decision must be yes or no, got {decision!r}")
        ts = (at or dt.datetime.now(dt.timezone.utc)).astimezone(AWST).isoformat(timespec="seconds")
        row = {
            "at_awst": ts,
            "request_id": _clean_decision_field("request_id", request_id, max_len=128, block_numeric_id=True),
            "action": _clean_decision_action(action),
            "decision": dec,
            "decider": _clean_decision_field("decider", decider, max_len=80, block_numeric_id=True),
            "channel": _clean_decision_field("channel", channel, max_len=64, block_numeric_id=True),
            "recorded_by": _clean_decision_field("recorded_by", recorded_by, max_len=80, block_numeric_id=True),
        }
        try:
            return self._record_locked(row)
        except OSError as exc:   # lock or path unusable: the spool is not safe to touch, so keep the row in memory
            logger.warning("approval decision log unavailable (err=%s); queued in memory", type(exc).__name__)
            self._pending = [*self._pending, row][:_MAX_PENDING_DECISIONS]
            return {"written": False, "duplicate": False, "queued_retry": True}

    def _record_locked(self, row: dict[str, str]) -> dict[str, Any]:
        with _file_lock(self.lock_path):
            self._flush_retries_locked()
            seen = self._load_seen()
            self._seen = seen
            pending = self._combined_pending()
            k = self._key(row)
            if k in seen or any(self._key(p) == k for p in pending):
                return {"written": False, "duplicate": True, "queued_retry": False}
            try:
                self._append_row(row)
                seen.add(k)
                return {"written": True, "duplicate": False, "queued_retry": False}
            except OSError as exc:
                logger.warning("approval decision log write failed (err=%s); queued retry", type(exc).__name__)
                pending.append(row)
                if self._write_pending_spool(pending):
                    self._pending = []
                else:
                    self._pending = pending[:_MAX_PENDING_DECISIONS]
                return {"written": False, "duplicate": False, "queued_retry": True}


class AgentLedger:
    """Per-agent JSONL log of records acted on and refused. The agent logs the record id on every action."""

    def __init__(self, agent: str, path: str):
        self.agent, self.path = agent, path

    def _read(self) -> list[dict]:
        if not os.path.exists(self.path):
            return []
        with open(self.path, encoding="utf-8") as fh:
            return [json.loads(x) for x in fh if x.strip()]

    def acted(self) -> set:
        return {(r["record_id"], r["target"], r["step"]) for r in self._read() if r["event"] == "acted"}

    def log(self, event: str, **kw: Any) -> None:
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"event": event, "agent": self.agent,
                                 "at": dt.datetime.now(dt.timezone.utc).isoformat(), **kw}) + "\n")

    def refusals(self) -> list[dict]:
        return [r for r in self._read() if r["event"] == "refused"]


def agent_handle(agent: str, rec: dict, request: dict, *, public_keys: dict, ledger: AgentLedger,
                 act: Callable[[dict], None], now: Optional[dt.datetime] = None) -> dict[str, Any]:
    """What every agent's adapter does: verify, act only inside scope, log the record id."""
    try:
        res = verify(rec, request, public_keys=public_keys, agent=agent, now=now, acted=ledger.acted())
    except Refused as e:
        ledger.log("refused", record_id=(rec or {}).get("id"), code=e.code, request=request, record=rec)
        return {"ok": False, "agent": agent, "code": e.code}
    act(request)
    ledger.log("acted", record_id=rec["id"], target=request["target"], step=request["step"])
    return res


# ---- hub: a valid record that an agent refused is a fault ------------------------------------------------

def hub_scan(ledgers: list[AgentLedger], *, public_keys: dict, open_task: Callable[[str, str], str],
             known_faults: Optional[dict] = None, now: Optional[dt.datetime] = None) -> dict[str, str]:
    """Re-verify every refusal on the hub. If the hub finds the record VALID for that request, the agent is wrong:
    mark it red and open one Paperclip fix task per (agent, code). Genuinely invalid refusals stay green."""
    status: dict[str, str] = {}
    faults = known_faults if known_faults is not None else {}
    for lg in ledgers:
        status.setdefault(lg.agent, "green")
        for r in lg.refusals():
            rec = r.get("record")
            req = dict(r.get("request") or {})
            try:
                verify(rec, req, public_keys=public_keys, agent=lg.agent,
                       now=now or _t(r["at"], "at"))  # judge it as of the refusal, not later
            except Refused:
                continue  # the hub agrees it is invalid
            status[lg.agent] = "red"
            key = (lg.agent, r["code"])
            if key not in faults:
                faults[key] = open_task(
                    f"F210 fault: {lg.agent} refused a valid approval record ({r['code']})",
                    f"Record {rec['id']} (msg {rec.get('claude_msg_id') or rec.get('msg_ref')}) is valid for {req.get('target')}/{req.get('step')} "
                    f"but {lg.agent} refused it with '{r['code']}'. Fix the agent's guard; do not re-ask the owner.")
    return status


if __name__ == "__main__":
    sys.exit("library; see test_approval_record.py")
