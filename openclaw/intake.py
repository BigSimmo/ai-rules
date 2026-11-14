"""On-demand, local engineering-document conversion and search. No watcher or network API."""
import argparse
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone

CONVERTER = Path(r"C:\Users\joshs\.local\bin\markitdown.exe")
ALLOWED = {".txt", ".md", ".docx", ".pdf"}
MAX_BYTES = 20 * 1024 * 1024
MAX_DOCUMENTS = 200
MAX_OUTPUT = 8 * 1024 * 1024
INDEX_LOCK_SECONDS = 10


class IntakeError(Exception):
    pass


def fail(message):
    raise IntakeError(message)


def safe_path(value):
    path = Path(value).absolute()
    for part in (path, *path.parents):
        try:
            metadata = part.lstat()
        except FileNotFoundError:
            continue
        if getattr(metadata, "st_file_attributes", 0) & 0x400 or stat.S_ISLNK(metadata.st_mode):
            fail("Reparse points and symlinks are not permitted")
    return path.resolve()


def atomic_json(path, value):
    atomic_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def atomic_text(path, value):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(value)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def index_lock(output):
    # Keep the lock file in place so all writers lock the same filesystem object.
    lock = safe_path(output / ".index.lock")
    with lock.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            def acquire():
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            def acquire():
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

        deadline = time.monotonic() + INDEX_LOCK_SECONDS
        while True:
            try:
                acquire()
                break
            except OSError as error:
                if error.errno not in {errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK}:
                    raise
                if time.monotonic() >= deadline:
                    fail("Intake index is busy; retry once the current operation completes")
                time.sleep(0.05)
        yield


def read_index(output, root):
    index = safe_path(output / "index.json")
    if not index.exists():
        return {"schema": 1, "root": str(root), "documents": {}}
    if index.stat().st_size > 2 * 1024 * 1024:
        fail("Index exceeds size bound")
    data = json.loads(index.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or set(data) != {"schema", "root", "documents"}
            or type(data["schema"]) is not int or data["schema"] != 1
            or not isinstance(data["root"], str) or data["root"] != str(root)
            or not isinstance(data["documents"], dict)):
        fail("Index does not belong to this nominated root")
    if len(data["documents"]) > MAX_DOCUMENTS:
        fail("Index exceeds document bound")
    # Validate every entry before any source/output access or manifest mutation.
    for key, item in data["documents"].items():
        if (not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{24}", key)
                or not isinstance(item, dict)
                or set(item) != {"source", "sha256", "markdown_sha256", "converted_at"}):
            fail("Invalid intake manifest entry")
        for field in ("sha256", "markdown_sha256"):
            if not isinstance(item[field], str) or not re.fullmatch(r"[0-9a-f]{64}", item[field]):
                fail("Invalid intake manifest entry")
        name, timestamp = item["source"], item["converted_at"]
        if (not isinstance(name, str) or not 1 <= len(name) <= 4096
                or any(ord(character) < 32 for character in name)):
            fail("Invalid intake manifest entry")
        relative = Path(name)
        if (relative.is_absolute() or relative.drive or relative.anchor
                or any(part in {".", ".."} or part.startswith(".") for part in relative.parts)
                or relative.as_posix() != name or relative.suffix.lower() not in ALLOWED
                or hashlib.sha256(name.encode("utf-8")).hexdigest()[:24] != key):
            fail("Invalid intake manifest entry")
        if not isinstance(timestamp, str) or not 1 <= len(timestamp) <= 64:
            fail("Invalid intake manifest entry")
        try:
            parsed = datetime.fromisoformat(timestamp)
        except ValueError:
            fail("Invalid intake manifest entry")
        if parsed.tzinfo is None:
            fail("Invalid intake manifest entry")
    return data


def eligible(root, name):
    candidate = Path(name)
    if candidate.is_absolute() or ".." in candidate.parts:
        fail("Select a relative file inside the nominated inbox")
    source = safe_path(root / candidate)
    if not source.is_relative_to(root) or not source.is_file():
        fail("Selected source must be a file inside the nominated inbox")
    if source.suffix.lower() not in ALLOWED:
        fail("Unsupported file type; allowed: .txt .md .docx .pdf")
    if any(part.startswith(".") for part in candidate.parts):
        fail("Hidden files and directories are excluded")
    if re.search(r"(?:secret|credential|transcript|patient|clinical|private.chat|token|password|\.env)", str(candidate), re.I):
        fail("Excluded sensitive filename; do not rename sensitive material to bypass this check")
    if source.stat().st_size > MAX_BYTES:
        fail("Source exceeds 20 MiB bound")
    if source.suffix.lower() == ".docx":
        with zipfile.ZipFile(source) as archive:
            entries = archive.infolist()
            if len(entries) > 5000 or sum(item.file_size for item in entries) > 100 * 1024 * 1024:
                fail("Word archive exceeds unpacked size/entry bound")
    return source


def converted_path(output, key, pending=False):
    if not re.fullmatch(r"[0-9a-f]{24}", key):
        fail("Invalid index document key")
    return safe_path(output / (key + (".pending" if pending else ".md")))


def matching_payload(path, digest):
    return (path.is_file() and path.stat().st_size <= MAX_OUTPUT + 4096
            and hashlib.sha256(path.read_bytes()).hexdigest() == digest)


