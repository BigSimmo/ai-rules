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

pc-local (PC-LOCAL-DESIGN.md, build step 1): the same code also runs as a second instance, `owner`
(127.0.0.1:8751, Josh's account, local agents only), chosen with --mode / PC_LOCAL_MODE. Per-agent
tokens with profiles (Full, Everyday, Read-only) live as SHA-256 digests in state/tokens.json. Every
tool call is refused while the local or cloud ESTOP is set, unreadable or unreachable.

Zero third-party dependencies. MCP over streamable HTTP, JSON responses only.
"""
from __future__ import annotations

import argparse
import ctypes
import datetime as _dt
import hashlib
import hmac
import json
import os
import pathlib
import platform
import fnmatch
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
# Installed copies keep the shared guards beside server.py; the repo keeps them one level up.
for _p in (REPO_ROOT, HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import hardstops  # noqa: E402  (shared vital fence)
import patient_filter  # noqa: E402  (shared patient filter)
import protected_names  # noqa: E402  (names Dot never opens; shared with protected_sweep.py)


class _WindowsFileTime(ctypes.Structure):
    _fields_ = (("low", ctypes.c_uint32), ("high", ctypes.c_uint32))


class _ProcessorPerformance(ctypes.Structure):
    # SYSTEM_PROCESSOR_PERFORMANCE_INFORMATION. One row per logical processor, every group.
    # Stride is 48 bytes: five 8-byte times, then a 4-byte interrupt count, then padding.
    _fields_ = (
        ("idle", ctypes.c_uint64),
        ("kernel", ctypes.c_uint64),
        ("user", ctypes.c_uint64),
        ("dpc", ctypes.c_uint64),
        ("interrupt_time", ctypes.c_uint64),
        ("interrupt_count", ctypes.c_uint32),
        ("_pad", ctypes.c_uint32),
    )


class _WindowsMemoryStatus(ctypes.Structure):
    # MEMORYSTATUSEX. Two DWORDs, then seven DWORDLONGs. 64 bytes, no padding.
    _fields_ = (
        ("length", ctypes.c_uint32),
        ("load", ctypes.c_uint32),
        ("total", ctypes.c_uint64),
        ("available", ctypes.c_uint64),
        ("page_total", ctypes.c_uint64),
        ("page_available", ctypes.c_uint64),
        ("virtual_total", ctypes.c_uint64),
        ("virtual_available", ctypes.c_uint64),
        ("extended_available", ctypes.c_uint64),
    )


_WINDOWS_STATUS_FIELDS = ("uptime hours", "cpu load %", "memory free GB")
_CPU_SAMPLE_SECONDS = 0.12
_CPU_ROLLING_SAMPLES = 5
_METRIC_TIMEOUT_SECONDS = 1.0
_MAX_METRIC_TIMEOUT_SECONDS = 2.0
_MAX_LOGICAL_PROCESSORS = 4096
_SYSTEM_PROCESSOR_PERFORMANCE = 8
_STATUS_INFO_LENGTH_MISMATCH = 0xC0000004
_WINDOWS_STATUS_REASONS = frozenset({
    "native API unavailable",
    "native metric failed",
    "invalid sample",
    "timed out",
    "already running",
})
_cpu_samples: deque[float] = deque(maxlen=_CPU_ROLLING_SAMPLES)
_cpu_samples_lock = threading.Lock()
_WINERROR_REASON = re.compile(r"native metric failed, winerror [1-9][0-9]{0,9}\Z")
_metric_slots = {field: threading.Lock() for field in _WINDOWS_STATUS_FIELDS}


class _MetricUnavailable(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _valid_sample_window(value: object) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and 0 < value <= 0.25


def _timeout_seconds(sample: float = 0.0) -> float:
    extra = _METRIC_TIMEOUT_SECONDS
    if isinstance(extra, bool) or not isinstance(extra, (int, float)) or not 0 < extra <= _MAX_METRIC_TIMEOUT_SECONDS:
        extra = 1.0
    window = 0.0
    if not isinstance(sample, bool) and isinstance(sample, (int, float)) and sample > 0:
        window = min(float(sample), 0.25)
    return min(window + float(extra), _MAX_METRIC_TIMEOUT_SECONDS)


def _windows_unavailable(field: str, reason: str) -> str:
    if reason not in _WINDOWS_STATUS_REASONS and _WINERROR_REASON.fullmatch(reason or "") is None:
        reason = "native metric failed"
    return f"{field}: unavailable ({reason})"


def _set_last_error(code: int = 0) -> None:
    # set_last_error is Windows-only. Offline tests and non-Windows imports still run the probes.
    setter = getattr(ctypes, "set_last_error", None)
    if setter is not None:
        setter(code)


def _winerror_reason() -> str:
    getter = getattr(ctypes, "get_last_error", None)
    if getter is None:
        return "native metric failed"
    try:
        code = int(getter())
    except (TypeError, ValueError, OverflowError):
        return "native metric failed"
    if 0 < code <= 0xFFFFFFFF:
        return f"native metric failed, winerror {code}"
    return "native metric failed"


def _remember_cpu(percent: float) -> float:
    """Keep the last few samples. The first call returns that sample with no extra wait."""
    with _cpu_samples_lock:
        _cpu_samples.append(percent)
        return sum(_cpu_samples) / len(_cpu_samples)


def _percent_from_totals(start: tuple[int, int, int], end: tuple[int, int, int]) -> float:
    idle, kernel, user = [current - previous for previous, current in zip(start, end)]
    total = kernel + user  # Windows kernel time includes idle time.
    if not 0 <= idle <= total or kernel < 0 or user < 0 or not total:
        raise _MetricUnavailable("invalid sample")
    return 100 * (total - idle) / total


def _read_processor_totals(fn, count: int) -> tuple[int, int, int, int]:
    size = ctypes.sizeof(_ProcessorPerformance)
    while True:
        buf = (_ProcessorPerformance * count)()
        needed = ctypes.c_uint32(0)
        _set_last_error(0)
        status = int(fn(
            _SYSTEM_PROCESSOR_PERFORMANCE,
            ctypes.byref(buf),
            ctypes.sizeof(buf),
            ctypes.byref(needed),
        )) & 0xFFFFFFFF
        if status == _STATUS_INFO_LENGTH_MISMATCH:
            requested = int(needed.value) // size
            grown = max(count * 2, (requested + 1) if requested else count * 2)
            if grown <= count or grown > _MAX_LOGICAL_PROCESSORS:
                raise _MetricUnavailable("native metric failed")
            count = grown
            continue
        if status != 0:
            raise _MetricUnavailable(_winerror_reason())
        nbytes = int(needed.value)
        if nbytes <= 0 or nbytes % size != 0 or nbytes > ctypes.sizeof(buf):
            raise _MetricUnavailable("invalid sample")
        idle = kernel = user = 0
        for row in buf[: nbytes // size]:
            idle += int(row.idle)
            kernel += int(row.kernel)
            user += int(row.user)
        return idle, kernel, user, count


def _all_processor_reader():
    """One reader for every logical processor, or None when that API is not there."""
    try:
        ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
        fn = ntdll.NtQuerySystemInformation
        fn.argtypes = [
            ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
        ]
        fn.restype = ctypes.c_uint32
    except (AttributeError, OSError, TypeError):
        return None
    state = {"count": 64}

    def read() -> tuple[int, int, int]:
        idle, kernel, user, state["count"] = _read_processor_totals(fn, state["count"])
        return idle, kernel, user

    return read


def _group_count(api) -> int:
    fn = api.GetActiveProcessorGroupCount
    fn.argtypes = []
    fn.restype = ctypes.c_uint16
    _set_last_error(0)
    return int(fn())


def _system_times_reader(api):
    fn = api.GetSystemTimes
    fn.argtypes = [ctypes.POINTER(_WindowsFileTime)] * 3
    fn.restype = ctypes.c_int

    def read() -> tuple[int, int, int]:
        counts = [_WindowsFileTime() for _ in range(3)]
        _set_last_error(0)
        if not fn(*(ctypes.byref(entry) for entry in counts)):
            raise _MetricUnavailable(_winerror_reason())
        return tuple((entry.high << 32) | entry.low for entry in counts)

    return read


def _bounded_metric(field: str, probe, timeout: float):
    """Run one counter on its own thread so a stuck call cannot block the others."""
    slot = _metric_slots[field]
    if not slot.acquire(blocking=False):
        raise _MetricUnavailable("already running")
    box: dict = {}

    def run() -> None:
        try:
            box["value"] = probe()
        except Exception as exc:
            box["error"] = exc
        finally:
            slot.release()

    worker = threading.Thread(target=run, name="pc-door-metric", daemon=True)
    try:
        worker.start()
    except Exception:
        slot.release()
        raise
    worker.join(timeout)
    if worker.is_alive():
        raise TimeoutError
    if "error" in box:
        raise box["error"]
    if "value" not in box:
        raise _MetricUnavailable("native metric failed")
    return box["value"]


def _collect_windows_status() -> list[str]:
    try:
        api = ctypes.WinDLL("kernel32", use_last_error=True)
    except Exception:
        return [_windows_unavailable(field, "native API unavailable") for field in _WINDOWS_STATUS_FIELDS]

    def call(fn):
        _set_last_error(0)
        return fn()

    def tick():
        fn = api.GetTickCount64
        fn.argtypes = []
        fn.restype = ctypes.c_uint64
        raw = call(fn)
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw < 0:
            raise _MetricUnavailable("invalid sample")
        return f"{float(raw) / 3_600_000:.1f}"

    def memory():
        fn = api.GlobalMemoryStatusEx
        fn.argtypes = [ctypes.POINTER(_WindowsMemoryStatus)]
        fn.restype = ctypes.c_int
        data = _WindowsMemoryStatus()
        data.length = ctypes.sizeof(data)
        _set_last_error(0)
        if not fn(ctypes.byref(data)):
            raise _MetricUnavailable(_winerror_reason())
        if not 0 <= data.available <= data.total or not data.total:
            raise _MetricUnavailable("invalid sample")
        gib = 1024 ** 3
        return f"{data.available / gib:.1f} of {data.total / gib:.1f}"

    def cpu():
        if not _valid_sample_window(_CPU_SAMPLE_SECONDS):
            raise _MetricUnavailable("native metric failed")
        reader = _all_processor_reader()
        start = None
        if reader is not None:
            try:
                start = reader()
            except _MetricUnavailable:
                reader = None
                start = None
        if reader is None:
            # GetSystemTimes is only the whole machine when there is one processor group.
            try:
                one_group = _group_count(api) == 1
            except (AttributeError, OSError, TypeError, ValueError, OverflowError):
                one_group = False
            if not one_group:
                raise _MetricUnavailable("native metric failed")
            reader = _system_times_reader(api)
            start = reader()
        time.sleep(_CPU_SAMPLE_SECONDS)
        end = reader()
        return f"{_remember_cpu(_percent_from_totals(start, end)):.1f}"

    cpu_window = _CPU_SAMPLE_SECONDS if _valid_sample_window(_CPU_SAMPLE_SECONDS) else 0.0
    probes = (
        ("uptime hours", tick, _timeout_seconds()),
        ("cpu load %", cpu, _timeout_seconds(cpu_window)),
        ("memory free GB", memory, _timeout_seconds()),
    )
    lines = []
    for field, probe, timeout in probes:
        try:
            value = _bounded_metric(field, probe, timeout)
            if not isinstance(value, str) or not value.strip() or "\n" in value or "\r" in value:
                raise _MetricUnavailable("invalid sample")
            lines.append(f"{field}: {value}")
        except AssertionError:
            raise
        except TimeoutError:
            lines.append(_windows_unavailable(field, "timed out"))
        except _MetricUnavailable as exc:
            lines.append(_windows_unavailable(field, exc.reason))
        except Exception:
            lines.append(_windows_unavailable(field, "native metric failed"))
    return lines


def _windows_status_lines() -> list[str]:
    """Uptime, CPU and free memory from Windows, one line each.

    CPU is the average of the last few 0.12s samples, across every processor
    group. The first call returns that one sample. Each metric stands alone.
    No PowerShell, WMI or shell. The text is a fixed reason, never an exception message.
    """
    try:
        lines = _collect_windows_status()
    except AssertionError:
        raise
    except Exception:
        lines = []
    if len(lines) != len(_WINDOWS_STATUS_FIELDS):
        return [_windows_unavailable(field, "native metric failed") for field in _WINDOWS_STATUS_FIELDS]
    return lines



SERVER_NAME = "dot-pc-door"
SERVER_VERSION = "1.0.0"
PROTOCOL_VERSION = "2025-06-18"
DEFAULT_PORT = 8750
OWNER_SERVER_NAME = "pc-local-owner"
OWNER_PORT = 8751
MODES = ("dot", "owner")
ESTOP_CLOUD_CACHE_S = 10
APPROVAL_TTL_S = 15 * 60
MAX_PENDING_APPROVALS = 50
MAX_APPROVAL_TRIES = 5
MAX_SEARCH_RESULTS = 200
MAX_SEARCH_VISITS = 20_000
MAX_SEARCH_FILE_BYTES = 1024 * 1024

# Design section 3: guard and rule files, cloud CLI credential folders and browser profiles are refused for every
# profile. (The other protected patterns above are reused as they are.)
GUARD_PATH_RE = re.compile(
    r"(?i)[\\/](?:hardstops\.[^\\/\s'\"]*|pc-shell-gate\.[^\\/\s'\"]*|rules\.json)(?=$|[\s'\"])"
    r"|[\\/](?:shared-guard-adapter\.mjs|guard-tripwire\.ps1|(?:global-rules|hard-lines|core|working-rules)\.md)(?=$|[\s'\"])"
    r"|[\\/](?:admin-broker|dot-pc-door)(?=$|[\\/\s'\"])"
    r"|[\\/]ai-rules[\\/](?:hooks|\.claude|\.githooks)(?:[\\/]|$)"
    r"|[\\/]\.(?:aws|azure|wrangler|cloudflared|agentvault)(?:[\\/]|$)"
    r"|[\\/]appdata[\\/]local[\\/][^\\/]+[\\/]user data(?:[\\/]|$)"
)

PROFILES = ("Full", "Everyday", "Read-only")
# Profiles each instance accepts (design table).
INSTANCE_PROFILES = {"dot": ("Everyday", "Read-only"), "owner": ("Full", "Read-only")}
PROFILE_TOOLS = {
    "Full": ("pc_status", "run_command", "list_dir", "read_file", "write_file", "search_files", "process_list",
             "process_stop", "open_app", "screenshot", "approve"),
    "Everyday": ("pc_status", "run_command", "list_dir", "read_file", "write_file"),
    "Read-only": ("pc_status", "list_dir", "read_file", "search_files"),
}

# Commands that wait for Josh's one-time approval code (design section 6, Full profile). Recursive deletes always
# wait: the "outside work folders" exemption is not built, because a text match cannot prove where a path lands.
# BEST-EFFORT ONLY: a regex over command text cannot stop obfuscation (variables, encoded commands, aliases, scripts).
# That is why run_command on the owner instance stays off until a stronger gate exists.
DESTRUCTIVE_COMMAND_RE = re.compile(
    r"(?i)\brm\s+(?:-[a-z]*r[a-z]*|--recursive)\b"
    r"|\b(?:remove-item|ri|rm|del|erase|rd|rmdir)\b[^;|&\n]*(?:\s-r(?:e(?:c(?:u(?:r(?:s(?:e)?)?)?)?)?)?(?=[\s:=;|&)]|$)|\s/s\b)"
    r"|\]::Delete\("
    r"|\breg(?:\.exe)?\s+(?:add|delete|import|copy|restore|load)\b"
    r"|\b(?:set|new|remove|clear)-itemproperty\b[^;|&\n]*\b(?:hk(?:lm|cu|cr|u|cc)|registry)\b"
    r"|\bhk(?:lm|cu|cr|u|cc):"
    r"|\bsc(?:\.exe)?\s+(?:create|config|delete|stop|failure)\b"
    r"|\b(?:new|set|remove|stop|restart)-service\b|\bpnputil\b|\bbcdedit\b|\bdism\b"
    r"|\bnet(?:\.exe)?\s+(?:user|localgroup|stop)\b|\b(?:new|set|remove|disable|enable)-localuser\b"
    r"|\b(?:add|remove)-localgroupmember\b"
    r"|\bnetsh\b[^;|&\n]*\b(?:advfirewall|firewall)\b|\b(?:new|set|remove|disable|enable)-netfirewall\w*"
)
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
# A web address is not a folder on this PC. file: is left out, because that one is, and so is any address with ".." in it.
WEB_ADDRESS_RE = re.compile(r"(?i)(?<![^\s\"'=,;|&<>(){}])(?:https?|ssh|git|ftps?|wss?)://[^\s\"'`|;&<>(){}\[\],]*")
# Only where an argument starts. Any other "./" is left to the stricter check, which reads what follows as a root path.
RELATIVE_PATH_RE = re.compile(r"""(?:(["'])(\.{1,2}[\\/].*?)\1|(?<![^\s"'=,;|&<>(){}])(\.{1,2}[\\/][^\s"'|;&<>()]*))""")
PATH_END_RE = re.compile(r"""[\s"'`,;|&<>(){}=$]""")
CHANGE_FOLDER_RE = re.compile(r"""(?i)(?:^|[;&|({\r\n])\s*(?:cd|chdir|sl|pushd|Set-Location|Push-Location)\s+"""
                              r"""(?:(?:-Path|-LiteralPath|/d)\s+)?(?:(["'])(.+?)\1|([^\s"'|;&<>()]+))""")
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
    {
        "name": "search_files",
        "description": "Find files under a folder by name pattern (e.g. *.md), optionally containing some text. Protected folders are skipped.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Folder to search under."},
                "name": {"type": "string", "description": "File name pattern, e.g. *.txt (default *)."},
                "text": {"type": "string", "description": "Only files containing this text (optional)."},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "process_list",
        "description": "List processes this door started that are still running. all=true adds the system process list.",
        "inputSchema": {"type": "object", "properties": {"all": {"type": "boolean"}}, "additionalProperties": False},
    },
    {
        "name": "process_stop",
        "description": "Stop a process this door itself started (by pid). Any other pid is refused.",
        "inputSchema": {"type": "object", "properties": {"pid": {"type": "integer"}}, "required": ["pid"], "additionalProperties": False},
    },
    {
        "name": "open_app",
        "description": "Open an application (not enabled in this build).",
        "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}}, "additionalProperties": False},
    },
    {
        "name": "screenshot",
        "description": "Take a screenshot (not enabled in this build).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "approve",
        "description": "Run a command that returned needs_approval, using the one-time code Josh gives you. The door never shows the code to the agent.",
        "inputSchema": {
            "type": "object",
            "properties": {"request_id": {"type": "string"}, "code": {"type": "string"}},
            "required": ["request_id", "code"],
            "additionalProperties": False,
        },
    },
]
TOOL_DEFS = {t["name"]: t for t in TOOLS}


