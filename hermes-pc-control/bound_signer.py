"""Bound approval proofs for Hermes Cloud changes (no Telegram), version 2.

Two separate signed actions:
  approve-change  Josh approved this exact ordered change ({path, before, after} intent) for this
                  pending request, before it is applied.
  confirm-change  Josh confirmed this exact applied transaction, answering a fresh cloud challenge,
                  after the cloud has read the result back. An approve-change proof never confirms.

Both bind Josh's exact words, the chat and source message they came from, when he said them, an
audience (the cloud instance), a single-use nonce and an expiry of at most 2 hours.

The PC signs (approve-cloud.ps1 -ApproveChange / -ConfirmChange). verify_approve(),
verify_confirm() and authorize_under_lock() are the reference checks Hermes Cloud must apply; they
live here so both sides are tested against one definition. See BOUND-SIGNER.md.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import pathlib
import re
import threading
import uuid

PROOF_VERSION = 2
APPROVE = "approve-change"
CONFIRM = "confirm-change"
DEFAULT_AUDIENCE = "hermes-cloud:/opt/data"
SIGNING_DOMAIN = b"hermes-pc-approval-v2\x00"
MAX_TTL_SEC = 2 * 60 * 60
CLOCK_SKEW_SEC = 5 * 60
MAX_INTENT_ENTRIES = 64
PERTH_TZ = dt.timezone(dt.timedelta(hours=8))

_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_SOURCE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._()-]{2,79}")
_MSGREF_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/#-]{2,199}")
_AUDIENCE_RE = re.compile(r"[a-z0-9][a-z0-9._-]{1,63}:/[A-Za-z0-9._/-]{0,127}")
_HEX64_RE = re.compile(r"[0-9a-f]{64}")
_SEGMENT_RE = re.compile(r"[A-Za-z0-9_@+-][A-Za-z0-9._@+-]{0,127}")

COMMON_FIELDS = ("v", "action", "audience", "plan_id", "operator_words", "said_in", "said_at",
                 "source_message", "relayed_by", "issued_at", "expires_at", "nonce")
APPROVE_FIELDS = COMMON_FIELDS + ("run_id", "request_id", "generation", "intent", "intent_sha256",
                                  "files", "bundle_sha256")
CONFIRM_FIELDS = COMMON_FIELDS + ("transaction_id", "applied_sha256", "challenge")


class ProofError(ValueError):
    pass


# ---------- canonical forms ----------

def canonical_bytes(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def signing_bytes(payload: dict) -> bytes:
    return SIGNING_DOMAIN + canonical_bytes(payload)


def loads_strict(text: str):
    """JSON loader that refuses duplicate keys (so two parsers can't disagree on a value)."""
    def hook(pairs):
        out = {}
        for k, v in pairs:
            if k in out:
                raise ProofError(f"duplicate JSON key {k!r}")
            out[k] = v
        return out
    return json.loads(text, object_pairs_hook=hook)


def normalise_path(path) -> str:
    """Canonical POSIX path relative to /opt/data: no leading slash, no backslash, no . or .. segments."""
    if not isinstance(path, str):
        raise ProofError("path must be a string")
    if not path or path.startswith("/") or "\\" in path or "//" in path or path.endswith("/"):
        raise ProofError(f"path {path!r} must be relative to /opt/data, POSIX style")
    for seg in path.split("/"):
        if seg in (".", "..") or not _SEGMENT_RE.fullmatch(seg):
            raise ProofError(f"path {path!r} has a bad segment {seg!r}")
    return path


def _hex64(value, what: str, allow_none: bool = False):
    if value is None and allow_none:
        return None
    if not isinstance(value, str) or not _HEX64_RE.fullmatch(value):
        raise ProofError(f"{what} must be 64 lowercase hex")
    return value


def normalise_intent(intent) -> list[dict]:
    """Ordered {path, before, after}; before is null for a new file. Order is kept, as signed."""
    if not isinstance(intent, list) or not intent:
        raise ProofError("intent: at least one {path, before, after} entry is required")
    if len(intent) > MAX_INTENT_ENTRIES:
        raise ProofError(f"intent: at most {MAX_INTENT_ENTRIES} entries")
    out, seen = [], set()
    for item in intent:
        if not isinstance(item, dict) or set(item) != {"path", "before", "after"}:
            raise ProofError("intent: each entry needs exactly path, before, after")
        path = normalise_path(item["path"])
        if path in seen:
            raise ProofError(f"intent: duplicate path {path}")
        seen.add(path)
        out.append({"path": path,
                    "before": _hex64(item["before"], f"{path} before", allow_none=True),
                    "after": _hex64(item["after"], f"{path} after")})
    return out


def files_from_intent(intent: list[dict]) -> list[dict]:
    return sorted(({"path": e["path"], "sha256": e["after"]} for e in intent), key=lambda f: f["path"])


def sha256_of(obj) -> str:
    return hashlib.sha256(canonical_bytes(obj)).hexdigest()


def parse_perth_time(text) -> dt.datetime:
    text = (text or "").strip() if isinstance(text, str) else ""
    try:
        when = dt.datetime.fromisoformat(text)
    except ValueError as exc:
        raise ProofError("said_at must be ISO-8601, e.g. 2026-12-12T10:03:57+08:00") from exc
    if when.tzinfo is None or when.utcoffset() != dt.timedelta(hours=8):
        raise ProofError("said_at must carry the Perth offset +08:00")
    return when


def _require(regex, name: str, value, hint: str) -> str:
    value = str(value or "").strip()
    if not regex.fullmatch(value):
        raise ProofError(f"{name} is required ({hint})")
    return value


# ---------- PC side: build and sign ----------

def _common(action, *, plan_id, words, said_in, said_at, source_message, relayed_by, audience,
            ttl_sec, now, sensitive_check, nonce) -> dict:
    words = (words or "").strip()
    if not words:
        raise ProofError("words: Josh's exact words are required")
    if len(words) > 1000:
        raise ProofError("words: too long (max 1000 characters)")
    if sensitive_check:
        hit = sensitive_check(words)
        if hit:
            raise ProofError(f"words: blocked sensitive marker ({hit})")
    said = parse_perth_time(said_at)
    if said.timestamp() > now + CLOCK_SKEW_SEC:
        raise ProofError("said_at is in the future")
    if said.timestamp() < now - MAX_TTL_SEC:
        raise ProofError("said_at is older than 2 hours: ask Josh again")
    ttl = int(ttl_sec)
    if ttl <= 0 or ttl > MAX_TTL_SEC:
        raise ProofError("expiry must be between 1 second and 2 hours")
    return {
        "v": PROOF_VERSION,
        "action": action,
        "audience": _require(_AUDIENCE_RE, "audience", audience, "e.g. hermes-cloud:/opt/data"),
        "plan_id": _require(_ID_RE, "plan_id", plan_id, "letters, digits and . _ : -"),
        "operator_words": words,
        "said_in": _require(_SOURCE_RE, "said_in", said_in, "3-80 characters naming the chat"),
        "said_at": said.isoformat(),
        "source_message": _require(_MSGREF_RE, "source_message", source_message,
                                   "a stable reference to Josh's message, e.g. cmsg_..."),
        "relayed_by": _require(_SOURCE_RE, "relayed_by", relayed_by, "3-80 characters naming the agent"),
        "issued_at": round(now, 3),
        "expires_at": round(now + ttl, 3),
        "nonce": nonce or uuid.uuid4().hex,
    }


def _int_generation(generation) -> int:
    if isinstance(generation, bool):
        raise ProofError("generation is required (whole number >= 0)")
    try:
        gen = int(str(generation).strip())
    except ValueError as exc:
        raise ProofError("generation is required (whole number >= 0)") from exc
    if gen < 0:
        raise ProofError("generation is required (whole number >= 0)")
    return gen


def build_approve(*, plan_id, run_id, request_id, generation, intent, words, said_in, said_at,
                  source_message, relayed_by, audience=DEFAULT_AUDIENCE, ttl_sec=MAX_TTL_SEC,
                  now=None, sensitive_check=None, nonce=None) -> dict:
    now = now if now is not None else dt.datetime.now(PERTH_TZ).timestamp()
    payload = _common(APPROVE, plan_id=plan_id, words=words, said_in=said_in, said_at=said_at,
                      source_message=source_message, relayed_by=relayed_by, audience=audience,
                      ttl_sec=ttl_sec, now=now, sensitive_check=sensitive_check, nonce=nonce)
    ordered = normalise_intent(intent)
    files = files_from_intent(ordered)
    payload.update({
        "run_id": _require(_ID_RE, "run_id", run_id, "the cloud run"),
        "request_id": _require(_ID_RE, "request_id", request_id, "the current approval prompt"),
        "generation": _int_generation(generation),
        "intent": ordered,
        "intent_sha256": sha256_of(ordered),
        "files": files,
        "bundle_sha256": sha256_of(files),
    })
    return payload


def build_confirm(*, plan_id, transaction_id, applied_sha256, challenge, words, said_in, said_at,
                  source_message, relayed_by, audience=DEFAULT_AUDIENCE, ttl_sec=MAX_TTL_SEC,
                  now=None, sensitive_check=None, nonce=None) -> dict:
    now = now if now is not None else dt.datetime.now(PERTH_TZ).timestamp()
    payload = _common(CONFIRM, plan_id=plan_id, words=words, said_in=said_in, said_at=said_at,
                      source_message=source_message, relayed_by=relayed_by, audience=audience,
                      ttl_sec=ttl_sec, now=now, sensitive_check=sensitive_check, nonce=nonce)
    payload.update({
        "transaction_id": _require(_ID_RE, "transaction_id", transaction_id, "the applied transaction"),
        "applied_sha256": _hex64(str(applied_sha256 or "").strip(), "applied_sha256"),
        "challenge": _require(_ID_RE, "challenge", challenge, "the fresh challenge the cloud issued"),
    })
    return payload


def sign(payload: dict, priv_pem: bytes) -> dict:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    priv = serialization.load_pem_private_key(priv_pem, password=None)
    if not isinstance(priv, Ed25519PrivateKey):
        raise ProofError("approver key must be Ed25519")
    return {"payload": payload, "sig": base64.b64encode(priv.sign(signing_bytes(payload))).decode("ascii")}


# ---------- cloud side: reference verifier ----------

class NonceStore:
    """Single-use nonces, persisted atomically. Use only under the commit lock."""

    def __init__(self, path: pathlib.Path | None = None):
        self.path = pathlib.Path(path) if path else None
        self._seen: set[str] = set()
        if self.path and self.path.is_file():
            self._seen = set(loads_strict(self.path.read_text("utf-8") or "[]"))

    def used(self, nonce: str) -> bool:
        return nonce in self._seen

    def consume(self, nonce: str) -> bool:
        if nonce in self._seen:
            return False
        self._seen.add(nonce)
        if self.path:
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(sorted(self._seen)), "utf-8")
            tmp.replace(self.path)
        return True


