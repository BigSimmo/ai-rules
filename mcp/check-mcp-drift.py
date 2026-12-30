#!/usr/bin/env python3
"""Read-only MCP configuration drift auditor.

Compare names, enabled state and explicit metadata only. Catalog endpoints
follow host_binding. Optional live_mcp_servers.metadata[server] fields
endpoint and tool_count override catalog values. Counts are declarations,
never inferred from allowlists or queried from a provider. A zero coverage
count means unchecked, even when all other checks passed.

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
from urllib.parse import urlsplit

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


def _host(url: Any) -> str | None:
    """Accept a single literal HTTP(S) URL, ignoring credentials, path and port."""
    if not isinstance(url, str) or re.search(r"[\s\x00-\x1f\x7f\\]", url):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
        _ = parts.port  # Reject malformed or out-of-range ports.
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not host:
        return None
    if ":" in host:  # urlsplit validates bracketed IPv6.
        return host if "%" not in host else None
    host = host.removesuffix(".")
    if all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in host.split(".")):
        return host
    return None


def _declared_host(tool: dict, override: dict) -> str | None:
    if "endpoint" in override:
        return _host(override["endpoint"])
    binding = tool.get("host_binding")
    if binding == "cloud":
        return _host(tool.get("cloud_endpoint"))
    if binding == "pc-local":
        return _host(tool.get("local_endpoint"))
    return _single_host(tool, ("local_endpoint", "cloud_endpoint"))


def _single_host(entry: dict, keys: tuple[str, ...]) -> str | None:
    urls = [entry[k] for k in keys if k in entry]
    return _host(urls[0]) if len(urls) == 1 else None


def _count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _split_servers(servers: dict[str, Any]) -> dict[str, Any]:
    enabled: list[str] = []
    disabled: list[str] = []
    metadata = {}
    if not all(isinstance(name, str) for name in servers):
        raise ValueError("invalid server names")
    for name in sorted(servers):
        entry = servers[name] if isinstance(servers[name], dict) else {}
        metadata[name] = {
            "endpoint_host": _single_host(entry, ("url", "httpUrl", "serverUrl")),
            "tool_count": _count(entry.get("tool_count")),
        }
        if _is_disabled_entry(servers[name]):
            disabled.append(name)
        else:
            enabled.append(name)
    return {"enabled": enabled, "disabled": disabled, "metadata": metadata}


def _read_json_servers(path: Path, keys: tuple[str, ...] = ("mcpServers", "mcp_servers")) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    raw = path.read_text(encoding="utf-8-sig")
    if not raw.strip():
        return _split_servers({})
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"unexpected JSON object shape in {path.name}")
    for key in keys:
        if key in data:
            servers = data[key] or {}
            if not isinstance(servers, dict):
                raise ValueError(f"unexpected {key} mapping in {path.name}")
            return _split_servers(servers)
    return _split_servers({})


def _read_toml_servers(path: Path, keys: tuple[str, ...] = ("mcp_servers", "mcpServers")) -> dict[str, Any] | None:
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
    return _split_servers({})


def _parse_yaml_mcp_servers_fallback(text: str) -> dict[str, Any]:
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


def _read_hermes_yaml_servers(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    if yaml is not None:
        data = yaml.safe_load(text) or {}
        if isinstance(data, dict):
            servers = data.get("mcp_servers") or {}
            if isinstance(servers, dict):
                return _split_servers(servers)
            return _split_servers({})
    return _parse_yaml_mcp_servers_fallback(text)


def _report_id(name: str) -> str:
    # A config key may itself be a URL or path. Only display simple IDs.
    return name if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) else "[redacted]"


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


def _collect_deprecated_aliases(tools: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """Map normalized deprecated alias -> (tool_id, canonical_connector)."""
    deprecated: dict[str, tuple[str, str]] = {}
    for tool_id, tool in tools.items():
        if not isinstance(tool, dict):
            continue
        aliases = tool.get("deprecated_aliases")
        if not isinstance(aliases, list):
            continue
        raw_canonical = tool.get("canonical_connector")
        canonical = raw_canonical if isinstance(raw_canonical, str) and raw_canonical.strip() else str(tool_id)
        for alias in aliases:
            if not isinstance(alias, str):
                continue
            norm_alias = _norm(alias)
            if norm_alias:
                deprecated[norm_alias] = (str(tool_id), canonical)
    return deprecated


def audit_mcp_drift(
    home: Path,
    manifest_path: Path = DEFAULT_MANIFEST,
    *,
    require_present: bool = False,
) -> dict[str, Any]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    clients_meta = manifest.get("clients", {})
    tools = manifest.get("tools", {})
    if not isinstance(tools, dict):
        raise ValueError("invalid metadata mapping")
    deprecated_map = _collect_deprecated_aliases(tools)
    results: list[dict[str, Any]] = []
    drift_count = 0

    for cid, cmeta in clients_meta.items():
        if cid not in CLIENT_LOADERS:
            results.append({
                "client": _report_id(cid),
                "status": "skipped",
                "reason": "non-local client",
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
        common = sorted((set(exp_enabled) | set(exp_disabled)) & actual["metadata"].keys())
        checked = {"endpoint_host": 0, "tool_count": 0}
        diff.update({field: [] for field in checked})
        overrides = expected.get("metadata", {})
        if not isinstance(overrides, dict):
            raise ValueError("invalid metadata mapping")
        for name in common:
            tool = tools.get(name, {})
            override = overrides.get(name, {})
            if not isinstance(tool, dict) or not isinstance(override, dict):
                continue
            declared = {
                "endpoint_host": _declared_host(tool, override),
                "tool_count": _count(override.get("tool_count", tool.get("tool_count"))),
            }
            for field, baseline in declared.items():
                observed = actual["metadata"][name][field]
                if baseline is not None and observed is not None:
                    checked[field] += 1
                    if observed != baseline:
                        diff[field].append(name)
        deprecated_present: list[dict[str, str]] = []
        for state, names in (("enabled", act_enabled), ("disabled", act_disabled)):
            for name in names:
                dep = deprecated_map.get(_norm(name))
                if dep is not None:
                    tool_id, canonical = dep
                    deprecated_present.append({
                        "id": _report_id(name),
                        "state": state,
                        "tool": _report_id(tool_id),
                        "canonical_connector": _report_id(canonical),
                    })
        serialized_diff: dict[str, Any] = {
            k: [_report_id(n) for n in names] for k, names in diff.items()
        }
        serialized_diff["deprecated_present"] = deprecated_present
        has_drift = any(serialized_diff.values())
        if has_drift:
            drift_count += 1
        results.append({
            "client": cid,
            "status": "DRIFT" if has_drift else "MATCH",
            "expected_counts": {"enabled": len(exp_enabled), "disabled": len(exp_disabled)},
            "actual_counts": {"enabled": len(act_enabled), "disabled": len(act_disabled)},
            "diff": serialized_diff,
            "metadata_checked": checked,
            "metadata_total": len(common),
            "previously_used_account_connector_matches": [_report_id(n) for n in account_provided],
            "may_be_provided_by_account_connector_or_plugin": [_report_id(n) for n in maybe_external],
        })

    return {
        "read_only": True,
        "drift_count": drift_count,
        "ok": drift_count == 0,
        "clients": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only MCP configuration drift auditor.")
    parser.add_argument("--home", type=Path, default=HOME, help="User home directory.")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST, help="Path to mcp/manifest.json.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    parser.add_argument("--report-only", action="store_true", help="Always exit 0.")
    parser.add_argument("--require-present", action="store_true", help="Fail if a local client config is missing.")
    args = parser.parse_args(argv)

    try:
        report = audit_mcp_drift(args.home, args.manifest, require_present=args.require_present)
    except CONFIG_READ_ERRORS as exc:
        error = f"unreadable manifest ({type(exc).__name__})"
        report = {"read_only": True, "ok": False, "drift_count": 1,
                  "clients": [{"client": "manifest", "status": "ERROR", "error": error}]}

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("=== Read-Only MCP Drift Audit (configuration only) ===")
        for item in report["clients"]:
            cid = item["client"]
            st = item["status"]
            if st in ("MATCH", "DRIFT"):
                ac = item["actual_counts"]
                detail = f"enabled={ac['enabled']}, disabled={ac['disabled']}"
                total = item["metadata_total"]
                detail += " | checked " + ", ".join(
                    f"{k}={v}/{total}" for k, v in item["metadata_checked"].items()
                )
                if st == "DRIFT":
                    non_empty = {
                        k: v for k, v in item["diff"].items()
                        if v and k != "deprecated_present"
                    }
                    if non_empty:
                        detail += f" | {non_empty}"
                    deprecated = item["diff"].get("deprecated_present") or []
                    if deprecated:
                        flagged = ", ".join(
                            f"{d['id']} ({d['state']}, use {d['canonical_connector']})"
                            for d in deprecated
                        )
                        detail += f" | DEPRECATED: {flagged}"
                if item.get("previously_used_account_connector_matches"):
                    detail += f" | name matches a previously used claude.ai connector (history, not proof it is connected now): {item['previously_used_account_connector_matches']}"
                if item.get("may_be_provided_by_account_connector_or_plugin"):
                    detail += f" | may be provided by account connector or plugin (not in local config): {item['may_be_provided_by_account_connector_or_plugin']}"
                print(f"  {cid:14s}: {st} ({detail})")
            else:
                reason = item.get("reason") or item.get("error") or "config absent"
                print(f"  {cid:14s}: {st} ({reason})")
        print(f"\nDRIFT GATE: {'PASS' if report['ok'] else 'FAIL'} (drift_count={report['drift_count']})")

    if args.report_only:
        return 0
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
