#!/usr/bin/env python3
"""PC client for cross-agent & CLI approvals on Hermes Cloud.

For a reviewed shared rule only, first show Josh the plan ID and manifest
SHA in the originating chat. Verify his direct, unconditional answer there.
Use -Rule -CanonicalWords -Words <actual affirmative reply> -ApprovalRef
"<chat-id> YYYY-MM-DD HH:MM AWST <plan-id> <manifest-sha>" for both steps.
The caller authenticates the conversation. The signer checks formatting,
records the quote locally and encodes the v1 operation for Cloud. Confirm
only after verified-pending with the same reference and returned challenge.
"""

from __future__ import annotations

import argparse
import base64
import ctypes
from ctypes import wintypes
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import shlex
import subprocess
import sys
import time
import uuid

SSH_EXE = r"C:\Windows\System32\OpenSSH\ssh.exe"
CLOUD_SSH_HOST = os.environ.get("HERMES_CLOUD_SSH_HOST", "hermes-cloud").strip() or "hermes-cloud"
PRIVATE_KEY_PATH = pathlib.Path(r"D:\secrets\hermes-cloud-approver.ed25519")
PUBLIC_KEY_PATH = pathlib.Path(r"C:\Users\joshs\AppData\Local\hermes\pc-control\hermes-cloud-approver.pub")
AUDIT_LOG_PATH = pathlib.Path(r"C:\Users\joshs\AppData\Local\hermes\pc-control\approvals-audit.jsonl")
PERTH_TZ = dt.timezone(dt.timedelta(hours=8))
MAX_PROOF_TTL_SEC = 600
DEFAULT_HEALTH_CMD = "/opt/hermes/.venv/bin/python -B /opt/data/scripts/cloud_health_check.py --snapshot"
HEALTH_POLL_SEC = 30
DEFAULT_SETTLE_SEC = 20
MAX_SETTLE_SEC = 60
ALLOWED_HEALTH_CMDS = frozenset({DEFAULT_HEALTH_CMD})
_OVERALL_RE = re.compile(r"^\s*Overall:\s*(?:(OK)|PROBLEM\s*\((\d+)\))\s*$", re.M)


def parse_problem_count(text: str):
    """Problem count from the snapshot's 'Overall:' line (OK = 0), or None if absent/unparseable."""
    m = None
    for m in _OVERALL_RE.finditer(text or ""):
        pass
    if m is None:
        return None
    return 0 if m.group(1) else int(m.group(2))
MAX_CONFIRM_WAIT_SEC = 780  # the guard's confirm window is ~15 min (900 s); leave margin