def _check_signed(proof, pub_pem, action, fields, audience, now):
    """Signature, shape, audience, time window. Returns (payload, None) or (None, reason)."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        payload, sig = proof["payload"], base64.b64decode(proof["sig"], validate=True)
    except Exception:
        return None, "malformed proof"
    if not isinstance(payload, dict) or set(payload) != set(fields if payload.get("action") == action else ()):
        return None, "payload fields missing or unexpected (or wrong action)"
    pub = serialization.load_pem_public_key(pub_pem)
    if not isinstance(pub, Ed25519PublicKey):
        return None, "verifier key is not Ed25519"
    try:
        pub.verify(sig, signing_bytes(payload))
    except InvalidSignature:
        return None, "bad signature"
    if payload["v"] != PROOF_VERSION:
        return None, "wrong proof version"
    if payload["audience"] != audience:
        return None, "proof is for a different audience"
    issued, expires = payload["issued_at"], payload["expires_at"]
    if not all(isinstance(t, (int, float)) and not isinstance(t, bool) for t in (issued, expires)):
        return None, "bad timestamps"
    if expires <= issued or expires - issued > MAX_TTL_SEC:
        return None, "expiry window longer than 2 hours"
    if issued > now + CLOCK_SKEW_SEC:
        return None, "issued in the future"
    if now >= expires:
        return None, "expired"
    try:
        said = parse_perth_time(payload["said_at"]).timestamp()
    except ProofError as exc:
        return None, str(exc)
    if said > issued + CLOCK_SKEW_SEC or said < issued - MAX_TTL_SEC:
        return None, "said_at is outside the allowed window"
    if not str(payload["operator_words"]).strip() or not str(payload["source_message"]).strip():
        return None, "empty words or source message"
    return payload, None


def verify_approve(proof, pub_pem, pending: dict, audience=DEFAULT_AUDIENCE, now=None):
    """Checks against the AUTHORITATIVE pending request (read by the cloud, never taken from the proof).

    pending: plan_id, run_id, request_id, generation, intent (ordered), expires_at (request deadline),
             created_at (when the prompt was issued).
    Does not touch nonces; use authorize_under_lock() to apply.
    """
    now = now if now is not None else dt.datetime.now(PERTH_TZ).timestamp()
    payload, why = _check_signed(proof, pub_pem, APPROVE, APPROVE_FIELDS, audience, now)
    if payload is None:
        return False, why
    try:
        intent = normalise_intent(payload["intent"])
        if intent != payload["intent"] or sha256_of(intent) != payload["intent_sha256"]:
            return False, "intent hash does not match intent"
        files = files_from_intent(intent)
        if files != payload["files"] or sha256_of(files) != payload["bundle_sha256"]:
            return False, "file list or bundle hash does not match intent"
        expected_intent = normalise_intent(pending["intent"])
    except (ProofError, KeyError, TypeError) as exc:
        return False, f"bad intent: {exc}"
    for key in ("plan_id", "run_id", "request_id"):
        if payload[key] != pending.get(key):
            return False, f"{key} does not match the pending request"
    if payload["generation"] != pending.get("generation"):
        return False, "generation does not match (stale approval)"
    if intent != expected_intent:
        return False, "intent differs from the pending change"
    if now >= pending.get("expires_at", 0):
        return False, "pending request has expired"
    if parse_perth_time(payload["said_at"]).timestamp() < pending.get("created_at", 0) - CLOCK_SKEW_SEC:
        return False, "decision predates the approval prompt"
    return True, "ok"


def verify_confirm(proof, pub_pem, txn: dict, audience=DEFAULT_AUDIENCE, now=None):
    """txn: plan_id, transaction_id, applied_sha256 (from readback), challenge (issued after readback,
    unused), challenge_issued_at."""
    now = now if now is not None else dt.datetime.now(PERTH_TZ).timestamp()
    payload, why = _check_signed(proof, pub_pem, CONFIRM, CONFIRM_FIELDS, audience, now)
    if payload is None:
        return False, why
    for key in ("plan_id", "transaction_id", "applied_sha256", "challenge"):
        if payload[key] != txn.get(key):
            return False, f"{key} does not match the applied transaction"
    # Josh's decision itself must come after the challenge (after the read-back), not just the signature.
    if parse_perth_time(payload["said_at"]).timestamp() < txn.get("challenge_issued_at", float("inf")):
        return False, "confirmation predates the challenge"
    return True, "ok"


def authorize_under_lock(proof, pub_pem, *, lock, load_pending, current_hashes, nonces: NonceStore,
                         apply, audience=DEFAULT_AUDIENCE, now=None):
    """The apply gate. Verify, recheck, consume the nonce AND write, all inside one hold of the lock.

    lock: a context manager (the same lock every writer of these targets takes).
    load_pending(): re-reads the authoritative pending record (with generation) inside the lock.
    current_hashes(paths): sha256 of each target on disk now (None if absent), read inside the lock.
    apply(intent): performs the backup and write; runs only on success, before the lock is released.
    Returns (ok, reason).
    """
    with lock:
        pending = load_pending()
        if pending is None:
            return False, "no pending request"
        ok, why = verify_approve(proof, pub_pem, pending, audience=audience, now=now)
        if not ok:
            return False, why
        intent = proof["payload"]["intent"]
        live = current_hashes([e["path"] for e in intent])
        for e in intent:
            if live.get(e["path"]) != e["before"]:
                return False, f"{e['path']} changed since approval (drift)"
        if not nonces.consume(str(proof["payload"]["nonce"])):
            return False, "nonce already used (replay)"
        apply(intent)
        return True, "ok"


def new_lock():
    return threading.Lock()


def confirm_under_lock(proof, pub_pem, *, lock, load_txn, nonces: NonceStore, keep,
                       audience=DEFAULT_AUDIENCE, now=None):
    """The keep gate after readback. The challenge is single use as well as the nonce.
    keep(txn) records the confirmation; it runs inside the same hold of the lock."""
    with lock:
        txn = load_txn()
        if txn is None:
            return False, "no applied transaction awaiting confirmation"
        ok, why = verify_confirm(proof, pub_pem, txn, audience=audience, now=now)
        if not ok:
            return False, why
        if nonces.used("challenge:" + txn["challenge"]):
            return False, "challenge already answered"
        if not nonces.consume(str(proof["payload"]["nonce"])):
            return False, "nonce already used (replay)"
        nonces.consume("challenge:" + txn["challenge"])
        keep(txn)
        return True, "ok"
