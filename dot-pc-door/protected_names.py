"""Which file and folder names Dot never opens. One list, used by the door (server.py) and by protected_sweep.py.

A name counts at any depth. The one exception is source code: files and folders that Git already tracks, in a checkout
inside one of Dot's work folders, may be called "password-reset" or ".claude". The file itself has to be tracked, not
only the folder around it, so a private folder or file dropped into a checkout stays closed. Dot can write in those
checkouts, Git's list included, so being tracked never opens a key file (project
settings in .npmrc aside), a data file with one of the usual credential names, or a document type such as .csv, .pdf or .docx.
"""
from __future__ import annotations

import fnmatch
import functools
import os
import re
import struct

CLINICAL_NAME_RE = re.compile(r"(?i)clinic|patient|wa[ _.\-]*health|health[ _.\-]*wa|outlook|mail[ _.\-]*archive")
SECRET_NAME_RE = re.compile(
    r"(?i)^\.(?:ssh|gnupg|aws|azure|kube|docker|config|codex|gemini|grok|wrangler|cloudflared)$"
    r"|^\.(?:claude|hermes|openclaw|agentvault)"
    r"|1password|keepass|bitwarden|secret|password|credential|private[ _.\-]*key|vault"
)
KEY_FILE_PATTERNS = ("*.pem", "*.key", "*.pfx", "*.p12", "*.kdbx", "*.ppk", "id_rsa*", "id_ed25519*", "id_ecdsa*", "id_dsa*",
                     "*.opvault", ".env", ".env.*", ".git-credentials", ".npmrc", ".pypirc", ".netrc", "_netrc")
PUBLIC_CA_RE = re.compile(r"(?i)^(?:cacerts?|ca-bundle|ca-certificates|roots)\.pem$")
CODE_FILE_RE = re.compile(r"(?i)\.(?:py[cdiow]?|[cm]?[jt]sx?|ps[dm]?1|c|h|cc|cpp|hpp|cs|go|rs|java|dll|exe|so|css|map)$")
EXAMPLE_FILE_RE = re.compile(r"(?i)\.(?:example|sample|template|dist)$")
PROJECT_TEXT_RE = re.compile(r"(?i)\.(?:md|mdx|json|ya?ml|toml|sh|sql|html|svg|ql)$")
CREDENTIAL_DATA_RE = re.compile(r"(?i)^(?:.*[-_.])?(?:credentials?|secrets?|passwords?|tokens?|vault|private[-_]?key"
                                r"|client[-_]?secret.*|service[-_]?account.*)(?:[-_.](?:prod(?:uction)?|dev(?:elopment)?|staging|local))?\.(?:json|ya?ml|toml)$")
PROJECT_FILES = {".npmrc", ".gitignore", ".gitattributes", ".gitkeep", ".gitmodules", ".dockerignore", ".prettierignore",
                 "license", "makefile", "dockerfile"}

MAX_INDEX_BYTES = 32 * 1024 * 1024
MAX_TRACKED_NAME = 4096
MAX_TRACKED_DEPTH = 64
MAX_TRACKED_CHARS = 8 * 1024 * 1024  # all stored names together; Dot can write an index, so memory needs a ceiling


def key_file(name: str) -> bool:
    """A file that holds a key or password. Public halves, public certificate lists and .env examples hold none."""
    low = name.lower()
    if low.endswith(".pub") or PUBLIC_CA_RE.search(low) or (low.startswith(".env.") and EXAMPLE_FILE_RE.search(low)):
        return False
    return any(fnmatch.fnmatchcase(low, pattern) for pattern in KEY_FILE_PATTERNS)


def project_file(name: str) -> bool:
    """A file type that source code is made of. Only these can be excused by Git's list."""
    if name.lower() in PROJECT_FILES:
        return True
    return not key_file(name) and not CREDENTIAL_DATA_RE.search(name) and bool(CODE_FILE_RE.search(name) or PROJECT_TEXT_RE.search(name))


def protected_name(name: str) -> bool:
    """True for a clinical, mail or secret name, wherever it sits. A program file such as secrets.py is not a secret."""
    return bool(CLINICAL_NAME_RE.search(name) or (SECRET_NAME_RE.search(name) and not CODE_FILE_RE.search(name)))


def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("\\/") + os.sep)


def code_checkout(path: str, work_roots) -> str | None:
    """The Git checkout holding `path`, when that checkout is strictly inside a work folder; else None."""
    cur = _norm(path)
    roots = [_norm(root) for root in work_roots]
    while any(_inside(cur, root) and cur != root for root in roots):
        if os.path.exists(os.path.join(cur, ".git")):
            return cur
        cur = os.path.dirname(cur)
    return None


def submodule(name: str) -> str:
    return name + "\0"  # no real name can hold this


def _git_dir(checkout: str) -> str | None:
    git = os.path.join(checkout, ".git")
    if not os.path.isfile(git):
        return git
    with open(git, "rb") as fh:  # a linked worktree: "gitdir: <path>"
        text = fh.read(4096).decode("utf-8").strip()
    target = text.removeprefix("gitdir:").strip()
    if target == text or target.replace("\\", "/").startswith("//"):  # never send SYSTEM to a network address
        return None
    return os.path.join(checkout, target)


