#!/usr/bin/env python3
"""[R67] Plain-English map of how Josh's agent setup works, generated from live files (never hand-written).
Read-only. Usage: python generate-system-map.py [--out how-my-system-works.md] [--no-tasks]
Sources: the rules in this folder (core.md, adapter-manifest.json), each agent's hook config,
pc-control scripts, Hermes josh-ops skills, shared client skills, and Windows Scheduled Tasks.
A missing file is reported as "not found", never guessed."""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys

HOME = os.path.expanduser("~")
HERE = os.path.dirname(os.path.abspath(__file__))
LOCALAPPDATA = os.environ.get("LOCALAPPDATA") or os.path.join(HOME, "AppData", "Local")


def read(p):
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def hook_events(path):
    text = read(path)
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return "unreadable"
    hooks = data.get("hooks", data)
    out = {}
    if isinstance(hooks, dict):
        for ev, entries in hooks.items():
            n = 0
            for e in (entries if isinstance(entries, list) else []):
                n += len(e.get("hooks", [e])) if isinstance(e, dict) else 1
            out[ev] = n
    return out


def yaml_description(skill_md_path):
    text = read(skill_md_path)
    if not text:
        return ""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return ""
    for line in lines[1:35]:
        s = line.strip()
        if s == "---":
            break
        m = re.match(r'^description:\s*(.+)$', s)
        if m:
            val = m.group(1).strip().strip('"').strip("'").strip()
            if val in (">", "|", ">-", "|-"):
                continue
            return re.sub(r"\s+", " ", val)[:110]
    return ""


def scan_skill_dir(path):
    if not os.path.isdir(path):
        return None
    out = {}
    skip_dirs = {".git", "__pycache__", "node_modules", "references", "scripts", "assets", "agents"}
    try:
        for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in skip_dirs)
            if "SKILL.md" in filenames:
                rel = os.path.relpath(dirpath, path).replace("\\", "/")
                name = os.path.basename(dirpath) if rel != "." else os.path.basename(path)
                key = name if name not in out else rel
                out[key] = yaml_description(os.path.join(dirpath, "SKILL.md"))
    except OSError:
        return None
    return out


