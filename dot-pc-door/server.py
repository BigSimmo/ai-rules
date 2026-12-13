"""Dot PC door: a small MCP server that lets Dot (ChatGPT) act on Josh's PC on its own.

Runs as the dedicated, non-administrator Windows account `dot-agent` (see
setup-dot-account.ps1). Windows file permissions, not this code, keep Dot out of
Josh's profile, Outlook data and clinical folders. This server adds:

* bearer-token check (the gateway holds the token; the server listens on 127.0.0.1 only)
* the shared vital fence (hardstops.py: ESTOP, push to main, force-push, protected
  deletes, printing secrets) before every command
* patient-data redaction (patient_filter.py, store/send tier) on everything returned
* a secrets fence (owner-profile AppData, .ssh, credential stores, key files, password
  managers) on top of the Windows permissions, as a second wall, not the first
* an off switch (a file named DISABLED next to this server)
* a content-free audit log (time, tool, exit code, sizes; never commands or output)

Zero third-party dependencies. MCP over streamable HTTP, JSON responses only.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import hmac
import json
import os
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
# Installed copies keep the shared guards beside server.py; the repo keeps them one level up.
for _p in (REPO_ROOT, HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import hardstops  # noqa: E402  (shared vital fence)
import patient_filter  # noqa: E402  (shared patient filter)

SERVER_NAME = "dot-pc-door"
SERVER_VERSION = "1.0.0"
PROTOCOL_VERSION = "2025-06-18"
DEFAULT_PORT = 8750
MAX_OUTPUT_CHARS = 100_000
MAX_FILE_BYTES = 5 * 1024 * 1024
HEARTBEAT_MAX_AGE_S = 180  # the SYSTEM mirror task refreshes it every minute
MAX_TIMEOUT_S = 600

# Second wall behind Windows permissions (Josh 12 Dec 2026: everyday profile folders yes,
# browser sign-ins, saved passwords, keys and credential stores never).
PROFILE_NEVER = {
    "appdata", ".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".config", ".claude", ".codex",
    ".gemini", ".grok", ".hermes", ".wrangler", ".cloudflared", ".openclaw", ".agentvault",
    ".git-credentials", ".npmrc", ".pypirc", ".netrc", "_netrc", "ntuser.dat",
}
SECRET_FILE_RE = re.compile(
    r"(?i)(?:^|[\\/])(?:id_(?:rsa|ed25519|ecdsa|dsa)(?:\.pub)?|[^\\/]*\.(?:pem|key|pfx|p12|kdbx|ppk|opvault|keychain)"
    r"|\.env(?:\.[^\\/]*)?|\.git-credentials|known_hosts|authorized_keys)$"
)
SECRET_DIR_RE = re.compile(
    r"(?i)[\\/](?:\.ssh|\.gnupg|1password|bitwarden|keepass)(?:[\\/]|$)"
    r"|[\\/]microsoft[\\/](?:credentials|protect|vault)(?:[\\/]|$)"
    r"|[\\/](?:google[\\/]chrome|microsoft[\\/]edge|bravesoftware|mozilla[\\/]firefox)[\\/]"
)
# Clinical or WA Health folders the Windows permissions cannot lock (e.g. Google Drive's G:, which
# shows as FAT32 with no ACLs). Same names setup-dot-account.ps1 auto-protects.
CLINICAL_PATH_RE = re.compile(r"(?i)[\\/][^\\/]*(?:clinic|patient|wa ?health|health ?wa|mail.?archive)[^\\/]*(?:[\\/]|$)")
SECRET_COMMAND_RE = re.compile(
    r"(?i)\bcmdkey\b|\bvaultcmd\b|Get-StoredCredential|CredRead|\bop\s+(?:read|item|signin|inject|run|document)\b"
    r"|ConvertFrom-SecureString|\bgit\s+credential\b|\bmimikatz\b|\bsekurlsa\b|\breg(?:\.exe)?\s+save\b"
    r"|ProtectedData\]?::Unprotect|Login Data|\bCookies\b|Local State"
)

TOOLS = [
    {
        "name": "pc_status",
        "description": "Show the PC's name, the account Dot runs as, uptime, CPU load, memory and free disk space.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "run_command",
        "description": (
            "Run a PowerShell command on Josh's PC as the dot-agent account and return its output. "
            "Runs without asking. Josh's everyday folders (Documents, Desktop, Downloads and so on) are open; "
            "his sign-ins, saved passwords, keys, raw Outlook files and clinical folders are not. Read mail with the mail_* tools."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "PowerShell command to run."},
                "cwd": {"type": "string", "description": "Working folder (optional)."},
                "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": MAX_TIMEOUT_S, "default": 120},
            },
            "required": ["command"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_dir",
        "description": "List a folder's entries with sizes and modified times.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_file",
        "description": "Read a text file (up to 5 MB).",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "write_file",
        "description": "Create or overwrite a text file. Parent folders are created.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
            "additionalProperties": False,
        },
    },
]


class ToolError(Exception):
    pass


class Door:
    def __init__(self, token: str, state_dir: pathlib.Path, shell: list[str] | None = None, estop_path: str | None = None,
                 heartbeat_path: str | None = None, owner_profile: str | None = None):
        if not token or len(token) < 32:
            raise ValueError("door token missing or too short")
        self._token_digest = hashlib.sha256(token.encode()).digest()
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.audit_path = state_dir / "audit.jsonl"
        self.shell = shell or default_shell()
        self.estop_path = estop_path
        self.heartbeat_path = heartbeat_path
        self.owner_profile = os.path.normcase(os.path.abspath(owner_profile)) if owner_profile else None

    # ---- secrets fence (second wall; Windows ACLs are the first) ----------
    def secret_path(self, path: str) -> bool:
        norm = os.path.normcase(os.path.abspath(path))
        if SECRET_FILE_RE.search(norm) or SECRET_DIR_RE.search(norm) or CLINICAL_PATH_RE.search(norm):
            return True
        if self.owner_profile:
            prefix = self.owner_profile.rstrip("\\/") + os.sep
            if norm.startswith(prefix):
                first = norm[len(prefix):].replace("\\", "/").split("/", 1)[0].lower()
                if first in PROFILE_NEVER:
                    return True
        return False

    def secret_command(self, command: str) -> bool:
        if SECRET_COMMAND_RE.search(command) or SECRET_DIR_RE.search(command) or CLINICAL_PATH_RE.search(command):
            return True
        if re.search(r"(?i)\bid_(?:rsa|ed25519|ecdsa|dsa)\b|\.(?:kdbx|pfx|p12|ppk|opvault)\b", command):
            return True
        if self.owner_profile:
            low = command.lower().replace("/", "\\")
            root = self.owner_profile.lower().replace("/", "\\").rstrip("\\")
            for name in PROFILE_NEVER:
                if f"{root}\\{name}" in low:
                    return True
        return False

    # ---- auth / switches -------------------------------------------------
    def token_ok(self, header: str | None) -> bool:
        if not header or not header.startswith("Bearer "):
            return False
        presented = hashlib.sha256(header[7:].strip().encode()).digest()
        return hmac.compare_digest(presented, self._token_digest)

    def disabled(self) -> bool:
        return (HERE / "DISABLED").exists() or (self.state_dir / "DISABLED").exists()

    # ---- audit (content-free) ----------------------------------------------
    def audit(self, tool: str, outcome: str, **fields) -> None:
        rec = {"ts": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"), "tool": tool, "outcome": outcome}
        rec.update({k: v for k, v in fields.items() if isinstance(v, (int, float, bool)) or k in ("code",)})
        try:
            with self.audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
        except OSError:
            pass

    # ---- guards ----------------------------------------------------------
    def mirror_fresh(self) -> bool:
        """The ESTOP copy is only trusted while the SYSTEM mirror task keeps its heartbeat fresh."""
        if not self.heartbeat_path:
            return True
        try:
            age = time.time() - os.stat(self.heartbeat_path).st_mtime
        except OSError:
            return False
        return -60 <= age <= HEARTBEAT_MAX_AGE_S

    def fence(self, tool: str, command: str = "", action: str = "") -> None:
        if not self.mirror_fresh():
            raise ToolError("The emergency-stop mirror is not running, so the door stays shut until it is. (ESTOP_MIRROR_STALE)")
        if command and self.secret_command(command):
            raise ToolError("Dot does not open sign-ins, saved passwords, keys, credential stores or clinical folders. (SECRET_PATH)")
        opts = {"estop_path": self.estop_path} if self.estop_path else {}
        req = {"toolName": f"dot_pc_{tool}", "command": command}
        if action:
            req["action"] = action
        verdict = hardstops.evaluate_hardstops(req, opts)
        if not verdict.get("allowed"):
            raise ToolError(f"{verdict.get('reason', 'Blocked by the vital fence.')} ({verdict.get('code', 'BLOCKED')})")

    @staticmethod
    def clean(text: str) -> str:
        text = text if isinstance(text, str) else str(text)
        if len(text) > MAX_OUTPUT_CHARS:
            text = text[:MAX_OUTPUT_CHARS] + f"\n[... cut at {MAX_OUTPUT_CHARS} characters]"
        redacted, _reasons = patient_filter.redact_patient_data(text, tier="store_send")
        return redacted

    # ---- tools -----------------------------------------------------------
    def call(self, name: str, args: dict) -> str:
        if self.disabled():
            raise ToolError("The Dot PC door is switched off on this PC.")
        if not isinstance(args, dict):
            raise ToolError("arguments must be an object")
        handler = getattr(self, f"_t_{name}", None)
        if handler is None:
            raise ToolError(f"unknown tool: {name}")
        return self.clean(handler(args))

    def _t_pc_status(self, args: dict) -> str:
        self.fence("pc_status")
        total, used, free = shutil.disk_usage(os.path.abspath(os.sep))
        lines = [
            f"computer: {platform.node()}",
            f"account: {os.environ.get('USERNAME') or os.environ.get('USER') or 'unknown'}",
            f"system: {platform.system()} {platform.release()}",
            f"system disk free: {free // (1024 ** 3)} GB of {total // (1024 ** 3)} GB",
        ]
        if platform.system() == "Windows":
            ps = (
                "$o=Get-CimInstance Win32_OperatingSystem;"
                "$c=(Get-CimInstance Win32_Processor|Measure-Object LoadPercentage -Average).Average;"
                "'uptime hours: '+[math]::Round(((Get-Date)-$o.LastBootUpTime).TotalHours,1);"
                "'cpu load %: '+$c;"
                "'memory free GB: '+[math]::Round($o.FreePhysicalMemory/1MB,1)+' of '+[math]::Round($o.TotalVisibleMemorySize/1MB,1)"
            )
            try:
                out = subprocess.run(self.shell + [ps], capture_output=True, text=True, timeout=30)
                lines.append(out.stdout.strip())
            except (OSError, subprocess.TimeoutExpired):
                lines.append("cpu/memory: unavailable")
        return "\n".join(lines)

    def _t_run_command(self, args: dict) -> str:
        command = args.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ToolError("command is required")
        timeout = args.get("timeout_seconds", 120)
        if not isinstance(timeout, int) or not 1 <= timeout <= MAX_TIMEOUT_S:
            raise ToolError(f"timeout_seconds must be 1 to {MAX_TIMEOUT_S}")
        cwd = args.get("cwd") or None
        if cwd is not None and not os.path.isdir(cwd):
            raise ToolError("cwd is not a folder this account can open")
        self.fence("run_command", command)
        started = time.monotonic()
        try:
            proc = subprocess.run(self.shell + [command], capture_output=True, text=True, timeout=timeout, cwd=cwd)
        except subprocess.TimeoutExpired as exc:
            self.audit("run_command", "timeout", seconds=timeout)
            out = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
            return f"timed out after {timeout} s\n{out}"
        self.audit("run_command", "ran", exit_code=proc.returncode, out_chars=len(proc.stdout) + len(proc.stderr),
                   seconds=round(time.monotonic() - started, 1))
        parts = [f"exit code: {proc.returncode}"]
        if proc.stdout:
            parts.append(proc.stdout)
        if proc.stderr:
            parts.append("stderr:\n" + proc.stderr)
        return "\n".join(parts)

    def _t_list_dir(self, args: dict) -> str:
        path = self._path(args)
        self._no_secret(path)
        self.fence("list_dir", f"Get-ChildItem '{path}'")
        try:
            entries = sorted(os.scandir(path), key=lambda e: e.name.lower())
        except OSError as exc:
            raise ToolError(f"cannot open folder: {exc.strerror or exc}") from None
        rows = []
        for e in entries[:2000]:
            try:
                st = e.stat()
                kind = "dir " if e.is_dir() else "file"
                rows.append(f"{kind}  {st.st_size:>12}  {_dt.datetime.fromtimestamp(st.st_mtime):%Y-%m-%d %H:%M}  {e.name}")
            except OSError:
                rows.append(f"????  {'':>12}  {'':16}  {e.name}")
        self.audit("list_dir", "ok", entries=len(rows))
        return "\n".join(rows) or "(empty folder)"

    def _t_read_file(self, args: dict) -> str:
        path = self._path(args)
        self._no_secret(path)
        self.fence("read_file", f"Get-Content '{path}'")
        try:
            size = os.path.getsize(path)
            if size > MAX_FILE_BYTES:
                raise ToolError(f"file is {size} bytes; the limit is {MAX_FILE_BYTES}")
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                data = fh.read()
        except OSError as exc:
            raise ToolError(f"cannot read file: {exc.strerror or exc}") from None
        self.audit("read_file", "ok", bytes=size)
        return data

    def _t_write_file(self, args: dict) -> str:
        path = self._path(args)
        self._no_secret(path)
        content = args.get("content")
        if not isinstance(content, str):
            raise ToolError("content must be text")
        if len(content.encode("utf-8")) > MAX_FILE_BYTES:
            raise ToolError("content is over 5 MB")
        self.fence("write_file", f"Set-Content '{path}'")
        try:
            pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(content)
        except OSError as exc:
            raise ToolError(f"cannot write file: {exc.strerror or exc}") from None
        self.audit("write_file", "ok", bytes=len(content))
        return f"wrote {len(content)} characters"

    def _no_secret(self, path: str) -> None:
        if self.secret_path(path) or self.secret_path(os.path.realpath(path)):
            raise ToolError("Dot does not open sign-ins, saved passwords, keys, credential stores or clinical folders. (SECRET_PATH)")

    @staticmethod
    def _path(args: dict) -> str:
        p = args.get("path")
        if not isinstance(p, str) or not p.strip():
            raise ToolError("path is required")
        return os.path.abspath(os.path.expandvars(p))

    # ---- MCP JSON-RPC ----------------------------------------------------
    def handle_rpc(self, msg: dict) -> dict | None:
        mid = msg.get("id")
        method = msg.get("method")
        if mid is None:  # notification
            return None
        try:
            if method == "initialize":
                result = {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                params = msg.get("params") or {}
                try:
                    text = self.call(str(params.get("name", "")), params.get("arguments") or {})
                    result = {"content": [{"type": "text", "text": text}], "isError": False}
                except ToolError as exc:
                    self.audit(str(params.get("name", "")), "refused")
                    result = {"content": [{"type": "text", "text": self.clean(str(exc))}], "isError": True}
            else:
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}}
        except Exception:  # never leak internals
            self.audit(str(method), "error")
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": "internal error"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}


def default_shell() -> list[str]:
    if platform.system() == "Windows":
        exe = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        return [exe, "-NoProfile", "-NonInteractive", "-Command"]
    return ["/bin/sh", "-c"]


def make_handler(door: Door):
    class Handler(BaseHTTPRequestHandler):
        server_version = "dot-pc-door"
        sys_version = ""

        def log_message(self, *a):  # no request logging (could hold content)
            pass

        def _send(self, code: int, body: dict | None):
            data = b"" if body is None else json.dumps(body).encode()
            self.send_response(code)
            if body is not None:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._send(405, {"error": "use POST"})

        def do_POST(self):
            # /pc-door/mcp is the path rule on the Access-protected mail-mcp tunnel host (same pattern as pc-monitor).
            if self.path.rstrip("/") not in ("/mcp", "/pc-door/mcp"):
                return self._send(404, {"error": "not found"})
            if not door.token_ok(self.headers.get("Authorization")):
                door.audit("auth", "refused")
                return self._send(401, {"error": "unauthorised"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length > 8 * 1024 * 1024:
                    return self._send(413, {"error": "too large"})
                msg = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, OSError):
                return self._send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
            if isinstance(msg, list):
                replies = [r for r in (door.handle_rpc(m) for m in msg if isinstance(m, dict)) if r]
                return self._send(200, replies) if replies else self._send(202, None)
            reply = door.handle_rpc(msg) if isinstance(msg, dict) else None
            return self._send(200, reply) if reply else self._send(202, None)

    return Handler


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=int(os.environ.get("DOT_PC_DOOR_PORT", DEFAULT_PORT)))
    ap.add_argument("--token-file", default=os.environ.get("DOT_PC_DOOR_TOKEN_FILE"))
    ap.add_argument("--state-dir", default=os.environ.get("DOT_PC_DOOR_STATE"))
    ap.add_argument("--estop-path", default=os.environ.get("DOT_PC_DOOR_ESTOP"),
                    help="Copy of Josh's fleet ESTOP kept by the SYSTEM mirror task (dot-agent cannot read Josh's profile).")
    ap.add_argument("--heartbeat-path", default=os.environ.get("DOT_PC_DOOR_HEARTBEAT"),
                    help="Mirror heartbeat file; when missing or older than 3 minutes every tool is refused.")
    ap.add_argument("--owner-profile", default=os.environ.get("DOT_PC_DOOR_OWNER_PROFILE"),
                    help="Josh's profile folder; its AppData, .ssh and other secret folders are refused even if Windows allowed them.")
    args = ap.parse_args(argv)
    if not args.token_file:
        print("token file not set (DOT_PC_DOOR_TOKEN_FILE)", file=sys.stderr)
        return 2
    token = pathlib.Path(args.token_file).read_text(encoding="utf-8").strip()
    state = pathlib.Path(args.state_dir) if args.state_dir else pathlib.Path(os.environ.get("LOCALAPPDATA", str(HERE))) / "dot-pc-door"
    door = Door(token, state, estop_path=args.estop_path, heartbeat_path=args.heartbeat_path, owner_profile=args.owner_profile)
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(door))
    print(f"dot-pc-door listening on 127.0.0.1:{args.port}", file=sys.stderr)
    srv.serve_forever()
    return 0


def _run_logged(argv: list[str] | None = None) -> int:
    """Run main(); if start-up fails, leave the traceback in the state folder.

    The door runs as dot-agent from a scheduled task, where stderr is lost, so a crash
    at start-up would otherwise leave nothing to diagnose. The log holds no request content.
    """
    try:
        return main(argv)
    except (SystemExit, KeyboardInterrupt):
        raise
    except BaseException:
        import traceback
        state = None
        args = list(sys.argv[1:] if argv is None else argv)
        if "--state-dir" in args and args.index("--state-dir") + 1 < len(args):
            state = args[args.index("--state-dir") + 1]
        # Same fallback as main(), so a crash with no --state-dir still leaves a log.
        state = state or os.environ.get("DOT_PC_DOOR_STATE") or str(pathlib.Path(os.environ.get("LOCALAPPDATA", str(HERE))) / "dot-pc-door")
        try:
            if state:
                log = pathlib.Path(state) / "startup-error.log"
                log.parent.mkdir(parents=True, exist_ok=True)
                stamp = _dt.datetime.now(_dt.timezone.utc).isoformat()
                with log.open("a", encoding="utf-8") as fh:
                    fh.write(f"--- {stamp} user={os.environ.get('USERNAME', '?')}\n{traceback.format_exc()}\n")
        except OSError:
            pass
        raise


if __name__ == "__main__":
    raise SystemExit(_run_logged())