def index_stamp(checkout: str) -> tuple[int, int] | None:
    """Changes whenever Git rewrites its list. None when there is no list."""
    try:
        git = _git_dir(checkout)
        st = os.stat(os.path.join(git, "index")) if git else None
        return (st.st_mtime_ns, st.st_size) if st else None
    except (OSError, ValueError):
        return None


def git_busy(checkout: str) -> bool:
    """True while Git is still writing its list: a clone in progress, or any command holding index.lock.
    An empty `.git` folder is not a checkout, so it is never busy."""
    try:
        git = _git_dir(checkout)
        return bool(git) and os.path.isfile(os.path.join(git, "HEAD")) and (
            os.path.lexists(os.path.join(git, "index.lock")) or not os.path.exists(os.path.join(git, "index")))
    except (OSError, ValueError):
        return False


def tracked_paths(checkout: str) -> frozenset[str]:
    """Every file Git tracks in `checkout`, and the folders above them, lower case with "/". Empty when unsure.
    A submodule is listed twice, the second time as submodule(name).

    Dot can write these files and SYSTEM reads them, so nothing in them is trusted to be sensible."""
    try:
        git = _git_dir(checkout)
        if git is None:
            return frozenset()
        index = os.path.join(git, "index")
        st = os.stat(index)
        if st.st_size > MAX_INDEX_BYTES:
            return frozenset()
        return _read_index(index, st.st_mtime_ns, st.st_size)
    except (OSError, ValueError, IndexError, struct.error, MemoryError):
        return frozenset()


@functools.lru_cache(maxsize=4)
def _read_index(index: str, _mtime: int, size: int) -> frozenset[str]:
    with open(index, "rb") as fh:
        data = fh.read(size)
    signature, version, count = struct.unpack(">4sLL", data[:12])
    if signature != b"DIRC" or version not in (2, 3):
        return frozenset()
    out, pos, chars = set(), 12, 0
    for _ in range(count):
        start = pos + 62 + (2 if data[pos + 60] & 0x40 else 0)
        end = data.index(b"\0", start)
        if end - start > MAX_TRACKED_NAME or data.count(b"/", start, end) > MAX_TRACKED_DEPTH:
            return frozenset()
        name = data[start:end].decode("utf-8").lower()
        if struct.unpack(">L", data[pos + 24:pos + 28])[0] & 0o170000 == 0o160000:
            out.add(submodule(name))
        pos += (end - pos + 8) // 8 * 8
        while name and name not in out:
            out.add(name)
            chars += len(name)
            if chars > MAX_TRACKED_CHARS:
                return frozenset()
            name = name.rpartition("/")[0]
    return frozenset(out)


def protected_path(path: str, work_roots=()) -> bool:
    """True when any part of `path` has a protected name, or its last part is a key file. Names Git tracks are code."""
    parts = _parts(path)
    if parts and key_file(parts[-1]):
        return True
    hits = [index for index, part in enumerate(parts) if protected_name(part)]
    if not hits:
        return False
    checkout = code_checkout(path, work_roots) if work_roots else None
    if checkout is None:
        return True
    above, tracked = len(_parts(checkout)), tracked_paths(checkout)
    if not tracked or hits[0] < above - 1:
        return True
    if hits[0] == above - 1 and not _tracked_by_outer(checkout, work_roots):
        return True
    # A checkout's own private name is excused for the checkout itself and its `.git`, not for whatever is put in it.
    if hits[-1] < above and (len(parts) == above or parts[above].lower() == ".git"):
        return False
    # Each private-named folder has to be tracked, and so does the item itself.
    return (any("/".join(parts[above:index + 1]).lower() not in tracked for index in hits if index >= above)
            or not _tracked_or_new(checkout, parts[above:], tracked))


def _tracked_by_outer(checkout: str, work_roots) -> bool:
    """A checkout's own name is excused, but one lying inside another checkout has to be a submodule there."""
    outer = code_checkout(os.path.dirname(checkout), work_roots)
    if outer is None:
        return True
    return submodule("/".join(_parts(checkout)[len(_parts(outer)):]).lower()) in tracked_paths(outer)


def _tracked_or_new(checkout: str, inside: list[str], tracked) -> bool:
    """True when Git tracks this very item, or when it does not exist yet and would be made in a tracked folder or at the
    top of the checkout. A file also has to be of a type code is made of. The caller has checked every private-named
    folder on the way."""
    if any(":" in part for part in inside):  # an alternate data stream is never a tracked name
        return False
    if not project_file(inside[-1]) and not os.path.isdir(os.path.join(checkout, *inside)):
        return False
    for end in range(len(inside), 0, -1):
        if "/".join(inside[:end]).lower() in tracked:
            return True
        try:
            os.lstat(os.path.join(checkout, *inside[:end]))
        except (FileNotFoundError, NotADirectoryError):
            continue
        except (OSError, ValueError):
            return False
        return False
    return True


def _parts(path: str) -> list[str]:
    return [part for part in re.split(r"[\\/]+", os.path.abspath(path)) if part and not re.fullmatch(r"[A-Za-z]:", part)]
