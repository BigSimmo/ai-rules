#!/usr/bin/env python3
"""Copies the hub's public emergency-stop status to this PC, so apps opened here obey a stop set there.

usage: estop_hub_mirror.py <https address of the hub's public stop status>
Run once a minute by the scheduled task "Josh ESTOP hub mirror" (scripts/install-estop-hub-mirror.ps1).
Writes <hermes>/scripts/state/estop-edge-cache.json atomically, which protect-ward-flow.mjs, hardstops.mjs and hardstops.py read.
The scheduled entrypoint holds an OS writer lock and atomically fences a new attempt before fetching; its separate bounded .attempt.json receipt binds successful cache bytes by SHA-256 (never stop authority).
If another run holds the lock, or the lock or the first receipt fails, a stop is still fetched and copied but a clear is refused.
Network fetches run in a disposable child with an absolute deadline; only three normalized public status fields leave the child.

It never touches the ESTOP file or stop-all-agents.json, so it cannot clear a stop set on this PC. The copied stop is dropped
only when the hub itself gives a fresh, complete "not stopped" answer, which happens after Josh resumes or when a timed stop ends.
That answer must also carry a hub time at least 90 seconds after the last answer that said "stopped", so a delayed or
out-of-date answer cannot drop a newer stop. The last stop time stays in the copy after a clear. If the hub cannot be reached or its answer is not trusted, the last copy stays
exactly as it was.
No credentials are sent and none are needed.
"""
from __future__ import annotations

import datetime as dt
import errno
import hashlib
import json
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import hardstops  # noqa: E402