class ToolError(Exception):
    pass


class CommandTimedOut(ToolError):
    """The process was started. Its side effects may already have occurred."""


class StopUnconfirmed(ToolError):
    """_kill_tree() ran, but the process had not exited when checked."""


_startup_stage = threading.local()


def _proc_start_token(pid: int) -> str | None:
    """A value that changes if the pid is reused: the process start time. None when it cannot be read."""
    try:
        if sys.platform.startswith("linux"):
            stat = pathlib.Path(f"/proc/{pid}/stat").read_text()
            return stat.rsplit(")", 1)[1].split()[19]
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.windll.kernel32
            k32.OpenProcess.restype = wintypes.HANDLE
            h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return None
            try:
                c, e, k, u = (wintypes.FILETIME() for _ in range(4))
                if not k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
                    return None
                return str((c.dwHighDateTime << 32) | c.dwLowDateTime)
            finally:
                k32.CloseHandle(h)
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=10).stdout.strip()
        return out or None
    except (OSError, IndexError, ValueError, subprocess.TimeoutExpired, AttributeError):
        return None


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=20)
            proc.kill()
    except (OSError, subprocess.TimeoutExpired):
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None  # never follow a redirect with the bearer attached


def _http_get_no_redirect(url: str, bearer: str) -> tuple[int, bytes]:
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {bearer}", "Accept": "application/json", "User-Agent": "josh-dot-pc-door/1.0"})
    try:
        with opener.open(req, timeout=3) as r:
            return r.status, r.read(65536)
    except urllib.error.HTTPError as e:
        return e.code, b""


