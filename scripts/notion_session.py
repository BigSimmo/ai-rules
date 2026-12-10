#!/usr/bin/env python3
"""Standalone Notion MCP session helper for rule_ledger.py (decoupled from paperclip-notion-sync.py)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

NOTION_MCP_URL = "https://mcp.notion.com/mcp"
MCP_PROTOCOL_VERSION = "2025-03-26"
TRANSIENT_HTTP_CODES = frozenset({429, 500, 502, 503, 504})


def _notion_token_file() -> Path:
    hermes_home = os.environ.get("HERMES_HOME")
    if hermes_home:
        return Path(hermes_home) / "mcp-tokens" / "notion.json"
    # Hermes on Windows defaults to %LOCALAPPDATA%\hermes; elsewhere ~/.hermes. Use whichever holds the token.
    candidates = []
    local_appdata = os.environ.get("LOCALAPPDATA")
    if sys.platform == "win32" and local_appdata:
        candidates.append(Path(local_appdata) / "hermes")
    candidates.append(Path.home() / ".hermes")
    for base in candidates:
        token_file = base / "mcp-tokens" / "notion.json"
        if token_file.exists():
            return token_file
    return candidates[0] / "mcp-tokens" / "notion.json"


def _refresh_notion_token() -> bool:
    hermes_exe = shutil.which("hermes")
    if not hermes_exe:
        return False
    try:
        proc = subprocess.run(
            [hermes_exe, "mcp", "test", "notion"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=45,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return proc.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def notion_access_token() -> str:
    token_file = _notion_token_file()
    if not token_file.exists():
        raise RuntimeError(f"Notion token file not found at {token_file}")
    data = json.loads(token_file.read_text(encoding="utf-8"))
    if data.get("expires_at") and float(data["expires_at"]) <= time.time():
        _refresh_notion_token()
        data = json.loads(token_file.read_text(encoding="utf-8"))
        if data.get("expires_at") and float(data["expires_at"]) <= time.time():
            raise RuntimeError("Notion OAuth token expired and refresh failed; re-authorize Notion MCP in Hermes")
    tok = str(data.get("access_token") or "").strip()
    if not tok:
        raise RuntimeError("Notion access_token missing from hermes mcp-tokens/notion.json")
    return tok


def notion_rpc(
    token: str,
    body: dict[str, Any],
    sid: str | None = None,
    timeout: int = 30,
    retry_ambiguous: bool = True,
) -> tuple[dict[str, Any] | None, str | None]:
    """Send one JSON-RPC request. With retry_ambiguous=False (tool calls that change Notion), only failures where the
    request was certainly not applied (HTTP 429, connection refused) are retried, so a write is never replayed."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if sid:
        headers["Mcp-Session-Id"] = sid
    payload_bytes = json.dumps(body).encode("utf-8")
    raw = ""
    for attempt in range(3):
        req = urllib.request.Request(NOTION_MCP_URL, payload_bytes, headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                sid = resp.headers.get("Mcp-Session-Id") or sid
                raw = resp.read().decode("utf-8")
            break
        except urllib.error.HTTPError as exc:
            retryable = exc.code in TRANSIENT_HTTP_CODES if retry_ambiguous else exc.code == 429
            if retryable and attempt < 2:
                time.sleep(min(2 ** attempt, 8))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            not_sent = isinstance(reason, ConnectionRefusedError)
            if (retry_ambiguous or not_sent) and attempt < 2:
                time.sleep(min(2 ** attempt, 8))
                continue
            raise
    if not raw.strip():
        return None, sid
    if raw.lstrip().startswith("{"):
        return json.loads(raw), sid
    # An SSE stream can carry notifications before the response: return the event that answers this request's id.
    events = []
    for line in raw.splitlines():
        if line.startswith("data:") and line[5:].strip():
            try:
                events.append(json.loads(line[5:]))
            except json.JSONDecodeError:
                continue
    for event in events:
        if isinstance(event, dict) and event.get("id") == body.get("id") and ("result" in event or "error" in event):
            return event, sid
    return (events[-1] if events else None), sid


def notion_call_tool(token: str, sid: str, req_id: int, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    res, _ = notion_rpc(
        token,
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        },
        sid,
        retry_ambiguous=False,
    )
    result = (res or {}).get("result") or {}
    if result.get("isError") or "error" in (res or {}):
        raise RuntimeError(f"Notion MCP tool '{tool_name}' returned a JSON-RPC error")
    text = "".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
    return json.loads(text) if text.strip().startswith("{") else {"text": text}


def open_notion_session() -> tuple[str, str]:
    tok = notion_access_token()
    init_body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "ai-rules-ledger", "version": "1"},
        },
    }
    try:
        _, sid = notion_rpc(tok, init_body)
    except urllib.error.HTTPError as exc:
        if exc.code != 401 or not _refresh_notion_token():
            raise
        tok = notion_access_token()
        _, sid = notion_rpc(tok, init_body)
    if not sid:
        raise RuntimeError("Notion MCP initialize did not return Mcp-Session-Id")
    notion_rpc(tok, {"jsonrpc": "2.0", "method": "notifications/initialized"}, sid)
    return tok, sid
