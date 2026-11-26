"""Print only the current Windows Codex conversation's locally verified privacy mode."""
import json
import os
import queue
import re
import subprocess
import threading
import time
from pathlib import Path

THREAD_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
PRIVATE_FLAGS = ("CODEX_EPHEMERAL", "CODEX_TEMPORARY", "TEMPORARY_CHAT", "INCOGNITO", "PRIVATE_MODE", "SUPERMEMORY_DISABLED")
DESKTOP_PATH = re.compile(
    r"[A-Z]:\\Program Files\\WindowsApps\\OpenAI\.Codex_[^\\]+\\app\\resources\\codex\.exe",
    re.I,
)


def metadata_mode(thread, expected_id):
    if not isinstance(thread, dict) or thread.get("id") != expected_id:
        return "unknown"
    ephemeral = thread.get("ephemeral")
    if ephemeral is True:
        return "private"
    # Only an explicit negative flag from the exact native thread establishes persistence.
    return "regular" if ephemeral is False and thread.get("turns") == [] else "unknown"


def desktop_executable():
    result = subprocess.run(
        [
            "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
            "(Get-CimInstance Win32_Process -Filter \"name='codex.exe'\").ExecutablePath | Sort-Object -Unique",
        ],
        capture_output=True, text=True, errors="replace", timeout=6, check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    candidates = [p for p in result.stdout.splitlines() if DESKTOP_PATH.fullmatch(p) and Path(p).is_file()]
    return candidates[0] if len(candidates) == 1 else None


def read_native_thread(executable, thread_id):
    with subprocess.Popen(
        [executable, "app-server", "--listen", "stdio://"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
    ) as process:
        events = queue.Queue()

        def read_lines():
            for line in process.stdout:
                events.put(line)
            events.put(None)

        threading.Thread(target=read_lines, daemon=True).start()
        deadline = time.monotonic() + 12

        def send(message):
            process.stdin.write(json.dumps(message) + "\n")
            process.stdin.flush()

        def response(request_id):
            while time.monotonic() < deadline:
                line = events.get(timeout=max(0.01, deadline - time.monotonic()))
                if line is None:
                    break
                event = json.loads(line)
                if event.get("id") == request_id:
                    return event.get("result")
            return None

        try:
            send({"id": 1, "method": "initialize", "params": {
                "clientInfo": {"name": "remember_session_mode", "version": "1"},
            }})
            if response(1) is None:
                return None
            send({"method": "initialized"})
            send({"id": 2, "method": "thread/read", "params": {
                "threadId": thread_id, "includeTurns": False,
            }})
            read_back = response(2)
            return read_back.get("thread") if isinstance(read_back, dict) else None
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def session_mode():
    if any(os.environ.get(name, "").strip().lower() not in ("", "0", "false", "no") for name in PRIVATE_FLAGS):
        return "private"
    thread_id = os.environ.get("CODEX_THREAD_ID", "")
    if os.name != "nt" or not THREAD_ID.fullmatch(thread_id):
        return "unknown"
    try:
        executable = desktop_executable()
        return metadata_mode(read_native_thread(executable, thread_id), thread_id) if executable else "unknown"
    except (OSError, ValueError, subprocess.SubprocessError, queue.Empty):
        return "unknown"


if __name__ == "__main__":
    print(session_mode())
