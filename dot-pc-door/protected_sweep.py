"""Keep private folders closed to Dot at any depth. Runs as SYSTEM every 15 minutes.

The door's name check cannot see what a recursive command reads, so Windows itself has to refuse. The installer locks
matching folders once; this finds the ones that are deeper, or made later, and adds the same Deny for dot-agent.
It only ever adds a Deny for that one account. It never opens a file, and never changes anyone else's access. An item
that dot-agent owns is handed to Administrators first, because an owner can always rewrite the permissions.

Code is left alone only when Git already tracks it, in a checkout inside one of Dot's work folders. A private folder
dropped into a checkout is not tracked, so it is locked, and an empty `.git` folder earns nothing. In a tracked folder
with a private name, every untracked item is locked too, and so is any file that is not of a type code is made of.

Git writes files before it lists them. While a clone or checkout is running, private-named folders and code files in it
wait, for up to an hour under the checkout's present name; keys, data files and documents in it never wait.

The heartbeat is written only after a complete sweep. If any part could not be read or locked, the heartbeat goes
stale and sweep_alert.py tells josh; the door keeps running commands.
"""
from __future__ import annotations

import argparse
import ctypes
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
REAPPLY_S = 24 * 3600  # every lock is checked on each pass and applied again after a day
GIT_WAIT_S = 3600  # how long one checkout may hold up its own locks while Git is busy
ADMINISTRATORS = "S-1-5-32-544"


def _long(path: str) -> str:
    """With this prefix Windows takes paths over 260 characters, and names that end in a dot or a space, as they are."""
    if os.name != "nt" or path.startswith("\\\\"):
        return path
    return "\\\\?\\" + path


def _is_link(entry) -> bool:
    return entry.is_symlink() or bool(getattr(entry, "is_junction", lambda: False)())


def _identity(path: str) -> str:
    st = os.stat(_long(path), follow_symlinks=False)
    return f"{st.st_dev}:{st.st_ino}"


def find_protected(roots, work_roots=(), drive_roots=(), waits=lambda checkout: False, judged=None):
    """Return (matches, unreadable). matches is [(path, is_dir)]; nothing inside a match is visited.

    `waits(checkout)` says whether Git is still writing that checkout's list. `judged`, if given, is filled with
    path: (checkout, index stamp) for each match that rests on Git's list."""
    matches, unreadable, seen = [], [], set()
    drives = {protected_names._norm(root) for root in drive_roots}
    # Each folder carries its checkout as (root, tracked names, waiting, index stamp), or None outside one; whether a folder at or above it has
    # a private name; and whether it is itself a private-named checkout, whose own list then decides what stays open.
    stack = [(os.path.abspath(root), None, False, False) for root in (*drive_roots, *roots)]
    while stack:
        folder, code, named, own = stack.pop()
        norm = protected_names._norm(folder)
        exact = os.path.normcase(folder)  # _norm drops a final dot or space, which can tell two folders apart
        if exact in seen:
            continue
        seen.add(exact)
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
            stamp = protected_names.index_stamp(folder)  # read first, so a list replaced meanwhile shows as changed
            code = (folder, protected_names.tracked_paths(folder), waits(folder), stamp)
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
            if (own or (code and code[2])) and name.lower() == ".git":
                continue
            by_name = protected_names.protected_name(name)
            private = by_name or named or (not is_dir and protected_names.key_file(name))
            rel = os.path.relpath(path, code[0]).replace(os.sep, "/").lower() if private and code else ""
            if rel:
                private = not (is_dir or protected_names.project_file(name)) or (rel not in code[1] and not code[2])
            elif private and is_dir and _new_checkout(path, work_roots):
                private = not protected_names.tracked_paths(path) and not waits(path)
            if private:
                matches.append((path, is_dir))
                if rel and judged is not None and (is_dir or protected_names.project_file(name)):
                    judged[path] = (code[0], code[3])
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