def scheduled_tasks_summary(timeout_sec=20):
    if os.name != "nt":
        return None, "non-Windows host"
    cmd = (
        "Get-ScheduledTask -ErrorAction SilentlyContinue | "
        "Where-Object { $_.TaskPath -notlike '\\Microsoft\\*' } | "
        "Select-Object TaskName,@{N='State';E={$_.State.ToString()}} | "
        "ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None, f"exit {proc.returncode}"
        raw = json.loads(proc.stdout)
        if isinstance(raw, dict):
            raw = [raw]
        if not isinstance(raw, list):
            return None, "unexpected format"
        return raw, None
    except Exception as exc:
        return None, type(exc).__name__


def build_map(include_tasks=True):
    agents = [
        ("Claude Code", os.path.join(HOME, ".claude", "settings.json")),
        ("Codex", os.path.join(HOME, ".codex", "hooks.json")),
        ("Antigravity", os.path.join(HOME, ".gemini", "config", "hooks.json")),
    ]
    core = read(os.path.join(HERE, "core.md")) or ""
    lines = [
        "# How my system works",
        "",
        f"_Generated {datetime.datetime.now().strftime('%a %d %b %Y %H:%M')} (Perth) by generate-system-map.py from live files. Do not edit by hand; re-run the script._",
        "",
        "## The rules every agent follows",
        f"One short rule file (`core.md`, {len(core)} of 5,500 characters) is copied into each agent. Detail lives in `working-rules.md`. "
        "Josh can say \"make this a rule\" and the agent edits the master and syncs it.",
        "",
        "## The safety guards (hooks)",
        "Each agent has small programs that look at a command *before* it runs. They refuse deleting protected folders, pushing to `main`, "
        "changing guard files, and sending email to or from WA Health. Reading, searching and drafting are never blocked.",
        "",
    ]
    for name, path in agents:
        ev = hook_events(path)
        if ev is None:
            lines.append(f"- **{name}**: config not found at `{path}`")
        elif ev == "unreadable":
            lines.append(f"- **{name}**: config exists but could not be read")
        else:
            lines.append(f"- **{name}**: " + (", ".join(f"{k} ({v})" for k, v in sorted(ev.items())) or "no hooks"))

    lines += [
        "",
        "## Machines and helpers",
        "- **This PC** runs the local agents, the Hermes gateway and the health script `status.ps1`.",
        "- **Cloud Hermes** is the 24/7 coordinator; heavy or remote jobs go there.",
        "",
    ]

    pc = os.path.join(LOCALAPPDATA, "hermes", "pc-control")
    if os.path.isdir(pc):
        lines.append("## PC control scripts (live folder listing)")
        for n in sorted(os.listdir(pc)):
            if n.lower().endswith((".ps1", ".py", ".mjs")):
                first = (read(os.path.join(pc, n)) or "").splitlines()[:3]
                why = next((re.sub(r"^[#/ ]+", "", l).strip() for l in first if l.strip().startswith(("#", "//")) and not l.startswith("#!")), "")
                lines.append(f"- `{n}`" + (f": {why[:110]}" if why else ""))
        lines.append("")

    josh_ops_dir = os.path.join(LOCALAPPDATA, "hermes", "skills", "josh-ops")
    josh_ops = scan_skill_dir(josh_ops_dir)
    lines.append("## Hermes josh-ops skills (live folder listing)")
    if josh_ops is None:
        lines.append(f"- _directory not found at `{josh_ops_dir}`_")
    elif not josh_ops:
        lines.append("- _no skills found_")
    else:
        for name, desc in josh_ops.items():
            lines.append(f"- `{name}`" + (f": {desc}" if desc else ""))
    lines.append("")

    client_roots = [
        ("Antigravity", os.path.join(HOME, ".gemini", "config", "skills")),
        ("Claude Code", os.path.join(HOME, ".claude", "skills")),
        ("Codex", os.path.join(HOME, ".codex", "skills")),
        ("ai-rules", os.path.join(HERE, "skills")),
    ]
    lines.append("## Shared client skills (live folder listing)")
    by_skill = {}
    for label, root in client_roots:
        found = scan_skill_dir(root)
        if found is None:
            lines.append(f"- **{label}**: directory not found at `{root}`")
            continue
        lines.append(f"- **{label}**: {len(found)} skill(s) at `{root}`")
        for sname in found:
            by_skill.setdefault(sname, []).append(label)
    shared = [(s, owners) for s, owners in sorted(by_skill.items()) if len(owners) >= 2]
    if shared:
        lines.append("- **Cross-client skills (2+ locations)**: " + ", ".join(f"`{s}` ({'/'.join(owners)})" for s, owners in shared))
    lines.append("")

    if include_tasks:
        lines.append("## Active scheduled tasks (non-Microsoft)")
        tasks, err = scheduled_tasks_summary()
        if tasks is None:
            lines.append(f"- _scheduled tasks unavailable ({err})_")
        else:
            active = [t for t in tasks if t.get("State") in ("Running", "Ready")]
            disabled = [t for t in tasks if t.get("State") not in ("Running", "Ready")]
            for t in sorted(active, key=lambda x: str(x.get("TaskName", "")).lower()):
                lines.append(f"- `{t.get('TaskName')}` ({t.get('State')})")
            lines.append(f"- _Summary: {len(active)} Ready/Running, {len(disabled)} Disabled/Other_")
        lines.append("")

    lines += [
        "## Where to check what is true right now",
        "- Health: `powershell -NoProfile -File %LOCALAPPDATA%\\hermes\\pc-control\\status.ps1`",
        "- Waiting on Josh: `powershell -NoProfile -File %LOCALAPPDATA%\\hermes\\pc-control\\waiting-on-josh.ps1`",
        "- Clinic catch-up: `powershell -NoProfile -File %LOCALAPPDATA%\\hermes\\pc-control\\catchup.ps1`",
        "- Sentry summary: `powershell -NoProfile -File %LOCALAPPDATA%\\hermes\\pc-control\\sentry-summary.ps1`",
        "- Rules in step with the master: `python check-rules-freshness.py`",
        "- Boundaries (WA Health, deletion, project separation): `node check-boundaries-offline.mjs`",
        "- Git/files are the truth for code, Paperclip for task status and agent coordination, memory for continuity only.",
    ]
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", help="Write markdown output to this path")
    ap.add_argument("--no-tasks", action="store_true", help="Skip querying Windows Scheduled Tasks")
    a = ap.parse_args()
    text = build_map(include_tasks=not a.no_tasks)
    if a.out:
        parent = os.path.dirname(os.path.abspath(a.out))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(a.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print(f"wrote {a.out} ({len(text)} bytes)")
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
