"""/admin: Josh approves one agent admin (elevated) PowerShell request at a time from his Telegram DM (Josh, 12 Dec 2026).

Agents file a request with `node scripts/admin-broker/admin.mjs request "<command>"`. The gateway dispatches this
slash command before any agent turn, so no model decides anything here. It runs only for a Telegram DM from
JOSH_TELEGRAM_ID, reads the signing key from admin-approval.key (agents are refused that file by the hardstops),
and signs {id, command hash, 15-minute expiry}. The elevated scheduled task then runs that exact command once.

  /admin list         pending requests with their exact commands
  /admin yes <id>     run that one command once (within a minute)
  /admin no <id>      refuse it
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Optional

_AGENT_MARKERS = ("CLAUDECODE", "CODEX_CI", "CODEX_SANDBOX", "ANTIGRAVITY_AGENT", "HERMES_AGENT",
                  "OPENCLAW_AGENT", "PAPERCLIP_RUN_ID", "PAPERCLIP_WORKER_LEASE_ID")
_ID_RE = re.compile(r"^[a-f0-9]{8}$")
_HELP = "Usage: /admin list · /admin yes <id> · /admin no <id>"


def _local_appdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")


def _key_file() -> Path:
    return Path(os.environ.get("HERMES_ADMIN_KEY_FILE") or _local_appdata() / "hermes" / "secrets" / "admin-approval.key")


def _ai_rules() -> Path:
    return Path(os.environ.get("AI_RULES_DIR") or Path.home() / "ai-rules")


def _is_josh(source) -> bool:
    josh = str(os.environ.get("JOSH_TELEGRAM_ID") or "").strip()
    if not josh or source is None:
        return False
    platform = getattr(getattr(source, "platform", None), "value", getattr(source, "platform", ""))
    return (str(platform).lower() == "telegram" and str(getattr(source, "chat_type", "")) == "dm"
            and str(getattr(source, "user_id", "") or "") == josh and not getattr(source, "is_bot", False))


def _run(args: list[str], with_key: bool) -> str:
    env = {k: v for k, v in os.environ.items() if k not in _AGENT_MARKERS and k != "ADMIN_APPROVAL_KEY"}
    key = ""
    if with_key:
        try:
            key = _key_file().read_text(encoding="utf-8").strip()
        except OSError:
            return "Admin helper is not set up: the approval key file is missing on the PC."
        if not key:
            return "Admin helper is not set up: the approval key file is empty."
        env["ADMIN_APPROVAL_KEY"] = key
    node = os.environ.get("NODE_BIN") or "node"
    try:
        proc = subprocess.run([node, str(_ai_rules() / "scripts" / "admin-broker" / "admin.mjs"), *args], env=env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"Admin helper failed to run ({type(exc).__name__})."
    out = (proc.stdout or proc.stderr or "").strip()
    if key and key in out:
        out = out.replace(key, "[key]")
    return out[:3500] or f"admin.mjs exited {proc.returncode}."


def _list() -> str:
    raw = _run(["list"], with_key=False)
    try:
        items = json.loads(raw)
    except ValueError:
        return raw
    if not items:
        return "No admin requests waiting."
    lines = []
    for r in items[:10]:
        lines.append(f"{r.get('id')} from {r.get('by')}: {r.get('reason') or '(no reason)'}\n  {r.get('command')}")
    return "Waiting for you (reply /admin yes <id> or /admin no <id>):\n" + "\n".join(lines)


def handle(raw_args: str, source=None, **_kw) -> Optional[str]:
    if not _is_josh(source):
        return "Only Josh, in his own Telegram DM, can use /admin."
    argv = (raw_args or "").strip().split()
    if not argv or argv[0].lower() in {"help", "-h", "--help"}:
        return _HELP
    cmd = argv[0].lower()
    if cmd == "list" and len(argv) == 1:
        return _list()
    if cmd in {"yes", "approve", "no", "deny"} and len(argv) == 2 and _ID_RE.match(argv[1].lower()):
        approve = cmd in {"yes", "approve"}
        return _run(["approve" if approve else "deny", argv[1].lower()], with_key=approve)
    return _HELP


def register(ctx) -> None:
    ctx.register_command("admin", handler=handle, description="Josh only: approve or refuse one admin PowerShell request.",
                         args_hint="list | yes <id> | no <id>")