# Josh, 13 Dec 2026 (batch A): the bare "WA Health" and "Medicare" labels are no longer refused (WA Health content may go to cloud agents; only patient identifiers are vital, enforced by the shared patient filter). UMRN, IHI and the health.wa.gov.au domain rule stay.
SENSITIVE_PATTERNS = [
    ("paperclip_token", re.compile(r"pcp_", re.I)),
    ("bearer_literal", re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]{6,}", re.I)),
    ("notion_token", re.compile(r"\bntn_[A-Za-z0-9_-]{12,}\b")),
    ("sk_token", re.compile(r"\bsk-(?:proj-|ant-|live-)?[A-Za-z0-9_-]{20,}\b")),
    ("github_pat", re.compile(r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("pem_private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("wa_health_domain", re.compile(r"\bhealth\.wa\.gov\.au\b", re.I)),
    ("patient_umrn", re.compile(r"\bumrn\b", re.I)),
    ("patient_ihi", re.compile(r"\bihi\s*(?:number|id|#|:)", re.I)),
]


# Josh, 19 Dec 2026 13:51 AWST ("Keep mask and mail rule"): the health.wa.gov.au domain, bare "UMRN" word and IHI label
# tripwires are retired; the shared core filter (_patient_identifier_hit) does the content check. HARDSTOPS_STRICT=1
# brings them back.
_CORE_FILTER_RETIRED_NAMES = frozenset({"wa_health_domain", "patient_umrn", "patient_ihi"})


def check_sensitive(text: str):
    strict = os.environ.get("HARDSTOPS_STRICT", "").strip() == "1"
    for name, rx in SENSITIVE_PATTERNS:
        if not strict and name in _CORE_FILTER_RETIRED_NAMES:
            continue
        if rx.search(text or ""):
            return name
    return _patient_identifier_hit(text)


def _patient_identifier_hit(text):
    # Josh, 13 Dec 2026 (batch A, Codex review): with the bare WA Health/Medicare labels gone, patient
    # identifiers (UMRN/MRN near a likely patient name) are caught by the shared patient filter here.
    # JOSA-979 (privacy fails closed): if the filter cannot be loaded or errors, the text is treated as a hit, whatever it says.
    try:
        _root = str(pathlib.Path(__file__).resolve().parent.parent)
        if _root not in sys.path:
            sys.path.insert(0, _root)
        import patient_filter as _pf
        res = _pf.check_patient_data(text or "", tier="paperclip_write")
        return "patient_identifier" if res.get("blocked") else None
    except Exception:
        # Fail closed (owner, 19 Dec 2026): if the shared check itself errors, nothing goes to the cloud.
        return "patient_filter_unavailable"


def sanitize_value(val):
    if isinstance(val, str):
        hit = check_sensitive(val)
        return f"[redacted by local secret/PHI guard ({hit})]" if hit else val
    if isinstance(val, list):
        return [sanitize_value(x) for x in val]
    if isinstance(val, dict):
        return {k: sanitize_value(v) for k, v in val.items()}
    return val


def check_not_incoming_ssh(env=None) -> tuple[bool, str | None]:
    e = os.environ if env is None else env
    for var in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"):
        if str(e.get(var, "")).strip():
            return False, f"env:{var}"
    if sys.platform == "win32":
        if _has_sshd_ancestor():
            return False, "ancestor:sshd.exe"
    return True, None


def _has_sshd_ancestor() -> bool:
    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.windll.kernel32
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE:
        return False
    procs: dict[int, tuple[int, str]] = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                procs[int(entry.th32ProcessID)] = (int(entry.th32ParentProcessID), str(entry.szExeFile).lower())
                if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        kernel32.CloseHandle(snap)

    pid = os.getpid()
    seen = set()
    while pid and pid not in seen:
        seen.add(pid)
        info = procs.get(pid)
        if not info:
            break
        ppid, exe = info
        if pid != os.getpid() and exe == "sshd.exe":
            return True
        pid = ppid
    return False


def append_audit(entry: dict, *, required: bool = False) -> None:
    try:
        AUDIT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        safe = {
            "ts_awst": dt.datetime.now(PERTH_TZ).isoformat(),
            **sanitize_value(entry),
        }
        with AUDIT_LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(safe, sort_keys=True) + "\n")
    except Exception:
        if required:
            raise


def ssh_run(remote_cmd: str, stdin_text: str | None = None, timeout: int = 30) -> tuple[int, str, str]:
    cmd = [
        SSH_EXE,
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=5",
        "-o", "Compression=no",
        "-o", "GSSAPIAuthentication=no",
        "-o", "LogLevel=ERROR",
        CLOUD_SSH_HOST,
        remote_cmd,
    ]
    proc = subprocess.run(
        cmd,
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def ssh_python(script_src: str, stdin_text: str | None = None, timeout: int = 30) -> tuple[int, str, str]:
    b64 = base64.b64encode(script_src.encode("utf-8")).decode("ascii")
    remote_cmd = f"/opt/hermes/.venv/bin/python -c \"import base64; exec(base64.b64decode('{b64}'))\""
    return ssh_run(remote_cmd, stdin_text=stdin_text, timeout=timeout)


def canonical_payload_bytes(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def canonical_operator_words(action: str, task_id: str, sha: str) -> str:
    if action == "confirm":
        return f"Confirm {task_id}"
    if action == "apply-guard":
        return f"Apply guard {task_id} {sha[:12]}"
    if action == "resolve":
        return f"Resolve {task_id} {sha}"
    if action == "resolve-scoped-conflict":
        return f"Resolve scoped {task_id} {sha}"
    if action == "apply-bundle":
        return f"Apply bundle {task_id} {sha}"
    raise ValueError(f"Unsupported action: {action}")


def sign_proof(
    *,
    action: str,
    task_id: str,
    sha: str,
    source: str,
    words: str,
    priv_path: pathlib.Path = PRIVATE_KEY_PATH,
    ttl_sec: int = MAX_PROOF_TTL_SEC,
) -> dict:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    now_dt = dt.datetime.now(PERTH_TZ)
    issued_at = now_dt.timestamp()
    priv = serialization.load_pem_private_key(priv_path.read_bytes(), password=None)
    if not isinstance(priv, Ed25519PrivateKey):
        raise ValueError("approver key must be Ed25519")
    payload = {
        "v": 1,
        "action": action,
        "task_id": task_id,
        "sha": sha,
        "issued_at": round(issued_at, 3),
        "expires_at": round(issued_at + ttl_sec, 3),
        "nonce": uuid.uuid4().hex,
        "source": source.strip(),
        "operator_words": words.strip(),
        "chat_time_awst": now_dt.strftime("%Y-%m-%d %H:%M AWST"),
    }
    sig = priv.sign(canonical_payload_bytes(payload))
    return {
        "payload": payload,
        "sig": base64.b64encode(sig).decode("ascii"),
    }


def verify_proof_local(proof_obj: dict, pub_pem_bytes: bytes) -> bool:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    pub = serialization.load_pem_public_key(pub_pem_bytes)
    if not isinstance(pub, Ed25519PublicKey):
        return False
    sig = base64.b64decode(proof_obj["sig"])
    pub.verify(sig, canonical_payload_bytes(proof_obj["payload"]))
    return True


_REMOTE_PENDING_PY = r"""
import contextlib, json, pathlib, sqlite3, subprocess, sys, urllib.request, urllib.error

API_BASE = "http://127.0.0.1:8642"
KEY_FILE = pathlib.Path("/opt/data/secrets/api-server.key")

def http_get(path, key):
    req = urllib.request.Request(f"{API_BASE}{path}", headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode("utf-8", "ignore"))
    except urllib.error.HTTPError as exc:
        return exc.code, {"raw": exc.read().decode("utf-8", "ignore")[:300]}
    except Exception as exc:
        return 0, {"error": str(exc)}

api_runs = []
key = KEY_FILE.read_text("utf-8").strip() if KEY_FILE.is_file() else ""
with contextlib.closing(sqlite3.connect("file:/opt/data/state.db?mode=ro", uri=True, timeout=5)) as c:
    c.row_factory = sqlite3.Row
    rows = c.execute(
        "SELECT request_id, target_session_id, generation FROM session_admissions "
        "WHERE principal_id='api' AND status='started' ORDER BY rowid DESC LIMIT 20"
    ).fetchall()
for r in rows:
    rid = r["request_id"]
    if key:
        code, body = http_get(f"/v1/runs/{rid}", key)
        if code == 200 and isinstance(body, dict):
            api_runs.append({
                "run_id": rid,
                "session_id": body.get("session_id") or r["target_session_id"],
                "status": body.get("status"),
                "execution_generation": body.get("execution_generation") or r["generation"],
                "pending_controls": body.get("pending_controls") or [],
            })
            continue
    api_runs.append({
        "run_id": rid,
        "session_id": r["target_session_id"],
        "status": "started",
        "execution_generation": r["generation"],
        "pending_controls": [],
    })

preflight_open = []
p = subprocess.run(
    ["/opt/hermes/.venv/bin/python", "-B", "/opt/data/scripts/preflight_rollback.py", "status"],
    capture_output=True, text=True, timeout=10,
)
if p.returncode == 0 and p.stdout.strip():
    try:
        tx = json.loads(p.stdout.strip().splitlines()[-1])
        if tx.get("status") not in (None, "no-transaction", "confirmed", "committed", "restored", "reverted", "auto-reverted", "resolved", "resolved-scoped"):
            preflight_open.append(tx)
    except Exception:
        pass
rb_dir = pathlib.Path("/opt/data/state/preflight-safety/rollback")
if rb_dir.is_dir():
    for rf in sorted(rb_dir.glob("*.receipt.json")):
        try:
            d = json.loads(rf.read_text("utf-8"))
            if d.get("status") not in ("confirmed", "committed", "restored", "reverted", "auto-reverted", "resolved", "resolved-scoped"):
                if not any(x.get("task_id") == d.get("task_id") for x in preflight_open):
                    preflight_open.append(d)
        except Exception:
            pass

def read_pending_dir(sub):
    d = pathlib.Path("/opt/data/pending") / sub
    out = []
    if not d.is_dir():
        return out
    for f in sorted(d.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            rec = json.loads(f.read_text("utf-8"))
            out.append({
                "id": rec.get("id") or f.stem,
                "action": rec.get("action", ""),
                "origin": rec.get("origin", "foreground"),
                "summary": (rec.get("summary") or "")[:200],
                "created_at": rec.get("created_at"),
            })
        except Exception:
            pass
    return out

skills = read_pending_dir("skills")
memory = read_pending_dir("memory")
print(json.dumps({
    "ok": True,
    "api_runs": api_runs,
    "api_waiting_count": sum(1 for x in api_runs if x.get("status") == "waiting_for_approval" or x.get("pending_controls")),
    "preflight_open": preflight_open,
    "pending_skills_count": len(skills),
    "pending_skills": skills[:20],
    "pending_memory_count": len(memory),
    "pending_memory": memory[:20],
}))
"""

_REMOTE_RUN_CONTROL_PY = r"""
import json, pathlib, sys, time, urllib.error, urllib.parse, urllib.request

API_BASE = "http://127.0.0.1:8642"
KEY = pathlib.Path("/opt/data/secrets/api-server.key").read_text("utf-8").strip()
HDRS = {"Authorization": f"Bearer {KEY}"}
req_data = json.loads(sys.stdin.read())
run_id = req_data["run_id"]
kind = req_data["kind"]  # approval | clarify

def http_json(method, path, body=None, timeout=15):
    hdrs = dict(HDRS)
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{API_BASE}{path}", data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "ignore")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "ignore")
        try:
            err = json.loads(raw)
        except Exception:
            err = {"raw": raw[:400]}
        return exc.code, err

sc, status_body = http_json("GET", f"/v1/runs/{urllib.parse.quote(run_id, safe='')}")
if sc != 200 or not isinstance(status_body, dict):
    print(json.dumps({"ok": False, "http": sc, "run_id": run_id, "error": status_body}))
    sys.exit(1)

request_id = req_data.get("request_id") or ""
generation = req_data.get("generation")
if generation is None:
    generation = status_body.get("execution_generation")
pending = [p for p in (status_body.get("pending_controls") or []) if p.get("kind") == kind]
if not request_id:
    if len(pending) == 1:
        request_id = str(pending[0].get("prompt_id") or "")
    elif len(pending) == 0:
        print(json.dumps({"ok": False, "http": 409, "run_id": run_id, "status": status_body.get("status"), "error": f"no_pending_{kind}_prompt"}))
        sys.exit(1)
    else:
        print(json.dumps({"ok": False, "http": 409, "run_id": run_id, "pending_controls": pending, "error": f"ambiguous_pending_{kind}_prompts_specify_request_id"}))
        sys.exit(1)

if kind == "approval":
    post_body = {"request_id": request_id, "execution_generation": generation, "choice": req_data["choice"]}
    endpoint = f"/v1/runs/{urllib.parse.quote(run_id, safe='')}/approval"
else:
    post_body = {"request_id": request_id, "execution_generation": generation, "answer": req_data["answer"]}
    endpoint = f"/v1/runs/{urllib.parse.quote(run_id, safe='')}/clarify"

pc, pb = http_json("POST", endpoint, body=post_body)
if pc not in (200, 201):
    print(json.dumps({"ok": False, "http": pc, "run_id": run_id, "error": pb}))
    sys.exit(1)

if not req_data.get("wait"):
    print(json.dumps({"ok": True, "run_id": run_id, "kind": kind, "response": pb}))
    sys.exit(0)

deadline = time.monotonic() + float(req_data.get("timeout_sec", 180))
terminal = {"completed", "succeeded", "done", "failed", "cancelled", "canceled", "error", "stopped", "timed_out"}
latest = status_body
cur_status = "running"
while cur_status not in terminal and time.monotonic() < deadline:
    time.sleep(1.0)
    gc, gb = http_json("GET", f"/v1/runs/{urllib.parse.quote(run_id, safe='')}")
    if gc == 200 and isinstance(gb, dict):
        latest = gb
        cur_status = gb.get("status") or cur_status
        if cur_status == "waiting_for_approval" or gb.get("pending_controls"):
            print(json.dumps({
                "ok": True,
                "needs_approval": True,
                "run_id": run_id,
                "session_id": gb.get("session_id"),
                "status": "waiting_for_approval",
                "execution_generation": gb.get("execution_generation"),
                "pending_controls": gb.get("pending_controls") or [],
            }))
            sys.exit(0)

ok = cur_status in {"completed", "succeeded", "done"}
print(json.dumps({
    "ok": ok,
    "run_id": run_id,
    "session_id": latest.get("session_id"),
    "status": cur_status,
    "reply": latest.get("output") or "",
    "error": None if ok else latest.get("error"),
}))
sys.exit(0 if ok else 1)
"""

_REMOTE_WRITE_APPROVAL_PY = r"""
import json, os, sys
os.environ["HERMES_HOME"] = "/opt/data"
sys.path.insert(0, "/opt/hermes")
from hermes_cli.write_approval_commands import handle_pending_subcommand
from tools import write_approval as wa

req = json.loads(sys.stdin.read())
sub = req["subsystem"]
act = req["action"]
target = req.get("target") or ""
args = ["pending"] if act == "list" else [act, target]
store = None
if sub == "memory" and act == "approve":
    from tools.memory_tool import load_on_disk_store
    store = load_on_disk_store()
out = handle_pending_subcommand(sub, args, memory_store=store)
print(json.dumps({"ok": True, "subsystem": sub, "action": act, "target": target, "output": out or ""}))
"""


def parse_last_json(text: str) -> dict | None:
    for line in reversed((text or "").splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                return json.loads(s)
            except Exception:
                continue
    return None


def run_self_test() -> int:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    import tempfile

    # 1. Sign & verify with temporary keypair (never touches D:\secrets)
    with tempfile.TemporaryDirectory() as td:
        td_p = pathlib.Path(td)
        priv = Ed25519PrivateKey.generate()
        priv_path = td_p / "test.ed25519"
        priv_path.write_bytes(priv.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))
        pub_bytes = priv.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        proof = sign_proof(
            action="confirm",
            task_id="PLAN-TEST-1",
            sha="",
            source="selftest",
            words="Confirm PLAN-TEST-1",
            priv_path=priv_path,
        )
        assert verify_proof_local(proof, pub_bytes)

        # 2. Tamper check must fail
        tampered = json.loads(json.dumps(proof))
        tampered["payload"]["task_id"] = "PLAN-OTHER"
        tamper_failed = False
        try:
            verify_proof_local(tampered, pub_bytes)
        except Exception:
            tamper_failed = True
        assert tamper_failed

    # 3. Incoming SSH check must block when SSH_CONNECTION is set
    ok_ssh, reason = check_not_incoming_ssh({"SSH_CONNECTION": "100.1.2.3 12345 100.4.5.6 22"})
    assert not ok_ssh and reason == "env:SSH_CONNECTION"

    # 4. Real keypair existence & public key match check (without printing key)
    real_ok = PRIVATE_KEY_PATH.is_file() and PUBLIC_KEY_PATH.is_file()
    if real_ok:
        probe = sign_proof(
            action="confirm",
            task_id="PLAN-SELFTEST-0",
            sha="",
            source="selftest",
            words="Confirm PLAN-SELFTEST-0",
        )
        assert verify_proof_local(probe, PUBLIC_KEY_PATH.read_bytes())

    # 5. Canonical wording helper check
    assert canonical_operator_words("confirm", "PLAN-X", "") == "Confirm PLAN-X"
    assert canonical_operator_words("apply-guard", "PLAN-X", "abcdef123456") == "Apply guard PLAN-X abcdef123456"
    assert canonical_operator_words("resolve", "PLAN-X", "a" * 64) == "Resolve PLAN-X " + ("a" * 64)

    print(json.dumps({
        "ok": True,
        "self_test": "passed",
        "real_keypair_ready": real_ok,
        "public_key_path": str(PUBLIC_KEY_PATH),
    }))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Cross-agent approval client for Hermes Cloud")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--approve-run", default="")
    ap.add_argument("--choice", choices=["once", "session", "always", "deny"], default="")
    ap.add_argument("--clarify-run", default="")
    ap.add_argument("--answer", default="")
    ap.add_argument("--request-id", default="")
    ap.add_argument("--generation", type=int, default=None)
    ap.add_argument("--wait", action="store_true")
    ap.add_argument("--timeout", type=int, default=180)

    ap.add_argument("--skills", default="")
    ap.add_argument("--memory", default="")
    ap.add_argument("--action", choices=["list", "approve", "reject", "diff"], default="approve")

    ap.add_argument("--deploy-task", default="")
    ap.add_argument("--rule", action="store_true")
    ap.add_argument("--confirm-deploy", default="")
    ap.add_argument("--candidate", default="")
    ap.add_argument("--candidate-sha", default="")
    ap.add_argument("--challenge", default="")
    ap.add_argument("--confirm-task", default="")
    ap.add_argument("--apply-guard", default="")
    ap.add_argument("--bundle-sha", default="")
    ap.add_argument("--resolve-task", default="")
    ap.add_argument("--live-sha", default="")
    ap.add_argument("--resolve-scoped", default="")
    ap.add_argument("--review-sha", default="")
    ap.add_argument("--apply-bundle", default="")
    ap.add_argument("--manifest", default="")
    ap.add_argument("--expect-sha", default="")

    ap.add_argument("--from", dest="sender", default="")
    ap.add_argument("--words", default="")
    ap.add_argument("--token-only", action="store_true")
    # No-paste flow (Josh, 14 Dec 2026). The approval itself happens in the Claude chat (card tap / "yes");
    # --approval-ref records where and when. NOTE: it is deliberately NOT part of the signed payload. The
    # Cloud verifier (preflight_rollback.py) is not in this repo and may reject unknown payload keys, and
    # `source` is regex-limited to [A-Za-z0-9_-]{3,40}. So approval_ref lives only in the local audit log
    # and the JSON output; it is not cryptographically bound to the proof.
    ap.add_argument("--approval-ref", default="")
    ap.add_argument("--canonical-words", action="store_true")
    ap.add_argument("--apply-and-confirm", action="store_true")
    ap.add_argument("--health-cmd", default="")
    ap.add_argument("--confirm-wait", type=int, default=300)
    ap.add_argument("--settle", type=int, default=DEFAULT_SETTLE_SEC)

    args = ap.parse_args()
    if args.rule and not (args.deploy_task or args.confirm_deploy):
        ap.error('--rule requires --deploy-task or --confirm-deploy')

    if args.self_test:
        return run_self_test()

    if args.list:
        rc, out, err = ssh_python(_REMOTE_PENDING_PY)
        parsed = parse_last_json(out)
        if parsed is None:
            print(json.dumps({"ok": False, "error": (err or out or f"ssh exit {rc}")[:400]}))
            return 1
        print(json.dumps(sanitize_value(parsed)))
        return 0 if rc == 0 else 1

    if args.approve_run:
        if not args.choice:
            print(json.dumps({"ok": False, "error": "--choice is required with --approve-run"}))
            return 2
        payload = {
            "run_id": args.approve_run.strip(),
            "kind": "approval",
            "choice": args.choice,
            "request_id": args.request_id.strip(),
            "generation": args.generation,
            "wait": bool(args.wait),
            "timeout_sec": max(5, args.timeout),
        }
        ssh_timeout = max(30, args.timeout + 20) if args.wait else 30
        rc, out, err = ssh_python(
            _REMOTE_RUN_CONTROL_PY,
            stdin_text=json.dumps(payload),
            timeout=ssh_timeout,
        )
        parsed = parse_last_json(out)
        append_audit({"action": "approve_run", "run_id": args.approve_run, "choice": args.choice, "source": args.sender, "ok": bool(parsed and parsed.get("ok"))})
        if parsed is None:
            print(json.dumps({"ok": False, "error": (err or out or f"ssh exit {rc}")[:400]}))
            return 1
        print(json.dumps(sanitize_value(parsed)))
        return 0 if rc == 0 and parsed.get("ok") else 1

    if args.clarify_run:
        if not args.answer.strip():
            print(json.dumps({"ok": False, "error": "--answer is required with --clarify-run"}))
            return 2
        payload = {
            "run_id": args.clarify_run.strip(),
            "kind": "clarify",
            "answer": args.answer,
            "request_id": args.request_id.strip(),
            "generation": args.generation,
            "wait": bool(args.wait),
            "timeout_sec": max(5, args.timeout),
        }
        ssh_timeout = max(30, args.timeout + 20) if args.wait else 30
        rc, out, err = ssh_python(
            _REMOTE_RUN_CONTROL_PY,
            stdin_text=json.dumps(payload),
            timeout=ssh_timeout,
        )
        parsed = parse_last_json(out)
        append_audit({"action": "clarify_run", "run_id": args.clarify_run, "source": args.sender, "ok": bool(parsed and parsed.get("ok"))})
        if parsed is None:
            print(json.dumps({"ok": False, "error": (err or out or f"ssh exit {rc}")[:400]}))
            return 1
        print(json.dumps(sanitize_value(parsed)))
        return 0 if rc == 0 and parsed.get("ok") else 1

    if args.skills or args.memory:
        sub = "skills" if args.skills else "memory"
        target = (args.skills or args.memory).strip()
        act = "list" if target.lower() == "list" else args.action
        rc, out, err = ssh_python(
            _REMOTE_WRITE_APPROVAL_PY,
            stdin_text=json.dumps({"subsystem": sub, "action": act, "target": target}),
        )
        parsed = parse_last_json(out)
        append_audit({"action": f"{sub}_{act}", "target": target, "source": args.sender, "ok": bool(parsed and parsed.get("ok"))})
        if parsed is None:
            print(json.dumps({"ok": False, "error": (err or out or f"ssh exit {rc}")[:400]}))
            return 1
        print(json.dumps(sanitize_value(parsed)))
        return 0 if rc == 0 else 1

    if args.apply_and_confirm:
        if args.token_only:
            print(json.dumps({"ok": False, "error": "--apply-and-confirm cannot be combined with --token-only"}))
            return 2
        if not args.apply_bundle:
            print(json.dumps({"ok": False, "error": "--apply-and-confirm requires --apply-bundle"}))
            return 2
        if not 0 <= args.confirm_wait <= MAX_CONFIRM_WAIT_SEC:
            print(json.dumps({"ok": False, "error": f"--confirm-wait must be 0-{MAX_CONFIRM_WAIT_SEC} seconds"}))
            return 2
        if not 0 <= args.settle <= MAX_SETTLE_SEC:
            print(json.dumps({"ok": False, "error": f"--settle must be 0-{MAX_SETTLE_SEC} seconds"}))
            return 2
        if args.health_cmd.strip() and args.health_cmd.strip() not in ALLOWED_HEALTH_CMDS:
            print(json.dumps({"ok": False, "error": "--health-cmd is restricted to the standard cloud_health_check.py command"}))
            return 2

    # Signed operator proof modes (preflight_rollback.py)
    signed_action = None
    task_id = ""
    sha = ""
    remote_args: list[str] = []

    reviewed_action = args.deploy_task or args.confirm_deploy
    direct_rule = reviewed_action and args.rule and args.canonical_words
    if reviewed_action:
        if args.deploy_task and args.confirm_deploy or args.token_only:
            print(json.dumps({"ok": False, "error": "Choose one reviewed operation without --token-only"}))
            return 2
        if args.canonical_words and not args.rule:
            print(json.dumps({"ok": False, "error": "--canonical-words is not supported for --deploy-task/--confirm-deploy; deploys need explicit --words with the exact owner wording"}))
            return 2
        signed_action = "approve-deploy" if args.deploy_task else "confirm-deploy"
        task_id = reviewed_action.strip()
        sha = args.expect_sha.strip()
        candidate_sha = args.candidate_sha.strip()
        verb = "Approve live deploy" if args.deploy_task else "Confirm live deploy"
        if (not re.fullmatch(r"PLAN-[A-Za-z0-9][A-Za-z0-9._-]{0,119}", task_id)
                or not re.fullmatch(r"[0-9a-f]{64}", sha)
                or not re.fullmatch(r"[0-9a-f]{64}", candidate_sha)
                or not re.fullmatch(r"[A-Za-z0-9_-]{3,40}", args.sender.strip())
                or (not direct_rule and args.words.strip() != f"{verb} {task_id} {candidate_sha} {sha}")):
            print(json.dumps({"ok": False, "error": "Expected exact owner wording, reviewed task, manifest and candidate digests"}))
            return 2
        if direct_rule:
            # The caller must verify Josh's answer to a single displayed plan in
            # the original chat. Never infer consent from arbitrary prose.
            ref = args.approval_ref.strip()
            scope = f" {task_id} {sha}"
            if (args.apply_bundle or args.apply_and_confirm
                    or not re.fullmatch(r"(?:yes|go ahead|i approve|approved|ok[., ]+i approve)[.!]?", args.words.strip(), re.I)
                    or not ref.endswith(scope)
                    or not re.fullmatch(r"[A-Za-z0-9_.:/-]{3,80} [0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2} AWST", ref[:-len(scope)])):
                print(json.dumps({"ok": False, "error": "Explicit rule approval and original chat, time AWST, plan and manifest SHA required"}))
                return 2
        reviewed_target = 'rule' if args.rule else 'script'
        if args.deploy_task:
            if not args.manifest.strip() or not args.candidate.strip():
                print(json.dumps({"ok": False, "error": "--manifest and --candidate are required"}))
                return 2
            remote_args = [f"deploy-reviewed-{reviewed_target}", task_id, args.manifest.strip(), args.candidate.strip()]
        else:
            challenge = args.challenge.strip()
            if not re.fullmatch(r"[0-9a-f]{32}", challenge):
                print(json.dumps({"ok": False, "error": "Fresh post-deployment --challenge is required"}))
                return 2
            remote_args = [f"confirm-reviewed-{reviewed_target}", task_id]
        remote_args += ["--expect-sha", sha, "--candidate-sha", candidate_sha]
        if args.confirm_deploy:
            sha = hashlib.sha256(f"confirm-deploy:{sha}:{challenge}".encode()).hexdigest()
    elif args.confirm_task:
        signed_action = "confirm"
        task_id = args.confirm_task.strip()
        remote_args = ["confirm", task_id]
    elif args.apply_guard:
        if not re.fullmatch(r"[0-9a-f]{12}|[0-9a-f]{64}", args.bundle_sha.strip()):
            print(json.dumps({"ok": False, "error": "--bundle-sha (12 or 64 lowercase hex) is required with --apply-guard"}))
            return 2
        signed_action = "apply-guard"
        task_id = args.apply_guard.strip()
        sha = args.bundle_sha.strip()[:12]
    elif args.resolve_task:
        if not re.fullmatch(r"[0-9a-f]{64}", args.live_sha.strip()):
            print(json.dumps({"ok": False, "error": "--live-sha (64 lowercase hex) is required with --resolve-task"}))
            return 2
        signed_action = "resolve"
        task_id = args.resolve_task.strip()
        sha = args.live_sha.strip()
        remote_args = ["resolve", task_id, "--expect-live", sha]
    elif args.resolve_scoped:
        if not re.fullmatch(r"[0-9a-f]{64}", args.review_sha.strip()):
            print(json.dumps({"ok": False, "error": "--review-sha (64 lowercase hex) is required with --resolve-scoped"}))
            return 2
        signed_action = "resolve-scoped-conflict"
        task_id = args.resolve_scoped.strip()
        sha = args.review_sha.strip()
        remote_args = ["resolve-scoped-conflict", task_id, "--review-sha", sha]
    elif args.apply_bundle:
        if not args.manifest.strip() or not re.fullmatch(r"[0-9a-f]{64}", args.expect_sha.strip()):
            print(json.dumps({"ok": False, "error": "--manifest and --expect-sha (64 hex) are required with --apply-bundle"}))
            return 2
        signed_action = "apply-bundle"
        task_id = args.apply_bundle.strip()
        sha = args.expect_sha.strip()
        remote_args = ["apply-bundle", task_id, args.manifest.strip(), "--expect-sha", sha]
    else:
        print(json.dumps({"ok": False, "error": "No action specified; use --list, --approve-run, --skills, --confirm-task, --deploy-task, etc."}))
        return 2

    if args.apply_and_confirm and signed_action != "apply-bundle":
        print(json.dumps({"ok": False, "error": "--apply-and-confirm is only valid with --apply-bundle"}))
        return 2

    ok_ssh, ssh_reason = check_not_incoming_ssh()
    if not ok_ssh:
        append_audit({"action": signed_action, "task_id": task_id, "blocked": True, "reason": ssh_reason})
        print(json.dumps({"ok": False, "blocked": True, "error": "refused_incoming_ssh_session", "reason": ssh_reason}))
        return 2

    if not re.fullmatch(r"[A-Za-z0-9_-]{3,40}", args.sender.strip()):
        print(json.dumps({"ok": False, "error": "--from <agent-or-cli> (3-40 chars of [A-Za-z0-9_-]) is required for signed approvals"}))
        return 2
    words = args.words
    if (args.canonical_words or args.apply_and_confirm) and not reviewed_action:
        words = canonical_operator_words(signed_action, task_id, sha)
    approval_ref = args.approval_ref.strip()
    if args.canonical_words or args.apply_and_confirm or signed_action == "apply-bundle" or approval_ref:
        if not 3 <= len(approval_ref) <= 200:
            print(json.dumps({"ok": False, "error": "--approval-ref (3-200 chars: where and when Josh approved) is required with --canonical-words / --apply-and-confirm / --apply-bundle"}))
            return 2
        ref_hit = check_sensitive(approval_ref)
        if ref_hit:
            print(json.dumps({"ok": False, "blocked": True, "error": f"Blocked sensitive marker in --approval-ref: {ref_hit}"}))
            return 2
    if not words.strip():
        print(json.dumps({"ok": False, "error": "--words \"<Josh's exact approval wording>\" is required for signed approvals"}))
        return 2
    if not reviewed_action:
        expected_words = canonical_operator_words(signed_action, task_id, sha)
        if words.strip() != expected_words:
            print(json.dumps({
                "ok": False,
                "error": f"--words must match exact authorizing phrase: {expected_words!r}",
                "expected_words": expected_words,
            }))
            return 2
    hit = check_sensitive(words)
    if hit:
        print(json.dumps({"ok": False, "blocked": True, "error": f"Blocked sensitive marker in --words: {hit}"}))
        return 2
    if not PRIVATE_KEY_PATH.is_file():
        print(json.dumps({"ok": False, "error": f"Approver private key not found at {PRIVATE_KEY_PATH}"}))
        return 1

    ref_extra = {"approval_ref": approval_ref} if approval_ref else {}
    baseline = None
    if args.apply_and_confirm:
        health_cmd = args.health_cmd.strip() or DEFAULT_HEALTH_CMD
        try:
            brc, bout, _berr = ssh_run(health_cmd, timeout=60)
            baseline = parse_problem_count(bout) if brc == 0 else None
        except subprocess.TimeoutExpired:
            baseline = None
        if baseline is None:
            print(json.dumps({"ok": False, "action": "apply-and-confirm", "task_id": task_id, "stage": "baseline", "applied": False,
                              "error": "could not read a baseline health snapshot ('Overall: OK' / 'Overall: PROBLEM (<n>)'); NOT applying.", **ref_extra}))
            return 2
        args._health_baseline = baseline
    protocol_words = words.strip()
    if direct_rule:
        consent = {"task_id": task_id, "candidate_sha": candidate_sha,
                   "manifest_sha": args.expect_sha.strip(), "source": args.sender,
                   "words": words.strip(), **ref_extra}
        if args.confirm_deploy:
            receipt = {**consent, "stage": "rule-verified", "binding": sha}
            try:
                with AUDIT_LOG_PATH.open(encoding="utf-8") as log:
                    matched = any(receipt.items() <= json.loads(line).items() for line in log)
            except (OSError, ValueError, AttributeError):
                matched = False
            if not matched:
                print(json.dumps({"ok": False, "error": "No matching verified rule deployment receipt"}))
                return 2
        # Use the v1 wire encoding only for the reviewed SOUL core. The
        # transcript excerpt, never the wire command, is the local quote.
        protocol_words = f"{verb} {task_id} {candidate_sha} {args.expect_sha.strip()}"
        try:
            append_audit({"action": signed_action, "stage": "direct-rule-consent",
                          **consent}, required=True)
        except OSError:
            print(json.dumps({"ok": False, "error": "Could not record rule consent"}))
            return 1
    proof = sign_proof(
        action=signed_action,
        task_id=task_id,
        sha=sha,
        source=args.sender.strip(),
        words=protocol_words,
        priv_path=PRIVATE_KEY_PATH,
        **({"ttl_sec": 600} if reviewed_action else {}),
    )

    if args.token_only or signed_action == "apply-guard":
        append_audit({"action": signed_action, "task_id": task_id, "sha": sha, "source": args.sender, "words": words[:160], "mode": "token_only", "ok": True, **ref_extra})
        print(json.dumps({"ok": True, "action": signed_action, "task_id": task_id, "sha": sha, "operator_proof": proof, **ref_extra}))
        return 0

    cmd_parts = ["/opt/hermes/.venv/bin/python", "-B", "/opt/data/scripts/preflight_rollback.py", *remote_args]
    if not reviewed_action:
        cmd_parts.extend(["--operator-proof", "-"])
    remote_cmd = " ".join(shlex.quote(p) for p in cmd_parts)
    try:
        rc, out, err = ssh_run(remote_cmd, stdin_text=json.dumps(proof), timeout=120 if reviewed_action else 30)
    except subprocess.TimeoutExpired:
        append_audit({"action": signed_action, "task_id": task_id, "status": "unknown", **ref_extra})
        print(json.dumps({"ok": False, "action": signed_action, "task_id": task_id,
                          "error": "SSH timed out. Reconcile the task receipt before retrying.", **ref_extra}))
        return 1
    parsed = parse_last_json(out) or parse_last_json(err)
    ok = rc == 0
    if direct_rule and args.deploy_task and ok:
        challenge = parsed.get("confirmation_challenge") if isinstance(parsed, dict) else None
        if (not isinstance(challenge, str) or not re.fullmatch(r"[0-9a-f]{32}", challenge)
                or parsed.get("status") != "verified-pending" or parsed.get("task_id") != task_id
                or parsed.get("manifest_sha256") != sha or parsed.get("candidate_sha256") != candidate_sha):
            print(json.dumps({"ok": False, "error": "Missing verified rule receipt. Reconcile before retrying."}))
            return 1
        binding = hashlib.sha256(f"confirm-deploy:{sha}:{challenge}".encode()).hexdigest()
        append_audit({**consent, "stage": "rule-verified", "binding": binding}, required=True)
    append_audit({"action": signed_action, "task_id": task_id, "sha": sha, "source": args.sender, "words": words[:160], "ok": ok, **ref_extra})
    if args.apply_and_confirm:
        return _apply_and_confirm_tail(args, task_id, ok, parsed, out, err, ref_extra)
    if parsed is not None:
        print(json.dumps({"ok": ok, "action": signed_action, "task_id": task_id, "result": sanitize_value(parsed), **ref_extra}))
    else:
        print(json.dumps({"ok": ok, "action": signed_action, "task_id": task_id, "stdout": sanitize_value(out[:400]), "stderr": sanitize_value(err[:400]), **ref_extra}))
    return 0 if ok else 1


def _apply_and_confirm_tail(args, task_id: str, apply_ok: bool, apply_parsed, out: str, err: str, ref_extra: dict) -> int:
    """After a successful apply-bundle: poll health, then send a freshly signed Confirm."""
    base = {"action": "apply-and-confirm", "task_id": task_id, **ref_extra}
    if not apply_ok:
        print(json.dumps({"ok": False, **base, "stage": "apply", "result": sanitize_value(apply_parsed),
                          "stderr": sanitize_value((err or out)[:400])}))
        return 1
    health_cmd = args.health_cmd.strip() or DEFAULT_HEALTH_CMD
    if health_cmd not in ALLOWED_HEALTH_CMDS:
        print(json.dumps({"ok": False, **base, "stage": "health", "applied": True, "confirmed": False,
                          "error": "health command not allowed; NOT confirming. The guard will auto-revert."}))
        return 2
    wait = min(args.confirm_wait, MAX_CONFIRM_WAIT_SEC)
    deadline = time.monotonic() + wait  # measured from when the apply returned
    baseline = getattr(args, "_health_baseline", None)
    if baseline is None:
        print(json.dumps({"ok": False, **base, "stage": "health", "applied": True, "confirmed": False,
                          "error": "no health baseline recorded; NOT confirming. The guard will auto-revert."}))
        return 2
    attempts = 0
    healthy = False
    last = ""
    settle = min(max(args.settle, 0), MAX_SETTLE_SEC)
    if settle:
        time.sleep(min(settle, max(0.0, deadline - time.monotonic())))
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        attempts += 1
        try:
            hrc, hout, herr = ssh_run(health_cmd, timeout=min(60, remaining))
            last = f"rc={hrc} {(hout or herr).strip()[-200:]}"
            count = parse_problem_count(hout) if hrc == 0 else None
            healthy = count is not None and count <= baseline
            last += f" (problems={count}, baseline={baseline})"
        except subprocess.TimeoutExpired:
            last = "health check timed out"
        if healthy:
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(HEALTH_POLL_SEC, remaining))
    if healthy and time.monotonic() >= deadline:
        healthy = False
        last = "deadline passed before confirm: " + last
    if not healthy:
        append_audit({"action": "apply-and-confirm", "task_id": task_id, "stage": "health", "ok": False, **ref_extra})
        print(json.dumps({"ok": False, **base, "stage": "health", "applied": True, "confirmed": False,
                          "error": f"Health check did not pass within {wait}s ({attempts} attempts); NOT confirming. The guard will auto-revert.",
                          "last_health": sanitize_value(last)}))
        return 1
    confirm_proof = sign_proof(
        action="confirm",
        task_id=task_id,
        sha="",
        source=args.sender.strip(),
        words=canonical_operator_words("confirm", task_id, ""),
        priv_path=PRIVATE_KEY_PATH,
    )
    cmd = ["/opt/hermes/.venv/bin/python", "-B", "/opt/data/scripts/preflight_rollback.py", "confirm", task_id, "--operator-proof", "-"]
    try:
        crc, cout, cerr = ssh_run(" ".join(shlex.quote(p) for p in cmd), stdin_text=json.dumps(confirm_proof), timeout=30)
    except subprocess.TimeoutExpired:
        append_audit({"action": "confirm", "task_id": task_id, "status": "unknown", **ref_extra})
        print(json.dumps({"ok": False, **base, "stage": "confirm", "applied": True,
                          "error": "SSH timed out on confirm. Reconcile the task receipt before retrying."}))
        return 1
    cparsed = parse_last_json(cout) or parse_last_json(cerr)
    cok = crc == 0
    append_audit({"action": "confirm", "task_id": task_id, "source": args.sender, "words": canonical_operator_words("confirm", task_id, ""), "ok": cok, **ref_extra})
    print(json.dumps({"ok": cok, **base, "stage": "confirm", "applied": True, "confirmed": cok,
                      "health_attempts": attempts, "apply_result": sanitize_value(apply_parsed),
                      "confirm_result": sanitize_value(cparsed)}))
    return 0 if cok else 1


if __name__ == "__main__":
    raise SystemExit(main())
