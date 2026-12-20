"""Build a delivery queue from the roster policy and local receipts."""

import hashlib
import json
import os
import re
import runpy
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path


HOME = Path.home()
HERE = Path(__file__).resolve().parent
CONFIG = HERE if (HERE / "sync-contract.json").is_file() else HERE.parents[1]
STATE = HOME / "AppData/Local/AgentInstructionReview/state/latest.json"
SNAPSHOT = HOME / "hermes-cloud-inbox/status/cloud-snapshot.json"
RELEASE_CACHE = HOME / "ai-rules-sync"
MAX_AGE = timedelta(hours=1)

# The ten seats are the Paperclip Agent Ops roster. Routes describe where their
# separate receipts come from. This reader neither dispatches nor assigns work.
# Crosswalk was retired 15-18 Dec 2026 and is not a fleet seat or directory entry.
ROUTES = {
    "Antigravity": "managed Windows sections; Antigravity native receipt",
    "Hermes Local": "managed Windows sections; Hermes Local native receipt",
    "Claude Code": "managed Windows sections; Claude Code native receipt",
    "Grok Bot": "manual pause; no automated delivery",
    "Hermes Cloud": "local Hermes status mirror; Hermes Cloud native receipt",
    "Dot": "manual ChatGPT Dot; Paperclip binding and Dot native receipt",
    "OpenClaw Cloud": "local Hermes status mirror; OpenClaw gateway native receipt",
    "OpenClaw Local": "Windows Node (JOSH) workspace; model runs on OpenClaw Cloud",
    "Codex": "managed Windows sections; Codex native receipt",
    "Claude Desktop": "interactive Claude Desktop native receipt",
    "Gemini CLI": "managed Windows sections; Gemini CLI native receipt",
    "Grok CLI": "managed Windows sections; Grok CLI native receipt",
    "Copilot CLI": "managed Windows sections; Copilot CLI native receipt",
    "Codex Cloud": "manual hosted Codex receipt",
    "Claude hosted": "manual hosted Claude receipt",
    "Notion custom agents": "Docs only; verify the reference page separately",
    "ChatGPT web": "manual web client receipt",
    "Gemini web": "manual web client receipt",
    "Cursor GUI": "retired; inventory only",
}
INVENTORY_ONLY = {"Cursor GUI": "retired", "Notion custom agents": "docs-only"}
MANAGED_PATHS = {
    "Claude Code": ".claude/CLAUDE.md",
    "Codex": ".codex/AGENTS.md",
    "Antigravity": ".gemini/GEMINI.md",
    "Gemini CLI": ".gemini/GEMINI.md",
    "Copilot CLI": ".copilot/copilot-instructions.md",
    "Grok CLI": ".grok/rules/josh-shared-core.md",
    "Hermes Local": "AppData/Local/hermes/SOUL.md",
}
CLOUD_NAMES = ("Hermes Cloud", "OpenClaw Cloud")


def _mapping(path):
    try:
        if path.is_symlink():
            return {}
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _fresh(timestamp, now):
    if not isinstance(timestamp, str):
        return False
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None and timedelta(0) <= now - parsed <= MAX_AGE


def _core_fingerprint(revision):
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        return None
    # Use the local object database. Forbid all Git transports, including lazy fetches.
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1")
    try:
        result = subprocess.run(
            ["git", "--no-replace-objects", "-c", "protocol.allow=never", "cat-file", "blob", f"{revision}:core.md"],
            cwd=RELEASE_CACHE, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=8,
        )
        if result.returncode == 0 and result.stdout:
            core = result.stdout.decode("utf-8").replace("\r\n", "\n").rstrip("\n") + "\n"
            return hashlib.sha256(core.encode("utf-8")).hexdigest()
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def _openclaw_local(path, fingerprint):
    """Only a unique, complete managed section counts as installed."""
    try:
        if path.resolve(strict=True) != path or path.stat().st_nlink != 1 or path.stat().st_size >= 20000:
            return False
        text = path.read_text(encoding="utf-8")
    except (OSError, RuntimeError, ValueError):
        return False
    if text.count("BEGIN:josh-rules-core") != 1 or text.count("END:josh-rules-core") != 1:
        return False
    match = re.search(r"^<!-- BEGIN:josh-rules-core(?: [^>\n]+)? -->\n(.*?)^<!-- END:josh-rules-core -->$", text, re.M | re.S)
    return bool(match and hashlib.sha256(match[1].encode()).hexdigest() == fingerprint)