def _security(path: str) -> str:
    """Owner and permission list of `path` as Windows writes them in text (SDDL)."""
    advapi, kernel = ctypes.WinDLL("advapi32"), ctypes.WinDLL("kernel32")
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    descriptor, text = ctypes.c_void_p(), ctypes.c_wchar_p()
    wanted = 0x1 | 0x4  # owner and DACL
    code = advapi.GetNamedSecurityInfoW(ctypes.c_wchar_p(_long(path)), 1, wanted, None, None, None, None, ctypes.byref(descriptor))
    if code:
        raise ctypes.WinError(code)
    try:
        if not advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, wanted, ctypes.byref(text), None):
            raise ctypes.WinError()
        try:
            return text.value or ""
        finally:
            kernel.LocalFree(text)
    finally:
        kernel.LocalFree(descriptor)


def _owned(sddl: str, sid: str) -> bool:
    return sddl.startswith(f"O:{sid}D:")


def _locked(sddl: str, is_dir: bool, sid: str) -> bool:
    """True when the Deny is there, ahead of anything that allows access, and dot-agent is not the owner."""
    if _owned(sddl, sid):
        return False
    for ace in re.findall(r"\(([^()]*)\)", sddl):
        kind, flags, rights, _, _, who = (ace.split(";") + [""] * 6)[:6]
        if kind != "D":
            return False
        if who == sid and rights in ("FA", "0x1f01ff") and flags == ("OICI" if is_dir else ""):
            return True
    return False


def _shut(sddl: str, sid: str) -> bool:
    """True when dot-agent is refused everything here, by its own Deny or an inherited one, and is not the owner."""
    if _owned(sddl, sid):
        return False
    for ace in re.findall(r"\(([^()]*)\)", sddl):
        kind, flags, rights, _, _, who = (ace.split(";") + [""] * 6)[:6]
        if "IO" in re.findall("..", flags):  # only for things made inside it, not for the item itself
            continue
        if kind != "D":
            return False
        if who == sid and rights in ("FA", "0x1f01ff"):
            return True
    return False


def _open_inside(folder: str, sid: str, read) -> tuple[list[tuple[str, bool]], bool]:
    """Items under `folder` that dot-agent owns or is not refused, parents first, and whether everything could be read.
    A file moved in, or one with its own permissions, does not get the folder's Deny. Links are not followed.
    The caller changes each item with /L, so one swapped for a link meanwhile is not followed either."""
    found, stack, whole = [], [folder], True
    while stack:
        here = stack.pop()
        try:
            with os.scandir(_long(here)) as it:
                entries = list(it)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            whole = False
            continue
        for entry in entries:
            path = os.path.join(here, entry.name)
            try:
                if _is_link(entry):
                    continue
                is_dir = entry.is_dir(follow_symlinks=False)
                if is_dir:
                    stack.append(path)
                if not _shut(read(path), sid):
                    found.append((path, is_dir))
            except FileNotFoundError:
                continue
            except OSError:
                whole = False
    return found, whole


def _apply(path: str, is_dir: bool, sid: str, run, read) -> bool:
    if _owned(read(path), sid) and not run([_long(path), "/setowner", f"*{ADMINISTRATORS}", "/L"]):
        return False
    return run([_long(path), "/deny", f"*{sid}:(OI)(CI)F" if is_dir else f"*{sid}:F", "/L"])


def shut_inside(folder: str, sid: str, run, read) -> bool:
    """Lock whatever in a locked folder is still open to Dot. Goes past an item that fails, but then returns False."""
    items, ok = _open_inside(folder, sid, read)
    for path, is_dir in items:
        try:
            if _shut(read(path), sid):  # the lock just put on a folder above it was enough
                continue
            ok = _apply(path, is_dir, sid, run, read) and _shut(read(path), sid) and ok
        except FileNotFoundError:
            continue
        except OSError:
            ok = False
    return ok


