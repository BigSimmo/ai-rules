#!/usr/bin/env python3
"""Read-only MCP configuration drift auditor (names and enabled booleans only).

Compares live local client MCP server registrations (enabled / disabled names
ONLY -- never reads or prints secrets, tokens, headers, commands, or URLs)
against mcp/manifest.json.

Exit codes:
  0  All present local clients match mcp/manifest.json (or --report-only)
  1  Drift detected (or config unreadable / missing when --require-present)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore
except ImportError:
    yaml = None

CONFIG_READ_ERRORS = (OSError, ValueError, tomllib.TOMLDecodeError)
if yaml is not None:
    CONFIG_READ_ERRORS += (yaml.YAMLError,)

HOME = Path(os.environ.get("USERPROFILE") or os.environ.get("HOME") or Path.home())
MCP_DIR = Path(__file__).resolve().parent
DEFAULT_MANIFEST = MCP_DIR / "manifest.json"


def _is_disabled_entry(entry: Any) -> bool:
    if entry is False:
        return True
    if isinstance(entry, dict):
        if entry.get("disabled") is True or entry.get("enabled") is False:
            return True
    return False


def _split_servers(servers: dict[str, Any]) -> dict[str, list[str]]:
    enabled: list[str] = []
    disabled: list[str] = []
    for name in sorted(servers):
        if _is_disabled_entry(servers[name]):
            disabled.append(str(name))
        else:
            enabled.append(str(name))
    return {"enabled": enabled, "disabled": disabled}


def _read_json_servers(path: Path, keys: tuple[str, ...] = ("mcpServers", "mcp_servers")) -> dict[str, list[str]] | None:
    if not path.is_file():
        return None
    raw = path.read_text(encoding="utf-8-sig")
    if not raw.strip():
        return {"enabled": [], "disabled": []}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"unexpected JSON object shape in {path.name}")
    for key in keys:
        if key in data:
            servers = data[key] or {}
            if not isinstance(servers, dict):
                raise ValueError(f"unexpected {key} mapping in {path.name}")
            return _split_servers(servers)
    return {"enabled": [], "disabled": []}


def _read_toml_servers(path: Path, keys: tuple[str, ...] = ("mcp_servers", "mcpServers")) -> dict[str, list[str]] | None:
    if not path.is_file():
        return None
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    for key in keys:
        if key in data:
            servers = data[key] or {}
            if not isinstance(servers, dict):
                raise ValueError(f"unexpected {key} mapping in {path.name}")
            return _split_servers(servers)
    return {"enabled": [], "disabled": []}


def _parse_yaml_mcp_servers_fallback(text: str) -> dict[str, list[str]]:
    """Minimal indentation parser for top-level `mcp_servers:` names & enabled flags."""
    lines = text.splitlines()
    in_section = False
    section_indent = 0
    servers: dict[str, dict[str, bool]] = {}
    current_name: str | None = None
    entry_indent: int | None = None

    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        if not in_section:
            if re.match(r"^mcp_servers\s*:\s*(?:#.*)?$", stripped):
                in_section = True
                section_indent = indent
            continue
        if indent <= section_indent:
            break
        if entry_indent is None:
            entry_indent = indent
        if indent == entry_indent:
            m = re.match(r"^([A-Za-z0-9_.\-\"' ]+?)\s*:(?:\s*(?:#.*)?)?$", stripped)
            if m:
                current_name = m.group(1).strip().strip("\"'")
                servers.setdefault(current_name, {})
        elif current_name is not None and indent > entry_indent:
            em = re.match(r"^(enabled|disabled)\s*:\s*(true|false)\b", stripped, re.I)
            if em:
                servers[current_name][em.group(1).lower()] = em.group(2).lower() == "true"

    return _split_servers(servers)


def _read_hermes_yaml_servers(path: Path) -> dict[str, list[str]] | None:
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    if yaml is not None:
        data = yaml.safe_load(text) or {}
        if isinstance(data, dict):
            servers = data.get("mcp_servers") or {}
            if isinstance(servers, dict):
                return _split_servers(servers)
            return {"enabled": [], "disabled": []}
    return _parse_yaml_mcp_servers_fallback(text)


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def read_account_connectors(home: Path) -> list[str] | None:
    """Names of claude.ai account-level connectors Claude Code has used (names only).

    They are not in ~/.claude.json `mcpServers`, so a local-config read alone
    reports them as missing. Source: `claudeAiMcpEverConnected` in ~/.claude.json.
    """
    path = home / ".claude.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except CONFIG_READ_ERRORS:
        return None
    names = data.get("claudeAiMcpEverConnected") if isinstance(data, dict) else None
    if not isinstance(names, list):
        return []
    return sorted(re.sub(r"^claude\.ai\s+", "", str(n), flags=re.I) for n in names)


def _provided_by_account(expected: str, connectors: list[str]) -> bool:
    e = _norm(expected)
    return bool(e) and any(_norm(c) == e for c in connectors)


CLIENT_LOADERS = {
    "claude_code": (".claude.json", lambda p: _read_json_servers(p, ("mcpServers",))),
    "codex": (".codex/config.toml", lambda p: _read_toml_servers(p, ("mcp_servers",))),
    "antigravity": (".gemini/config/mcp_config.json", lambda p: _read_json_servers(p, ("mcpServers",))),
    "grok": (".grok/config.toml", lambda p: _read_toml_servers(p, ("mcp_servers", "mcpServers"))),
    "hermes_local": ("AppData/Local/hermes/config.yaml", _read_hermes_yaml_servers),
    "gemini_cli": (".gemini/settings.json", lambda p: _read_json_servers(p, ("mcpServers",))),
    "copilot_cli": (".copilot/mcp-config.json", lambda p: _read_json_servers(p, ("mcpServers",))),
}


def audit_mcp_drift(
    home: Path,
    manifest_path: Path = DEFAULT_MANIFEST,
    *,
    require_present: bool = False,
) -> dict[str, Any]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    clients_meta = manifest.get("clients", {})
    results: list[dict[str, Any]] = []
    drift_count = 0

    for cid, cmeta in clients_meta.items():
        if cid not in CLIENT_LOADERS:
            results.append({
                "client": cid,
                "status": "skipped",
                "reason": f"non-local host_type={cmeta.get('host_type')}",
            })
            continue

        rel_cfg, loader = CLIENT_LOADERS[cid]
        cfg_path = home / rel_cfg
        expected = cmeta.get("live_mcp_servers", {})
        exp_enabled = sorted(str(x) for x in expected.get("enabled", []))
        exp_disabled = sorted(str(x) for x in expected.get("disabled", []))

        try:
            actual = loader(cfg_path)
        except CONFIG_READ_ERRORS as exc:
            drift_count += 1
            results.append({
                "client": cid,
                "config_rel": rel_cfg,
                "status": "ERROR",
                "error": f"unreadable config ({type(exc).__name__})",
            })
            continue

        if actual is None:
            status = "MISSING" if require_present else "absent"
            if require_present:
                drift_count += 1
            results.append({
                "client": cid,
                "config_rel": rel_cfg,
                "status": status,
            })
            continue

        act_enabled = actual["enabled"]
        act_disabled = actual["disabled"]
        diff = {
            "extra_enabled": sorted(set(act_enabled) - set(exp_enabled)),
            "missing_enabled": sorted(set(exp_enabled) - set(act_enabled)),
            "extra_disabled": sorted(set(act_disabled) - set(exp_disabled)),
            "missing_disabled": sorted(set(exp_disabled) - set(act_disabled)),
        }
        account_provided: list[str] = []
        maybe_external: list[str] = []
        if cid == "claude_code":
            connectors = read_account_connectors(home) or []
            declared_external = sorted({str(x) for x in cmeta.get("external_servers", [])})
            # History is evidence only, not proof of current availability: a missing
            # expected server stays in the diff (drift) and is merely annotated.
            account_provided = [n for n in diff["missing_enabled"] if _provided_by_account(n, connectors)]
            # External servers are classified on their own, independent of the local diff.
            maybe_external = [n for n in declared_external if n not in act_enabled]
        if cid == "claude_code":
            # Declared external servers may also be registered locally without being drift.
            diff["extra_enabled"] = [n for n in diff["extra_enabled"] if n not in declared_external]
        has_drift = any(diff.values())
        if has_drift:
            drift_count += 1
        results.append({
            "client": cid,
            "config_rel": rel_cfg,
            "status": "DRIFT" if has_drift else "MATCH",
            "expected_counts": {"enabled": len(exp_enabled), "disabled": len(exp_disabled)},
            "actual_counts": {"enabled": len(act_enabled), "disabled": len(act_disabled)},
            "diff": diff,
            "previously_used_account_connector_matches": account_provided,
            "may_be_provided_by_account_connector_or_plugin": maybe_external,
        })

    return {
        "read_only": True,
        "manifest": str(manifest_path),
        "drift_count": drift_count,
        "ok": drift_count == 0,
        "clients": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only MCP server-name drift auditor.")
    parser.add_argument("--home", type=Path, default=HOME, help="User home directory.")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST, help="Path to mcp/manifest.json.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    parser.add_argument("--report-only", action="store_true", help="Always exit 0.")
    parser.add_argument("--require-present", action="store_true", help="Fail if a local client config is missing.")
    args = parser.parse_args(argv)

    report = audit_mcp_drift(args.home, args.manifest, require_present=args.require_present)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("=== Read-Only MCP Drift Audit (server names only; zero secrets) ===")
        for item in report["clients"]:
            cid = item["client"]
            st = item["status"]
            if st in ("MATCH", "DRIFT"):
                ac = item["actual_counts"]
                detail = f"enabled={ac['enabled']}, disabled={ac['disabled']}"
                if st == "DRIFT":
                    non_empty = {k: v for k, v in item["diff"].items() if v}
                    detail += f" | {non_empty}"
                if item.get("previously_used_account_connector_matches"):
                    detail += f" | name matches a previously used claude.ai connector (history, not proof it is connected now): {item['previously_used_account_connector_matches']}"
                if item.get("may_be_provided_by_account_connector_or_plugin"):
                    detail += f" | may be provided by account connector or plugin (not in local config): {item['may_be_provided_by_account_connector_or_plugin']}"
                print(f"  {cid:14s}: {st} ({detail})")
            else:
                reason = item.get("reason") or item.get("error") or item.get("config_rel", "")
                print(f"  {cid:14s}: {st} ({reason})")
        print(f"\nDRIFT GATE: {'PASS' if report['ok'] else 'FAIL'} (drift_count={report['drift_count']})")

    if args.report_only:
        return 0
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