class Door:
    def __init__(self, token: str | None, state_dir: pathlib.Path, shell: list[str] | None = None, estop_path: str | None = None,
                 heartbeat_path: str | None = None, owner_profile: str | None = None, *, mode: str = "dot",
                 tokens_path: pathlib.Path | None = None, owner_run_command: bool = False,
                 edge_hub_url: str | None = None, edge_hub_token: str | None = None, cloud_fetch=None, clock=time.time,
                 clinical_roots: list[str] | None = None,
                 work_roots: list[str] | None = None):
        if mode not in MODES:
            raise ValueError("mode must be dot or owner")
        if mode == "owner" and token is not None:
            raise ValueError("the owner instance uses tokens.json only (no single shared token)")
        if token is not None and len(token) < 32:  # '' counts as too short; None means tokens.json only
            raise ValueError("door token missing or too short")
        self.mode = mode
        self._token_digest = hashlib.sha256(token.encode()).digest() if token is not None else None
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.tokens_path = pathlib.Path(tokens_path) if tokens_path else state_dir / "tokens.json"
        self.audit_path = state_dir / "audit.jsonl"
        self.approvals_dir = state_dir / "approvals"
        # The door's own files: state dir, the server's folder and the tokens file's folder are never readable or writable.
        self._protected_roots = sorted({os.path.normcase(os.path.realpath(str(p))) for p in (state_dir, HERE, self.tokens_path.parent, self.approvals_dir)})
        # Clinical folders by what they really are, not what they are called (I60, JOSA-953 d): each configured root is
        # kept as its resolved real path AND its filesystem identity, so a renamed, linked or junctioned folder is still refused.
        self._clinical_roots = [self._clinical_root_entry(r) for r in (clinical_roots or []) if str(r).strip()]
        self._audit_error: str | None = None
        self._audit_probe(first=True)
        self.shell = shell or default_shell()
        self.estop_path = estop_path
        self.heartbeat_path = heartbeat_path
        self.work_roots = [str(r) for r in (work_roots or []) if str(r).strip()]
        self.owner_profile = os.path.normcase(os.path.abspath(owner_profile)) if owner_profile else None
        self.owner_run_command = bool(owner_run_command)
        self.clock = clock
        self.edge_hub_url = (edge_hub_url or "").rstrip("/") or None
        self.edge_hub_token = edge_hub_token or None
        if self.edge_hub_url:
            u = urllib.parse.urlparse(self.edge_hub_url)
            if u.scheme != "https" and not (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost")):
                raise ValueError("EDGE_HUB_URL must be https (the bearer must not travel in clear)")
        self._cloud_fetch = cloud_fetch or _http_get_no_redirect
        self._cloud_cache: tuple[float, str | None] | None = None
        self._ctx = threading.local()
        self._lock = threading.Lock()
        self._children: dict[int, dict] = {}
        self._approvals: dict[str, dict] = {}
        # What a request with no token record is treated as: the original single-token door was Everyday.
        self.default_principal = {"name": "legacy-token", "profile": "Everyday"} if mode == "dot" else None

    @property
    def server_name(self) -> str:
        return SERVER_NAME if self.mode == "dot" else OWNER_SERVER_NAME

    # ---- secrets fence (second wall; Windows ACLs are the first) ----------
    def _under_protected(self, norm: str) -> bool:
        for root in self._protected_roots:
            if norm == root or norm.startswith(root.rstrip("\\/") + os.sep):
                return True
        return False

    @staticmethod
    def _file_id(path: str) -> tuple[int, int] | None:
        try:
            st = os.stat(path)
        except FileNotFoundError:
            return None
        if not st.st_ino:
            raise OSError("filesystem identity unavailable")
        return st.st_dev, st.st_ino

    @classmethod
    def _clinical_root_entry(cls, root: str) -> tuple[str, tuple[int, int]]:
        real = os.path.realpath(str(root))
        try:
            identity = cls._file_id(real)
        except OSError as exc:
            raise ValueError("cannot establish clinical root filesystem identity") from exc
        if identity is None:
            raise ValueError("cannot establish clinical root filesystem identity")
        return os.path.normcase(real), identity

    def _under_clinical_root(self, path: str) -> bool:
        """True when `path`, once resolved, is a configured clinical root or inside one, by real path or by folder identity.

        Fails closed: if this check itself errors, the path is treated as clinical."""
        if not self._clinical_roots:
            return False
        try:
            real = os.path.normcase(os.path.realpath(path))
            ids = {fid for _, fid in self._clinical_roots}
            for root, _ in self._clinical_roots:
                if real == root or real.startswith(root.rstrip("\\/") + os.sep):
                    return True
            cur = real
            while True:  # a renamed or re-linked root keeps its identity; check every existing ancestor
                fid = self._file_id(cur)
                if fid and fid in ids:
                    return True
                parent = os.path.dirname(cur)
                if parent == cur:
                    return False
                cur = parent
        except Exception:
            return True

    def secret_path(self, path: str) -> bool:
        for candidate in (os.path.abspath(path), os.path.realpath(path)):
            if self._secret_norm(os.path.normcase(candidate)):
                return True
            if self.mode == "dot" and protected_names.protected_path(candidate, self.work_roots):
                return True
        return self._under_clinical_root(path)

    def _secret_norm(self, norm: str) -> bool:
        if self._under_protected(norm):
            return True
        if SECRET_FILE_RE.search(norm) or SECRET_DIR_RE.search(norm) or CLINICAL_PATH_RE.search(norm) or GUARD_PATH_RE.search(norm):
            return True
        if self.owner_profile:
            prefix = self.owner_profile.rstrip("\\/") + os.sep
            if norm.startswith(prefix):
                first = norm[len(prefix):].replace("\\", "/").split("/", 1)[0].lower()
                if first in PROFILE_NEVER:
                    return True
        return False

    @staticmethod
    def _after_first_path(found: re.Match) -> str:
        """What is left once the first path is taken out. A quoted command can hold more, so the stricter check reads it."""
        quote = found.group(1) or ""
        end = PATH_END_RE.search(found.group(0), len(quote))
        return quote + " " + (found.group(0)[end.start():] if end else "")

    def _named_paths(self, command: str, cwd: str | None) -> list[str]:
        """Paths written in `command`. One that starts with ./ or ../ is read from the folder the command works in."""
        text = WEB_ADDRESS_RE.sub(lambda found: found.group(0) if ".." in found.group(0) else " ", command)
        named, starts = [], set()
        base, moves = cwd or os.getcwd(), list(CHANGE_FOLDER_RE.finditer(text))
        for found in RELATIVE_PATH_RE.finditer(text):
            while moves and moves[0].end() <= found.start():
                move = moves.pop(0)
                base = os.path.join(base, move.group(2) or move.group(3))
            whole = found.group(2) or found.group(3)
            starts.add(found.start(2 if found.group(2) else 3) + len(whole) - len(whole.lstrip(".")))
            # A quoted command can end in "cd ../..", which would cancel out the path before it, so shorter readings count too.
            ends = {whole, PATH_END_RE.split(whole, 1)[0], re.split(r"""[\s"'|;&<>()]""", whole, maxsplit=1)[0]}
            named += [os.path.join(base, end) for end in ends]
        rest = RELATIVE_PATH_RE.sub(self._after_first_path, text)
        # `text` as well as `rest`, because a full path can have "./" further along, and `rest` then holds only part of it.
        root = re.compile(r"(?<![\w\"'])(?:[A-Za-z]:[\\/]|\\[\\/]|/)[^\s\"'|;&<>()]*")
        named += [found.group(0) for found in root.finditer(text) if found.start() not in starts]
        named += root.findall(rest)
        for source in (text, rest):
            named += [quoted for _, quoted in re.findall(r"""(["'])([A-Za-z]:[\\/].*?|\\\\.*?|\\/.*?|/.*?)\1""", source)]
        return named

    def secret_command(self, command: str, cwd: str | None = None) -> bool:
        if (SECRET_COMMAND_RE.search(command) or SECRET_DIR_RE.search(command) or CLINICAL_PATH_RE.search(command)
                or GUARD_PATH_RE.search(command)):
            return True
        if re.search(r"(?i)\bid_(?:rsa|ed25519|ecdsa|dsa)\b|\.(?:kdbx|pfx|p12|ppk|opvault)\b", command):
            return True
        if self.mode == "dot":
            # Best effort on the text; the Deny that protected_sweep.py keeps on these folders is the real wall.
            if any(protected_names.protected_path(path, self.work_roots) for path in self._named_paths(command, cwd)):
                return True
        if self._clinical_roots:
            for tok in re.findall(r"[A-Za-z]:[\\/][^\s\"'|;&<>]*|(?<![\w.])/[^\s\"'|;&<>]+|(?<![\w])\.{0,2}[\\/][^\s\"'|;&<>]+", command):
                if self._under_clinical_root(tok):
                    return True
            # Folder names with spaces ("Consult Notes"): quoted strings, and every whitespace-joined prefix of a path-like start.
            for m in re.finditer(r"""["']([^"'\r\n]+)["']""", command):
                if self._under_clinical_root(m.group(1)):
                    return True
            for m in re.finditer(r"(?:[A-Za-z]:[\\/]|(?<![\w.])/|(?<![\w])\.{0,2}[\\/])", command):
                words = re.split(r"\s+", command[m.start():].replace('"', ' ').replace("'", ' ').strip())[:10]
                for n in range(1, len(words) + 1):
                    if self._under_clinical_root(" ".join(words[:n])):
                        return True
        if self.owner_profile:
            low = command.lower().replace("/", "\\")
            root = self.owner_profile.lower().replace("/", "\\").rstrip("\\")
            for name in PROFILE_NEVER:
                if f"{root}\\{name}" in low:
                    return True
        return False

    # ---- auth / switches -------------------------------------------------
    def _load_tokens(self) -> list[dict]:
        try:
            data = json.loads(self.tokens_path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            return []  # unreadable or corrupt map: no token from it is valid (fail closed)
        if isinstance(data, dict):
            data = data.get("tokens")
        return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []

    def _expiry_ts(self, value) -> float | None:
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str) and value.strip():
            text = value.strip()
            if text.endswith(("Z", "z")):
                text = text[:-1] + "+00:00"
            try:
                when = _dt.datetime.fromisoformat(text)
            except ValueError:
                return None
            if when.tzinfo is None:
                when = when.replace(tzinfo=_dt.timezone.utc)
            return when.timestamp()
        return None

    def check_token(self, header: str | None) -> tuple[dict | None, str]:
        """Return (principal, reason). principal is {name, profile}; reason is 'ok' or why it was refused."""
        if not header or not header.startswith("Bearer "):
            return None, "no_bearer"
        presented = hashlib.sha256(header[7:].strip().encode()).digest()
        presented_hex = presented.hex().encode()
        matched = None
        # Compare against every entry (no early exit) so timing does not reveal which entry was close.
        for entry in self._load_tokens():
            digest = entry.get("sha256")
            if isinstance(digest, str) and len(digest) == 64 and hmac.compare_digest(presented_hex, digest.lower().encode("ascii", "replace")):
                matched = matched or entry
        if matched is not None:
            exp = self._expiry_ts(matched.get("expires"))
            profile = matched.get("profile")
            name = matched.get("name")
            if exp is None or exp <= self.clock():
                return None, "expired"
            if profile not in PROFILES:
                return None, "bad_profile"
            if not isinstance(name, str) or not name.strip():
                return None, "bad_entry"
            if profile == "Full" and self.mode == "dot":
                return None, "full_on_dot"
            marked = matched.get("instance", "dot")
            if marked not in MODES or marked != self.mode:
                return None, "wrong_instance"
            if profile not in INSTANCE_PROFILES[self.mode]:
                return None, "profile_not_accepted"
            return {"name": name.strip()[:64], "profile": profile}, "ok"
        if self._token_digest is not None and hmac.compare_digest(presented, self._token_digest):
            return dict(self.default_principal), "ok"
        return None, "unknown"

    def authenticate(self, header: str | None) -> dict | None:
        return self.check_token(header)[0]

    def token_ok(self, header: str | None) -> bool:
        return self.authenticate(header) is not None

    def disabled(self) -> bool:
        return (HERE / "DISABLED").exists() or (self.state_dir / "DISABLED").exists()

    # ---- audit (content-free) ----------------------------------------------
    def audit(self, tool: str, outcome: str, **fields) -> None:
        rec = {"ts": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"), "tool": tool, "outcome": outcome,
               "instance": self.mode}
        rec.update({k: v for k, v in fields.items()
                    if isinstance(v, (int, float, bool)) or (k in ("code", "agent", "profile", "reason") and isinstance(v, str))})
        try:
            with self.audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
            self._audit_error = None
        except OSError as exc:
            # Loud, not silent (I60): say so on stderr and shut the door until the log can be written again (gate()).
            self._audit_error = exc.strerror or type(exc).__name__
            print(f"dot-pc-door: AUDIT LOG CANNOT BE WRITTEN ({self._audit_error}); the door stays shut until it can", file=sys.stderr)

    def _audit_probe(self, first: bool = False) -> None:
        try:
            with self.audit_path.open("a", encoding="utf-8"):
                pass
            self._audit_error = None
        except OSError as exc:
            self._audit_error = exc.strerror or type(exc).__name__
            if first:
                raise ValueError(f"audit log cannot be written ({self._audit_error}): {self.audit_path}") from None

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

    def cloud_estop_refusal(self) -> str | None:
        """None when the cloud ESTOP is configured and clear (or not configured); else why every tool is refused."""
        if not self.edge_hub_url:
            return None
        now = self.clock()
        cached = self._cloud_cache
        if cached and 0 <= now - cached[0] < ESTOP_CLOUD_CACHE_S:
            return cached[1]
        verdict: str | None
        cacheable = True
        try:
            if not self.edge_hub_token:
                raise OSError("no bearer configured")
            status, body = self._cloud_fetch(self.edge_hub_url + "/api/estop", self.edge_hub_token)
            if status != 200:
                raise OSError(f"status {status}")
            data = json.loads(body.decode("utf-8-sig") if isinstance(body, (bytes, bytearray)) else body)
            # Edge Hub GET /api/estop answers {ok, stopped, corrupt, expired, reason, ...}.
            obj = data if isinstance(data, dict) else {}
            active = obj.get("stopped")
            if obj.get("ok") is not True or obj.get("corrupt") is True or not isinstance(active, bool):
                verdict = "The cloud emergency stop record is unreadable, so the door stays shut. (CLOUD_ESTOP_CORRUPT)"
                cacheable = False
            elif active:
                verdict = "The cloud emergency stop is set. (CLOUD_ESTOP_ACTIVE)"
            else:
                verdict = None
                # A clear verdict is cached for the dot instance only; the owner instance asks every time.
                cacheable = self.mode == "dot"
        except (OSError, ValueError, urllib.error.URLError, UnicodeDecodeError):
            verdict = "The cloud emergency stop cannot be reached, so the door stays shut. (CLOUD_ESTOP_UNREACHABLE)"
            cacheable = False  # never cache unreachable
        self._cloud_cache = (now, verdict) if cacheable else None
        return verdict

    def gate(self) -> None:
        """Runs before every tool call. Any doubt about an ESTOP refuses everything (no read-only grace)."""
        if self._audit_error is not None:
            self._audit_probe()
            if self._audit_error is not None:
                raise ToolError(f"The door's audit log cannot be written ({self._audit_error}), so it stays shut until it can. (AUDIT_LOG_FAILED)")
        if self.disabled():
            raise ToolError("The Dot PC door is switched off on this PC.")
        if not self.mirror_fresh():
            raise ToolError("The emergency-stop mirror is not running, so the door stays shut until it is. (ESTOP_MIRROR_STALE)")
        try:
            local = hardstops.check_estop(self.estop_path if self.estop_path else hardstops.default_estop_path())
        except Exception:
            local = {"blocked": True, "reason": "BLOCKED: ESTOP unreadable or corrupt (fail-closed)"}
        if local.get("blocked"):
            raise ToolError(f"{local.get('reason', 'BLOCKED: ESTOP')} (ESTOP_ACTIVE)")
        refusal = self.cloud_estop_refusal()
        if refusal:
            raise ToolError(refusal)

    def fence(self, tool: str, command: str = "", action: str = "", cwd: str | None = None) -> None:
        if not self.mirror_fresh():
            raise ToolError("The emergency-stop mirror is not running, so the door stays shut until it is. (ESTOP_MIRROR_STALE)")
        if command and self.secret_command(command, cwd):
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

    # ---- profiles ----------------------------------------------------------
    def run_command_enabled(self) -> bool:
        return self.mode == "dot" or self.owner_run_command

    def tool_names(self, principal: dict | None) -> list[str]:
        if not principal:
            return []
        names = list(PROFILE_TOOLS.get(principal.get("profile"), ()))
        if not self.run_command_enabled():
            names = [n for n in names if n not in ("run_command", "approve")]
        if self.mode != "owner":  # process control, app and screen tools exist on the owner instance only
            names = [n for n in names if n not in ("process_list", "process_stop", "open_app", "screenshot", "approve")]
        return names

    def tool_list(self, principal: dict | None) -> list[dict]:
        return [TOOL_DEFS[n] for n in self.tool_names(principal)]

    # ---- tools -----------------------------------------------------------
    def call(self, name: str, args: dict, principal: dict | None = None) -> str:
        principal = principal or self.default_principal
        agent = principal["name"] if principal else "none"
        profile = principal["profile"] if principal else "none"
        started = time.monotonic()
        outcome = "refused"
        self._ctx.principal = principal
        try:
            self.gate()
            if not principal:
                raise ToolError("no access profile for this caller")
            if not isinstance(args, dict):
                raise ToolError("arguments must be an object")
            handler = getattr(self, f"_t_{name}", None) if name in TOOL_DEFS else None
            if handler is None:
                raise ToolError(f"unknown tool: {name}")
            if name not in self.tool_names(principal):
                raise ToolError(f"{name} is not available to the {profile} profile on this door. (TOOL_NOT_ALLOWED)")
            text = self.clean(handler(args))
            outcome = "ok"
            return text
        except CommandTimedOut:
            outcome = "timeout"
            raise
        except StopUnconfirmed:
            outcome = "unconfirmed"
            raise
        finally:
            self._ctx.principal = None
            self.audit(name if name in TOOL_DEFS else "unknown", outcome, agent=agent, profile=profile,
                       ms=int((time.monotonic() - started) * 1000))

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
            try:
                lines.extend(_windows_status_lines())
            except Exception:
                lines.extend(
                    _windows_unavailable(field, "native metric failed") for field in _WINDOWS_STATUS_FIELDS
                )
        return "\n".join(lines)

    def _principal(self) -> dict:
        return getattr(self._ctx, "principal", None) or {"name": "unknown", "profile": "Read-only"}

    def _t_run_command(self, args: dict) -> str:
        if not self.run_command_enabled():
            raise ToolError("run_command is switched off on the owner instance. (RUN_COMMAND_OFF)")
        command = args.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ToolError("command is required")
        timeout = args.get("timeout_seconds", 120)
        if not isinstance(timeout, int) or isinstance(timeout, bool) or not 1 <= timeout <= MAX_TIMEOUT_S:
            raise ToolError(f"timeout_seconds must be 1 to {MAX_TIMEOUT_S}")
        cwd = args.get("cwd") or None
        if cwd is not None and not os.path.isdir(cwd):
            raise ToolError("cwd is not a folder this account can open")
        if cwd is not None and self.secret_path(cwd):
            raise ToolError("Dot does not open sign-ins, saved passwords, keys, credential stores or clinical folders. (SECRET_PATH)")
        self.fence("run_command", command, cwd=cwd)
        if self.mode == "owner" and DESTRUCTIVE_COMMAND_RE.search(command):
            return self._request_approval(command, cwd, timeout)
        return self._run_now(command, cwd, timeout)

    def _run_now(self, command: str, cwd: str | None, timeout: int) -> str:
        started = time.monotonic()
        popen_kw = {"start_new_session": True} if os.name == "posix" else {}
        if os.name == "nt" and self.mode == "dot":
            # A scheduled listener can run BelowNormal and starve PowerShell during startup.
            popen_kw["creationflags"] = subprocess.NORMAL_PRIORITY_CLASS
        try:
            proc = subprocess.Popen(
                self.shell + [command], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, cwd=cwd, **popen_kw,
            )
        except OSError as exc:
            raise ToolError(f"cannot start command: {exc.strerror or exc}") from None
        with self._lock:
            # A prior timeout may have left a live child. Reap tracking only after exit.
            for pid, child in list(self._children.items()):
                if child["proc"].poll() is not None:
                    del self._children[pid]
            self._children[proc.pid] = {"proc": proc, "start": _proc_start_token(proc.pid), "since": time.time()}
        try:
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired as first_exc:
                _kill_tree(proc)
                # An escaped descendant can keep a pipe open after the shell exits.
                stdout: str | bytes = ""
                try:
                    stdout, _ = proc.communicate(timeout=2)
                except subprocess.TimeoutExpired as exc:
                    # CPython on Windows leaves TimeoutExpired.stdout empty even
                    # when the stdout reader finished and only stderr is held.
                    # Its reader appends one complete string. Never read the pipe
                    # concurrently or wait for the other reader here.
                    captured = getattr(proc, "_stdout_buff", None)
                    stdout = (
                        exc.stdout
                        or (captured[0] if isinstance(captured, list) and captured else "")
                        or first_exc.stdout
                    )
                except (UnicodeError, OSError):
                    captured = getattr(proc, "_stdout_buff", None)
                    stdout = first_exc.stdout or (captured[0] if isinstance(captured, list) and captured else "")
                if isinstance(stdout, bytes):
                    stdout = stdout.decode(getattr(proc.stdout, "encoding", None) or "utf-8", errors="replace")
                # The process was started, so report an error and never retry automatically.
                raise CommandTimedOut(
                    f"timed out after {timeout} s. Check the outcome before retrying.\n{stdout or ''}"
                ) from None
        finally:
            with self._lock:
                rec = self._children.get(proc.pid)
                if rec and rec["proc"] is proc and proc.poll() is not None:
                    del self._children[proc.pid]
        self.audit("run_command", "ran", exit_code=proc.returncode, out_chars=len(stdout) + len(stderr),
                   seconds=round(time.monotonic() - started, 1))
        parts = [f"exit code: {proc.returncode}"]
        if stdout:
            parts.append(stdout)
        if stderr:
            parts.append("stderr:\n" + stderr)
        return "\n".join(parts)

    # ---- needs_approval: single-use code that only Josh sees ----------------------
    @staticmethod
    def _code_digest(request_id: str, code: str) -> str:
        return hashlib.sha256(f"{request_id}:{code}".encode()).hexdigest()

    def _purge_approvals(self) -> None:
        now = self.clock()
        for rid in [r for r, rec in self._approvals.items() if rec["expires"] <= now]:
            self._drop_approval(rid)

    def _drop_approval(self, rid: str) -> None:
        self._approvals.pop(rid, None)
        for suffix in (".txt", ".json"):
            try:
                (self.approvals_dir / f"{rid}{suffix}").unlink()
            except OSError:
                pass

    def _request_approval(self, command: str, cwd: str | None, timeout: int) -> str:
        with self._lock:
            self._purge_approvals()
            if len(self._approvals) >= MAX_PENDING_APPROVALS:
                raise ToolError("too many approval requests are waiting; ask Josh to clear them. (APPROVAL_QUEUE_FULL)")
            rid = secrets.token_hex(6)
            code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
            expires = self.clock() + APPROVAL_TTL_S
            who = self._principal()["name"]
            self._approvals[rid] = {"digest": self._code_digest(rid, code), "expires": expires, "tries": 0,
                                    "agent": who, "command": command, "cwd": cwd, "timeout": timeout}
            try:
                self.approvals_dir.mkdir(parents=True, exist_ok=True)
                note = self.approvals_dir / f"{rid}.txt"
                note.write_text(
                    f"Approval request {rid} from agent '{who}' (expires in 15 minutes).\n"
                    f"To approve, give the agent this code in chat: {code}\n"
                    f"Command it wants to run:\n{command[:1000]}\n", encoding="utf-8")
                try:
                    os.chmod(note, 0o600)
                except OSError:
                    pass
                # Digest only: even this record cannot be used to approve.
                (self.approvals_dir / f"{rid}.json").write_text(
                    json.dumps({"id": rid, "agent": who, "sha256": self._approvals[rid]["digest"], "expires": expires}), encoding="utf-8")
            except OSError:
                self._approvals.pop(rid, None)
                raise ToolError("cannot record the approval request, so the command was not run. (APPROVAL_UNAVAILABLE)") from None
        self.audit("run_command", "needs_approval")
        return (f"needs_approval: this command changes the PC in a way that waits for Josh. Request id: {rid}. "
                f"Josh finds the one-time code in the approvals folder on this PC and gives it to you; "
                f"then call approve with request_id and code. It expires in 15 minutes and works once.")

    def _t_approve(self, args: dict) -> str:
        rid, code = args.get("request_id"), args.get("code")
        if not isinstance(rid, str) or not isinstance(code, str) or not rid or not code:
            raise ToolError("request_id and code are required")
        with self._lock:
            self._purge_approvals()
            rec = self._approvals.get(rid)
            if rec is None:
                raise ToolError("unknown or expired approval request. (APPROVAL_INVALID)")
            if rec["agent"] != self._principal()["name"]:
                raise ToolError("unknown or expired approval request. (APPROVAL_INVALID)")
            rec["tries"] += 1
            if not hmac.compare_digest(self._code_digest(rid, code.strip().upper()), rec["digest"]):
                if rec["tries"] >= MAX_APPROVAL_TRIES:
                    self._drop_approval(rid)
                raise ToolError("wrong approval code. (APPROVAL_INVALID)")
            self._drop_approval(rid)  # single use
        self.fence("run_command", rec["command"], cwd=rec["cwd"])
        self.audit("run_command", "approved")
        return self._run_now(rec["command"], rec["cwd"], rec["timeout"])

    # ---- search / processes / stubs -----------------------------------------------
    def _t_search_files(self, args: dict) -> str:
        root = self._path(args)
        self._no_secret(root)
        pattern = args.get("name") or "*"
        text = args.get("text")
        if not isinstance(pattern, str) or (text is not None and (not isinstance(text, str) or not text)):
            raise ToolError("name and text must be non-empty text")
        if not os.path.isdir(root):
            raise ToolError("path is not a folder this account can open")
        self.fence("search_files", f"Get-ChildItem '{root}'")
        needle = text.lower() if text else None
        hits, visited, cut = [], 0, False
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))
                                 and not self.secret_path(os.path.join(dirpath, d)))
            for fn in sorted(filenames):
                visited += 1
                full = os.path.join(dirpath, fn)
                if visited > MAX_SEARCH_VISITS or len(hits) >= MAX_SEARCH_RESULTS:
                    cut = True
                    break
                if os.path.islink(full) or not fnmatch.fnmatch(fn.lower(), pattern.lower()) or self.secret_path(full):
                    continue
                if needle is not None:
                    try:
                        if os.path.getsize(full) > MAX_SEARCH_FILE_BYTES:
                            continue
                        with open(full, "r", encoding="utf-8", errors="replace") as fh:
                            if needle not in fh.read().lower():
                                continue
                    except OSError:
                        continue
                hits.append(full)
            if cut:
                break
        self.audit("search_files", "ok", matches=len(hits), visited=visited)
        out = "\n".join(hits) or "(no matches)"
        return out + ("\n[search stopped at its limit]" if cut else "")

    def _t_process_list(self, args: dict) -> str:
        with self._lock:
            rows = [(pid, rec) for pid, rec in self._children.items() if rec["proc"].poll() is None]
        lines = [f"{pid}  started {_dt.datetime.fromtimestamp(rec['since']):%H:%M:%S}  (started by this door)" for pid, rec in sorted(rows)]
        if args.get("all") is True:
            cmd = ["tasklist", "/FO", "CSV", "/NH"] if platform.system() == "Windows" else ["ps", "-eo", "pid,etime,comm"]
            try:
                out = subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout.strip()
            except (OSError, subprocess.TimeoutExpired):
                out = "(system process list unavailable)"
            lines.append("system processes:\n" + out)
        return "\n".join(lines) or "(this door has no running processes of its own)"

    def _t_process_stop(self, args: dict) -> str:
        pid = args.get("pid")
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
            raise ToolError("pid must be a positive integer")
        with self._lock:
            rec = self._children.get(pid)
            if rec is None or rec["start"] is None:
                raise ToolError("that process was not started by this door, so it will not be stopped. (NOT_DOOR_PROCESS)")
            proc = rec["proc"]
            if proc.poll() is not None:
                self._children.pop(pid, None)
                raise ToolError("that process has already finished.")
            if rec.get("stopping"):
                raise ToolError("a stop is already in progress for that process. Check process_list before retrying.")
            expected_start = rec["start"]
            rec["stopping"] = True
        exited = False
        try:
            if _proc_start_token(pid) != expected_start:  # pid reused by another process
                raise ToolError("that process was not started by this door, so it will not be stopped. (NOT_DOOR_PROCESS)")
            if proc.poll() is not None:
                exited = True
                raise ToolError("that process has already finished.")
            _kill_tree(proc)
            exited = proc.poll() is not None
            if not exited:
                raise StopUnconfirmed("Process termination not confirmed. Check process_list before retrying.")
        finally:
            with self._lock:
                rec["stopping"] = False
                if exited and self._children.get(pid) is rec:
                    self._children.pop(pid, None)
        self.audit("process_stop", "stopped")
        return f"stopped process {pid}"

    def _t_open_app(self, args: dict) -> str:
        raise ToolError("open_app is not enabled in this build. (NOT_ENABLED)")

    def _t_screenshot(self, args: dict) -> str:
        raise ToolError("screenshot is not enabled in this build. (NOT_ENABLED)")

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
    def handle_rpc(self, msg: dict, principal: dict | None = None) -> dict | None:
        mid = msg.get("id")
        method = msg.get("method")
        if mid is None:  # notification
            return None
        try:
            if method == "initialize":
                result = {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": self.server_name, "version": SERVER_VERSION},
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.tool_list(principal or self.default_principal)}
            elif method == "tools/call":
                params = msg.get("params") or {}
                try:
                    text = self.call(str(params.get("name", "")), params.get("arguments") or {}, principal)
                    result = {"content": [{"type": "text", "text": text}], "isError": False}
                except ToolError as exc:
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
        server_version = "pc-local"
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

        def _owner_request_ok(self) -> bool:
            """Owner instance: only a Host of 127.0.0.1:<port> / localhost:<port>, and never an Origin header
            (a web page in a browser, including via DNS rebinding, cannot reach it)."""
            if door.mode != "owner":
                return True
            port = self.server.server_address[1]
            host = (self.headers.get("Host") or "").strip().lower()
            if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                door.audit("request", "refused", reason="host")
                self._send(403, {"error": "forbidden"})
                return False
            if self.headers.get("Origin") is not None:
                door.audit("request", "refused", reason="origin")
                self._send(403, {"error": "forbidden"})
                return False
            return True

        def do_GET(self):
            if not self._owner_request_ok():
                return
            self._send(405, {"error": "use POST"})

        def do_POST(self):
            if not self._owner_request_ok():
                return
            # /pc-door/mcp is the path rule on the Access-protected mail-mcp tunnel host (same pattern as pc-monitor).
            if self.path.rstrip("/") not in ("/mcp", "/pc-door/mcp"):
                return self._send(404, {"error": "not found"})
            principal, why = door.check_token(self.headers.get("Authorization"))
            if principal is None:
                door.audit("auth", "refused", reason=why)
                return self._send(401, {"error": "unauthorised"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length > 8 * 1024 * 1024:
                    return self._send(413, {"error": "too large"})
                msg = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, OSError):
                return self._send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
            if isinstance(msg, list):
                replies = [r for r in (door.handle_rpc(m, principal) for m in msg if isinstance(m, dict)) if r]
                return self._send(200, replies) if replies else self._send(202, None)
            reply = door.handle_rpc(msg, principal) if isinstance(msg, dict) else None
            return self._send(200, reply) if reply else self._send(202, None)

    return Handler


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--mode", choices=MODES, default=os.environ.get("PC_LOCAL_MODE", "dot"),
                    help="dot: today's Dot door (port 8750). owner: pc-local owner instance (127.0.0.1:8751, tokens.json only).")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--token-file", default=os.environ.get("DOT_PC_DOOR_TOKEN_FILE"))
    ap.add_argument("--state-dir", default=os.environ.get("DOT_PC_DOOR_STATE"))
    ap.add_argument("--estop-path", default=os.environ.get("DOT_PC_DOOR_ESTOP"),
                    help="Copy of Josh's fleet ESTOP kept by the SYSTEM mirror task (dot-agent cannot read Josh's profile).")
    ap.add_argument("--heartbeat-path", default=os.environ.get("DOT_PC_DOOR_HEARTBEAT"),
                    help="Mirror heartbeat file; when missing or older than 3 minutes every tool is refused.")
    ap.add_argument("--owner-profile", default=os.environ.get("DOT_PC_DOOR_OWNER_PROFILE"),
                    help="Josh's profile folder; its AppData, .ssh and other secret folders are refused even if Windows allowed them.")
    ap.add_argument("--work-root", action="append", default=[],
                    help="A work folder that holds Git checkouts; code names inside a checkout there are not treated as private.")
    ap.add_argument("--edge-hub-url", default=os.environ.get("EDGE_HUB_URL"),
                    help="Edge Hub base URL for the cloud ESTOP check (GET /api/estop).")
    ap.add_argument("--edge-hub-token-file", default=os.environ.get("EDGE_HUB_TOKEN_FILE"),
                    help="File holding the Edge Hub bearer (kept out of the task command line).")
    ap.add_argument("--clinical-root", action="append", default=None,
                    help="A clinical folder (by real path; repeat or use DOT_PC_DOOR_CLINICAL_ROOTS, ';'-separated). It is refused under any name or link.")
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = _build_parser()
    args = ap.parse_args(argv)
    _startup_stage.parsed = True
    clinical_roots = args.clinical_root or [r for r in os.environ.get("DOT_PC_DOOR_CLINICAL_ROOTS", "").split(";") if r.strip()]
    edge_token = os.environ.get("EDGE_HUB_TOKEN")
    if args.edge_hub_token_file:
        edge_token = pathlib.Path(args.edge_hub_token_file).read_text(encoding="utf-8").strip()
    owner = args.mode == "owner"
    port = args.port if args.port is not None else (OWNER_PORT if owner else int(os.environ.get("DOT_PC_DOOR_PORT", DEFAULT_PORT)))
    folder = "pc-local-owner" if owner else "dot-pc-door"
    state = pathlib.Path(args.state_dir) if args.state_dir else pathlib.Path(os.environ.get("LOCALAPPDATA", str(HERE))) / folder
    token = None
    if args.token_file:
        token = pathlib.Path(args.token_file).read_text(encoding="utf-8").strip()
    if owner and token is not None:
        print("the owner instance uses state/tokens.json only; drop --token-file", file=sys.stderr)
        return 2
    if owner and (not args.edge_hub_url or not args.owner_profile):
        print("the owner instance needs --edge-hub-url (cloud ESTOP is mandatory) and --owner-profile", file=sys.stderr)
        return 2
    if token is None and not (state / "tokens.json").exists():
        print("no token: set DOT_PC_DOOR_TOKEN_FILE or create tokens.json in the state folder", file=sys.stderr)
        return 2
    door = Door(token, state, estop_path=args.estop_path, heartbeat_path=args.heartbeat_path, owner_profile=args.owner_profile,
                mode=args.mode, owner_run_command=os.environ.get("PC_LOCAL_OWNER_RUN_COMMAND") == "1",
                edge_hub_url=args.edge_hub_url, edge_hub_token=edge_token, clinical_roots=clinical_roots,
                work_roots=args.work_root)
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(door))
    print(f"{door.server_name} listening on 127.0.0.1:{port}", file=sys.stderr)
    srv.serve_forever()
    return 0


