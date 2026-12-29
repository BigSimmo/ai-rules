#!/usr/bin/env python3
"""Fast PC <-> Hermes Cloud rules and skills sync CLI over Tailscale (:8642 + SSH)."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable

ROOT_DIR = pathlib.Path(__file__).resolve().parent
HOME_DIR = pathlib.Path(os.environ.get("HOME", pathlib.Path.home()))
PC_CONTROL_DIR = HOME_DIR / "AppData" / "Local" / "hermes" / "pc-control"
DISPATCH_PS1 = PC_CONTROL_DIR / "dispatch-cloud.ps1"
DISPATCH_API_PY = PC_CONTROL_DIR / "_dispatch-cloud-api.py"
APPROVE_PS1 = PC_CONTROL_DIR / "approve-cloud.ps1"
SYNC_CLOUD_RULES_PS1 = ROOT_DIR / "sync-cloud-rules.ps1"
SYNC_DELIVERY_PY = ROOT_DIR / "sync_delivery.py"

OPENCLAW_NODE_EXE = pathlib.Path(r"C:\Users\joshs\Tools\OpenClaw\BrowserNode\runtime\node.exe")
OPENCLAW_HEALTH_MJS = pathlib.Path(r"C:\Users\joshs\Tools\OpenClaw\Integrations\workflows\hosted_health.mjs")
SSH_EXE = r"C:\Windows\System32\OpenSSH\ssh.exe"
POWERSHELL_EXE = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
PYTHON_EXE = sys.executable or "python"
CLOUD_SSH_HOST = os.environ.get("HERMES_CLOUD_SSH_HOST", "hermes-cloud").strip() or "hermes-cloud"
REMOTE_PYTHON = "/opt/hermes/.venv/bin/python"

# Josh, 13 Dec 2026 (batch A): the bare "WA Health" and "Medicare" labels are no longer refused (WA Health content may go to cloud agents; only patient identifiers are vital, enforced by the shared patient filter). UMRN, IHI and the health.wa.gov.au domain rule stay.
# Fallback copy of _dispatch-cloud-api.py SENSITIVE_PATTERNS; never weaker than upstream.
_FALLBACK_SENSITIVE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("paperclip_token", re.compile(r"pcp_", re.I)),
    ("bearer_literal", re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]{6,}", re.I)),
    ("notion_token", re.compile(r"\bntn_[A-Za-z0-9_-]{12,}\b")),
    ("sk_token", re.compile(r"\bsk-(?:proj-|ant-|live-)?[A-Za-z0-9_-]{20,}\b")),
    ("github_pat", re.compile(r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("pem_private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("wa_health_domain", re.compile(r"\bhealth\.wa\.gov\.au\b", re.I)),
    ("patient_umrn", re.compile(r"\bumrns?\b", re.I)),
    ("patient_ihi", re.compile(r"\bihi\s*(?:number|id|#|:)", re.I)),
]

_RETIRED_PATTERN_NAMES = frozenset({"wa_health_label", "patient_medicare"})
# Josh, 19 Dec 2026 13:51 AWST ("Keep mask and mail rule"): cloud dispatch uses the one shared core filter. The
# health.wa.gov.au domain, bare "UMRN" word and IHI label tripwires are retired; secrets stay, and the shared filter
# (_patient_identifier_hit) flags secrets, card/bank, TFN/Medicare/passport numbers and a UMRN next to a name.
# HARDSTOPS_STRICT=1 brings the three tripwires back.
_CORE_FILTER_RETIRED_NAMES = frozenset({"wa_health_domain", "patient_umrn", "patient_ihi"})


def _retired_names() -> frozenset[str]:
    if os.environ.get("HARDSTOPS_STRICT", "").strip() == "1":
        return _RETIRED_PATTERN_NAMES
    return _RETIRED_PATTERN_NAMES | _CORE_FILTER_RETIRED_NAMES

_SHARED_CORE_RE = re.compile(
    r"^<!-- BEGIN:josh-hermes-shared-core(?: [^>\n]+)? -->\n(.*?)^<!-- END:josh-hermes-shared-core -->$",
    re.MULTILINE | re.DOTALL,
)

# Executed remotely in a single read-only SSH call to compute SOUL.md + /opt/data/* SHA-256s.
_REMOTE_HASH_PROBE_PY = r"""
import hashlib, json, pathlib, re, sys

def norm_sha(text):
    norm = text.replace("\r\n", "\n").rstrip("\n") + "\n"
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()

def read_shared_core(path_str):
    p = pathlib.Path(path_str)
    if not p.is_file():
        return {"status": "missing", "sha256": None, "multiple_blocks": False}
    text = p.read_text("utf-8", errors="replace").replace("\r\n", "\n")
    begin_n = text.count("<!-- BEGIN:josh-hermes-shared-core")
    end_n = text.count("<!-- END:josh-hermes-shared-core")
    blocks = re.findall(
        r"^<!-- BEGIN:josh-hermes-shared-core(?: [^>\n]+)? -->\n(.*?)^<!-- END:josh-hermes-shared-core -->$",
        text,
        re.MULTILINE | re.DOTALL,
    )
    if len(blocks) > 1 or begin_n > 1 or end_n > 1 or (len(blocks) == 1 and (begin_n != 1 or end_n != 1)):
        return {"status": "multiple_blocks", "sha256": None, "multiple_blocks": True}
    if len(blocks) != 1:
        return {"status": "missing_block", "sha256": None, "multiple_blocks": False}
    body = blocks[0].rstrip("\n") + "\n"
    if not body.strip():
        return {"status": "empty_block", "sha256": None, "multiple_blocks": False}
    return {"status": "ok", "sha256": norm_sha(body), "multiple_blocks": False}

rels = json.loads(sys.argv[1]) if len(sys.argv) > 1 else []
files = {}
for rel in rels:
    sp = pathlib.Path("/opt/data") / rel
    if sp.is_file():
        files[rel] = norm_sha(sp.read_text("utf-8", errors="replace"))
    else:
        files[rel] = None