def inventory(revision: str, *, local_receipt: dict | None = None, probe_cloud=False) -> dict:
    """Return route and proof states for this exact revision, with an optional read-only gateway check."""
    now = datetime.now(timezone.utc)
    records = {
        name: {
            "status": "manual-pause" if name == "Grok Bot" else INVENTORY_ONLY.get(name, "pending"),
            "route": route,
            "installed": "unverified",
            "native_runtime": "unverified",
            "pending_revision": None if name in INVENTORY_ONLY else revision,
        }
        for name, route in ROUTES.items()
    }

    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        return records

    receipt = _mapping(STATE) if local_receipt is None else local_receipt
    if receipt.get("revision") == revision and _fresh(receipt.get("checked_at"), now):
        contract = _mapping(CONFIG / "sync-contract.json")
        sections = receipt.get("sections")
        blocks = contract.get("blocks")
        if isinstance(sections, dict) and isinstance(blocks, list):
            for name, path in MANAGED_PATHS.items():
                paths = {path}
                if name in ("Gemini CLI", "Antigravity"):
                    paths.add(".gemini/config/skills/collaboration-policy/SKILL.md")
                expected = [(b["target"], b["name"]) for b in blocks if b["target"] in paths]
                # "updated" is a plan result. Only a post-write/current readback counts.
                if {p for p, _ in expected} == paths and all(
                    isinstance(sections.get(p), dict) and sections[p].get(section) == "current"
                    for p, section in expected
                ):
                    records[name].update(status="installed", installed="verified")

    fingerprint = _core_fingerprint(revision)
    if fingerprint is None:
        return records
    if _openclaw_local(HOME / ".openclaw/workspace/AGENTS.md", fingerprint):
        # This PC hosts the Windows node. Only the cloud gateway loads the model prompt.
        records["OpenClaw Local"].update(status="installed", installed="verified",
                                         native_runtime="node-only", pending_revision=None)

    snapshot = _mapping(SNAPSHOT)
    checker_path = CONFIG / "rules-rollout.py"
    if not checker_path.is_file():
        return records
    try:
        checker = runpy.run_path(str(checker_path))
    except (OSError, ImportError, SyntaxError, ValueError):
        return records
    rows = [(name, "Unknown", "Unverified", "") for name in CLOUD_NAMES]
    snapshot_api = ("_valid_snapshot_for_receipts", "apply_hermes_snapshot_fallback", "native_cloud_rows")
    if snapshot and all(callable(checker.get(k)) for k in snapshot_api) and checker[snapshot_api[0]](snapshot, now):
        rows = checker["apply_hermes_snapshot_fallback"](rows, snapshot, fingerprint, now)
        rows = checker["native_cloud_rows"](rows, snapshot, revision, fingerprint, now)
    if probe_cloud:
        try:
            observed = checker["openclaw_cloud_sha256"]()
            rows = checker["apply_openclaw_cloud_probe"](rows, observed, fingerprint)
        except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError):
            # A missing or older optional checker must not discard local results.
            pass
    for name, installed, runtime, _ in rows:
        if installed == "Differs":
            records[name].update(status="drift", installed="differs")
        elif runtime == "Native prompt match":
            records[name].update(
                status="verified", installed="verified",
                native_runtime="verified", pending_revision=None,
            )
        elif installed == "Matches core":
            records[name].update(status="installed", installed="verified")
    return records