def _startup_failure(argv: list[str] | None, reason: str) -> None:
    # Scheduled tasks can lose stderr. Never record argument values or exception text.
    args = list(sys.argv[1:] if argv is None else argv)
    parser = _build_parser()
    long_opts = {opt for opt in parser._option_string_actions if opt.startswith("--")}
    value_opts = {opt for opt, act in parser._option_string_actions.items() if opt.startswith("--") and act.nargs != 0}
    # Match argparse option scanning: stop at --, skip values of value-taking flags,
    # resolve unique long-option prefixes, and keep the last occurrence.
    parsed: dict[str, str] = {}
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            break
        if arg.startswith("--") and len(arg) > 2:
            opt, sep, val = arg.partition("=")
            if len(opt) > 2:
                resolved = opt if opt in long_opts else None
                if resolved is None:
                    matches = [candidate for candidate in long_opts if candidate.startswith(opt)]
                    if len(matches) == 1:
                        resolved = matches[0]
                if resolved in value_opts:
                    if sep:
                        parsed[resolved] = val
                        i += 1
                        continue
                    if i + 1 < len(args):
                        parsed[resolved] = args[i + 1]
                        i += 2
                        continue
                    break
        i += 1

    mode = parsed.get("--mode", os.environ.get("PC_LOCAL_MODE", "dot"))
    folder = "pc-local-owner" if mode == "owner" else "dot-pc-door"
    state = parsed.get("--state-dir", os.environ.get("DOT_PC_DOOR_STATE"))
    root = pathlib.Path(state) if state else pathlib.Path(os.environ.get("LOCALAPPDATA", str(HERE))) / folder
    try:
        root.mkdir(parents=True, exist_ok=True)
        with (root / "startup-error.log").open("a", encoding="utf-8") as fh:
            fh.write(f"{_dt.datetime.now(_dt.timezone.utc).isoformat()} {reason}\n")
    except (OSError, ValueError):
        pass


def _run_logged(argv: list[str] | None = None) -> int:
    """Keep scheduled startup failures observable without logging private arguments."""
    _startup_stage.parsed = False
    try:
        code = main(argv)
    except SystemExit as exc:
        if exc.code:
            if getattr(_startup_stage, "parsed", False):
                reason = (f"startup exited (exit {exc.code})" if type(exc.code) is int
                          else "startup exited (SystemExit)")
            else:
                reason = "argument parsing failed"
            _startup_failure(argv, reason)
        raise
    except Exception as exc:
        _startup_failure(argv, f"startup exception: {type(exc).__name__}")
        raise
    finally:
        _startup_stage.parsed = False
    if code:
        _startup_failure(argv, f"configuration rejected (exit {code})")
    return code


if __name__ == "__main__":
    raise SystemExit(_run_logged())
