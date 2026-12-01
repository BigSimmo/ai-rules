"""Fixed on-demand OpenClaw workflows; no shell runner, scheduler or memory writer."""
import argparse
import hashlib
import json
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


def run_json(command, timeout, runner=subprocess.run):
    """Run one fixed check command and return its JSON object, or {} when it gave none."""
    try:
        result = runner(command, shell=False, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                        timeout=timeout, encoding='utf-8')
        value = json.loads(result.stdout)
        if not isinstance(value, dict):
            return {}
        value["_workflow_exit_code"] = result.returncode
        return value
    except (OSError, ValueError, UnicodeError, subprocess.TimeoutExpired):
        return {}


def status_lines(health_result, alerts_result, labels):
    """One plain line per check from `health` and `alerts --status`; the worse reading wins. Returns (lines, all_pass)."""
    rank = {'ok': 0, 'unverified': 1, 'failed': 2}
    states = {}
    health_checks = health_result.get('checks') if isinstance(health_result, dict) else None
    alert_checks = alerts_result.get('checks') if isinstance(alerts_result, dict) else None
    readings = [(key, 'ok' if value is True else 'failed')
                for key, value in (health_checks.items() if isinstance(health_checks, dict) else [])]
    readings += [(key, state if state in rank else 'unverified')
                 for key, state in (alert_checks.items() if isinstance(alert_checks, dict) else [])]
    for key, state in readings:
        if key not in states or rank[state] > rank[states[key]]:
            states[key] = state
    words = {'ok': 'PASS', 'unverified': 'UNKNOWN', 'failed': 'FAIL'}
    lines = [f"{words[state]:<8}{labels.get(key, key)}" for key, state in states.items()]
    for name, report, checks in (('health', health_result, health_checks),
                                 ('alerts --status', alerts_result, alert_checks)):
        if not isinstance(checks, dict) or not checks:
            lines.append(f"{'FAIL':<8}The `{name}` check returned no result")
            continue
        code = report.get('_workflow_exit_code', 0)
        expected = True if name == 'health' else 'ok'
        if code != 0 and (code != 1 or all(value == expected for value in checks.values())):
            lines.append(f"{'FAIL':<8}The `{name}` command exited with status {code}")
    seen = alerts_result.get('observations') if isinstance(alerts_result, dict) else None
    seen = seen if isinstance(seen, dict) else {}
    if seen.get('iphone_node') is False:
        hours = seen.get('iphone_last_seen_hours')
        ago = f", last seen about {hours} h ago" if type(hours) is int else ''
        lines.append(f"{'NOTE':<8}iPhone node is offline{ago} (not alerted)")
    elif seen.get('iphone_node') is True:
        lines.append(f"{'NOTE':<8}iPhone node is connected")
    if type(seen.get('openai_auth_days_left')) is int:
        lines.append(f"{'NOTE':<8}OpenAI sign-in has {seen['openai_auth_days_left']} day(s) left")
    if type(seen.get('openai_usage_percent')) is int:
        lines.append(f"{'NOTE':<8}OpenAI usage window is at {seen['openai_usage_percent']}%")
    bad = sum(1 for line in lines if line.startswith(('FAIL', 'UNKNOWN')))
    lines.append('ALL PASS' if not bad else f'{bad} check(s) not passing')
    return lines, not bad


def status(base=None, runner=subprocess.run):
    import alerts
    base = Path(__file__).resolve().parent if base is None else Path(base)
    lines, ok = status_lines(run_json(build_command('health', base=base), 150, runner),
                             run_json(build_command('alerts', '--status', base=base), 330, runner),
                             alerts.LABELS)
    for line in lines:
        print(line)
    return 0 if ok else 1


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
    sub.add_parser("pc-status", help="Read local Windows version, uptime and disk space")
    popup = sub.add_parser("pc-notify", help="Show one local Windows notification")
    popup.add_argument("--title", required=True)
    popup.add_argument("--message", required=True)
    recording = sub.add_parser("pc-record", help="Record one named Windows window to a local MP4")
    recording.add_argument("--window", required=True)
    recording.add_argument("--seconds", type=int, default=5, choices=range(1, 21), metavar="1..20")
    sub.add_parser("status", help="Run health and alerts --status; one plain pass/fail line per check")
    sub.add_parser("e2e-chat", help="Opt-in synthetic Gateway chat round-trip probe (explicit manual run only)")
    alerts = sub.add_parser("alerts", help="Send deduplicated local exception alerts; no scheduler installed")
    alerts.add_argument('--status', action='store_true', help='Check without notification or cursor write')
    args = parser.parse_args(argv)
    try:
        if args.kind in {"pc-status", "pc-notify", "pc-record"}:
            import pc_actions

            if args.kind == "pc-status":
                pc_actions.status()
            elif args.kind == "pc-notify":
                pc_actions.notify(args.title, args.message)
            else:
                pc_actions.record(args.window, args.seconds)
            return 0
        if args.kind == "brief":
            print(render_brief(CANONICAL_ROOT), end="")
            return 0
        if args.kind == "status":
            return status()
        argument = (args.file if args.kind == "ingest" else args.query if args.kind == "search"
                    else '--status' if args.kind == 'alerts' and args.status else None)
        command = build_command(args.kind, argument, getattr(args, "limit", 20))
        return subprocess.run(command, shell=False).returncode
    except (ValueError, OSError, UnicodeError, ImportError):
        print("Workflow unavailable: check the selected input, installed local tools and canonical policy sources.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", newline="")
    sys.exit(main())
