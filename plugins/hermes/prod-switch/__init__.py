"""/prod: Josh switches all production on or off from his own Telegram DM (Josh, 12 Dec 2026).

The gateway dispatches this slash command before any agent turn, so no model decides anything here.
It runs only when the message is a Telegram DM from JOSH_TELEGRAM_ID, reads the signing key from a file
the guards forbid agents to touch (prod-approval.key, see hardstops PROD_KEY_BLOCKED), and runs
ai-rules/scripts/prod.mjs with a clean environment. The key is never printed or returned.

  /prod on            all production, 2 hours
  /prod on 24h        all production, up to 24 hours
  /prod off           production off
  /prod status        is production on?
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Optional

_AGENT_MARKERS = ("CLAUDECODE", "CODEX_CI", "CODEX_SANDBOX", "ANTIGRAVITY_AGENT", "HERMES_AGENT",
                  "OPENCLAW_AGENT", "PAPERCLIP_RUN_ID", "PAPERCLIP_WORKER_LEASE_ID")
_DURATION_RE = re.compile(r"^\d{1,3}(?:m|h)$", re.I)
_HELP = "Usage: /prod on [30m|2h|24h] · /prod off · /prod status"


def _local_appdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")


def _key_file() -> Path:
    return Path(os.environ.get("HERMES_PROD_KEY_FILE") or _local_appdata() / "hermes" / "secrets" / "prod-approval.key")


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
    # Drop the agent markers (prod.mjs refuses agents) and any inherited key; keep path settings such as HERMES_PROD_OPEN_PATH.
    env = {k: v for k, v in os.environ.items() if k not in _AGENT_MARKERS and k != "HERMES_APPROVAL_HMAC_KEY"}
    if with_key:
        try:
            key = _key_file().read_text(encoding="utf-8").strip()
        except OSError:
            return "Production switch is not set up: the signing key file is missing on the PC."
        if not key:
            return "Production switch is not set up: the signing key file is empty."
        env["HERMES_APPROVAL_HMAC_KEY"] = key
        env["JOSH_TELEGRAM_ID"] = str(os.environ.get("JOSH_TELEGRAM_ID", ""))
    node = os.environ.get("NODE_BIN") or "node"
    try:
        proc = subprocess.run([node, str(_ai_rules() / "scripts" / "prod.mjs"), *args], env=env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"Production switch failed to run ({type(exc).__name__})."
    out = (proc.stdout or proc.stderr or "").strip()
    key = env.get("HERMES_APPROVAL_HMAC_KEY")
    if key and key in out:  # never echo the key, whatever prod.mjs prints
        out = out.replace(key, "[key]")
    return out[:1500] or f"prod.mjs exited {proc.returncode}."


def handle(raw_args: str, source=None, **_kw) -> Optional[str]:
    if not _is_josh(source):
        return "Only Josh, in his own Telegram DM, can use /prod."
    argv = (raw_args or "").strip().split()
    if not argv or argv[0].lower() in {"help", "-h", "--help"}:
        return _HELP
    cmd = argv[0].lower()
    if cmd in {"on", "open"}:
        extra = argv[1:]
        if len(extra) > 1 or (extra and not _DURATION_RE.match(extra[0])):
            return _HELP
        return _run(["on", *(["--for", extra[0]] if extra else [])], with_key=True)
    if cmd in {"off", "close"} and len(argv) == 1:
        return _run(["off"], with_key=False)
    if cmd == "status" and len(argv) == 1:
        return _run(["status"], with_key=False)
    return _HELP


def register(ctx) -> None:
    ctx.register_command("prod", handler=handle, description="Josh only: switch all production on or off.",
                         args_hint="on [2h|24h] | off | status")
