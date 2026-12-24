"""Keep private folders closed to Dot at any depth. Runs as SYSTEM every 15 minutes.

The door's name check cannot see what a recursive command reads, so Windows itself has to refuse. The installer locks
matching folders once; this finds the ones that are deeper, or made later, and adds the same Deny for dot-agent.
It only ever adds a Deny for that one account. It never opens a file, and never changes anyone else's access.

Code is left alone only when Git already tracks it, in a checkout inside one of Dot's work folders. A private folder
dropped into a checkout is not tracked, so it is locked, and an empty `.git` folder earns nothing. In a tracked folder
with a private name, every untracked item is locked too.

The heartbeat is written only after a complete sweep. If any part could not be read or locked, the heartbeat goes
stale and the door stops running commands.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import protected_names  # noqa: E402

SID_RE = re.compile(r"S-1-5-21(?:-\d+){4}\Z")
SKIP_AT_DRIVE_ROOT = {"windows", "users", "programdata", "program files", "program files (x86)", "$recycle.bin",
                      "system volume information", "recovery", "$winreagent", "config.msi"}
SKIP_PACKAGES = {"node_modules", "site-packages"}  # installed code; its folder names mean nothing
SKIP_IN_CHECKOUT = {".git", ".venv", "venv"}
REAPPLY_S = 24 * 3600  # also repairs files moved into a locked folder, which keep their old permissions


def _long(path: str) -> str:
    """Windows refuses paths over 260 characters unless they carry this prefix."""
    if os.name != "nt" or len(path) < 240 or path.startswith("\\\\"):
        return path
    return "\\\\?\\" + path


def _is_link(entry) -> bool:
    return entry.is_symlink() or bool(getattr(entry, "is_junction", lambda: False)())


def _identity(path: str) -> str:
    st = os.stat(_long(path), follow_symlinks=False)
    return f"{st.st_dev}:{st.st_ino}"


def find_protected(roots, work_roots=(), drive_roots=()):
    """Return (matches, unreadable). matches is [(path, is_dir)]; nothing inside a match is visited."""
    matches, unreadable, seen = [], [], set()
    drives = {protected_names._norm(root) for root in drive_roots}
    # Each folder carries its checkout as (root, tracked names), or None outside one; whether a folder at or above it has
    # a private name; and whether it is itself a private-named checkout, whose own list then decides what stays open.
    stack = [(os.path.abspath(root), None, False, False) for root in (*drive_roots, *roots)]
    while stack:
        folder, code, named, own = stack.pop()
        norm = protected_names._norm(folder)
        if norm in seen:
            continue
        seen.add(norm)
        try:
            with os.scandir(_long(folder)) as it:
                entries = list(it)
        except (FileNotFoundError, NotADirectoryError):
            continue  # gone, so there is nothing for Dot to read either
        except OSError:
            unreadable.append(folder)
            continue
        # A `.git` inside a private-named folder earns nothing: only the checkout around it counts there.
        if (own or not named) and _new_checkout(folder, work_roots):
            code = (folder, protected_names.tracked_paths(folder))
        for entry in entries:
            name, path = entry.name, os.path.join(folder, entry.name)
            try:
                if _is_link(entry):
                    continue
                is_dir = entry.is_dir(follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError:
                unreadable.append(path)
                continue
            if is_dir and norm in drives and name.lower() in SKIP_AT_DRIVE_ROOT:
                continue
            if is_dir and (name.lower() in SKIP_PACKAGES or (code and name.lower() in SKIP_IN_CHECKOUT
                                                             and not (named and not own and name.lower() == ".git"))):
                continue
            if own and name.lower() == ".git":
                continue
            by_name = protected_names.protected_name(name)
            private = by_name or named or (not is_dir and protected_names.key_file(name))
            rel = os.path.relpath(path, code[0]).replace(os.sep, "/").lower() if private and code else ""
            if rel:
                private = rel not in code[1]
            elif private and is_dir and _new_checkout(path, work_roots):
                private = not protected_names.tracked_paths(path)
            if private:
                matches.append((path, is_dir))
            elif is_dir:
                # A submodule is judged by its own list, once there is one; an empty shell of one is not.
                module = (rel and protected_names.submodule(rel) in code[1] and _new_checkout(path, work_roots)
                          and protected_names.tracked_paths(path))
                stack.append((path, code, named or by_name, bool(by_name and not named and (module or not rel))))
    return matches, unreadable


def _new_checkout(path: str, work_roots) -> bool:
    return bool(work_roots) and protected_names.code_checkout(path, work_roots) == protected_names._norm(path)


def _icacls(args: list[str]) -> bool:
    try:
        return subprocess.run(["icacls.exe", *args], capture_output=True, timeout=1800).returncode == 0
    except subprocess.TimeoutExpired:  # reported as not locked; the rest still get theirs
        return False


def deny(path: str, is_dir: bool, sid: str, run=_icacls) -> bool:
    return run([_long(path), "/deny", f"*{sid}:(OI)(CI)F" if is_dir else f"*{sid}:F"])


def _load(path: pathlib.Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    return data if isinstance(data, dict) else {}


def _save(path: pathlib.Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def sweep(roots, work_roots, drive_roots, sid: str, state_dir: pathlib.Path, heartbeat: pathlib.Path,
          run=_icacls, now=time.time) -> dict:
    """One pass. Returns counts only; the paths stay in state_dir, which Dot cannot read."""
    record_path = state_dir / "denied.json"
    try:
        record = _load(record_path)
    except ValueError:  # damaged: keep it for the undo, start again
        os.replace(record_path, state_dir / f"denied.damaged-{int(now())}.json")
        record = {}
    matches, unreadable = find_protected(roots, work_roots, drive_roots)
    failed, added = [], 0
    for path, is_dir in matches:
        try:
            identity = _identity(path)
        except FileNotFoundError:
            continue
        except OSError:
            failed.append(path)
            continue
        known = record.get(path)
        if known and known.get("id") == identity and 0 <= now() - known.get("at", 0) < REAPPLY_S:
            continue
        # Recorded first, so a crash between the two still leaves an undo.
        record[path] = {"id": identity, "dir": is_dir, "at": 0}
        _save(record_path, record)
        if deny(path, is_dir, sid, run):
            record[path]["at"] = now()
            added += not known
        elif os.path.lexists(_long(path)):
            failed.append(path)
    _save(record_path, record)
    _save(state_dir / "last-problems.json", {"unreadable": unreadable, "not_locked": failed})
    complete = not unreadable and not failed
    if complete:
        _save(heartbeat, str(int(now())))
    return {"complete": complete, "protected": len(matches), "new": added,
            "unreadable": len(unreadable), "not_locked": len(failed)}


def undo(sid: str, state_dir: pathlib.Path, keep=(), run=_icacls) -> dict:
    """Take off the Denies this sweep added, except paths the installer also protects."""
    record = _load(state_dir / "denied.json")
    kept = {protected_names._norm(path) for path in keep}
    removed, left = 0, {}
    for path, item in record.items():
        if protected_names._norm(path) in kept or not os.path.lexists(_long(path)):
            continue
        if run([_long(path), "/remove:d", f"*{sid}"]):
            removed += 1
        else:
            left[path] = item
    _save(state_dir / "denied.json", left)
    return {"removed": removed, "failed": len(left)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--record", required=True, type=pathlib.Path, help="install-record.json written by the installer")
    ap.add_argument("--state-dir", required=True, type=pathlib.Path)
    ap.add_argument("--heartbeat", required=True, type=pathlib.Path)
    ap.add_argument("--drive", action="append", default=[], help="fixed NTFS or ReFS drive root, for example D:\\.")
    ap.add_argument("--undo", action="store_true")
    args = ap.parse_args(argv)
    record = json.loads(args.record.read_text(encoding="utf-8-sig"))
    sid = str(record.get("account_sid") or "")
    if not SID_RE.match(sid):
        print("no valid dot-agent account in the install record", file=sys.stderr)
        return 2
    listed = lambda key: [str(p) for p in (record.get(key) or []) if p]
    if args.undo:
        result = undo(sid, args.state_dir, keep=listed("protected_paths"))
        ok = not result["failed"]
    else:
        result = sweep([*listed("profile_folders"), *listed("work_folders")], listed("work_folders"), args.drive,
                       sid, args.state_dir, args.heartbeat)
        ok = result["complete"]
    print(json.dumps(result))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
