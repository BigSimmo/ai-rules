"""Bound approval proofs for Hermes Cloud changes (no Telegram).

A bound proof says: Josh said these exact words, in this chat, at this time, about this exact
change (PLAN/run ID, request ID, execution generation and the SHA-256 of every bundle file).
It is single use (random nonce) and expires within 2 hours.

sign_bound() runs on the PC (approve-cloud.ps1 -ApproveChange). verify_bound() is the reference
check Hermes Cloud must apply before acting on a proof; it is kept here so both sides are tested
against one definition. See BOUND-SIGNER.md.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import pathlib
import re
import uuid

PROOF_VERSION = 2
ACTION = "approve-change"
MAX_TTL_SEC = 2 * 60 * 60
CLOCK_SKEW_SEC = 5 * 60
PERTH_TZ = dt.timezone(dt.timedelta(hours=8))

_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_SOURCE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._()-]{2,79}")
_HEX64_RE = re.compile(r"[0-9a-f]{64}")
_PATH_RE = re.compile(r"[A-Za-z0-9_./-][A-Za-z0-9 _./@+-]{0,511}")

REQUIRED_FIELDS = (
    "v", "action", "plan_id", "run_id", "request_id", "generation", "files", "bundle_sha256",
    "operator_words", "said_in", "said_at", "relayed_by", "issued_at", "expires_at", "nonce",
)


class ProofError(ValueError):
    pass


def canonical_bytes(payload) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def normalise_files(files) -> list[dict]:
    """Return the manifest as a sorted list of {path, sha256}; refuse anything malformed."""
    if isinstance(files, dict):
        files = [{"path": k, "sha256": v} for k, v in files.items()]
    if not isinstance(files, list) or not files:
        raise ProofError("files: at least one bundle file is required")
    out, seen = [], set()
    for item in files:
        if not isinstance(item, dict):
            raise ProofError("files: each entry needs path and sha256")
        path, sha = str(item.get("path", "")).strip(), str(item.get("sha256", "")).strip().lower()
        if not _PATH_RE.fullmatch(path) or ".." in path.split("/"):
            raise ProofError(f"files: bad path {path!r}")
        if not _HEX64_RE.fullmatch(sha):
            raise ProofError(f"files: {path} needs a 64-hex sha256")
        if path in seen:
            raise ProofError(f"files: duplicate path {path}")
        seen.add(path)
        out.append({"path": path, "sha256": sha})
    return sorted(out, key=lambda f: f["path"])


def bundle_sha256(files: list[dict]) -> str:
    return hashlib.sha256(canonical_bytes(normalise_files(files))).hexdigest()


def hash_bundle_dir(root: pathlib.Path) -> list[dict]:
    root = pathlib.Path(root)
    if not root.is_dir():
        raise ProofError(f"bundle dir not found: {root}")
    files = []
    for p in sorted(root.rglob("*")):
        if p.is_symlink():
            raise ProofError(f"bundle dir contains a link: {p}")
        if p.is_file():
            files.append({"path": p.relative_to(root).as_posix(),
                          "sha256": hashlib.sha256(p.read_bytes()).hexdigest()})
    return normalise_files(files)


def parse_perth_time(text: str) -> dt.datetime:
    text = (text or "").strip()
    try:
        when = dt.datetime.fromisoformat(text)
    except ValueError as exc:
        raise ProofError("said_at must be ISO-8601, e.g. 2026-12-12T10:03:57+08:00") from exc
    if when.tzinfo is None or when.utcoffset() != dt.timedelta(hours=8):
        raise ProofError("said_at must carry the Perth offset +08:00")
    return when


def _require_id(name: str, value) -> str:
    value = str(value or "").strip()
    if not _ID_RE.fullmatch(value):
        raise ProofError(f"{name} is required (letters, digits and . _ : - only)")
    return value


def build_payload(*, plan_id, run_id, request_id, generation, files, words, said_in, said_at,
                  relayed_by, ttl_sec=MAX_TTL_SEC, now=None, sensitive_check=None) -> dict:
    now = now if now is not None else dt.datetime.now(PERTH_TZ).timestamp()
    words = (words or "").strip()
    if not words:
        raise ProofError("words: Josh's exact words are required")
    if len(words) > 1000:
        raise ProofError("words: too long (max 1000 characters)")
    if sensitive_check:
        hit = sensitive_check(words)
        if hit:
            raise ProofError(f"words: blocked sensitive marker ({hit})")
    if isinstance(generation, bool) or not isinstance(generation, int):
        try:
            generation = int(str(generation).strip())
        except ValueError as exc:
            raise ProofError("generation is required (whole number >= 0)") from exc
    if generation < 0:
        raise ProofError("generation is required (whole number >= 0)")
    for name, value in (("said_in", said_in), ("relayed_by", relayed_by)):
        if not _SOURCE_RE.fullmatch(str(value or "").strip()):
            raise ProofError(f"{name} is required (3-80 characters naming the chat or agent)")
    said = parse_perth_time(said_at)
    if said.timestamp() > now + CLOCK_SKEW_SEC:
        raise ProofError("said_at is in the future")
    if said.timestamp() < now - MAX_TTL_SEC:
        raise ProofError("said_at is older than 2 hours: ask Josh again")
    ttl = int(ttl_sec)
    if ttl <= 0 or ttl > MAX_TTL_SEC:
        raise ProofError("expiry must be between 1 second and 2 hours")
    manifest = normalise_files(files)
    return {
        "v": PROOF_VERSION,
        "action": ACTION,
        "plan_id": _require_id("plan_id", plan_id),
        "run_id": _require_id("run_id", run_id),
        "request_id": _require_id("request_id", request_id),
        "generation": generation,
        "files": manifest,
        "bundle_sha256": bundle_sha256(manifest),
        "operator_words": words,
        "said_in": str(said_in).strip(),
        "said_at": said.isoformat(),
        "relayed_by": str(relayed_by).strip(),
        "issued_at": round(now, 3),
        "expires_at": round(now + ttl, 3),
        "nonce": uuid.uuid4().hex,
    }


def sign_bound(payload: dict, priv_pem: bytes) -> dict:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    priv = serialization.load_pem_private_key(priv_pem, password=None)
    if not isinstance(priv, Ed25519PrivateKey):
        raise ProofError("approver key must be Ed25519")
    return {"payload": payload, "sig": base64.b64encode(priv.sign(canonical_bytes(payload))).decode("ascii")}


class NonceStore:
    """Single-use nonces. Hermes Cloud must persist this (file or DB) across restarts."""

    def __init__(self, path: pathlib.Path | None = None):
        self.path = pathlib.Path(path) if path else None
        self._seen = set()
        if self.path and self.path.is_file():
            self._seen = set(json.loads(self.path.read_text("utf-8") or "[]"))

    def consume(self, nonce: str) -> bool:
        if nonce in self._seen:
            return False
        self._seen.add(nonce)
        if self.path:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(sorted(self._seen)), "utf-8")
            tmp.replace(self.path)
        return True


def verify_bound(proof: dict, pub_pem: bytes, expected: dict, nonces: NonceStore, now=None) -> tuple[bool, str]:
    """Check a bound proof against the change the verifier is about to make.

    expected: plan_id, run_id, request_id, generation and files (the exact bundle about to apply).
    Order matters: the nonce is consumed only after every other check passes.
    """
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    now = now if now is not None else dt.datetime.now(PERTH_TZ).timestamp()
    try:
        payload, sig = proof["payload"], base64.b64decode(proof["sig"], validate=True)
    except Exception:
        return False, "malformed proof"
    if not isinstance(payload, dict) or set(payload) != set(REQUIRED_FIELDS):
        return False, "payload fields missing or unexpected"
    pub = serialization.load_pem_public_key(pub_pem)
    if not isinstance(pub, Ed25519PublicKey):
        return False, "verifier key is not Ed25519"
    try:
        pub.verify(sig, canonical_bytes(payload))
    except InvalidSignature:
        return False, "bad signature"
    if payload["v"] != PROOF_VERSION or payload["action"] != ACTION:
        return False, "wrong proof version or action"
    try:
        files = normalise_files(payload["files"])
        if files != payload["files"] or bundle_sha256(files) != payload["bundle_sha256"]:
            return False, "bundle hash does not match file list"
        exp_files = normalise_files(expected["files"])
    except (ProofError, KeyError) as exc:
        return False, f"bad file list: {exc}"
    for key in ("plan_id", "run_id", "request_id"):
        if payload[key] != str(expected.get(key, "")):
            return False, f"{key} does not match the pending change"
    if payload["generation"] != expected.get("generation"):
        return False, "generation does not match (stale approval)"
    if files != exp_files:
        return False, "bundle files differ from the change being applied"
    issued, expires = payload["issued_at"], payload["expires_at"]
    if not isinstance(issued, (int, float)) or not isinstance(expires, (int, float)):
        return False, "bad timestamps"
    if expires - issued > MAX_TTL_SEC or expires <= issued:
        return False, "expiry window longer than 2 hours"
    if issued > now + CLOCK_SKEW_SEC:
        return False, "issued in the future"
    if now >= expires:
        return False, "expired"
    try:
        said = parse_perth_time(payload["said_at"]).timestamp()
    except ProofError as exc:
        return False, str(exc)
    if said > issued + CLOCK_SKEW_SEC or said < issued - MAX_TTL_SEC:
        return False, "said_at is outside the allowed window"
    if not str(payload["operator_words"]).strip():
        return False, "empty words"
    if not nonces.consume(str(payload["nonce"])):
        return False, "nonce already used (replay)"
    return True, "ok"
