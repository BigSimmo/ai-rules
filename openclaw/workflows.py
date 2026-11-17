"""Fixed on-demand OpenClaw workflows; no shell runner, scheduler or memory writer."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import sys


CANONICAL_ROOT = Path("C:/Users/joshs/ai-rules")
OWNER_HOME = Path("C:/Users/joshs")
PC_TOOLS = "C:/Users/joshs/Tools/OpenClaw/Integrations/PC-TOOLS.md"


def build_command(kind, arg=None, limit=20, home=None, base=None):
    """Return argv for one supported job, with document roots fixed to the user's inbox."""
    home = OWNER_HOME if home is None else Path(home)
    base = Path(__file__).resolve().parent if base is None else Path(base)
    if kind == "alerts":
        if arg not in (None, '--status'):
            raise ValueError("Alerts accepts only --status")
        return [sys.executable, str(base / 'alerts.py')] + ([arg] if arg else [])
    if kind == "e2e-chat":
        if arg is not None:
            raise ValueError("This workflow accepts no arbitrary arguments")
        return [
            "C:/Users/joshs/Tools/OpenClaw/BrowserNode/runtime/node.exe",
            str(base / "hosted_health.mjs"),
            "--e2e-chat",
        ]
    if kind in {"digest", "health"}:
        if arg is not None:
            raise ValueError("This workflow accepts no arbitrary arguments")
        return [sys.executable, str(base / (kind + ".py"))]
    if kind not in {"ingest", "search"}:
        raise ValueError("Unknown workflow")
    if not isinstance(arg, str) or not arg.strip():
        raise ValueError("A selected relative file or search query is required")
    folder = home / "Documents" / "OpenClaw"
    command = [sys.executable, str(base / "intake.py"),
               "--root", str(folder / "Engineering-Inbox"),
               "--output", str(folder / "Engineering-Converted")]
    if kind == "ingest":
        return command + ["ingest", "--file", arg]
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
        raise ValueError("Search limit must be between 1 and 100")
    return command + ["search", "--limit", str(limit), "--", arg]


def render_brief(canonical_root):
    """Preserve policy bodies exactly as decoded UTF-8 and hash their original bytes."""
    root = Path(canonical_root)
    sections = [
        "# OpenClaw operating brief\n\n",
        "Delivery snapshot of maintained policy sources. This output is not proof of "
        "native instruction loading, automatic synchronisation or a controller-role transfer. "
        "Read the current project instructions before project work.\n\n",
    ]
    for name in ("core.md", "curated-supermemory-saving.md"):
        source = root / name
        raw = source.read_bytes()
        body = raw.decode("utf-8")
        sections.append(f"## Source: {source.as_posix()}\n\nSource-byte SHA-256: "
                        f"`{hashlib.sha256(raw).hexdigest()}`\n\n")
        sections.append(body)
        sections.append("\n\n")
    sections.append("## Maintained PC route\n\n"
                    f"Read [{PC_TOOLS}]({PC_TOOLS}) for current execution, browser and local "
                    "document-conversion routes. This pointer grants no additional access.\n")
    return "".join(sections)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="kind", required=True)
    ingest = sub.add_parser("ingest", help="Convert one selected non-sensitive engineering file")
    ingest.add_argument("--file", required=True)
    search = sub.add_parser("search", help="Search locally converted engineering documents")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=20, choices=range(1, 101), metavar="1..100")
    sub.add_parser("digest", help="Read existing bounded project/check metadata")
    sub.add_parser("brief", help="Print a source-hashed snapshot of canonical operating policy")
    sub.add_parser("health", help="Check local OpenClaw and execute one fixed harmless command")
    sub.add_parser("e2e-chat", help="Opt-in synthetic Gateway chat round-trip probe (explicit manual run only)")
    alerts = sub.add_parser("alerts", help="Send deduplicated local exception alerts; no scheduler installed")
    alerts.add_argument('--status', action='store_true', help='Check without notification or cursor write')
    args = parser.parse_args(argv)
    try:
        if args.kind == "brief":
            print(render_brief(CANONICAL_ROOT), end="")
            return 0
        argument = (args.file if args.kind == "ingest" else args.query if args.kind == "search"
                    else '--status' if args.kind == 'alerts' and args.status else None)
        command = build_command(args.kind, argument, getattr(args, "limit", 20))
        return subprocess.run(command, shell=False).returncode
    except (ValueError, OSError, UnicodeError):
        print("Workflow unavailable: check the selected input, installed local tools and canonical policy sources.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", newline="")
    sys.exit(main())
