"""Tells josh once when protected_sweep.py stops finishing. Dot's commands keep running meanwhile.

Runs every 15 minutes in josh's own account, because the alert route lives there. The sweep writes its heartbeat only after
a complete pass, so an old heartbeat covers a sweep that stopped, failed or could not lock something. The first old reading
is only noted: after sleep or a restart the sweep needs a few minutes to catch up. notify-josh.ps1 holds the alert in quiet
hours. One alert is sent per fault; a fresh heartbeat ends the fault.
"""
from __future__ import annotations

import argparse
import os
import pathlib
import subprocess
import sys
import time

SWEEP_MAX_AGE_S = 45 * 60  # the sweep runs every 15 minutes; two missed runs are tolerated
CONFIRM_S = 20 * 60  # two old readings further apart than this had a gap, such as sleep, between them
MESSAGE = ("AMBER: Dot's private-folder check has not finished in the last 45 minutes. Dot's commands still run, and private "
           "folders made since then may not be locked. Its Windows task is 'Dot PC Door Protected Sweep'.")


def _age(path: pathlib.Path, now: float) -> float | None:
    try:
        return now - path.stat().st_mtime
    except FileNotFoundError:
        return None


def notify(script: pathlib.Path, run=subprocess.run) -> bool:
    if not script.is_file():
        return False
    try:
        return run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script), MESSAGE],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def check(heartbeat: pathlib.Path, state: pathlib.Path, send, now=time.time) -> str:
    """One look. `state` holds "seen" after a first old reading and "sent" once josh has been told."""
    current = now()
    age = _age(heartbeat, current)
    if age is not None and -60 <= age <= SWEEP_MAX_AGE_S:
        state.unlink(missing_ok=True)
        return "ok"
    noted = _age(state, current)
    if noted is not None and state.read_text(encoding="ascii", errors="replace") == "sent":
        return "already sent"
    if noted is not None and 0 <= noted <= CONFIRM_S and send():
        state.write_text("sent", encoding="ascii")
        return "sent"
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text("seen", encoding="ascii")
    os.utime(state, (current, current))
    return "seen"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--heartbeat", type=pathlib.Path, required=True)
    ap.add_argument("--state", type=pathlib.Path, required=True)
    ap.add_argument("--notify", type=pathlib.Path, required=True, help="notify-josh.ps1")
    args = ap.parse_args(argv)
    check(args.heartbeat, args.state, lambda: notify(args.notify))
    return 0


if __name__ == "__main__":
    sys.exit(main())
