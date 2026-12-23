"""Diagnose estate health from existing watchdog receipts and report changes."""

import argparse
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path


CHECKS = {
    "gateway": ("Hermes gateway", "Check the gateway task and its API health."),
    "dashboard": ("Hermes dashboard", "Check the local dashboard listener."),
    "telegram-poller": ("Hermes Telegram", "Check gateway polling and delivery receipts."),
    "joshmail-telegram": ("Hermes Mail Telegram", "Check the profile poller and delivery receipts."),
    "openclaw-gateway": ("OpenClaw gateway", "Check the OpenClaw gateway status."),
    "openclaw-relay": ("OpenClaw relay", "Check the relay task and gateway health."),
    "antigravity-bloat": ("Antigravity memory", "Inspect idle processes with the RAM watchdog."),
    "pc-memory": ("PC memory", "Check available RAM and the largest process families."),
    "cloud-reachability": ("Hermes Cloud watchdog", "Check the snapshot collector and tailnet dispatch health."),
    "connector-signin": ("Connector sign-in", "Identify the affected connector and check its sign-in."),
    "crosswalk-unread": ("Crosswalk queue", "Check ownership and activity on pending handoffs."),
    "backup-cloud-mirror": ("Cloud backup mirror", "Check the latest backup and copy receipt."),
    "backup-nightly": ("Hermes nightly backup", "Check the task result and latest backup receipt."),
    "disk-space": ("PC disk space", "Check free space and the disk watchdog."),
    "log-size": ("Hermes log rotation", "Check the rotation job and current log sizes."),
    "ollama-loopback": ("Ollama", "Check local API health and the loopback task."),
    "onedrive-sync": ("OneDrive", "Check the sync process and its status."),
    "outlook-com": ("Outlook integration", "Check COM health using the local probe."),
    "python-link": ("Hermes Python runtime", "Check the runtime link and installed interpreter."),
    "stale-lock": ("Hermes update lock", "Check the lock owner and running updates."),
    "tailscale-key-expiry": ("Tailscale sign-in", "Check the device key expiry and sign-in route."),
    "tailscale-service": ("Tailscale", "Check service state and tailnet connectivity."),
    "usage-log": ("Hermes usage telemetry", "Check the log writer and latest receipt."),
}

CLOUD_PROBES = {
    "Cron jobs": "Cloud scheduled jobs",
    "Supermemory MCP": "Cloud Supermemory connection",
    "Dashboard parity": "Cloud dashboard configuration parity",
}


def read_json(path):
    try:
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError):
        return {}
    return obj if isinstance(obj, dict) else {}


def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (ValueError, TypeError):
        return None


def fresh(when, now, minutes=15):
    return when is not None and now - timedelta(minutes=minutes) <= when <= now


def recent_attempts(path, faults, now):
    try:
        with path.open("rb") as stream:
            start = max(0, stream.seek(0, os.SEEK_END) - 64 * 1024)
            stream.seek(start)
            if start:
                stream.readline()
            lines = stream.read().decode("utf-8-sig", errors="replace").splitlines()
    except OSError:
        return {}
    attempts = {}
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("dry_run") is not False or entry.get("report") != "fixed":
            continue
        when = timestamp(entry.get("observed_utc"))
        if not fresh(when, now, minutes=24 * 60):
            continue
        items = entry.get("items")
        for item in items if isinstance(items, list) else ():
            if not isinstance(item, str):
                continue
            check = faults.get(item.partition(":")[0])
            if check in CHECKS and (check not in attempts or when > attempts[check]):
                attempts[check] = when
    return attempts


def export_overdue(root, now, days=8):
    """Return a finding when no completed weekly Cloudflare export is recent enough, else None."""
    newest = None
    try:
        for entry in root.iterdir():
            # Only finished runs: a failed run keeps a ".partial" suffix and never matches.
            if not re.fullmatch(r"\d{8}-\d{4}", entry.name) or not entry.is_dir():
                continue
            try:
                when = datetime.strptime(entry.name, "%Y%m%d-%H%M").astimezone(timezone.utc)
            except (ValueError, OverflowError, OSError):
                continue
            if when <= now + timedelta(days=1) and (newest is None or when > newest):
                newest = when
    except FileNotFoundError:
        pass
    except OSError:
        return "The Cloudflare export folder could not be read. Check it on the PC."
    if newest is not None and now - newest <= timedelta(days=days):
        return None
    last = f"Last completed run {newest.astimezone():%d %b %Y}." if newest else "No completed run found."
    return f"Weekly Cloudflare export is overdue. {last} Check the task Estate_Cloudflare_Export_Weekly."


