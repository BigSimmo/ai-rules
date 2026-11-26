#!/usr/bin/env python3
"""[R67] Plain-English map of how Josh's agent setup works, generated from live files (never hand-written).
Read-only. Usage: python generate-system-map.py [--out how-my-system-works.md]
Sources: the rules in this folder (core.md, adapter-manifest.json), each agent's hook config, pc-control scripts.
A missing file is reported as "not found", never guessed."""
import argparse, json, os, re, sys, datetime
HOME = os.path.expanduser("~")
HERE = os.path.dirname(os.path.abspath(__file__))

def read(p):
    try:
        with open(p, encoding="utf-8") as f: return f.read()
    except OSError: return None

def hook_events(path):
    text = read(path)
    if text is None: return None
    try: data = json.loads(text)
    except ValueError: return "unreadable"
    hooks = data.get("hooks", data)
    out = {}
    if isinstance(hooks, dict):
        for ev, entries in hooks.items():
            n = 0
            for e in (entries if isinstance(entries, list) else []):
                n += len(e.get("hooks", [e])) if isinstance(e, dict) else 1
            out[ev] = n
    return out

AGENTS = [
    ("Claude Code", os.path.join(HOME, ".claude", "settings.json")),
    ("Codex", os.path.join(HOME, ".codex", "hooks.json")),
    ("Antigravity", os.path.join(HOME, ".gemini", "config", "hooks.json")),
]
core = read(os.path.join(HERE, "core.md")) or ""
lines = ["# How my system works", "",
         f"_Generated {datetime.datetime.now().strftime('%a %d %b %Y %H:%M')} (Perth) by generate-system-map.py from live files. Do not edit by hand; re-run the script._", "",
         "## The rules every agent follows",
         f"One short rule file (`core.md`, {len(core)} of 5,500 characters) is copied into each agent. Detail lives in `working-rules.md`. "
         "Josh can say \"make this a rule\" and the agent edits the master and syncs it.", "",
         "## The safety guards (hooks)",
         "Each agent has small programs that look at a command *before* it runs. They refuse deleting protected folders, pushing to `main`, "
         "changing guard files, and sending email to or from WA Health. Reading, searching and drafting are never blocked.", ""]
for name, path in AGENTS:
    ev = hook_events(path)
    if ev is None: lines.append(f"- **{name}**: config not found at `{path}`")
    elif ev == "unreadable": lines.append(f"- **{name}**: config exists but could not be read")
    else: lines.append(f"- **{name}**: " + (", ".join(f"{k} ({v})" for k, v in sorted(ev.items())) or "no hooks"))
lines += ["", "## Machines and helpers",
          "- **This PC** runs the local agents, the Hermes gateway and the health script `status.ps1`.",
          "- **Cloud Hermes** is the 24/7 coordinator; heavy or remote jobs go there.", ""]
pc = os.path.join(HOME, "AppData", "Local", "hermes", "pc-control")
if os.path.isdir(pc):
    lines.append("## PC control scripts (live folder listing)")
    for n in sorted(os.listdir(pc)):
        if n.lower().endswith((".ps1", ".py", ".mjs")):
            first = (read(os.path.join(pc, n)) or "").splitlines()[:3]
            why = next((re.sub(r"^[#/ ]+", "", l).strip() for l in first if l.strip().startswith(("#", "//")) and not l.startswith("#!")), "")
            lines.append(f"- `{n}`" + (f": {why[:110]}" if why else ""))
    lines.append("")
lines += ["## Where to check what is true right now",
          "- Health: `powershell -NoProfile -File %LOCALAPPDATA%\\hermes\\pc-control\\status.ps1`",
          "- Rules in step with the master: `python check-rules-freshness.py`",
          "- Boundaries (WA Health, deletion, project separation): `node check-boundaries-offline.mjs`",
          "- Git/files are the truth for code, Notion for task status, memory for continuity only."]
text = "\n".join(lines) + "\n"
ap = argparse.ArgumentParser(); ap.add_argument("--out"); a = ap.parse_args()
if a.out:
    with open(a.out, "w", encoding="utf-8", newline="\n") as f: f.write(text)
    print(f"wrote {a.out} ({len(text)} bytes)")
else: sys.stdout.write(text)