TIMEOUT_S = 10  # per socket operation; not an absolute deadline
# DNS, startup, slow body and decoding together. A slow stop must still arrive, so this is long; it leaves a minute of the
# task's 3-minute limit for writing.
FETCH_DEADLINE_S = 120
FETCH_FAILED = 75  # the child ran and its fetch failed; no crash or Python error exits with this
ATTEMPT_DEADLINE_S = 30  # check before committing a clear; a stop is never dropped for being late; scheduler backstop is longer
MAX_BYTES = 64 * 1024
MAX_SKEW_MS = 120_000  # same window as the server relay
CLEAR_AFTER_STOP_MS = 90_000  # the hub's own store can give an old answer for about a minute after a change
HARD_MAX = dt.timedelta(days=7)
AWST = dt.timezone(dt.timedelta(hours=8))
REASON = "stopped at the hub; only Josh resumes it"
# The hub writes its time as UTC with a Z. Any other form is not a time.
_HUB_TIME_RE = re.compile(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def _unique(pairs: list) -> dict:
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError("answer repeats a field")
    return dict(pairs)


def fetch(url: str) -> object:
    if not url.startswith("https://"):
        raise ValueError("the hub address must be https")
    request = urllib.request.Request(url, headers={"accept": "application/json", "user-agent": "estop-hub-mirror/1"})
    with urllib.request.build_opener(_NoRedirect).open(request, timeout=TIMEOUT_S) as response:
        body = response.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError("answer too large")
    return json.loads(body.decode("utf-8"), object_pairs_hook=_unique, parse_constant=hardstops._reject_constant)


class _AlreadyRunning(Exception):
    pass


@contextmanager
def _writer_lock(target: pathlib.Path):
    """One writer per target, also for manual overlap. OS releases the lease on crash."""
    lock = target.with_name(target.name + ".lock")
    target.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        if lock.is_symlink():
            raise OSError("writer lock is a symlink")
        handle = lock.open("a+b")
    else:
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        raw_fd = os.open(lock, flags, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(raw_fd).st_mode):
                raise OSError("writer lock is not a regular file")
            handle = os.fdopen(raw_fd, "r+b")
        except Exception:
            os.close(raw_fd)
            raise
    with handle as fd:
        if os.name == "nt":
            if not stat.S_ISREG(os.fstat(fd.fileno()).st_mode):
                raise OSError("writer lock is not a regular file")
            import msvcrt
            fd.seek(0)
            try:
                msvcrt.locking(fd.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EDEADLK):
                    raise  # a fault, not another run
                raise _AlreadyRunning() from exc
            try:
                fd.seek(0, os.SEEK_END)
                if fd.tell() == 0:
                    fd.write(b"\0")
                    fd.flush()
                # The file is intentionally retained: unlinking the path can split the lock across inodes.
                yield
            finally:
                try:
                    fd.seek(0)
                    msvcrt.locking(fd.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
        else:
            import fcntl
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise _AlreadyRunning() from exc
            # The file is intentionally retained: unlinking the path can split the lock across inodes.
            yield


def _minimal_status(body: object) -> dict:
    """Reduce a public response to primitive status fields; never emit unknown data."""
    if not isinstance(body, dict):
        raise ValueError("answer is not an object")
    stopped = body.get("stopped")
    corrupt = body.get("corrupt")
    server_time = body.get("server_time")
    return {
        "stopped": stopped if type(stopped) is bool else None,
        "corrupt": corrupt if type(corrupt) is bool else None,
        "server_time": server_time if _time_ms(server_time) is not None else None,
    }


def _status_payload(body: object) -> bytes:
    return json.dumps(_minimal_status(body), separators=(",", ":")).encode("utf-8")


def _fetch_here(url: str, seconds: float) -> object:
    """Fetch in this process, for when the child broke. A thread, so a stuck name lookup can't outlast the deadline."""
    box: dict = {}

    def work() -> None:
        try:
            box["body"] = _minimal_status(fetch(url))
        except Exception as exc:
            box["error"] = exc
    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    worker.join(max(0.0, seconds))
    if "body" in box:
        return box["body"]
    raise box.get("error") or TimeoutError("fetch deadline elapsed")


def bounded_fetch(url: str, *, deadline_s: float = FETCH_DEADLINE_S) -> object:
    """Isolate networking in a disposable, read-only process with an absolute timeout.

    urllib's timeout alone cannot bound DNS resolution or repeated slow body reads.
    The child receives no cache path and cannot commit; timeout kills/reaps it.
    """
    if not url.startswith("https://"):
        raise ValueError("the hub address must be https")
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    executable = pathlib.Path(sys.executable)
    if os.name == "nt" and executable.name.lower() == "pythonw.exe":
        console_exe = executable.with_name("python.exe")
        if console_exe.is_file():
            executable = console_exe
    began = time.monotonic()
    try:
        result = subprocess.run(
            [str(executable), "-B", str(pathlib.Path(__file__).resolve()), "--fetch-json", url],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=deadline_s, **kwargs,
        )
        if result.returncode == FETCH_FAILED:
            raise ConnectionError("the hub fetch failed")
        if result.returncode == 0 and len(result.stdout) <= 512:
            return _minimal_status(json.loads(result.stdout.decode("utf-8"), object_pairs_hook=_unique,
                                              parse_constant=hardstops._reject_constant))
    except ConnectionError:
        raise
    except (OSError, ValueError, RecursionError):
        pass
    # The child could not start, crashed or answered with nonsense. Fetch here so a stop is not missed.
    return _fetch_here(url, deadline_s - (time.monotonic() - began))


def run_attempt(url: str, target: pathlib.Path | None = None, *, fetcher=bounded_fetch,
                clock=time.monotonic, utcnow=lambda: dt.datetime.now(dt.timezone.utc)) -> int:
    """Scheduled entrypoint; distinct attempt receipt, never a source of stop authority."""
    target = target or cache_path()
    with ExitStack() as held:
        try:
            held.enter_context(_writer_lock(target))
            may_clear = True
        except _AlreadyRunning:
            return _copy_stop_only(url, target, fetcher, utcnow)
        except Exception:
            may_clear = False  # Not another run. Only a stop may be copied without the lock.
        return _attempt(url, target, may_clear, fetcher, clock, utcnow)


def _copy_stop_only(url: str, target: pathlib.Path, fetcher, utcnow) -> int:
    """Another run holds the lock, and may be stuck or hold an older answer. A stop is copied now; a clear is left to that run,
    and so is its receipt. 0: stop copied, 1: failed, 2: nothing to copy."""
    try:
        body = fetcher(url)
        if not (isinstance(body, dict) and (body.get("stopped") is True or body.get("corrupt") is True)):
            return 2
        now = utcnow()
        write_cache(target, build_cache(body, now, last_stop_ms(target, now)))
        return 0
    except Exception:
        return 1


def _attempt(url: str, target: pathlib.Path, may_clear: bool, fetcher, clock, utcnow) -> int:
    """One fetch and copy. may_clear is False when the lock failed, and becomes False when the receipt can't be written."""
    start = clock()
    started_at = utcnow().isoformat(timespec="seconds")
    outcome, stage, code = "failed", "fetch", 1
    error_kind = None
    cache_sha256 = None
    receipt_path = target.with_name(target.name + ".attempt.json")
    # Fence the prior success before any new fetch. If this cannot be persisted, a clear is refused; a stop is still copied.
    try:
        write_cache(receipt_path, {"started_at": started_at, "completed_at": None,
            "duration_ms": 0, "outcome": "in_progress", "stage": "fetch",
            "error_kind": None, "cache_sha256": None})
    except Exception:
        may_clear = False
    stop_answer = False

    def check_clear() -> None:
        # Only a clear can be refused here. A stop in hand is always copied, however slow or faulty this run was.
        if stop_answer:
            return
        if not may_clear:
            raise PermissionError("no lock or receipt, so a clear is refused")
        if clock() - start >= ATTEMPT_DEADLINE_S:
            raise TimeoutError("attempt deadline elapsed")
    try:
        body = fetcher(url)
        stop_answer = isinstance(body, dict) and (body.get("stopped") is True or body.get("corrupt") is True)
        now = utcnow()
        stage = "validate"
        check_clear()
        cache = build_cache(body, now, last_stop_ms(target, now))
        check_clear()
        stage = "commit"
        # Atomic replace; there is no retry on a lock/failure.
        def before_replace() -> None:
            check_clear()
            if not stop_answer:  # a run without the lock may have copied a stop meanwhile; this raises if so
                build_cache(body, now, last_stop_ms(target, now))
        cache_sha256 = write_cache(target, cache, before_replace=before_replace)
        outcome, stage, code = "success", "committed", 0
    except (subprocess.TimeoutExpired, TimeoutError) as exc:
        outcome, error_kind = "timeout", type(exc).__name__
    except Exception as exc:
        error_kind = type(exc).__name__
    # No URL, body, reason text, traceback, credential or user data in the receipt.
    # Cache last_success_at remains authoritative; successful attempt receipt is only added
    # after write_cache returns. A receipt-write failure never rolls back a valid cache.
    receipt = {
        "started_at": started_at,
        "completed_at": utcnow().isoformat(timespec="seconds"),
        "duration_ms": max(0, int((clock() - start) * 1000)),
        "outcome": outcome,
        "stage": stage,
        "error_kind": error_kind,
        "cache_sha256": cache_sha256 if code == 0 else None,
    }
    try:
        write_cache(receipt_path, receipt)
    except Exception:
        return 1
    return code


def _iso(moment: dt.datetime) -> str:
    return moment.astimezone(AWST).isoformat(timespec="seconds")


def _hub_iso(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _time_ms(value: object) -> int | None:
    if not isinstance(value, str) or not _HUB_TIME_RE.fullmatch(value):
        return None
    return hardstops._parse_estop_timestamp_ms(value)


def last_stop_ms(target: pathlib.Path, now: dt.datetime) -> int | None:
    """Hub time of the last stop this PC saw, kept in the copy even after a clear; None when it has seen none.

    A copy the readers treat as damaged blocks work and may have held a stop, so the time it was written is used.
    """
    now_ms = int(now.timestamp() * 1000)
    found = None
    try:
        copy = hardstops._read_hub_copy(target)
        verdict = hardstops._check_estop_mirror(target, now_ms)
        if not verdict["blocked"] or verdict["reason"].startswith("BLOCKED: ESTOP active"):
            if copy is None or (copy["estop"] is None and copy.get("hub_time") is None):
                return None
            found = _time_ms(copy.get("hub_time"))
    except (OSError, ValueError, RecursionError):
        pass
    if found is not None and found > now_ms + MAX_SKEW_MS:
        found = None  # a time in the future can't be right, and would hold the stop for good
    if found is None:
        st = target.lstat()
        if st.st_mtime * 1000 > now_ms + MAX_SKEW_MS:
            if stat.S_ISLNK(st.st_mode):
                return now_ms
            os.utime(target, (now.timestamp(), now.timestamp()))
            st = target.lstat()
        return int(st.st_mtime * 1000)
    return found


def build_cache(body: object, now: dt.datetime, stop_ms: int | None = None) -> dict:
    """Returns the file content for one hub answer. Raises ValueError when the answer cannot be trusted.

    stop_ms is the hub time of the last stop seen, if there was one.
    """
    if not isinstance(body, dict):
        raise ValueError("answer is not an object")
    stopped = body.get("stopped") is True or body.get("corrupt") is True
    now_ms = int(now.timestamp() * 1000)
    server_ms = _time_ms(body.get("server_time"))
    if not stopped:
        if body.get("stopped") is not False or body.get("corrupt") is not False:
            raise ValueError("answer is incomplete")
        if server_ms is None or abs(now_ms - server_ms) > MAX_SKEW_MS:
            raise ValueError("answer is not fresh")
        if stop_ms is not None and server_ms < stop_ms + CLEAR_AFTER_STOP_MS:
            raise ValueError("answer is too close to the last stop")
        return {"last_success_at": _iso(now), **({} if stop_ms is None else {"hub_time": _hub_iso(stop_ms)}), "estop": None}
    # No end time is copied, even for a timed stop: the hub ends its own stops, and the readers keep an active copy until the
    # hub's next good answer. hard_max_at is there only because the record format requires it; the readers ignore it here.
    record = {
        "schema_version": 2, "active": True, "mode": "until_cleared", "stop_id": "hub-mirror", "reason": REASON,
        "source": "telegram", "set_by": "hub-mirror", "created_at": _iso(now), "expires_at": None,
        "hard_max_at": _iso(now + HARD_MAX), "reminder_interval_hours": 12,
    }
    record["integrity"] = {"alg": "sha256", "value": hardstops.compute_estop_digest(record)}
    # The newest hub time this stop was seen at. A stop without a usable time counts from this PC's clock.
    seen_ms = max(now_ms if server_ms is None else min(server_ms, now_ms + MAX_SKEW_MS), stop_ms or 0)
    return {"last_success_at": _iso(now), "hub_time": _hub_iso(seen_ms), "estop": record}


def cache_path() -> pathlib.Path:
    return hardstops.default_estop_path().parent / "scripts" / "state" / "estop-edge-cache.json"


def write_cache(target: pathlib.Path, cache: dict, *, before_replace=None) -> str:
    target.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(cache).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f"{target.name}.tmp-", dir=target.parent)
    tmp = pathlib.Path(tmp_name)
    try:
        try:
            handle = os.fdopen(fd, "wb")
        except Exception:
            os.close(fd)
            raise
        with handle:
            handle.write(data)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                if not cache.get("estop"):
                    raise  # A stop is still copied: a copy torn by a power cut reads as damaged, which blocks.
        if before_replace is not None:
            before_replace()
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return hashlib.sha256(data).hexdigest()


def main(url: str, target: pathlib.Path | None = None, fetcher=fetch, now: dt.datetime | None = None) -> int:
    try:
        target = target or cache_path()
        body = fetcher(url)
        now = now or dt.datetime.now(dt.timezone.utc)
        write_cache(target, build_cache(body, now, last_stop_ms(target, now)))
    except Exception as exc:  # the last copy stays in place
        print(f"estop-hub-mirror: no change ({type(exc).__name__})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--fetch-json":
        # Read-only child. Its parent owns the writer lock and all cache/receipt commits.
        try:
            payload = _status_payload(fetch(sys.argv[2]))
        except Exception:
            # Keep error data, URLs and response fragments out of manual stdout/stderr too.
            sys.exit(FETCH_FAILED)
        try:
            sys.stdout.buffer.write(payload)
            sys.stdout.buffer.flush()
        except Exception:
            sys.exit(1)  # The answer was lost on the way out, so the parent fetches it itself.
        sys.exit(0)
    if len(sys.argv) != 2:
        sys.exit("usage: estop_hub_mirror.py <https address of the hub's public stop status>")
    sys.exit(run_attempt(sys.argv[1]))