def diagnose(home, cloud_path, now, export_root=None):
    watchdog = read_json(home / "logs" / "watchdog-v2-state.json")
    observed = timestamp(watchdog.get("observed_utc"))
    checks = watchdog.get("checks")
    findings = {}
    if watchdog.get("dry_run") is not False or not fresh(observed, now) or not isinstance(checks, list) or not checks:
        findings["watchdog"] = "The PC watchdog has no fresh live result. Check its task before assuming recovery."
    else:
        configured = read_json(home / "pc-control" / "watchdog" / "known-faults.json").get("faults", [])
        faults = {
            row["id"]: row["check"]
            for row in configured if isinstance(row, dict)
            and isinstance(row.get("id"), str) and isinstance(row.get("check"), str)
        } if isinstance(configured, list) else {}
        attempts = recent_attempts(home / "logs" / "self-heal-ledger.jsonl", faults, now)
        history = watchdog.get("faults")
        exhausted = {
            faults.get(fault) for fault, info in history.items()
            if isinstance(info, dict) and info.get("gave_up") is True
        } if isinstance(history, dict) else set()
        recognized = set()
        for row in checks:
            if not isinstance(row, dict) or not isinstance(row.get("check"), str):
                continue
            check = row["check"]
            if check not in CHECKS:
                continue
            recognized.add(check)
            label, next_step = CHECKS[check]
            if row.get("status") == "Healthy":
                if check in attempts and observed > attempts[check]:
                    findings[f"recovered/{check}"] = f"{label} passed its health check after a watchdog repair attempt."
                continue
            outcome = "Automatic retries ran out." if check in exhausted else "The health check is unresolved."
            findings[check] = f"{label}. {outcome} {next_step}"
        missing = len(CHECKS.keys() - recognized)
        if missing:
            findings["watchdog-coverage"] = f"The PC watchdog omitted {missing} expected health checks. Check its output schema."

    cloud = read_json(cloud_path)
    health = cloud.get("cloud_health")
    if not fresh(timestamp(cloud.get("completed_utc")), now) or not isinstance(health, dict) or not health.get("overall"):
        findings["cloud-snapshot"] = "Hermes Cloud has no fresh health snapshot. Check the snapshot collector."
    elif health.get("overall") != "Overall: OK" or health.get("exit_code") != 0:
        problems = health.get("problems")
        labels = {
            CLOUD_PROBES[item.partition(":")[0]]
            for item in problems if isinstance(item, str) and item.partition(":")[0] in CLOUD_PROBES
        } if isinstance(problems, list) else set()
        detail = ", ".join(sorted(labels)) if labels else "Cloud health check"
        findings["cloud-health"] = f"{detail}. Cloud Hermes needs to inspect the underlying probe results."
    if export_root is not None:
        overdue = export_overdue(export_root, now)
        if overdue:
            findings["cloudflare-export"] = overdue
    return findings


def atomic_json(path, payload):
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temp_path = Path(stream.name)
            json.dump(payload, stream, indent=2, sort_keys=True)
        os.replace(temp_path, path)
    finally:
        if temp_path:
            temp_path.unlink(missing_ok=True)


def run(home, cloud_path, now, notify, export_root=None):
    findings = diagnose(home, cloud_path, now, export_root)
    report = {"observed_utc": now.isoformat(), "findings": findings}
    if not notify:
        return report
    path = home / "run" / "estate-self-heal.json"
    saved = read_json(path)
    previous = saved.get("notified", {})
    if not isinstance(previous, dict):
        previous = {}
    report["notified"] = previous
    changed = [summary for key, summary in findings.items() if previous.get(key) != summary]
    if changed:
        omitted = len(changed) - 4
        message = "INFO: Agent health update. " + " ".join(changed[:4])
        if omitted > 0:
            message += f" {omitted} more in the PC health report."
        pending = saved.get("delivery_pending")
        report["delivery_pending"] = message
        atomic_json(path, report)
        if pending == message:
            return report
        if not notify(message):
            report["delivery_pending"] = None
            atomic_json(path, report)
            raise OSError("The existing alert route did not accept the report")
        report.pop("delivery_pending")
    report["notified"] = findings
    atomic_json(path, report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path(os.environ.get("LOCALAPPDATA", ".")) / "hermes")
    parser.add_argument("--cloud-snapshot", type=Path, default=Path.home() / "hermes-cloud-inbox" / "status" / "cloud-snapshot.json")
    parser.add_argument("--cloudflare-exports", type=Path, default=Path.home() / "Backups" / "cloudflare-export")
    parser.add_argument("--publish", action="store_true", help="Save the report and use the existing private alert route")
    args = parser.parse_args()

    def notify(message):
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
             str(args.home / "pc-control" / "notify-josh.ps1"), "-Json", message],
            check=True, timeout=45, capture_output=True,
        )
        try:
            receipt = json.loads(result.stdout)
        except (ValueError, UnicodeError):
            raise OSError("Missing alert route receipt") from None
        if not isinstance(receipt, dict) or receipt.get("ok") is not True:
            raise OSError("Invalid alert route receipt")
        return bool(receipt.get("file")) or receipt.get("queued") is True

    try:
        report = run(args.home, args.cloud_snapshot, datetime.now(timezone.utc), notify if args.publish else None,
                     args.cloudflare_exports)
    except (OSError, subprocess.SubprocessError):
        parser.exit(1, "Estate health report could not be recorded or handed to the alert route.\n")
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
