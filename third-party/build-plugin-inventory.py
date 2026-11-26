#!/usr/bin/env python3
"""Lane H: build plugin-inventory.csv. Reads KEY NAMES, enabled flags and versions only.
Never prints or stores a value from config.toml, config.yaml, .env or any secret-bearing file.
Run: python build-plugin-inventory.py [OUT.csv]   (default: agent-estate\\docs\\plugin-inventory.csv)
Moved here from agent-estate\\docs\\tools on 22 Nov 2026 so APM pins and the inventory change in one place (lane G).
"""
import csv, json, os, re, sys
from pathlib import Path

H = Path(os.environ.get("USERPROFILE", r"C:\Users\joshs"))
rows = []


def add(agent, kind, name, source="", version="", enabled="", notes=""):
    rows.append([agent, kind, name, source, version, enabled, notes])


def nm(x):
    """Only plain strings are written; anything else could carry a value."""
    return x if isinstance(x, str) else "(non-string entry)"


def flag(v):
    """Booleans only; anything else is not written."""
    return str(v).lower() if isinstance(v, bool) else "(not a flag)"


def tname(v):
    """A tool-server type field: a plain string or nothing."""
    return v if isinstance(v, str) else ""


def jload(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8-sig"))
    except Exception:
        return None


def skills(agent, root):
    root = Path(root)
    if not root.is_dir():
        return
    for d in sorted(root.iterdir()):
        if d.is_dir() and not d.name.startswith("."):
            has = (d / "SKILL.md").exists()
            add(agent, "skill", d.name, str(root), "", "yes" if has else "no", "" if has else "no SKILL.md")


# ---- Claude Code
s = jload(H / ".claude/settings.json") or {}
inst = jload(H / ".claude/plugins/installed_plugins.json") or {}
for k, v in (s.get("enabledPlugins") or {}).items():
    ver = ""
    ent = (inst.get("plugins") or {}).get(k)
    if ent:
        ver = ent[0].get("version", "")
    add("Claude Code", "plugin", k, k.split("@")[-1], ver, flag(v))
for k in (s.get("extraKnownMarketplaces") or {}):
    add("Claude Code", "marketplace", k)
cj = jload(H / ".claude.json") or {}
for k in (cj.get("mcpServers") or {}):
    add("Claude Code", "mcp", k, ".claude.json (user)", "", "true")
for k in (cj.get("_disabledMcpServers") or cj.get("_disabled_mcpServers") or []):
    add("Claude Code", "mcp", nm(k), ".claude.json (user)", "", "false", "listed as disabled")
skills("Claude Code", H / ".claude/skills")

# ---- Codex: headers + enabled lines only
cfg = H / ".codex/config.toml"
if cfg.exists():
    cur = None
    for line in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
        t = line.strip()
        m = re.match(r'^\[(plugins|mcp_servers|marketplaces)\.(.+)\]$', t)
        if m:
            kind = {"plugins": "plugin", "mcp_servers": "mcp", "marketplaces": "marketplace"}[m.group(1)]
            name = m.group(2).strip('"')
            cur = [kind, name]
            if (kind == "plugin" and ".mcp_servers." in name) or (kind == "mcp" and "." in name):
                cur = None  # nested plugin tool server: part of its plugin
                continue
            rows.append(["Codex", kind, name, name.split("@")[-1] if kind == "plugin" else "config.toml", "", "(default)", ""])
            continue
        if t.startswith("["):
            cur = None
            continue
        if cur and re.match(r'^enabled\s*=\s*(true|false)\s*$', t):
            rows[-1][5] = t.split("=")[1].strip()
skills("Codex", H / ".codex/skills")

# ---- Copilot CLI
s = jload(H / ".copilot/settings.json") or {}
ep = s.get("enabledPlugins") or {}
for k, v in (ep.items() if isinstance(ep, dict) else [(x, True) for x in ep]):
    add("Copilot CLI", "plugin", k, k.split("@")[-1], "", flag(v))
mc = jload(H / ".copilot/mcp-config.json") or {}
for k, v in (mc.get("mcpServers") or mc).items():
    add("Copilot CLI", "mcp", k, "mcp-config.json", "", "true", nm(v.get("type", "")) if isinstance(v, dict) and isinstance(v.get("type", ""), str) else "")
ip = H / ".copilot/installed-plugins"
if ip.is_dir():
    for mk in ip.iterdir():
        if mk.is_dir():
            for p in mk.iterdir():
                if p.is_dir():
                    add("Copilot CLI", "plugin-files", p.name, mk.name, "", "n/a", "installed on disk")
skills("Copilot CLI", H / ".copilot/skills")

# ---- OpenCode
oc = jload(H / ".config/opencode/opencode.json") or {}
for k, v in (oc.get("mcp") or {}).items():
    add("OpenCode", "mcp", k, "opencode.json", "", flag(v.get("enabled", True)) if isinstance(v, dict) else "(not a flag)", tname(v.get("type", "")) if isinstance(v, dict) else "")
for p in oc.get("plugin") or []:
    p = nm(p)  # an entry can be [name, {options}]: never write the options
    add("OpenCode", "plugin", p, "opencode.json", p.rsplit("@", 1)[-1] if "@" in p[1:] else "", "true")
skills("OpenCode", H / ".config/opencode/skills")

# ---- Grok CLI
g = H / ".grok/config.toml"
if g.exists():
    for line in g.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r'^\[mcp_servers\.(.+)\]$', line.strip())
        if m:
            add("Grok CLI", "mcp", m.group(1).strip('"'), "config.toml", "", "(default)")
