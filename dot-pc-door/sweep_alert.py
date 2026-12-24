"""Tells josh once when protected_sweep.py stops finishing. Dot's commands keep running meanwhile.

Runs every 15 minutes in josh's own account, because the alert route lives there. The sweep writes its heartbeat only after
a complete pass, so an old heartbeat covers a sweep that stopped, failed or could not lock something. The first old reading
is only noted: after sleep or a restart the sweep needs a few minutes to catch up. notify-josh.ps1 holds the alert in quiet
hours. One alert is sent per fault; a sweep that finishes ends the fault, even if no look happened in between. Something that
stays impossible to lock is one long fault, so if the sweep then also stops, there is no second alert.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import time

SWEEP_MAX_AGE_S = 45 * 60  # the sweep runs every 15 minutes; two missed runs are tolerated
CONFIRM_S = 35 * 60  # looks are 15 minutes apart, one may be missed; a longer gap means sleep or a restart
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
        done = run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Json", MESSAGE],
                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        receipt = json.loads(done.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False
    # The same receipt scripts/estate_self_heal.py asks for: saved to the alerts folder, or held for later.
    return (done.returncode == 0 and isinstance(receipt, dict) and receipt.get("ok") is True
            and (bool(receipt.get("file")) or receipt.get("queued") is True))


def _note(state: pathlib.Path, word: str, current: float) -> str:
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(word, encoding="ascii")
    os.utime(state, (current, current))
    return word


def check(heartbeat: pathlib.Path, state: pathlib.Path, send, now=time.time) -> str:
    """One look. `state` holds "seen" after a first old reading and "sent" once josh has been told."""
    current = now()
    age = _age(heartbeat, current)
    if age is not None and -60 <= age <= SWEEP_MAX_AGE_S:
        state.unlink(missing_ok=True)
        return "ok"
    noted = _age(state, current)
    if noted is not None and state.read_text(encoding="ascii", errors="replace") == "sent":
        if age is None or age < 0 or age >= noted:
            return "already sent"
        noted = None  # a sweep finished after that alert, so this is a new fault
    if noted is not None and 0 <= noted <= CONFIRM_S and send():
        return _note(state, "sent", current)
    return _note(state, "seen", current)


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