def ingest(args, root, output):
    source = eligible(root, args.file)
    relative = source.relative_to(root).as_posix()
    key = hashlib.sha256(relative.encode()).hexdigest()[:24]
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    target = converted_path(output, key)
    pending = converted_path(output, key, pending=True)
    output.mkdir(parents=True, exist_ok=True)
    with index_lock(output):
        data = read_index(output, root)
        previous = data["documents"].get(key)
        if previous and matching_payload(pending, previous["markdown_sha256"]):
            os.replace(pending, target)
        if previous and previous["sha256"] == digest and matching_payload(target, previous["markdown_sha256"]):
            print(json.dumps({"status": "unchanged", "source": relative, "output": str(target)}))
            return
        if previous is None and len(data["documents"]) >= MAX_DOCUMENTS:
            fail("Inbox index reached 200 documents")
    if not CONVERTER.is_file():
        fail("Existing local MarkItDown executable is unavailable")
    with tempfile.TemporaryDirectory(prefix="conversion-", dir=output) as scratch:
        temporary = Path(scratch) / "converted.md"
        # Fixed arguments: no URL, Azure mode, model client or plugin option accepted.
        result = subprocess.run([str(CONVERTER), str(source), "-o", str(temporary)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=90)
        if result.returncode or not temporary.is_file():
            fail("Offline conversion failed; converter output suppressed for privacy")
        if temporary.stat().st_size > MAX_OUTPUT:
            fail("Converted document exceeds 8 MiB bound")
        body = temporary.read_text(encoding="utf-8")
    if not body.strip():
        fail("No text extracted; scanned/image-only documents require a separate approved route")
    # URI percent-encodes spaces and Markdown punctuation. No HTML execution surface is created.
    title = relative.replace("[", "\\[").replace("]", "\\]").replace("\n", " ")
    rendered = (f"# {title}\n\nSource: [original document]({source.as_uri()})\n\n"
                f"Source SHA-256: `{digest}`\n\n"
                "Converted locally with existing MarkItDown. No semantic-memory upload.\n\n---\n\n" + body)
    item = {"source": relative, "sha256": digest,
            "markdown_sha256": hashlib.sha256(rendered.encode("utf-8")).hexdigest(),
            "converted_at": datetime.now(timezone.utc).isoformat()}
    with index_lock(output):
        data = read_index(output, root)
        if key not in data["documents"] and len(data["documents"]) >= MAX_DOCUMENTS:
            fail("Inbox index reached 200 documents")
        if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
            fail("Source changed during conversion; retry only after source is stable")
        previous = data["documents"].get(key)
        if previous and matching_payload(pending, previous["markdown_sha256"]):
            os.replace(pending, target)
        # The manifest is the commit point. Search can read the staged payload
        # if an interruption occurs before the final rename.
        atomic_text(pending, rendered)
        data["documents"][key] = item
        try:
            atomic_json(output / "index.json", data)
        except OSError:
            pending.unlink(missing_ok=True)
            raise
        os.replace(pending, target)
    print(json.dumps({"status": "converted", "source": relative, "output": str(target)}))


def search(args, root, output, data):
    query = args.query.casefold().strip()
    if not query or len(query) > 200:
        fail("Search requires 1-200 characters")
    matches = []
    missing = 0
    missing_sources = 0
    for key, item in sorted(data["documents"].items()):
        target = converted_path(output, key)
        # Keep path/reparse validation before treating an absent original as stale state.
        source = safe_path(root / item["source"])
        if not source.exists():
            missing_sources += 1
            continue
        source = eligible(root, item["source"])
        if not matching_payload(target, item["markdown_sha256"]):
            pending = converted_path(output, key, pending=True)
            if matching_payload(pending, item["markdown_sha256"]):
                os.replace(pending, target)
            elif not target.is_file() or target.stat().st_size > MAX_OUTPUT + 4096:
                missing += 1
                continue
            else:
                fail("Converted output changed outside intake; re-ingest the source")
        stale = hashlib.sha256(source.read_bytes()).hexdigest() != item["sha256"]
        lines = target.read_text(encoding="utf-8").splitlines()
        for number, line in enumerate(lines, 1):
            if query in line.casefold():
                matches.append({"source": item["source"], "source_uri": source.as_uri(),
                                "markdown": str(target), "line": number,
                                "excerpt": line[:240], "source_changed": stale})
                if len(matches) >= args.limit:
                    break
        if len(matches) >= args.limit:
            break
    print(json.dumps({"matches": matches, "missing_outputs": missing,
                      "missing_sources": missing_sources}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, help="Dedicated non-sensitive engineering inbox only")
    parser.add_argument("--output", required=True, help="Dedicated local Markdown/index directory outside inbox")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("ingest")
    add.add_argument("--file", required=True, help="One relative selected file; no recursion")
    find = sub.add_parser("search")
    find.add_argument("query")
    find.add_argument("--limit", type=int, default=20, choices=range(1, 101), metavar="1..100")
    args = parser.parse_args()
    try:
        root, output = safe_path(args.root), safe_path(args.output)
        if not root.is_dir():
            fail("Nominated inbox must already exist; it is never created automatically")
        if output == root or output.is_relative_to(root) or root.is_relative_to(output):
            fail("Inbox and output must be separate, non-nested directories")
        if args.command == "ingest":
            ingest(args, root, output)
        elif output.is_dir():
            with index_lock(output):
                search(args, root, output, read_index(output, root))
        else:
            search(args, root, output, read_index(output, root))
        return 0
    except IntakeError as error:
        print(str(error), file=sys.stderr)
        return 2
    except (ValueError, OSError, subprocess.TimeoutExpired, json.JSONDecodeError, KeyError, TypeError, zipfile.BadZipFile):
        # No converter traceback, input contents, environment or credentials in failures.
        print("Intake failed. Check selected path/type, size, stable source and local converter; malformed state may require recovery.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", newline="")
    sys.exit(main())