print(json.dumps({
    "ok": True,
    "soul": read_shared_core("/opt/data/SOUL.md"),
    "files": files,
}))
"""


@dataclass(frozen=True)
class MirrorSkillSpec:
    contract_name: str
    skill_alias: str
    source_rel: str
    target_rel: str
    cloud_rel: str

    @property
    def cloud_path(self) -> str:
        return f"/opt/data/{self.cloud_rel}"


@dataclass
class EnvConfig:
    root_dir: pathlib.Path = ROOT_DIR
    home_dir: pathlib.Path = HOME_DIR
    dispatch_ps1: pathlib.Path = DISPATCH_PS1
    dispatch_api_py: pathlib.Path = DISPATCH_API_PY
    approve_ps1: pathlib.Path = APPROVE_PS1
    sync_cloud_rules_ps1: pathlib.Path = SYNC_CLOUD_RULES_PS1
    sync_delivery_py: pathlib.Path = SYNC_DELIVERY_PY
    openclaw_node: pathlib.Path = OPENCLAW_NODE_EXE
    openclaw_health_mjs: pathlib.Path = OPENCLAW_HEALTH_MJS
    ssh_exe: str = SSH_EXE
    powershell_exe: str = POWERSHELL_EXE
    python_exe: str = PYTHON_EXE
    cloud_ssh_host: str = CLOUD_SSH_HOST
    run_cmd: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run


def normalize_text(text: str) -> str:
    """Normalize line endings to LF with exactly one trailing newline."""
    return text.replace("\r\n", "\n").rstrip("\n") + "\n"


def sha256_normalized(text: str) -> str:
    """Compute UTF-8 SHA-256 hex digest over LF-normalized text."""
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def extract_shared_core_sha256(text: str) -> dict[str, Any]:
    """Extract and hash the josh-hermes-shared-core marker block."""
    norm = text.replace("\r\n", "\n")
    begin_n = norm.count("<!-- BEGIN:josh-hermes-shared-core")
    end_n = norm.count("<!-- END:josh-hermes-shared-core")
    blocks = _SHARED_CORE_RE.findall(norm)
    if len(blocks) > 1 or begin_n > 1 or end_n > 1 or (len(blocks) == 1 and (begin_n != 1 or end_n != 1)):
        return {"status": "multiple_blocks", "sha256": None, "multiple_blocks": True}
    if len(blocks) != 1:
        return {"status": "missing_block", "sha256": None, "multiple_blocks": False}
    body = blocks[0].rstrip("\n") + "\n"
    if not body.strip():
        return {"status": "empty_block", "sha256": None, "multiple_blocks": False}
    return {"status": "ok", "sha256": sha256_normalized(body), "multiple_blocks": False}


def load_sensitive_patterns(api_py_path: pathlib.Path = DISPATCH_API_PY) -> list[tuple[str, re.Pattern[str]]]:
    """Load SENSITIVE_PATTERNS from _dispatch-cloud-api.py and merge with fallback."""
    retired = _retired_names()
    patterns = [p for p in _FALLBACK_SENSITIVE_PATTERNS if p[0] not in retired]
    seen = {(name, rx.pattern, rx.flags) for name, rx in patterns}
    # Josh, 13 Dec 2026 (batch A): labels retired here stay retired even if an older PC copy still lists them.
    if api_py_path.is_file():
        try:
            spec = importlib.util.spec_from_file_location("_dispatch_cloud_api_patterns", api_py_path)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                upstream = getattr(mod, "SENSITIVE_PATTERNS", None)
                if isinstance(upstream, list):
                    for item in upstream:
                        if isinstance(item, tuple) and len(item) == 2 and isinstance(item[1], re.Pattern):
                            sig = (item[0], item[1].pattern, item[1].flags)
                            if item[0] in retired:
                                continue
                            if sig not in seen:
                                patterns.append(item)
                                seen.add(sig)
        except Exception:
            pass
    return patterns


def _label_context_module() -> Any:
    """cloud_dispatch_labels.py beside this file, or None (then every check stays strict)."""
    try:
        spec = importlib.util.spec_from_file_location("_cloud_dispatch_labels", ROOT_DIR / "cloud_dispatch_labels.py")
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    except Exception:
        pass
    return None


def _patient_identifier_hit(text):
    # Josh, 13 Dec 2026 (batch A, Codex review): with the bare WA Health/Medicare labels gone, patient
    # identifiers (UMRN/MRN near a likely patient name) are caught by the shared patient filter here.
    # JOSA-979 (privacy fails closed): if the filter cannot be loaded or errors, the text is treated as a hit, whatever it says.
    try:
        _root = str(pathlib.Path(__file__).resolve().parent)
        if _root not in sys.path:
            sys.path.insert(0, _root)
        import patient_filter as _pf
        res = _pf.check_patient_data(text or "", tier="paperclip_write")
        return "patient_identifier" if res.get("blocked") else None
    except Exception:
        # Fail closed (owner, 19 Dec 2026): if the shared check itself errors, nothing goes to the cloud.
        return "patient_filter_unavailable"


def check_sensitive(text: str, api_py_path: pathlib.Path = DISPATCH_API_PY) -> str | None:
    """Return the name of the first SENSITIVE_PATTERNS entry that blocks text, else None.

    The WA Health, UMRN and Medicare label tripwires let a mention through only when it is
    an exclusion rule ("No WA Health mail in any report"); see cloud_dispatch_labels.py.
    Every other pattern, and every other mention, blocks as before.
    """
    patterns = load_sensitive_patterns(api_py_path)
    mod = _label_context_module()
    if mod is not None:
        return mod.first_blocking(text or "", patterns) or _patient_identifier_hit(text)
    for name, rx in patterns:
        if rx.search(text or ""):
            return name
    return _patient_identifier_hit(text)


def parse_last_json(text: str) -> dict[str, Any] | None:
    """Parse the last JSON object line from command output."""
    for line in reversed((text or "").splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                continue
    return None


def load_mirror_skills(cfg: EnvConfig) -> list[MirrorSkillSpec]:
    """Read skills-contract.json and return every hermes-cloud-mirror/* target."""
    contract_path = cfg.root_dir / "skills-contract.json"
    spec = json.loads(contract_path.read_text("utf-8"))
    out: list[MirrorSkillSpec] = []
    for sk in spec.get("skills", []):
        name = str(sk["name"])
        source = str(sk["source"])
        for target in sk.get("targets", []):
            t = str(target).replace("\\", "/")
            if not t.startswith("hermes-cloud-mirror/"):
                continue
            cloud_rel = t[len("hermes-cloud-mirror/"):]
            m = re.fullmatch(r"skills/([^/]+)/SKILL\.md", cloud_rel)
            alias = m.group(1) if m else name
            out.append(MirrorSkillSpec(
                contract_name=name,
                skill_alias=alias,
                source_rel=source,
                target_rel=t,
                cloud_rel=cloud_rel,
            ))
    return out


def match_skill_specs(specs: list[MirrorSkillSpec], skill_query: str) -> list[MirrorSkillSpec]:
    """Match a skill selector against contract_name, skill_alias, or cloud_rel."""
    q = skill_query.strip().lower().replace("\\", "/")
    if not q:
        return []
    matches = [
        s for s in specs
        if q in (s.contract_name.lower(), s.skill_alias.lower(), s.cloud_rel.lower())
    ]
    return matches


def _exec_cmd(cfg: EnvConfig, cmd: list[str], *, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return cfg.run_cmd(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def probe_ssh_hashes(cfg: EnvConfig, cloud_rels: list[str]) -> dict[str, Any]:
    """Run one fast read-only Tailscale SSH hash probe on Hermes Cloud."""
    import base64

    b64 = base64.b64encode(_REMOTE_HASH_PROBE_PY.encode("utf-8")).decode("ascii")
    rel_json = json.dumps(cloud_rels)
    # Single-quote JSON arg for POSIX sh on Hermes Cloud.
    quoted_arg = "'" + rel_json.replace("'", "'\"'\"'") + "'"
    remote_cmd = (
        f"{REMOTE_PYTHON} -B -c \"import base64,sys; exec(base64.b64decode('{b64}'))\" {quoted_arg}"
    )
    cmd = [
        cfg.ssh_exe,
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=5",
        "-o", "Compression=no",
        "-o", "GSSAPIAuthentication=no",
        "-o", "LogLevel=ERROR",
        cfg.cloud_ssh_host,
        remote_cmd,
    ]
    t0 = time.monotonic()
    try:
        proc = _exec_cmd(cfg, cmd, timeout=45)
    except Exception as exc:
        return {"ok": False, "elapsed_ms": int((time.monotonic() - t0) * 1000), "error": str(exc)}

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    parsed = parse_last_json(proc.stdout)
    if proc.returncode != 0 or not parsed or not parsed.get("ok"):
        err = (proc.stderr or proc.stdout or f"ssh exit {proc.returncode}").strip()[:300]
        return {"ok": False, "elapsed_ms": elapsed_ms, "error": err}
    parsed["elapsed_ms"] = elapsed_ms
    return parsed


def probe_openclaw_rules(cfg: EnvConfig, core_sha: str) -> dict[str, Any]:
    """Run existing hosted_health.mjs --rules-sha when present."""
    if not cfg.openclaw_health_mjs.is_file():
        return {"status": "not_present", "ok": None, "sha256": None, "multiple_blocks": False}
    node_exe = str(cfg.openclaw_node) if cfg.openclaw_node.is_file() else "node"
    cmd = [node_exe, str(cfg.openclaw_health_mjs), "--rules-sha"]
    t0 = time.monotonic()
    try:
        proc = _exec_cmd(cfg, cmd, timeout=45)
    except Exception as exc:
        return {"status": "error", "ok": False, "sha256": None, "error": str(exc), "elapsed_ms": int((time.monotonic() - t0) * 1000)}

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    parsed = parse_last_json(proc.stdout)
    if parsed is None:
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:300]
        return {"status": "error", "ok": False, "sha256": None, "error": err, "elapsed_ms": elapsed_ms}
    if parsed.get("error"):
        return {"status": "error", "ok": False, "sha256": None, "error": str(parsed["error"]), "elapsed_ms": elapsed_ms}
    if parsed.get("multiple_blocks") is True:
        return {"status": "diff", "ok": False, "sha256": None, "multiple_blocks": True, "reason": "multiple_blocks", "elapsed_ms": elapsed_ms}

    oc_sha = parsed.get("sha256")
    if parsed.get("ok") is True and isinstance(oc_sha, str) and re.fullmatch(r"[0-9a-fA-F]{64}", oc_sha):
        oc_sha_l = oc_sha.lower()
        status = "match" if oc_sha_l == core_sha else "diff"
        return {"status": status, "ok": status == "match", "sha256": oc_sha_l, "multiple_blocks": False, "elapsed_ms": elapsed_ms}

    return {"status": "diff", "ok": False, "sha256": None, "multiple_blocks": False, "reason": "missing_or_invalid_block", "elapsed_ms": elapsed_ms}


def probe_pending_approvals(cfg: EnvConfig) -> dict[str, Any]:
    """Query live Cloud pending approvals via approve-cloud.ps1 -List -Json."""
    cmd = [
        cfg.powershell_exe,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(cfg.approve_ps1),
        "-List",
        "-Json",
    ]
    t0 = time.monotonic()
    try:
        proc = _exec_cmd(cfg, cmd, timeout=35)
    except Exception as exc:
        return {"ok": False, "error": str(exc), "elapsed_ms": int((time.monotonic() - t0) * 1000)}

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    parsed = parse_last_json(proc.stdout)
    if proc.returncode != 0 or not parsed or not parsed.get("ok"):
        err = (parsed or {}).get("error") or (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:300]
        return {"ok": False, "error": str(err), "elapsed_ms": elapsed_ms}

    api_waiting = int(parsed.get("api_waiting_count") or 0)
    skills_count = int(parsed.get("pending_skills_count") or 0)
    memory_count = int(parsed.get("pending_memory_count") or 0)
    preflight_open = list(parsed.get("preflight_open") or [])
    return {
        "ok": True,
        "elapsed_ms": elapsed_ms,
        "api_waiting_count": api_waiting,
        "api_runs": list(parsed.get("api_runs") or []),
        "pending_skills_count": skills_count,
        "pending_skills": list(parsed.get("pending_skills") or []),
        "pending_memory_count": memory_count,
        "pending_memory": list(parsed.get("pending_memory") or []),
        "preflight_open_count": len(preflight_open),
        "preflight_open": preflight_open,
        "total_pending": api_waiting + skills_count + memory_count + len(preflight_open),
    }


def _compute_file_sha(path: pathlib.Path) -> str | None:
    if not path.is_file():
        return None
    return sha256_normalized(path.read_text("utf-8", errors="replace"))


def run_check(cfg: EnvConfig, *, include_approvals: bool = True) -> tuple[dict[str, Any], int]:
    """Run the fast Cloud drift + pending-approvals check. Returns (result_dict, exit_code)."""
    started = time.monotonic()
    core_path = cfg.root_dir / "core.md"
    if not core_path.is_file():
        return {"ok": False, "status": "error", "error": f"core.md not found at {core_path}"}, 2
    try:
        core_sha = sha256_normalized(core_path.read_text("utf-8"))
        specs = load_mirror_skills(cfg)
    except Exception as exc:
        return {"ok": False, "status": "error", "error": f"Failed reading local contract/core: {exc}"}, 2

    cloud_rels = [s.cloud_rel for s in specs]

    # Run SSH probe + OpenClaw WebSocket probe concurrently; keep SSH connections sequential.
    with ThreadPoolExecutor(max_workers=2) as pool:
        ssh_fut = pool.submit(probe_ssh_hashes, cfg, cloud_rels)
        oc_fut = pool.submit(probe_openclaw_rules, cfg, core_sha)
        ssh_res = ssh_fut.result()
        oc_res = oc_fut.result()

    approvals = probe_pending_approvals(cfg) if include_approvals else {"ok": True, "skipped": True, "total_pending": 0}

    probe_errors: list[str] = []
    if not ssh_res.get("ok"):
        probe_errors.append(f"ssh_probe: {ssh_res.get('error', 'unknown error')}")
    if oc_res.get("status") == "error":
        probe_errors.append(f"openclaw_probe: {oc_res.get('error', 'unknown error')}")
    if include_approvals and not approvals.get("ok"):
        probe_errors.append(f"approvals_probe: {approvals.get('error', 'unknown error')}")

    soul_info = ssh_res.get("soul") if ssh_res.get("ok") else {"status": "error", "sha256": None}
    hermes_sha = soul_info.get("sha256")
    if not ssh_res.get("ok"):
        hermes_status = "error"
    elif soul_info.get("status") == "ok" and hermes_sha == core_sha:
        hermes_status = "match"
    else:
        hermes_status = "diff"

    remote_files = ssh_res.get("files") if ssh_res.get("ok") else {}
    skill_rows: list[dict[str, Any]] = []
    for s in specs:
        source_sha = _compute_file_sha(cfg.root_dir / s.source_rel)
        mirror_sha = _compute_file_sha(cfg.home_dir / s.target_rel)
        cloud_sha = remote_files.get(s.cloud_rel) if ssh_res.get("ok") else None
        if not ssh_res.get("ok"):
            st = "error"
        elif mirror_sha is None and cloud_sha is None:
            st = "absent"
        elif mirror_sha == cloud_sha:
            st = "match"
        else:
            st = "diff"
        skill_rows.append({
            "name": s.contract_name,
            "alias": s.skill_alias,
            "source_rel": s.source_rel,
            "target_rel": s.target_rel,
            "cloud_path": s.cloud_path,
            "source_sha256": source_sha,
            "local_mirror_sha256": mirror_sha,
            "cloud_sha256": cloud_sha,
            "mirror_matches_source": (source_sha == mirror_sha) if (source_sha and mirror_sha) else None,
            "status": st,
        })

    has_diff = (
        hermes_status == "diff"
        or oc_res.get("status") == "diff"
        or any(row["status"] == "diff" for row in skill_rows)
    )

    if probe_errors:
        exit_code = 2
        overall = "error"
    elif has_diff:
        exit_code = 1
        overall = "diff"
    else:
        exit_code = 0
        overall = "match"

    result = {
        "ok": exit_code == 0,
        "status": overall,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "rules": {
            "local_core_sha256": core_sha,
            "hermes_cloud": {
                "status": hermes_status,
                "sha256": hermes_sha,
                "detail": soul_info.get("status"),
                "multiple_blocks": bool(soul_info.get("multiple_blocks")),
            },
            "openclaw_cloud": oc_res,
        },
        "skills": skill_rows,
        "approvals": approvals,
        "probe_errors": probe_errors,
    }
    return result, exit_code


def build_rules_prompt(core_text: str, core_sha: str, instruction: str = "") -> str:
    """Build the Hermes Cloud rules-sync instruction payload."""
    if instruction.strip():
        return (
            "Update only the josh-hermes-shared-core marker block in /opt/data/SOUL.md using your "
            "self-heal-begin guard (with backup, one-step undo, and SHA-256 read-back; do not bypass "
            "approvals), forward the updated block to OpenClaw Cloud via your existing route, and do not "
            "touch any guard, ESTOP, patient-filter, rollback, hook, or scheduler files (those require "
            "Josh's exact words).\n\n"
            f"Requested targeted change:\n{instruction.strip()}\n\n"
            "Report HERMES_SHA256=<sha256> and OPENCLAW_SHA256=<sha256|not_delivered> when done."
        )
    norm = normalize_text(core_text)
    return (
        "Rules delivery from the PC rules master (ai-rules/core.md).\n"
        "Apply /opt/data/SOUL.md changes through your self-heal-begin guard (do not bypass approvals; "
        "keep backup, one-step undo, and SHA-256 read-back) and do exactly this:\n"
        "1. Save a backup copy of /opt/data/SOUL.md via your guard workflow.\n"
        "2. Replace ONLY the text between '<!-- BEGIN:josh-hermes-shared-core' and "
        "'<!-- END:josh-hermes-shared-core -->' in /opt/data/SOUL.md with the RULES TEXT below "
        "(LF line endings, exact content). If multiple blocks exist, make no edit and report line numbers.\n"
        "3. Forward the same RULES TEXT to OpenClaw Cloud via your existing route between the same markers.\n"
        "4. Do not touch any guard, ESTOP, patient-filter, rollback, hook, usage-limit, or scheduler files.\n"
        f"5. Report 'HERMES_SHA256=<hash>' (expected {core_sha}) and 'OPENCLAW_SHA256=<hash|not_delivered>'.\n\n"
        f"RULES TEXT (SHA-256 {core_sha}, {len(norm)} chars):\n"
        "-----BEGIN RULES-----\n"
        f"{norm}-----END RULES-----"
    )


def build_skill_prompt(spec: MirrorSkillSpec, content: str | None, instruction: str = "") -> str:
    """Build a safe, targeted Cloud skill update prompt."""
    if instruction.strip():
        return (
            f"Update routine non-guard skill {spec.cloud_path} on Hermes Cloud through your native /skills "
            "staging or self-heal-begin guard with backup, one-step undo, and SHA-256 read-back "
            "(do not bypass approvals or touch guard, ESTOP, patient-filter, hook, or unrelated skill files).\n"
            "Preserve existing frontmatter, version/metadata, and existing safety exclusions unless the "
            "targeted instruction explicitly modifies them.\n\n"
            f"Targeted change for {spec.cloud_path}:\n{instruction.strip()}\n\n"
            "Report the applied or staged /skills pending ID (or self-heal task_id and bundle_sha256) and live/staged SHA-256."
        )
    assert content is not None
    norm = normalize_text(content)
    digest = sha256_normalized(norm)
    return (
        f"Update routine non-guard skill {spec.cloud_path} on Hermes Cloud through your native /skills "
        "staging or self-heal-begin guard with backup, one-step undo, and SHA-256 read-back "
        "(do not bypass approvals or touch guard, ESTOP, patient-filter, hook, or unrelated skill files).\n"
        f"Replace {spec.cloud_path} with the exact UTF-8 LF content below (expected SHA-256 {digest}), "
        "then report the applied or staged /skills pending ID (or self-heal task_id and bundle_sha256) and SHA-256.\n\n"
        "-----BEGIN SKILL-----\n"
        f"{norm}-----END SKILL-----"
    )


def ensure_local_skills_current(cfg: EnvConfig) -> tuple[bool, str]:
    """Ensure local skills-contract.json targets match repo sources without clobbering conflicts."""
    if not cfg.sync_delivery_py.is_file():
        return True, "sync_delivery.py not present; skipped local check"
    check_cmd = [cfg.python_exe, "-B", str(cfg.sync_delivery_py), "--scope", "skills", "--check"]
    proc = _exec_cmd(cfg, check_cmd, timeout=30)
    out = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode == 0:
        return True, "local skills-contract.json targets already current"
    if "SKILL CONFLICT" in out:
        return False, f"Local skill conflict detected by sync_delivery.py:\n{out.strip()}"
    sync_cmd = [cfg.python_exe, "-B", str(cfg.sync_delivery_py), "--scope", "skills"]
    proc2 = _exec_cmd(cfg, sync_cmd, timeout=30)
    out2 = (proc2.stdout or "") + (proc2.stderr or "")
    if proc2.returncode != 0 or "SKILL CONFLICT" in out2:
        return False, f"Failed syncing local skills-contract.json targets:\n{out2.strip()}"
    return True, "updated local skills-contract.json targets via sync_delivery.py"


def check_cloud_health(cfg: EnvConfig) -> dict[str, Any]:
    """Check Hermes Cloud :8642 / tailscale-https-443 health via dispatch-cloud.ps1 -Health -Json."""
    cmd = [
        cfg.powershell_exe,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(cfg.dispatch_ps1),
        "-Health",
        "-Json",
    ]
    try:
        proc = _exec_cmd(cfg, cmd, timeout=45)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    parsed = parse_last_json(proc.stdout)
    if parsed is None:
        return {"ok": False, "error": (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:300]}
    return parsed


def dispatch_prompt(
    cfg: EnvConfig,
    *,
    prompt_text: str,
    sender: str,
    session: str,
    timeout_sec: int,
    idempotency_key: str = "",
) -> tuple[dict[str, Any], int]:
    """Dispatch a sanitized prompt via dispatch-cloud.ps1 -Json -NoFallback with deterministic -IdempotencyKey."""
    hit = check_sensitive(prompt_text, cfg.dispatch_api_py)
    if hit:
        return {
            "ok": False,
            "blocked": True,
            "reason": hit,
            "error": f"Blocked locally by SENSITIVE_PATTERNS ({hit}). Never reword or bypass to get past the dispatch filter.",
        }, 2

    if not idempotency_key.strip():
        digest = hashlib.sha256(f"{sender}|{session}|{normalize_text(prompt_text)}".encode("utf-8")).hexdigest()[:24]
        idempotency_key = f"sync-{digest}"

    tmp_path: pathlib.Path | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False) as tf:
            tf.write(prompt_text)
            tmp_path = pathlib.Path(tf.name)
        cmd = [
            cfg.powershell_exe,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(cfg.dispatch_ps1),
            "-From",
            sender,
            "-Session",
            session,
            "-IdempotencyKey",
            idempotency_key.strip(),
            "-TimeoutSec",
            str(timeout_sec),
            "-File",
            str(tmp_path),
            "-Json",
            "-NoFallback",
        ]
        proc = _exec_cmd(cfg, cmd, timeout=max(30, timeout_sec + 30))
        parsed = parse_last_json(proc.stdout)
        if parsed is None:
            return {
                "ok": False,
                "error": (proc.stderr or proc.stdout or f"dispatch exit {proc.returncode}").strip()[:400],
            }, (proc.returncode if proc.returncode != 0 else 1)
        return parsed, proc.returncode
    except Exception as exc:
        return {"ok": False, "error": str(exc)}, 1
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass


def fetch_skill_diff(cfg: EnvConfig, skill_id: str) -> dict[str, Any]:
    """Read-only diff inspection for a staged /skills pending ID."""
    cmd = [
        cfg.powershell_exe,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(cfg.approve_ps1),
        "-Skills",
        skill_id,
        "-Diff",
        "-Json",
    ]
    try:
        proc = _exec_cmd(cfg, cmd, timeout=30)
    except Exception as exc:
        return {"ok": False, "id": skill_id, "error": str(exc)}
    parsed = parse_last_json(proc.stdout)
    if parsed is None:
        return {"ok": False, "id": skill_id, "error": (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:300]}
    return parsed


def format_approval_commands(
    cfg: EnvConfig,
    before: dict[str, Any] | None,
    after: dict[str, Any],
    *,
    sender: str = "antigravity",
) -> list[dict[str, Any]]:
    """Identify newly staged (or waiting) approvals and format exact one-line approve-cloud.ps1 commands."""
    before_skill_ids = {x.get("id") for x in (before or {}).get("pending_skills", []) if x.get("id")}
    before_run_ids = {x.get("run_id") for x in (before or {}).get("api_runs", []) if x.get("run_id") and (x.get("status") == "waiting_for_approval" or x.get("pending_controls"))}
    before_tx_sigs = {
        (x.get("task_id"), x.get("status"), x.get("bundle_sha256"))
        for x in (before or {}).get("preflight_open", [])
    }

    actions: list[dict[str, Any]] = []
    ps1 = str(cfg.approve_ps1)

    for run in after.get("api_runs", []):
        rid = run.get("run_id")
        if not rid:
            continue
        if run.get("status") == "waiting_for_approval" or run.get("pending_controls"):
            actions.append({
                "kind": "api_run",
                "id": rid,
                "is_new": rid not in before_run_ids,
                "command": (
                    f"powershell -NoProfile -ExecutionPolicy Bypass -File {ps1} "
                    f"-RunId {rid} -Choice once -Wait -Json"
                ),
            })

    for sk in after.get("pending_skills", []):
        sid = sk.get("id")
        if not sid:
            continue
        actions.append({
            "kind": "pending_skill",
            "id": sid,
            "summary": sk.get("summary", ""),
            "is_new": sid not in before_skill_ids,
            "diff_command": (
                f"powershell -NoProfile -ExecutionPolicy Bypass -File {ps1} "
                f"-Skills {sid} -Diff -Json"
            ),
            "command": (
                f"powershell -NoProfile -ExecutionPolicy Bypass -File {ps1} "
                f"-Skills {sid} -Json"
            ),
            "expected_words": f"Approve skills {sid}",
        })

    for tx in after.get("preflight_open", []):
        tid = str(tx.get("task_id") or "")
        bsha = str(tx.get("bundle_sha256") or "")
        status = str(tx.get("status") or "")
        if not tid:
            continue
        is_new = (tid, status, bsha) not in before_tx_sigs
        if status in ("armed", "committed", "needs-confirm"):
            expected = f"Confirm {tid}"
            cmd = (
                f'powershell -NoProfile -ExecutionPolicy Bypass -File {ps1} '
                f'-ConfirmTask {tid} -From {sender} -Words "{expected}" -Json'
            )
            kind = "confirm_task"
        elif bsha and re.fullmatch(r"[0-9a-fA-F]{12,64}", bsha):
            short_sha = bsha[:12].lower()
            expected = f"Apply guard {tid} {short_sha}"
            cmd = (
                f'powershell -NoProfile -ExecutionPolicy Bypass -File {ps1} '
                f'-ApplyGuard {tid} -BundleSha {short_sha} -From {sender} -Words "{expected}" -TokenOnly -Json'
            )
            kind = "apply_guard"
        else:
            expected = f"Confirm {tid}"
            cmd = (
                f'powershell -NoProfile -ExecutionPolicy Bypass -File {ps1} '
                f'-ConfirmTask {tid} -From {sender} -Words "{expected}" -Json'
            )
            kind = "confirm_task"
        actions.append({
            "kind": kind,
            "id": tid,
            "status": status,
            "bundle_sha256": bsha,
            "is_new": is_new,
            "expected_words": expected,
            "command": cmd,
        })

    return actions


def maybe_execute_approval(
    cfg: EnvConfig,
    actions: list[dict[str, Any]],
    approve_words: str,
    *,
    sender: str,
) -> tuple[bool, list[dict[str, Any]], str | None]:
    """Execute approval ONLY when -ApproveWords strictly matches Josh's exact confirmation."""
    words = approve_words.strip()
    if not words:
        return True, [], None
    hit = check_sensitive(words, cfg.dispatch_api_py)
    if hit:
        return False, [], f"Refused -ApproveWords: matched SENSITIVE_PATTERNS ({hit})"

    new_actions = [a for a in actions if a.get("is_new")]
    if not new_actions:
        return False, [], "Refused -ApproveWords: no newly staged guarded write or pending skill found."

    actionable = [a for a in new_actions if a["kind"] in ("apply_guard", "confirm_task", "pending_skill")]
    if not actionable:
        return False, [], "Refused -ApproveWords: no actionable guarded write or pending skill found."
    matching = [a for a in actionable if a.get("expected_words") == words]
    if len(matching) > 1:
        return False, [], "Refused -ApproveWords: ambiguous match across multiple pending actions."
    if not matching:
        act = actionable[0]
        expected = act.get("expected_words")
        return False, [], (
            f"Refused -ApproveWords on {act['kind']} {act['id']}: "
            f"must match exact confirmation {expected!r}"
        )

    executed: list[dict[str, Any]] = []
    for act in matching:
        expected = act.get("expected_words")
        if act["kind"] in ("apply_guard", "confirm_task"):
            if words != expected:
                return False, executed, (
                    f"Refused -ApproveWords on {act['kind']} {act['id']}: "
                    f"must match exact confirmation {expected!r}"
                )
            args = [cfg.powershell_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(cfg.approve_ps1)]
            if act["kind"] == "confirm_task":
                args += ["-ConfirmTask", act["id"], "-From", sender, "-Words", words, "-Json"]
            else:
                args += ["-ApplyGuard", act["id"], "-BundleSha", act["bundle_sha256"][:12].lower(), "-From", sender, "-Words", words, "-TokenOnly", "-Json"]
            proc = _exec_cmd(cfg, args, timeout=35)
            parsed = parse_last_json(proc.stdout)
            if proc.returncode != 0 or not parsed or not parsed.get("ok"):
                return False, executed, f"Approval command failed for {act['id']}: {(proc.stderr or proc.stdout).strip()[:300]}"
            executed.append({"action": act["kind"], "id": act["id"], "result": parsed})
        elif act["kind"] == "pending_skill":
            if words != expected:
                return False, executed, (
                    f"Refused -ApproveWords on pending_skill {act['id']}: "
                    f"must match exact confirmation {expected!r}"
                )
            args = [cfg.powershell_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(cfg.approve_ps1), "-Skills", act["id"], "-Json"]
            proc = _exec_cmd(cfg, args, timeout=35)
            parsed = parse_last_json(proc.stdout)
            if proc.returncode != 0 or not parsed or not parsed.get("ok"):
                return False, executed, f"Skill approval failed for {act['id']}: {(proc.stderr or proc.stdout).strip()[:300]}"
            executed.append({"action": "pending_skill", "id": act["id"], "result": parsed})
    return True, executed, None


def _summarize_payload(prompt_text: str, cfg: EnvConfig) -> dict[str, Any]:
    hit = check_sensitive(prompt_text, cfg.dispatch_api_py)
    preview = prompt_text if not hit else f"[redacted locally: matches SENSITIVE_PATTERNS ({hit})]"
    if len(preview) > 260 and not hit:
        preview = preview[:260] + "... (truncated)"
    return {
        "chars": len(prompt_text),
        "sha256": sha256_normalized(prompt_text),
        "would_block_filter": hit,
        "preview": preview,
    }


def run_dry_run(cfg: EnvConfig, args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    """Read-only dry-run: show local vs Cloud SHA-256 table and planned dispatch payloads."""
    check_res, check_rc = run_check(cfg, include_approvals=True)
    if check_rc == 2:
        return {"ok": False, "dry_run": True, "mutated": False, "check": check_res}, 2

    specs = load_mirror_skills(cfg)
    planned: list[dict[str, Any]] = []
    do_rules = bool(args.rules or (not args.skill and not args.all_skills))
    if do_rules:
        core_text = (cfg.root_dir / "core.md").read_text("utf-8")
        core_sha = sha256_normalized(core_text)
        prompt = build_rules_prompt(core_text, core_sha, args.instruction)
        planned.append({"target": "/opt/data/SOUL.md (josh-hermes-shared-core)", **_summarize_payload(prompt, cfg)})

    selected_specs: list[MirrorSkillSpec] = []
    if args.all_skills:
        selected_specs = specs
    elif args.skill:
        selected_specs = match_skill_specs(specs, args.skill)
        if not selected_specs:
            return {"ok": False, "dry_run": True, "mutated": False, "error": f"Unknown mirror skill: {args.skill}"}, 2

    for s in selected_specs:
        mirror_path = cfg.home_dir / s.target_rel
        if args.instruction.strip():
            prompt = build_skill_prompt(s, None, args.instruction)
            planned.append({"target": s.cloud_path, "skill": s.skill_alias, **_summarize_payload(prompt, cfg)})
        elif mirror_path.is_file():
            content = mirror_path.read_text("utf-8")
            prompt = build_skill_prompt(s, content, "")
            planned.append({"target": s.cloud_path, "skill": s.skill_alias, **_summarize_payload(prompt, cfg)})
        else:
            planned.append({"target": s.cloud_path, "skill": s.skill_alias, "skipped": "local mirror target absent"})

    return {
        "ok": True,
        "dry_run": True,
        "mutated": False,
        "check": check_res,
        "planned_payloads": planned,
    }, 0


def run_rules_apply(cfg: EnvConfig, args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    """Deliver core.md (or safe -Instruction) to Hermes Cloud + OpenClaw Cloud and verify live hashes."""
    core_path = cfg.root_dir / "core.md"
    if not core_path.is_file():
        return {"ok": False, "error": f"core.md not found at {core_path}"}, 2
    core_text = core_path.read_text("utf-8")
    core_sha = sha256_normalized(core_text)

    if args.instruction.strip():
        if args.fallback:
            return {
                "ok": False,
                "error": (
                    "-Fallback cannot be combined with -Instruction: sync-cloud-rules.ps1 -Send "
                    "only supports full core.md replacement and would discard the targeted instruction."
                ),
            }, 2
        hit = check_sensitive(args.instruction, cfg.dispatch_api_py)
        if hit:
            return {
                "ok": False,
                "blocked": True,
                "reason": hit,
                "error": f"Blocked -Instruction locally by SENSITIVE_PATTERNS ({hit}).",
            }, 2
        prompt_text = build_rules_prompt(core_text, core_sha, args.instruction)
    else:
        hit = check_sensitive(core_text, cfg.dispatch_api_py)
        if hit:
            if args.fallback:
                return _run_rules_inbox_fallback(
                    cfg,
                    core_sha,
                    reason=f"core.md hits {hit}; using sync-cloud-rules.ps1 inbox fallback",
                )
            return {
                "ok": False,
                "blocked": True,
                "reason": hit,
                "error": (
                    f"core.md mentions a guarded label ({hit}) outside an exclusion rule, so the :8642 "
                    "dispatch filter refuses it. Use sync-cloud-rules.ps1 -Send (or pass -Fallback). "
                    "Exclusion wording such as 'no WA Health mail' is allowed; do not reword text to "
                    "get past this filter."
                ),
            }, 2
        prompt_text = build_rules_prompt(core_text, core_sha, "")

    health = check_cloud_health(cfg)
    if not health.get("ok"):
        if args.fallback:
            if args.instruction.strip():
                return {
                    "ok": False,
                    "error": (
                        "-Fallback cannot be combined with -Instruction: sync-cloud-rules.ps1 -Send "
                        "only supports full core.md replacement and would discard the targeted instruction."
                    ),
                    "health": health,
                }, 2
            return _run_rules_inbox_fallback(cfg, core_sha, reason=str(health.get("error") or ":8642 unhealthy"))
        hint = (
            "retry once :8642 is healthy (-Fallback is not supported with -Instruction)."
            if args.instruction.strip()
            else "re-run with -Fallback to use sync-cloud-rules.ps1."
        )
        return {
            "ok": False,
            "error": f"Hermes Cloud :8642 health check failed ({health.get('error', 'unreachable')}); {hint}",
            "health": health,
        }, 1

    before_approvals = probe_pending_approvals(cfg)
    if not before_approvals.get("ok"):
        return {"ok": False, "error": f"Pre-dispatch approval list failed: {before_approvals.get('error')}"}, 2

    disp, disp_rc = dispatch_prompt(
        cfg,
        prompt_text=prompt_text,
        sender=args.sender,
        session=args.session,
        timeout_sec=args.timeout_sec,
    )
    if not disp.get("ok"):
        return {"ok": False, "dispatch": disp, "error": disp.get("error") or "dispatch failed"}, (disp_rc if disp_rc != 0 else 1)

    verify, verify_rc = run_check(cfg, include_approvals=True)
    after_approvals = verify.get("approvals", {})
    actions = format_approval_commands(cfg, before_approvals, after_approvals, sender=args.sender)
    new_actions = [a for a in actions if a.get("is_new")]

    approved_ok, executed, approve_err = maybe_execute_approval(cfg, actions, args.approve_words, sender=args.sender)
    if not approved_ok:
        return {
            "ok": False,
            "blocked": True,
            "error": approve_err,
            "dispatch": disp,
            "verify": verify,
            "pending_actions": new_actions or actions,
        }, 2
    if executed:
        verify, verify_rc = run_check(cfg, include_approvals=True)

    probe_errors = verify.get("probe_errors") or []
    if verify_rc == 2 or probe_errors:
        return {
            "ok": False,
            "status": "error",
            "mode": "rules-apply",
            "transport": disp.get("transport", "ssh-api-8642"),
            "dispatch": disp,
            "verify": verify,
            "pending_actions": new_actions,
            "all_pending_actions": actions,
            "executed_approvals": executed,
            "error": (
                f"Post-dispatch verification probe failed: {'; '.join(probe_errors)}"
                if probe_errors
                else f"Post-dispatch verification failed (exit {verify_rc})."
            ),
        }, (verify_rc if verify_rc != 0 else 2)

    return {
        "ok": verify_rc == 0 or bool(new_actions and not executed),
        "mode": "rules-apply",
        "transport": disp.get("transport", "ssh-api-8642"),
        "dispatch": disp,
        "verify": verify,
        "pending_actions": new_actions,
        "all_pending_actions": actions,
        "executed_approvals": executed,
    }, (0 if verify_rc == 0 else (0 if (new_actions and not executed) else verify_rc))


def _run_rules_inbox_fallback(cfg: EnvConfig, core_sha: str, *, reason: str) -> tuple[dict[str, Any], int]:
    cmd = [
        cfg.powershell_exe,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(cfg.sync_cloud_rules_ps1),
        "-Send",
    ]
    try:
        proc = _exec_cmd(cfg, cmd, timeout=1800)
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "mode": "rules-apply-fallback",
            "transport": "inbox-fallback",
            "fallback_reason": reason,
            "fallback_rc": 124,
            "timed_out": True,
            "error": f"sync-cloud-rules.ps1 -Send timed out after {exc.timeout}s",
        }, 1
    except Exception as exc:
        return {
            "ok": False,
            "mode": "rules-apply-fallback",
            "transport": "inbox-fallback",
            "fallback_reason": reason,
            "fallback_rc": 1,
            "error": f"sync-cloud-rules.ps1 -Send failed: {exc}",
        }, 1
    verify, verify_rc = run_check(cfg, include_approvals=True)
    # -Send stages SOUL.md and prints "STAGED <plan> <sha>": report staged results as pending approval;
    # routine non-guard rules text needs no Josh tap once backed up with undo, while guard/ESTOP/patient-filter
    # changes still require Josh's exact words in the originating chat.
    staged = _parse_staged_apply(proc.stdout or "") if proc.returncode == 0 else None
    ok = proc.returncode == 0 and (verify_rc == 0 or staged is not None)
    payload: dict[str, Any] = {
        "ok": ok,
        "mode": "rules-apply-fallback",
        "transport": "inbox-fallback",
        "fallback_reason": reason,
        "fallback_rc": proc.returncode,
        "fallback_output": (proc.stdout or "").strip()[-1000:],
        "verify": verify,
    }
    if staged is not None:
        payload["staged_apply"] = staged
    return payload, (0 if ok else 1)


_STAGED_LINE = re.compile(r"^STAGED (PLAN-[A-Za-z0-9._-]+) ([0-9a-f]{64})\b", re.MULTILINE)


def _parse_staged_apply(stdout: str) -> dict[str, str] | None:
    """Return the plan id and sha from sync-cloud-rules.ps1 -Send's STAGED line, or None."""
    match = _STAGED_LINE.search(stdout)
    if not match:
        return None
    return {"plan": match.group(1), "sha256": match.group(2), "status": "awaiting-apply-approval"}


def run_skill_apply(cfg: EnvConfig, args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    """Ensure local skills-contract.json is current, validate SENSITIVE_PATTERNS, and dispatch skill update."""
    specs = load_mirror_skills(cfg)
    if args.all_skills:
        targets = specs
        if args.instruction.strip():
            return {"ok": False, "error": "-Instruction cannot be combined with -AllSkills; target one -Skill at a time."}, 2
    else:
        targets = match_skill_specs(specs, args.skill)
        if not targets:
            valid = sorted({s.skill_alias for s in specs} | {s.contract_name for s in specs})
            return {"ok": False, "error": f"Unknown mirror skill {args.skill!r}. Known: {', '.join(valid)}"}, 2

    if args.instruction.strip():
        hit = check_sensitive(args.instruction, cfg.dispatch_api_py)
        if hit:
            return {
                "ok": False,
                "blocked": True,
                "reason": hit,
                "error": f"Blocked -Instruction locally by SENSITIVE_PATTERNS ({hit}).",
            }, 2

    local_ok, local_msg = ensure_local_skills_current(cfg)
    if not local_ok:
        return {"ok": False, "error": local_msg}, 1

    # Validate every target payload BEFORE dispatching anything.
    dispatches_to_send: list[tuple[MirrorSkillSpec, str]] = []
    skipped_absent: list[str] = []
    for spec in targets:
        if args.instruction.strip():
            prompt_text = build_skill_prompt(spec, None, args.instruction)
            dispatches_to_send.append((spec, prompt_text))
            continue

        mirror_path = cfg.home_dir / spec.target_rel
        if not mirror_path.is_file():
            skipped_absent.append(spec.target_rel)
            continue
        content = mirror_path.read_text("utf-8")
        hit = check_sensitive(content, cfg.dispatch_api_py)
        if hit:
            return {
                "ok": False,
                "blocked": True,
                "reason": hit,
                "skill": spec.skill_alias,
                "error": (
                    f"Local skill file {spec.target_rel} mentions a guarded label ({hit}) outside an "
                    "exclusion rule, so the :8642 dispatch filter refuses it; do not reword text to get past it. "
                    f"Use: sync-cloud-fast.ps1 -Skill {spec.skill_alias} -Apply -Instruction \"<safe targeted change>\" "
                    "to stage an update cleanly through Hermes Cloud's native /skills or self-heal-begin guard."
                ),
            }, 2
        dispatches_to_send.append((spec, build_skill_prompt(spec, content, "")))

    if not dispatches_to_send:
        return {
            "ok": False,
            "error": f"No dispatchable skill targets found (absent locally: {', '.join(skipped_absent)}).",
        }, 1

    before_approvals = probe_pending_approvals(cfg)
    if not before_approvals.get("ok"):
        return {"ok": False, "error": f"Pre-dispatch approval list failed: {before_approvals.get('error')}"}, 2

    dispatch_results: list[dict[str, Any]] = []
    for idx, (spec, prompt_text) in enumerate(dispatches_to_send):
        disp, disp_rc = dispatch_prompt(
            cfg,
            prompt_text=prompt_text,
            sender=args.sender,
            session=args.session,
            timeout_sec=args.timeout_sec,
        )
        dispatch_results.append({"skill": spec.skill_alias, "cloud_path": spec.cloud_path, "rc": disp_rc, "response": disp})
        if not disp.get("ok"):
            succeeded = [s.skill_alias for s, _ in dispatches_to_send[:idx]]
            not_attempted = [s.skill_alias for s, _ in dispatches_to_send[idx + 1:]]
            return {
                "ok": False,
                "mode": "skill-apply",
                "partial": bool(succeeded),
                "succeeded": succeeded,
                "failed": spec.skill_alias,
                "not_attempted": not_attempted,
                "local_sync": local_msg,
                "dispatches": dispatch_results,
                "error": disp.get("error") or f"Dispatch failed for {spec.skill_alias}",
            }, (disp_rc if disp_rc != 0 else 1)

    verify, verify_rc = run_check(cfg, include_approvals=True)
    after_approvals = verify.get("approvals", {})
    actions = format_approval_commands(cfg, before_approvals, after_approvals, sender=args.sender)
    new_actions = [a for a in actions if a.get("is_new")]

    # Inspect diffs read-only for any newly staged /skills pending IDs.
    staged_diffs: list[dict[str, Any]] = []
    for act in new_actions:
        if act["kind"] == "pending_skill":
            staged_diffs.append(fetch_skill_diff(cfg, act["id"]))

    approved_ok, executed, approve_err = maybe_execute_approval(cfg, actions, args.approve_words, sender=args.sender)
    if not approved_ok:
        return {
            "ok": False,
            "blocked": True,
            "error": approve_err,
            "dispatches": dispatch_results,
            "staged_diffs": staged_diffs,
            "pending_actions": new_actions or actions,
            "verify": verify,
        }, 2
    if executed:
        verify, verify_rc = run_check(cfg, include_approvals=True)

    payload: dict[str, Any] = {
        "ok": True,
        "status": "applied",
        "mode": "skill-apply",
        "local_sync": local_msg,
        "skipped_absent": skipped_absent,
        "dispatches": dispatch_results,
        "staged_diffs": staged_diffs,
        "pending_actions": new_actions,
        "all_pending_actions": actions,
        "executed_approvals": executed,
        "verify": verify,
    }

    probe_errors = verify.get("probe_errors") or []
    if verify_rc == 2 or probe_errors:
        payload["ok"] = False
        payload["status"] = "error"
        payload["error"] = (
            f"Post-dispatch verification probe failed: {'; '.join(probe_errors)}"
            if probe_errors
            else f"Post-dispatch verification failed (exit {verify_rc})."
        )
        return payload, (verify_rc if verify_rc != 0 else 2)

    if new_actions and not executed:
        payload["ok"] = True
        payload["status"] = "pending_approval"
        return payload, 0

    is_exact_content = not bool(args.instruction.strip())
    if is_exact_content:
        dispatched_paths = {spec.cloud_path for spec, _ in dispatches_to_send}
        target_rows = [row for row in verify.get("skills", []) if row.get("cloud_path") in dispatched_paths]
        unmatched_targets = [row for row in target_rows if row.get("status") != "match"]
        if unmatched_targets or not target_rows:
            missing_names = [str(r.get("alias") or r.get("name") or r.get("cloud_path")) for r in unmatched_targets]
            payload["ok"] = False
            payload["status"] = "unverified"
            payload["error"] = (
                f"Exact-content skill delivery left Cloud unchanged/mismatched without staging an approval: "
                f"{', '.join(missing_names)}"
                if missing_names
                else "Exact-content skill delivery could not verify target skill hashes on Cloud."
            )
            return payload, (verify_rc if verify_rc != 0 else 1)

    return payload, 0


def _short(sha: str | None) -> str:
    return sha[:12] if sha else "missing"


def format_human_report(payload: dict[str, Any]) -> str:
    """Format a concise, readable terminal report."""
    lines: list[str] = []
    if "dry_run" in payload:
        lines.append("=== sync-cloud-fast (DRY-RUN: zero Cloud mutations) ===")
        chk = payload.get("check", {})
    elif "verify" in payload:
        lines.append(f"=== sync-cloud-fast ({payload.get('mode', 'apply')}) ===")
        chk = payload.get("verify", {})
    else:
        lines.append(f"=== sync-cloud-fast -Check ({payload.get('elapsed_ms', 0)} ms) ===")
        chk = payload

    if chk:
        rules = chk.get("rules", {})
        hc = rules.get("hermes_cloud", {})
        oc = rules.get("openclaw_cloud", {})
        lines.append(
            f"Rules  core.md={_short(rules.get('local_core_sha256'))} | "
            f"Hermes={_short(hc.get('sha256'))} ({hc.get('status')}) | "
            f"OpenClaw={_short(oc.get('sha256'))} ({oc.get('status')})"
        )
        lines.append("")
        lines.append(f"{'Skill':30} {'Local Mirror':14} {'Cloud':14} {'Status':8}")
        lines.append("-" * 70)
        for row in chk.get("skills", []):
            src_note = ""
            if row.get("mirror_matches_source") is False:
                src_note = " [mirror!=repo]"
            lines.append(
                f"{row['name']:30} {_short(row.get('local_mirror_sha256')):14} "
                f"{_short(row.get('cloud_sha256')):14} {row['status']:8}{src_note}"
            )
        app = chk.get("approvals", {})
        if app.get("ok"):
            lines.append("")
            lines.append(
                f"Pending approvals: total={app.get('total_pending', 0)} "
                f"(api_waiting={app.get('api_waiting_count', 0)}, "
                f"skills={app.get('pending_skills_count', 0)}, "
                f"memory={app.get('pending_memory_count', 0)}, "
                f"preflight_open={app.get('preflight_open_count', 0)})"
            )
        if chk.get("probe_errors"):
            lines.append("Probe errors: " + "; ".join(chk["probe_errors"]))

    if payload.get("planned_payloads"):
        lines.append("")
        lines.append("Planned dispatch payloads (not sent):")
        for item in payload["planned_payloads"]:
            if item.get("skipped"):
                lines.append(f"  - {item['target']}: skipped ({item['skipped']})")
            elif item.get("would_block_filter"):
                lines.append(
                    f"  - {item['target']}: WOULD BLOCK local filter ({item['would_block_filter']}); "
                    "use safe -Instruction or -Fallback"
                )
            else:
                lines.append(f"  - {item['target']}: {item['chars']} chars sha={_short(item['sha256'])}")

    staged = payload.get("staged_apply")
    if staged:
        lines.append(
            f"STAGED {staged['plan']} {staged['sha256']} (not live yet): show the plan ID and full SHA in the "
            "original chat for one scoped decision. Verify signed activation with -Check."
        )
    for act in payload.get("pending_actions") or payload.get("all_pending_actions") or []:
        tag = "NEW" if act.get("is_new") else "EXISTING"
        lines.append(f"Approval [{tag} {act['kind']} {act['id']}]: {act['command']}")

    if payload.get("error"):
        lines.append(f"ERROR: {payload['error']}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Fast PC <-> Hermes Cloud sync CLI")
    ap.add_argument("--check", action="store_true", help="Fast read-only hash + approvals probe")
    ap.add_argument("--rules", action="store_true", help="Target shared core.md -> /opt/data/SOUL.md + OpenClaw Cloud")
    ap.add_argument("--skill", default="", help="Target one mirror skill (e.g. remember, auto-capabilities)")
    ap.add_argument("--all-skills", action="store_true", help="Target all hermes-cloud-mirror/* skills")
    ap.add_argument("--apply", action="store_true", help="Apply updates (dry-run by default without --apply)")
    ap.add_argument("--instruction", default="", help="Targeted safe instruction instead of raw file contents")
    ap.add_argument("--fallback", action="store_true", help="Allow sync-cloud-rules.ps1 inbox fallback if :8642 is down")
    ap.add_argument("--approve-words", default="", help="Josh's exact confirmation phrase for a guarded write")
    ap.add_argument("--from", dest="sender", default="antigravity", help="Sender label for dispatch/approvals")
    ap.add_argument("--session", default="cloud-ops", help="Cloud session slug (default: cloud-ops)")
    ap.add_argument("--timeout-sec", type=int, default=180, help="Dispatch wait timeout in seconds")
    ap.add_argument("--json", action="store_true", help="Emit machine-readable single-line JSON")
    return ap


def run_cli(argv: list[str] | None = None, cfg: EnvConfig | None = None) -> tuple[dict[str, Any], int]:
    """Execute CLI logic and return (payload_dict, exit_code)."""
    cfg = cfg or EnvConfig()
    ap = build_parser()
    args = ap.parse_args(argv)

    if args.check and args.apply:
        return {"ok": False, "error": "Use --check or --apply, not both."}, 2
    if args.skill and args.all_skills:
        return {"ok": False, "error": "Use --skill or --all-skills, not both."}, 2
    if args.rules and (args.skill or args.all_skills):
        return {"ok": False, "error": "Use --rules or --skill/--all-skills separately."}, 2

    if args.check:
        return run_check(cfg, include_approvals=True)
    if not args.apply:
        return run_dry_run(cfg, args)
    if args.rules:
        return run_rules_apply(cfg, args)
    if args.skill or args.all_skills:
        return run_skill_apply(cfg, args)
    return {"ok": False, "error": "--apply requires --rules, --skill <name>, or --all-skills."}, 2


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    payload, rc = run_cli(argv)
    if args.json:
        print(json.dumps(payload, separators=(",", ":")))
    else:
        print(format_human_report(payload))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
