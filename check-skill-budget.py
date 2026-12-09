#!/usr/bin/env python3
"""Read-only cross-client skill budget, duplicate, and plugin-parity gate.

Measures formatted skill character counts (`- {name} ({path}): {desc}\\n`),
budget headroom, internal duplicate skill names, and cross-client plugin parity
(`superpowers`, `cloudflare`, `supermemory`) across Antigravity, Claude Code,
Codex, Hermes Local, and Grok CLI.

Read-only: never writes files, never prints secrets or env values.

Exit codes:
  0  All clients within budget cliff and zero internal duplicates (or --report-only)
  1  One or more clients exceed budget cliff or contain internal duplicates
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib
from collections import defaultdict
from xml.sax.saxutils import escape as _xml_escape
from pathlib import Path

HOME = Path(os.environ.get("USERPROFILE") or os.environ.get("HOME") or Path.home())
DEFAULT_WORKSPACE = Path(r"D:\Repos\Database")

BUDGETS = {
    "antigravity": {"warn": 45000, "cliff": 52600},
    "claude": {"warn": 15000, "cliff": 16000},
    "codex": {"warn": 34000, "cliff": 40000},
    "hermes": {"warn": 45000, "cliff": 52600},
    "grok": {"warn": 45000, "cliff": 52600},
}
PER_DESC_WARN_CHARS = 200


def parse_frontmatter(text: str) -> dict[str, str]:
    match = re.match(r"^---\r?\n(.*?)\r?\n---", text, re.S)
    if not match:
        return {}
    fm = match.group(1)
    try:
        import yaml  # type: ignore

        loaded = yaml.safe_load(fm)
        if isinstance(loaded, dict):
            return {str(k): "" if v is None else str(v) for k, v in loaded.items()}
    except Exception:
        pass
    out: dict[str, str] = {}
    lines = fm.splitlines()
    i = 0
    while i < len(lines):
        km = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", lines[i])
        if km:
            key, val = km.group(1), km.group(2).strip()
            buf: list[str] = []
            if val not in (">", "|", ">-", "|-", ""):
                buf.append(val)
            i += 1
            while i < len(lines) and (
                lines[i].startswith(" ") or lines[i].startswith("\t") or lines[i].strip() == ""
            ):
                if lines[i].strip():
                    buf.append(lines[i].strip())
                i += 1
            joined = " ".join(buf).strip()
            if len(joined) >= 2 and (
                (joined[0] == '"' and joined[-1] == '"')
                or (joined[0] == "'" and joined[-1] == "'")
            ):
                joined = joined[1:-1]
            out[key] = joined
        else:
            i += 1
    return out


def parse_skill(skill_md: Path) -> dict[str, object]:
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    fm = parse_frontmatter(text)
    name = (fm.get("name") or skill_md.parent.name).strip()
    desc = re.sub(r"\s+", " ", fm.get("description") or "").strip()
    formatted = f"- {name} ({skill_md}): {desc}\n"
    xml_entry = (
        f"  <skill>\n    <name>{_xml_escape(name)}</name>\n"
        f"    <description>{_xml_escape(desc)}</description>\n"
        f"    <location>{_xml_escape(str(skill_md))}</location>\n  </skill>\n"
    )
    return {
        "name": name,
        "desc_chars": len(desc),
        "line_chars": len(formatted),
        "xml_chars": len(xml_entry),
        "path": str(skill_md),
    }


def collect_skills(root: Path, recursive: bool = True) -> list[dict[str, object]]:
    if not root.exists():
        return []
    paths = sorted(root.rglob("SKILL.md")) if recursive else sorted(root.glob("*/SKILL.md"))
    return [parse_skill(p) for p in paths if p.is_file()]


def find_duplicates(skills: list[dict[str, object]]) -> dict[str, list[str]]:
    by_name: dict[str, list[str]] = defaultdict(list)
    for item in skills:
        by_name[str(item["name"]).lower()].append(str(item["path"]))
    return {k: v for k, v in sorted(by_name.items()) if len(v) > 1}


def resolve_home_path(raw: str, home: Path) -> Path:
    s = raw.strip().strip("\"'")
    if s.startswith("~/") or s.startswith("~\\"):
        return home / s[2:]
    return Path(s)


def plugin_flag(states: dict[str, bool], name: str) -> str:
    value = states.get(name)
    if value is True:
        return "enabled"
    if value is False:
        return "disabled"
    return "absent"


_HOOK_INTERPRETERS = {"python", "python3", "pythonw", "py", "uv", "uvx"}


def _runs_supermemory_hook(item: object) -> bool:
    """True only when a hook entry has a command that actually invokes supermemory_hook.py.

    The script name must be the program itself or the script argument of a Python launcher in a `command`
    value. The name appearing in a description, matcher, comment, echo argument or any other field does not count,
    and an entry marked disabled does not count."""
    if isinstance(item, list):
        return any(_runs_supermemory_hook(sub) for sub in item)
    if not isinstance(item, dict):
        return False
    if item.get("disabled") is True or item.get("enabled") is False:
        return False
    command = item.get("command")
    if isinstance(command, str) and item.get("type", "command") == "command":
        tokens = [t.strip("\"'") for t in re.findall(r'"[^"]*"|\'[^\']*\'|\S+', command)]
        tokens = [t.replace("\\", "/") for t in tokens]
        names = [t.rsplit("/", 1)[-1].lower() for t in tokens]
        if names and names[0] == "supermemory_hook.py":
            return True
        if names and re.sub(r"\.exe$", "", names[0]) in _HOOK_INTERPRETERS:
            # python [-flags] script ... : the first non-flag argument is the script that runs.
            script = next((n for n in names[1:] if not n.startswith("-")), "")
            return script == "supermemory_hook.py"
    nested = item.get("hooks")
    return _runs_supermemory_hook(nested) if isinstance(nested, (list, dict)) else False


def antigravity_supermemory_state(
    path: Path,
    hooks_path: Path | None = None,
    hook_script: Path | None = None,
) -> str:
    if not path.is_file():
        return "absent"
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "unverified (MCP configuration unreadable)"
    if not isinstance(config, dict) or not isinstance(config.get("mcpServers", {}), dict):
        return "unverified (unexpected MCP configuration shape)"
    servers = config.get("mcpServers", {})
    if "supermemory" not in servers:
        return "absent"
    entry = servers["supermemory"]
    if entry is False or (isinstance(entry, dict) and (entry.get("disabled") is True or entry.get("enabled") is False)):
        return "disabled (MCP)"
    if hooks_path is not None and hooks_path.is_file() and hook_script is not None and hook_script.is_file():
        try:
            hooks_cfg = json.loads(hooks_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return "unverified (hooks configuration unreadable)"
        sm_hooks = hooks_cfg.get("supermemory") if isinstance(hooks_cfg, dict) else None
        if isinstance(sm_hooks, dict):
            required_events = ("SessionStart", "PreInvocation", "Stop")
            if all(
                isinstance(sm_hooks.get(ev), list)
                and any(_runs_supermemory_hook(item) for item in sm_hooks[ev])
                for ev in required_events
            ):
                return "enabled (MCP + hooks)"
    # The MCP object is registration evidence, not proof of required hooks or a loaded session.
    return "unverified (MCP entry present; hook activation not established)"


def measure_antigravity(home: Path, workspace: Path | None) -> tuple[dict[str, object], dict[str, object]]:
    user_dir = home / ".gemini/config/skills"
    builtin_dir = home / ".gemini/antigravity/builtin/skills"
    plugins_dir = home / ".gemini/config/plugins"
    cfg_path = home / ".gemini/config/config.json"

    user_top = collect_skills(user_dir, recursive=False)
    user_all = collect_skills(user_dir, recursive=True)
    user_nested_count = len(user_all) - len(user_top)
    builtin = collect_skills(builtin_dir, recursive=False)

    enabled_plugins: list[str] = []
    plugin_states: dict[str, bool] = {}
    if cfg_path.is_file():
        cfg = json.loads(cfg_path.read_text(encoding="utf-8", errors="replace"))
        for pname, pval in sorted(cfg.get("plugins", {}).items()):
            is_enabled = pval if isinstance(pval, bool) else not (isinstance(pval, dict) and pval.get("enabled") is False)
            plugin_states[pname] = is_enabled
            if is_enabled:
                enabled_plugins.append(pname)

    plugin_skills: list[dict[str, object]] = []
    for pname in enabled_plugins:
        pdir = plugins_dir / pname
        if pdir.is_dir():
            plugin_skills.extend(collect_skills(pdir, recursive=True))

    ws_skills: list[dict[str, object]] = []
    if workspace and (workspace / ".agents/skills").is_dir():
        ws_skills = collect_skills(workspace / ".agents/skills", recursive=True)

    projectless = user_top + builtin + plugin_skills
    with_ws = projectless + ws_skills

    # Internal duplicates within user_top + builtin (plugin overlaps reported separately)
    internal_dups = find_duplicates(user_top + builtin)
    plugin_overlaps = find_duplicates(user_top + plugin_skills)

    budget = BUDGETS["antigravity"]
    total_chars = sum(int(x["line_chars"]) for x in with_ws)
    proj_chars = sum(int(x["line_chars"]) for x in projectless)

    report = {
        "client": "antigravity",
        "workspace": str(workspace) if workspace else None,
        "projectless_skills": len(projectless),
        "projectless_chars": proj_chars,
        "workspace_skills": len(ws_skills),
        "workspace_chars": sum(int(x["line_chars"]) for x in ws_skills),
        "total_skills": len(with_ws),
        "total_chars": total_chars,
        "breakdown": {
            "user_top": {"count": len(user_top), "chars": sum(int(x["line_chars"]) for x in user_top)},
            "user_nested_unloaded": {"count": user_nested_count},
            "builtin": {"count": len(builtin), "chars": sum(int(x["line_chars"]) for x in builtin)},
            "enabled_plugins": {
                "plugins": len(enabled_plugins),
                "count": len(plugin_skills),
                "chars": sum(int(x["line_chars"]) for x in plugin_skills),
            },
            "workspace_agents_skills": {
                "count": len(ws_skills),
                "chars": sum(int(x["line_chars"]) for x in ws_skills),
            },
        },
        "budget_warn": budget["warn"],
        "budget_cliff": budget["cliff"],
        "headroom_to_cliff": budget["cliff"] - total_chars,
        "headroom_projectless": budget["cliff"] - proj_chars,
        "status": "OVERFLOW" if total_chars > budget["cliff"] else ("WARN" if total_chars > budget["warn"] else "OK"),
        "internal_duplicates": internal_dups,
        "plugin_name_overlaps": sorted(plugin_overlaps.keys()),
        "top_verbose_local": [
            {"name": x["name"], "desc_chars": x["desc_chars"], "line_chars": x["line_chars"]}
            for x in sorted(user_top, key=lambda r: int(r["desc_chars"]), reverse=True)[:10]
        ],
    }

    cloudflare_state = plugin_flag(plugin_states, "cloudflare")
    parity = {
        "superpowers": plugin_flag(plugin_states, "superpowers"),
        "cloudflare": cloudflare_state if cloudflare_state == "absent" else f"{cloudflare_state} (plugin)",
        "supermemory": antigravity_supermemory_state(
            home / ".gemini/config/mcp_config.json",
            hooks_path=home / ".gemini/config/hooks.json",
            hook_script=home / ".gemini/config/hooks/supermemory_hook.py",
        ),
    }
    return report, parity


def measure_claude(home: Path, workspace: Path | None) -> tuple[dict[str, object], dict[str, object]]:
    user_skills = collect_skills(home / ".claude/skills", recursive=False)
    settings_path = home / ".claude/settings.json"
    installed_path = home / ".claude/plugins/installed_plugins.json"

    enabled_map: dict[str, bool] = {}
    if settings_path.is_file():
        settings = json.loads(settings_path.read_text(encoding="utf-8", errors="replace"))
        enabled_map = {k: bool(v) for k, v in settings.get("enabledPlugins", {}).items()}

    installed_plugins: dict[str, list[dict[str, object]]] = {}
    if installed_path.is_file():
        raw = json.loads(installed_path.read_text(encoding="utf-8", errors="replace"))
        installed_plugins = raw.get("plugins", {})

    plugin_skills: list[dict[str, object]] = []
    enabled_plugin_names: list[str] = []
    for pid, is_on in sorted(enabled_map.items()):
        if not is_on:
            continue
        enabled_plugin_names.append(pid)
        entries = installed_plugins.get(pid) or []
        chosen_path: Path | None = None
        for entry in entries:
            if entry.get("scope") == "user" and entry.get("installPath"):
                chosen_path = Path(str(entry["installPath"]))
                break
        if chosen_path is None and entries and entries[0].get("installPath"):
            chosen_path = Path(str(entries[0]["installPath"]))
        if chosen_path and chosen_path.is_dir():
            plugin_skills.extend(collect_skills(chosen_path, recursive=True))

    ws_skills: list[dict[str, object]] = []
    if workspace and (workspace / ".claude/skills").is_dir():
        ws_dir = workspace / ".claude/skills"
        if ws_dir.resolve() != (home / ".claude/skills").resolve():
            ws_skills = collect_skills(ws_dir, recursive=True)

    all_skills = user_skills + plugin_skills + ws_skills
    internal_dups = find_duplicates(user_skills)
    budget = BUDGETS["claude"]
    total_chars = sum(int(x["line_chars"]) for x in all_skills)

    report = {
        "client": "claude",
        "total_skills": len(all_skills),
        "total_chars": total_chars,
        "breakdown": {
            "user_skills": {"count": len(user_skills), "chars": sum(int(x["line_chars"]) for x in user_skills)},
            "enabled_plugins": {
                "plugins": len(enabled_plugin_names),
                "count": len(plugin_skills),
                "chars": sum(int(x["line_chars"]) for x in plugin_skills),
            },
            "workspace_claude_skills": {
                "count": len(ws_skills),
                "chars": sum(int(x["line_chars"]) for x in ws_skills),
            },
        },
        "budget_warn": budget["warn"],
        "budget_cliff": budget["cliff"],
        "headroom_to_cliff": budget["cliff"] - total_chars,
        "status": "OVERFLOW" if total_chars > budget["cliff"] else ("WARN" if total_chars > budget["warn"] else "OK"),
        "internal_duplicates": internal_dups,
    }

    def claude_plug(substr: str) -> str:
        matches = {k: v for k, v in enabled_map.items() if substr in k.lower()}
        if not matches:
            return "absent"
        return "enabled" if any(matches.values()) else "disabled"

    parity = {
        "superpowers": claude_plug("superpowers@"),
        "cloudflare": f"{claude_plug('cloudflare')} (plugin)",
        "supermemory": f"{claude_plug('supermemory')} (plugin)",
    }
    return report, parity


def parse_codex_plugins(toml_path: Path) -> dict[str, bool]:
    """Read only [plugins.*] enabled flags from codex config.toml; never read secrets."""
    states: dict[str, bool] = {}
    if not toml_path.is_file():
        return states
    current_plugin: str | None = None
    for line in toml_path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if s.startswith("["):
            m = re.match(r'^\[plugins\."([^"]+)"\]$', s)
            current_plugin = m.group(1) if m else None
            continue
        if current_plugin:
            em = re.match(r"^enabled\s*=\s*(true|false)\b", s, re.I)
            if em:
                states[current_plugin] = em.group(1).lower() == "true"
    return states


def codex_disabled_skill_paths(toml_path: Path) -> set[Path]:
    """Read [[skills.config]] entries with enabled = false from codex config.toml."""
    disabled: set[Path] = set()
    if not toml_path.is_file():
        return disabled
    try:
        with toml_path.open("rb") as config_file:
            config = tomllib.load(config_file)
    except (OSError, ValueError):
        return disabled
    entries = config.get("skills", {}).get("config", []) if isinstance(config.get("skills"), dict) else []
    if not isinstance(entries, list):
        return disabled
    for entry in entries:
        if isinstance(entry, dict) and entry.get("enabled") is False and isinstance(entry.get("path"), str):
            try:
                disabled.add(Path(entry["path"]).resolve())
            except OSError:
                continue
    return disabled


def _codex_supermemory_hooks_active(config: dict, legacy_dir: Path, hooks_path: Path | None) -> bool:
    if not legacy_dir.is_dir() or hooks_path is None or not hooks_path.is_file():
        return False
    try:
        hooks_cfg = json.loads(hooks_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    hooks_map = hooks_cfg.get("hooks") if isinstance(hooks_cfg, dict) else None
    if not isinstance(hooks_map, dict):
        return False
    hooks_state = config.get("hooks", {}).get("state", {}) if isinstance(config.get("hooks"), dict) else {}
    hooks_state_norm = {
        str(k).replace("\\", "/").lower(): v for k, v in hooks_state.items()
    } if isinstance(hooks_state, dict) else {}
    hooks_path_norm = str(hooks_path).replace("\\", "/").lower()
    required = [
        ("SessionStart", "session_start", "session-start.js"),
        ("UserPromptSubmit", "user_prompt_submit", "recall.js"),
        ("Stop", "stop", "flush.js"),
    ]
    for event_key, state_key, script_name in required:
        if not (legacy_dir / script_name).is_file():
            return False
        groups = hooks_map.get(event_key)
        if not isinstance(groups, list):
            return False
        matched = False
        for g_idx, group in enumerate(groups):
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                continue
            for h_idx, hook in enumerate(group["hooks"]):
                if script_name not in json.dumps(hook):
                    continue
                state_entry = hooks_state_norm.get(f"{hooks_path_norm}:{state_key}:{g_idx}:{h_idx}")
                if isinstance(state_entry, dict) and state_entry.get("enabled") is False:
                    continue
                matched = True
                break
            if matched:
                break
        if not matched:
            return False
    return True


def codex_supermemory_state(toml_path: Path, legacy_dir: Path, hooks_path: Path | None = None) -> str:
    legacy_present = legacy_dir.is_dir()
    if not toml_path.is_file():
        return "unverified (local files only)" if legacy_present else "absent"
    try:
        with toml_path.open("rb") as config_file:
            config = tomllib.load(config_file)
    except (OSError, ValueError):
        return "unverified (configuration unreadable)"
    plugins, servers = config.get("plugins", {}), config.get("mcp_servers", {})
    if not isinstance(plugins, dict) or not isinstance(servers, dict):
        return "unverified (unexpected configuration shape)"
    records = [
        value for key, value in plugins.items()
        if key.lower().split("@", 1)[0] in {"supermemory", "codex-supermemory"}
    ]
    if "supermemory" in servers:
        records.append(servers["supermemory"])
    if records:
        if not legacy_present and all(
            isinstance(record, dict) and (record.get("enabled") is False or record.get("disabled") is True)
            for record in records
        ):
            return "disabled (local config)"
        has_active_record = any(
            not (isinstance(record, dict) and (record.get("enabled") is False or record.get("disabled") is True))
            for record in records
        )
        if has_active_record and _codex_supermemory_hooks_active(config, legacy_dir, hooks_path):
            return "enabled (MCP + hooks)"
        return "unverified (local registration; hook activation not established)"
    return "unverified (local files only)" if legacy_present else "absent"


def measure_codex(home: Path) -> tuple[dict[str, object], dict[str, object]]:
    codex_dir = home / ".codex/skills"
    agents_dir = home / ".agents/skills"
    cache_dir = home / ".codex/plugins/cache"
    toml_path = home / ".codex/config.toml"

    disabled_skill_paths = codex_disabled_skill_paths(toml_path)
    codex_skills = [
        s for s in collect_skills(codex_dir, recursive=True)
        if Path(str(s["path"])).resolve() not in disabled_skill_paths
    ]
    shared_skills = [
        s for s in collect_skills(agents_dir, recursive=False)
        if Path(str(s["path"])).resolve() not in disabled_skill_paths
    ]
    plugin_states = parse_codex_plugins(toml_path)

    plugin_skills: list[dict[str, object]] = []
    enabled_plugins = [k for k, v in sorted(plugin_states.items()) if v]
    for pid in enabled_plugins:
        if "@" not in pid:
            continue
        pname, marketplace = pid.split("@", 1)
        pdir = cache_dir / marketplace / pname
        if not pdir.is_dir():
            continue
        # Pick latest version subdir if versioned, else scan pdir directly
        if (pdir / "SKILL.md").is_file() or (pdir / "skills").is_dir():
            plugin_skills.extend(collect_skills(pdir, recursive=True))
        else:
            versions = [d for d in pdir.iterdir() if d.is_dir()]
            if versions:
                newest = max(versions, key=lambda d: d.stat().st_mtime)
                plugin_skills.extend(collect_skills(newest, recursive=True))

    all_skills = codex_skills + shared_skills + plugin_skills
    internal_dups = find_duplicates(codex_skills)
    cross_dups = find_duplicates(codex_skills + shared_skills)
    budget = BUDGETS["codex"]
    total_chars = sum(int(x["line_chars"]) for x in all_skills)
    xml_envelope_overhead = len("<skills_instructions>\n</skills_instructions>\n")
    xml_chars = xml_envelope_overhead + sum(int(x.get("xml_chars", 0)) for x in all_skills)
    over_200_desc = sorted(str(x["name"]) for x in all_skills if int(x.get("desc_chars", 0)) > PER_DESC_WARN_CHARS)

    report = {
        "client": "codex",
        "total_skills": len(all_skills),
        "total_chars": total_chars,
        "xml_chars": xml_chars,
        "per_desc_warnings": over_200_desc,
        "breakdown": {
            "codex_skills": {"count": len(codex_skills), "chars": sum(int(x["line_chars"]) for x in codex_skills)},
            "shared_agents_skills": {"count": len(shared_skills), "chars": sum(int(x["line_chars"]) for x in shared_skills)},
            "enabled_plugins": {
                "plugins": len(enabled_plugins),
                "count": len(plugin_skills),
                "chars": sum(int(x["line_chars"]) for x in plugin_skills),
            },
        },
        "budget_warn": budget["warn"],
        "budget_cliff": budget["cliff"],
        "headroom_to_cliff": budget["cliff"] - total_chars,
        "status": "OVERFLOW" if total_chars > budget["cliff"] else ("WARN" if total_chars > budget["warn"] else "OK"),
        "internal_duplicates": internal_dups,
        "shared_agents_overlaps": sorted(k for k in cross_dups if k not in internal_dups),
    }

    has_cf_shared = any(s["name"] in ("cloudflare", "cf-cli") for s in shared_skills)
    sp_state = plugin_states.get("superpowers@superpowers-marketplace")
    parity = {
        "superpowers": "enabled" if sp_state else ("disabled" if sp_state is False else "absent"),
        "cloudflare": "umbrella+cf-cli (.agents/skills+MCP)" if has_cf_shared else "MCP-only/absent",
        "supermemory": codex_supermemory_state(
            toml_path,
            home / ".codex/supermemory",
            hooks_path=home / ".codex/hooks.json",
        ),
    }
    return report, parity


def parse_hermes_skills_config(yaml_path: Path) -> tuple[list[str], set[str]]:
    """Read only skills.external_dirs and skills.disabled from Hermes config.yaml."""
    ext_dirs: list[str] = []
    disabled: set[str] = set()
    if not yaml_path.is_file():
        return ext_dirs, disabled
    in_skills = False
    section: str | None = None
    for line in yaml_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if re.match(r"^skills:\s*$", line):
            in_skills = True
            section = None
            continue
        if in_skills and re.match(r"^\S", line) and not line.startswith("#"):
            break
        if not in_skills:
            continue
        if re.match(r"^\s+external_dirs:\s*$", line):
            section = "external_dirs"
            continue
        if re.match(r"^\s+disabled:\s*$", line):
            section = "disabled"
            continue
        if re.match(r"^\s+[A-Za-z0-9_-]+:", line):
            section = None
            continue
        m = re.match(r"^\s*-\s+(.+?)\s*$", line)
        if m:
            val = m.group(1).strip().strip("\"'")
            if section == "external_dirs":
                ext_dirs.append(val)
            elif section == "disabled":
                disabled.add(val.lower())
    return ext_dirs, disabled


def measure_hermes(home: Path) -> tuple[dict[str, object], dict[str, object]]:
    h_root = home / "AppData/Local/hermes"
    own_skills = collect_skills(h_root / "skills", recursive=True)
    ext_dirs, disabled = parse_hermes_skills_config(h_root / "config.yaml")

    ext_skills: list[dict[str, object]] = []
    for raw_dir in ext_dirs:
        p = resolve_home_path(raw_dir, home)
        ext_skills.extend(collect_skills(p, recursive=False))

    active_own = [s for s in own_skills if str(s["name"]).lower() not in disabled]
    active_ext = [s for s in ext_skills if str(s["name"]).lower() not in disabled]
    all_active = active_own + active_ext

    internal_dups = find_duplicates(active_own)
    cross_dups = find_duplicates(all_active)
    budget = BUDGETS["hermes"]
    total_chars = sum(int(x["line_chars"]) for x in all_active)

    report = {
        "client": "hermes",
        "total_skills": len(all_active),
        "total_chars": total_chars,
        "breakdown": {
            "hermes_own_active": {"count": len(active_own), "chars": sum(int(x["line_chars"]) for x in active_own)},
            "external_dirs_active": {"count": len(active_ext), "chars": sum(int(x["line_chars"]) for x in active_ext)},
            "disabled_configured": len(disabled),
        },
        "budget_warn": budget["warn"],
        "budget_cliff": budget["cliff"],
        "headroom_to_cliff": budget["cliff"] - total_chars,
        "status": "OVERFLOW" if total_chars > budget["cliff"] else ("WARN" if total_chars > budget["warn"] else "OK"),
        "internal_duplicates": internal_dups,
        "external_overlaps": sorted(k for k in cross_dups if k not in internal_dups),
    }

    has_cf = any(s["name"] in ("cloudflare", "cf-cli") for s in all_active)
    has_sm = (h_root / "plugins/supermemory").is_dir()
    parity = {
        "superpowers": "absent",
        "cloudflare": "umbrella+cf-cli (.agents/skills)" if has_cf else "absent",
        "supermemory": "enabled (native provider)" if has_sm else "absent",
    }
    return report, parity


def measure_grok(home: Path) -> tuple[dict[str, object], dict[str, object]]:
    skills = collect_skills(home / ".grok/skills", recursive=True)
    internal_dups = find_duplicates(skills)
    budget = BUDGETS["grok"]
    total_chars = sum(int(x["line_chars"]) for x in skills)

    report = {
        "client": "grok",
        "total_skills": len(skills),
        "total_chars": total_chars,
        "budget_warn": budget["warn"],
        "budget_cliff": budget["cliff"],
        "headroom_to_cliff": budget["cliff"] - total_chars,
        "status": "OVERFLOW" if total_chars > budget["cliff"] else ("WARN" if total_chars > budget["warn"] else "OK"),
        "internal_duplicates": internal_dups,
    }

    has_cf = any("cloudflare" in str(s["name"]).lower() or s["name"] == "cf-cli" for s in skills)
    parity = {
        "superpowers": "absent",
        "cloudflare": "local skills" if has_cf else "absent",
        "supermemory": "hosted MCP",
    }
    return report, parity


def compute_parity_mismatches(parity_map: dict[str, dict[str, str]]) -> list[dict[str, object]]:
    mismatches: list[dict[str, object]] = []
    # superpowers: disabled in Claude & Codex -> flag if still enabled anywhere (e.g., Antigravity)
    sp = {c: v["superpowers"] for c, v in parity_map.items()}
    if any(s == "enabled" for s in sp.values()) and any(s == "disabled" for s in sp.values()):
        mismatches.append({
            "plugin": "superpowers",
            "severity": "WARN",
            "detail": "Enabled in some clients while explicitly disabled in others",
            "states": sp,
        })
    # cloudflare: check whether multiple heavy copies remain enabled
    cf = {c: v["cloudflare"] for c, v in parity_map.items()}
    enabled_cf_plugins = [c for c, s in cf.items() if "enabled" in s]
    if len(enabled_cf_plugins) >= 2:
        mismatches.append({
            "plugin": "cloudflare",
            "severity": "INFO",
            "detail": f"Full Cloudflare plugin enabled in {len(enabled_cf_plugins)} clients ({', '.join(enabled_cf_plugins)})",
            "states": cf,
        })
    # Supermemory: surface missing, disabled and unverified routes separately in the states.
    sm = {c: v["supermemory"] for c, v in parity_map.items()}
    if any(s.split(" ", 1)[0] in {"absent", "disabled", "unverified"} for s in sm.values()):
        mismatches.append({
            "plugin": "supermemory",
            "severity": "WARN",
            "detail": "Supermemory route missing, disabled or unverified on one or more clients",
            "states": sm,
        })
    return mismatches


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only cross-client skill budget & parity checker.")
    parser.add_argument("--home", type=Path, default=HOME, help="User home directory.")
    parser.add_argument("--workspace", type=Path, default=DEFAULT_WORKSPACE, help="Workspace repo for Antigravity/Claude.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    parser.add_argument("--report-only", action="store_true", help="Always exit 0 (report without failing gate).")
    args = parser.parse_args(argv)

    home = args.home
    workspace = args.workspace if args.workspace and args.workspace.exists() else None

    ag_rep, ag_par = measure_antigravity(home, workspace)
    cl_rep, cl_par = measure_claude(home, workspace)
    cx_rep, cx_par = measure_codex(home)
    hm_rep, hm_par = measure_hermes(home)
    gr_rep, gr_par = measure_grok(home)

    clients = [ag_rep, cl_rep, cx_rep, hm_rep, gr_rep]
    parity = {
        "antigravity": ag_par,
        "claude": cl_par,
        "codex": cx_par,
        "hermes": hm_par,
        "grok": gr_par,
    }
    mismatches = compute_parity_mismatches(parity)

    overflows = [c["client"] for c in clients if c["status"] == "OVERFLOW"]
    dup_clients = {c["client"]: c["internal_duplicates"] for c in clients if c["internal_duplicates"]}
    gate_ok = (len(overflows) == 0) and (len(dup_clients) == 0)

    payload = {
        "read_only": True,
        "gate_ok": gate_ok,
        "overflow_clients": overflows,
        "duplicate_clients": dup_clients,
        "clients": clients,
        "plugin_parity": parity,
        "plugin_parity_mismatches": mismatches,
    }

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print("=== Cross-Client Skill Budget Report (read-only) ===")
        for c in clients:
            extra = ""
            if c["client"] == "antigravity":
                extra = f" (projectless={c['projectless_chars']:,}c, ws={c['workspace_chars']:,}c)"
            elif c["client"] == "codex":
                extra = f" (xml={c.get('xml_chars', 0):,}c, warn_desc>200={len(c.get('per_desc_warnings', []))})"
            dups = list(c["internal_duplicates"].keys())
            print(
                f"  {c['client']:12s}: {c['total_skills']:3d} skills | "
                f"{c['total_chars']:6,d} chars | cliff={c['budget_cliff']:,d} | "
                f"headroom={c['headroom_to_cliff']:+7,d} | {c['status']}{extra}"
                + (f" | DUPS={dups}" if dups else "")
            )
        print("\n=== Cross-Client Plugin Parity (superpowers / cloudflare / supermemory) ===")
        for cname, pmap in parity.items():
            print(
                f"  {cname:12s}: superpowers={pmap['superpowers']} | "
                f"cloudflare={pmap['cloudflare']} | supermemory={pmap['supermemory']}"
            )
        if mismatches:
            print("\n=== Plugin Parity Mismatches ===")
            for m in mismatches:
                print(f"  [{m['severity']}] {m['plugin']}: {m['detail']}")
        print(
            f"\nGATE: {'PASS' if gate_ok else 'FAIL'} "
            f"(overflows={overflows or 'none'}, internal_dups={list(dup_clients.keys()) or 'none'})"
        )

    if args.report_only:
        return 0
    return 0 if gate_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