reg = jload(H / ".grok/installed-plugins/registry.json") or {}
for k in (reg.get("repos") or {}):
    add("Grok CLI", "plugin", nm(k), "installed-plugins/registry.json")
skills("Grok CLI", H / ".grok/skills")

# ---- Antigravity / Gemini
gs = jload(H / ".gemini/settings.json") or {}
for k in (gs.get("mcpServers") or {}):
    add("Antigravity", "mcp", nm(k), ".gemini/settings.json", "", "true")
gmc = jload(H / ".gemini/config/mcp_config.json") or {}
for k, v in (gmc.get("mcpServers") or {}).items():
    if isinstance(v, dict) and v.get("disabled") is True:
        continue
    add("Antigravity", "mcp", nm(k), ".gemini/config/mcp_config.json", "", "true")
gp = H / ".gemini/config/plugins"
if gp.is_dir():
    for d in sorted(gp.iterdir()):
        if d.is_dir() and not d.name.startswith("."):
            pj = jload(d / "plugin.json") or {}
            ver = nm(pj.get("version", "")) if isinstance(pj, dict) and pj.get("version") else ""
            add("Antigravity", "plugin", d.name, ".gemini/config/plugins", ver, "true")
            pm = jload(d / "mcp_config.json") or {}
            for mk, mv in (pm.get("mcpServers") or {}).items():
                if isinstance(mv, dict) and mv.get("disabled") is True:
                    continue
                add("Antigravity", "mcp", nm(mk), f".gemini/config/plugins/{d.name}/mcp_config.json", ver, "true")
            skills("Antigravity", d / "skills")
skills("Antigravity", H / ".gemini/config/skills")
skills("Antigravity", H / ".gemini/antigravity/skills")

# ---- Hermes local: key names only
try:
    import yaml  # type: ignore
    y = yaml.safe_load((H / "AppData/Local/hermes/config.yaml").read_text(encoding="utf-8"))
    for k in ((y or {}).get("mcp_servers") or {}):
        add("Hermes local", "mcp", nm(k), "config.yaml", "", "(default)")
    pl = (y or {}).get("plugins") or {}
    for k in (pl.get("enabled") or []):
        add("Hermes local", "plugin", nm(k), "config.yaml plugins.enabled", "", "true")
    for k in (pl.get("disabled") or []):
        add("Hermes local", "plugin", nm(k), "config.yaml plugins.disabled", "", "false")
except Exception as e:
    add("Hermes local", "note", "config.yaml not parsed", "", "", "", type(e).__name__)
hp = H / "AppData/Local/hermes/plugins"
if hp.is_dir():
    for d in sorted(hp.iterdir()):
        if d.is_dir():
            add("Hermes local", "plugin-files", d.name, "plugins folder", "", "n/a")
hs = H / "AppData/Local/hermes/skills"
if hs.is_dir():
    for sk in hs.rglob("SKILL.md"):
        add("Hermes local", "skill", sk.parent.name, str(sk.parent.parent.relative_to(hs)) or ".", "", "yes")

# ---- shared agent skills
skills("Shared (.agents)", H / ".agents/skills")

# ---- APM-ready columns (lane G: Microsoft APM 0.37.0 pins and scans third-party items only)
FIRST = {"openai-bundled", "openai-primary-runtime", "openai-curated", "openai-curated-remote", "claude-plugins-official",
         "anthropic-plugin-directory", "copilot-plugins", "josh-windows-hooks", "clinical-kb-local"}
VENDOR = {"sentry-plugin-marketplace", "supermemory-plugins"}
MERGED = {"docx", "pdf", "pptx", "xlsx", "skill-creator", "mcp-builder", "frontend-design"}  # lane G: merged variants


def apm_cols(r):
    agent, kind, name, source = r[0], r[1], r[2], r[3]
    if kind in ("marketplace", "plugin-files", "note"):
        return ["n/a", "n/a", "n/a"]
    if kind == "skill" and name in MERGED:
        return ["own merged variant (not upstream)", "see lane G reconcile diffs", "own merged variant, do not APM-install"]
    if kind == "skill":
        return ["unknown (copy; origin not recorded)" if "ai-rules" not in source else "no (ai-rules source)", "none recorded", "file-hash watch only (origin unknown; cannot pin)"]
    if kind == "mcp":
        return ["check", "none recorded", "not locked; needs APM approval (tool server)"]
    mk = source
    if agent == "Hermes local" and source.startswith("config.yaml"):
        return ["no (Hermes bundled; verify against its plugin list)", "none needed", "file-hash watch only (bundled; cannot pin)"]
    if mk in FIRST:
        return ["no (first-party)", "none needed", "file-hash watch only (vendor-curated; cannot pin)"]
    if mk in VENDOR:
        return ["vendor (service provider)", "none recorded", "not locked"]
    if mk in ("awesome-copilot", "awesome-codex-plugins"):
        return ["YES", "none recorded", "pin needs a newly chosen commit (local copy is not a git clone)"]
    return ["YES", "none recorded", "pinnable at an exact commit (git source); candidate for apm install"]
header_extra = ["third_party", "source_review", "apm_status"]
rows = [r + apm_cols(r) for r in rows]
out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(r"C:\Users\joshs\Backups\claude-work\agent-estate\docs\plugin-inventory.csv")
with out.open("w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["agent", "kind", "name", "source", "version", "enabled", "notes"] + header_extra)
    w.writerows(rows)
print(f"{len(rows)} rows -> {out}")