def deny(path: str, is_dir: bool, sid: str, run, read) -> bool:
    """Lock `path` and everything in it. True only if Windows then shows the locks."""
    try:
        if not _apply(path, is_dir, sid, run, read):
            return False
        inside = not is_dir or shut_inside(path, sid, run, read)
        return inside and _locked(read(path), is_dir, sid)
    except OSError:
        return False


def _load(path: pathlib.Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict) or not all(isinstance(item, dict) for item in data.values()):
        raise ValueError("not a record")
    return data


def _save(path: pathlib.Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def _load_or_set_aside(path: pathlib.Path, now=time.time) -> tuple[dict, bool]:
    """The record, and whether it was damaged. A damaged one is kept under another name."""
    try:
        return _load(path), False
    except ValueError:
        os.replace(path, path.with_name(f"denied.damaged-{int(now())}.json"))
        return {}, True


def sweep(roots, work_roots, drive_roots, sid: str, state_dir: pathlib.Path, heartbeat: pathlib.Path,
          run=_icacls, now=time.time, read=None) -> dict:
    """One pass. Returns counts only; the paths stay in state_dir, which Dot cannot read."""
    read = read or _security
    record_path = state_dir / "denied.json"
    record, _ = _load_or_set_aside(record_path, now)
    waiting_path = state_dir / "waiting.json"
    try:
        earlier = _load(waiting_path)
    except ValueError:
        earlier = {}
    busy, held = {}, set()

    def wait(checkout: str, *stamp) -> bool:
        """Leave this checkout for now? Yes while Git is busy in it, or has rewritten its list since `stamp`."""
        if not (protected_names.git_busy(checkout) or (stamp and protected_names.index_stamp(checkout) != stamp[0])):
            return False
        key = protected_names._norm(checkout)
        since = earlier.get(key, {}).get("since")
        busy[key] = {"since": since if isinstance(since, (int, float)) and since <= now() else now()}
        if now() - busy[key]["since"] >= GIT_WAIT_S:
            return False
        held.add(key)
        return True

    judged = {}
    matches, unreadable = find_protected(roots, work_roots, drive_roots, wait, judged)
    failed, added = [], 0
    for path, is_dir in matches:
        if path not in record and (wait(*judged[path]) if path in judged
                                   else is_dir and _new_checkout(path, work_roots) and wait(path)):
            continue  # Git started work here after this folder was looked at
        try:
            identity = _identity(path)
        except FileNotFoundError:
            continue
        except OSError:
            failed.append(path)
            continue
        known = record.get(path)
        if known and known.get("id") == identity and 0 <= now() - known.get("at", 0) < REAPPLY_S:
            try:
                if _locked(read(path), is_dir, sid):
                    if is_dir and not shut_inside(path, sid, run, read):
                        failed.append(path)
                    continue
            except OSError:
                pass  # apply it again; that reports the failure if it is still there
        # Recorded first, so a crash between the two still leaves an undo.
        record[path] = {"id": identity, "dir": is_dir, "at": 0}
        _save(record_path, record)
        if deny(path, is_dir, sid, run, read):
            record[path]["at"] = now()
            added += not known
        elif os.path.lexists(_long(path)):
            failed.append(path)
    _save(record_path, record)
    _save(waiting_path, busy)
    _save(state_dir / "last-problems.json", {"unreadable": unreadable, "not_locked": failed})
    complete = not unreadable and not failed
    if complete:
        _save(heartbeat, str(int(now())))
    return {"complete": complete, "protected": len(matches), "new": added,
            "unreadable": len(unreadable), "not_locked": len(failed), "waiting": len(held)}


def _unlock(path: str, is_dir: bool, sid: str, run) -> bool:
    remove = [_long(path), "/remove:d", f"*{sid}"]
    if is_dir:
        run([*remove, "/T", "/C", "/L"])  # past any item that fails, but with /C icacls can still report success
        remove += ["/T", "/L"]
    return run(remove)


def release(path: str, sid: str, state_dir: pathlib.Path, keep=(), run=_icacls, find=lambda: ([], [])) -> str:
    """Take the Deny off one item that was locked by mistake. Returns "" when done, or why not.

    Only an administrator can do this, and never for something that would be locked again: rename it, or let Git track
    it, first. The caller sweeps afterwards, which locks anything private inside it again."""
    path = os.path.abspath(path)
    norm, inside = protected_names._norm(path), protected_names._inside
    try:
        if os.path.normcase(os.path.realpath(path)) != norm:
            return "give its full name; that is a link, a short name, or reached through one"
        is_dir = os.path.isdir(_long(path))
        os.lstat(_long(path))
    except OSError:
        return "not found"
    if any(inside(norm, other) or inside(other, norm) for other in map(protected_names._norm, keep)):
        return "the installer protects it"
    matches, unreadable = find()
    if any(inside(norm, protected_names._norm(other)) for other, _ in matches):
        return "it still counts as private"
    if any(inside(norm, protected_names._norm(other)) for other in unreadable):
        return "a folder on the way to it could not be read"
    record_path = state_dir / "denied.json"
    record, _ = _load_or_set_aside(record_path)
    if not _unlock(path, is_dir, sid, run):
        return "Windows did not remove every lock"
    _save(record_path, {other: item for other, item in record.items() if not inside(protected_names._norm(other), norm)})
    return ""


def undo(sid: str, state_dir: pathlib.Path, keep=(), run=_icacls, find=lambda: []) -> dict:
    """Take off the Denies this sweep added, except paths the installer also protects.

    `find` lists today's private folders. It is used when the record was ever damaged or a recorded path has gone, as a
    renamed folder keeps its Deny. A path that is not found again is counted and stays in the record; ownership that was
    handed to Administrators stays there."""
    record, damaged = _load_or_set_aside(state_dir / "denied.json")
    gone = {path: item for path, item in record.items() if not os.path.lexists(_long(path))}
    if gone or damaged or list(state_dir.glob("denied.damaged-*.json")):
        for path, is_dir in find():
            record.setdefault(path, {"dir": is_dir})
    kept = {protected_names._norm(path) for path in keep}
    removed, left = 0, {}
    for path, item in record.items():
        if path in gone or protected_names._norm(path) in kept:
            continue
        if _unlock(path, bool(item.get("dir")), sid, run):
            removed += 1
        else:
            left[path] = item
    _save(state_dir / "denied.json", {**gone, **left})
    return {"removed": removed, "failed": len(left), "not_found": len(gone)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--record", required=True, type=pathlib.Path, help="install-record.json written by the installer")
    ap.add_argument("--state-dir", required=True, type=pathlib.Path)
    ap.add_argument("--heartbeat", required=True, type=pathlib.Path)
    ap.add_argument("--drive", action="append", default=[], help="fixed NTFS or ReFS drive root, for example D:\\.")
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--undo", action="store_true")
    what.add_argument("--release", metavar="PATH", help="unlock one item that was locked by mistake, then sweep")
    args = ap.parse_args(argv)
    record = json.loads(args.record.read_text(encoding="utf-8-sig"))
    sid = str(record.get("account_sid") or "")
    if not SID_RE.match(sid):
        print("no valid dot-agent account in the install record", file=sys.stderr)
        return 2
    listed = lambda key: [str(p) for p in (record.get(key) or []) if p]
    roots = [*listed("profile_folders"), *listed("work_folders")]
    if args.undo:
        result = undo(sid, args.state_dir, keep=listed("protected_paths"),
                      find=lambda: find_protected(roots, listed("work_folders"), args.drive)[0])
        ok = not result["failed"]
    else:
        if args.release:
            refused = release(args.release, sid, args.state_dir, keep=listed("protected_paths"),
                              find=lambda: find_protected(roots, listed("work_folders"), args.drive))
            if refused:
                print(f"not released: {refused}", file=sys.stderr)
                return 1
        result = sweep(roots, listed("work_folders"), args.drive, sid, args.state_dir, args.heartbeat)
        ok = result["complete"]
    print(json.dumps(result))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
