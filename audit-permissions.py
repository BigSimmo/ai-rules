#!/usr/bin/env python3
"""Read-only auditor for permissions-matrix.json, WA Health PERMISSIONS.md, and runtime configs.

Never reads or prints secret values, API keys, tokens, or raw config contents.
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
except ImportError:  # pragma: no cover
    yaml = None

VALID_LEVELS = frozenset({"allowed", "never", "2step_telegram", "confirm_in_chat", "confirm_owner_exact"})
REQUIRED_ENTRY_FIELDS = (
    "id",
    "capability",
    "level",
    "applies_to",
    "enforced_by",
    "approved_by",
    "approved_date",
    "notes",
)
MANDATORY_HARD_LINES = {
    "mail.wa_health.send": "never",
    "git.push_main_or_force": "never",
    "supermemory.phi_or_secrets": "never",
    "projects.psychsift_wardflow_isolation": "never",
}
RUNTIME_CONFIG_SPECS = (
    ("claude", ".claude/settings.json", "json"),
    ("codex", ".codex/config.toml", "toml"),
    ("gemini", ".gemini/config/config.json", "json"),
    ("grok", ".grok/config.toml", "toml"),
    ("hermes", "AppData/Local/hermes/config.yaml", "yaml"),
    ("hermes_joshmail", "AppData/Local/hermes/profiles/joshmail/config.yaml", "yaml"),
    ("hermes_questions", "AppData/Local/hermes/profiles/questions/config.yaml", "yaml"),
)

# Positive send authorization patterns that would contradict WA Health Draft-Only policy.
WA_HEALTH_SEND_CONTRADICTIONS = (
    re.compile(r"wa\s*health[^\n.]{0,80}\b(?:send|sending|auto-?send|reply|forward)\s+(?:is\s+)?(?:allowed|enabled|permitted)", re.I),
    re.compile(r"(?:allow|enable|permit)\s+wa\s*health\s+(?:mail\s+)?(?:send|sending|reply|forward)", re.I),
    re.compile(r"mail\.wa_health\.send\s*[:=]\s*['\"]?(?:allowed|2step_telegram|confirm_in_chat)['\"]?", re.I),
    re.compile(r"wa\s*health[^\n.]{0,80}telegram\s+send\s+button\s+(?:is\s+)?(?:enabled|allowed|shown)", re.I),
)


def validate_matrix(matrix_path: Path) -> tuple[dict[str, Any] | None, list[str]]:
    errors: list[str] = []
    if not matrix_path.is_file():
        return None, [f"Permissions matrix not found: {matrix_path}"]
    try:
        data = json.loads(matrix_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, [f"Permissions matrix is unreadable or invalid JSON ({type(exc).__name__})"]

    if not isinstance(data, dict):
        return None, ["Permissions matrix root must be a JSON object"]
    if data.get("schema_version") != 1:
        errors.append("Permissions matrix schema_version must equal 1")

    entries = data.get("entries")
    if not isinstance(entries, list) or not entries:
        errors.append("Permissions matrix entries must be a non-empty list")
        return None, errors

    by_id: dict[str, dict[str, Any]] = {}
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            errors.append(f"Entry {idx} must be a JSON object")
            continue
        missing = [field for field in REQUIRED_ENTRY_FIELDS if field not in entry]
        if missing:
            errors.append(f"Entry {idx} missing required fields: {', '.join(missing)}")
            continue
        entry_id = entry.get("id")
        if not isinstance(entry_id, str) or not entry_id.strip():
            errors.append(f"Entry {idx} has invalid id")
            continue
        if entry_id in by_id:
            errors.append(f"Duplicate permission id: {entry_id}")
            continue
        level = entry.get("level")
        if level not in VALID_LEVELS:
            errors.append(f"Entry {entry_id} has invalid level: {level!r}")
        for str_field in ("capability", "approved_by", "approved_date", "notes"):
            val = entry.get(str_field)
            if not isinstance(val, str) or not val.strip():
                errors.append(f"Entry {entry_id} has empty/non-string {str_field}")
        for list_field in ("applies_to", "enforced_by"):
            val = entry.get(list_field)
            if not isinstance(val, list) or not val or not all(isinstance(x, str) and x.strip() for x in val):
                errors.append(f"Entry {entry_id} must have non-empty string list for {list_field}")
        by_id[entry_id] = entry

    for invariant_id, expected_level in MANDATORY_HARD_LINES.items():
        if invariant_id not in by_id:
            errors.append(f"Missing mandatory hard-line entry: {invariant_id}")
        elif by_id[invariant_id].get("level") != expected_level:
            errors.append(
                f"Mandatory hard-line violation for {invariant_id}: expected {expected_level!r}, "
                f"got {by_id[invariant_id].get('level')!r}"
            )

    return {"schema_version": data.get("schema_version"), "entries_by_id": by_id, "count": len(entries)}, errors


def check_permissions_md(permissions_md_path: Path, entries_by_id: dict[str, dict[str, Any]] | None) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    if not permissions_md_path.is_file():
        return {"path": str(permissions_md_path), "exists": False, "draft_only_confirmed": False}, [
            f"WA Health PERMISSIONS.md not found: {permissions_md_path}"
        ]
    try:
        text = permissions_md_path.read_text(encoding="utf-8")
    except OSError as exc:
        return {"path": str(permissions_md_path), "exists": True, "draft_only_confirmed": False}, [
            f"WA Health PERMISSIONS.md unreadable ({type(exc).__name__})"
        ]

    lower = text.lower()
    has_draft_only = bool(re.search(r"wa\s*health[^\n]{0,120}(?:strictly\s+draft-only|draft-only|drafts\s+only)", lower))
    has_send_block = bool(
        re.search(r"(?:hard-blocked|never\s+send\s+any\s+email|sends\s+wa\s*health\s+emails\s+himself)", lower)
    )
    if not has_draft_only:
        errors.append("PERMISSIONS.md does not explicitly confirm WA Health is strictly Draft-Only")
    if not has_send_block:
        errors.append("PERMISSIONS.md does not confirm WA Health send routes are blocked")

    for pattern in WA_HEALTH_SEND_CONTRADICTIONS:
        if pattern.search(text):
            errors.append("PERMISSIONS.md contains a clause contradicting WA Health Draft-Only policy")
            break

    if entries_by_id is not None:
        wa_send = entries_by_id.get("mail.wa_health.send", {}).get("level")
        if wa_send != "never":
            errors.append("Matrix mail.wa_health.send contradicts PERMISSIONS.md Draft-Only policy")
        wa_it = entries_by_id.get("mail.wa_health_it_contact", {}).get("level")
        if wa_it == "never" and re.search(r"(?:allow|permit|ok\s+to)\s+(?:email|contact)\s+wa\s*health\s*it", lower):
            errors.append("PERMISSIONS.md contradicts mail.wa_health_it_contact == 'never'")

    return {
        "path": str(permissions_md_path),
        "exists": True,
        "draft_only_confirmed": has_draft_only and has_send_block and not errors,
    }, errors


def _parse_yaml_stdlib(raw: str) -> tuple[bool, str | None]:
    """Minimal stdlib YAML mapping syntax check used when PyYAML is absent."""
    stripped = raw.strip()
    if not stripped:
        return False, "ExpectedYAMLMapping"

    bracket_depth = 0
    brace_depth = 0
    saw_mapping = False
    saw_top_item = False
    for line in raw.splitlines():
        if "\t" in line[: len(line) - len(line.lstrip(" \t"))]:
            return False, "YAMLDecodeError"
        in_single = False
        in_double = False
        escape = False
        cleaned: list[str] = []
        for ch in line:
            if escape:
                escape = False
                cleaned.append(ch)
                continue
            if in_double:
                if ch == "\\":
                    escape = True
                elif ch == '"':
                    in_double = False
                cleaned.append(ch)
            elif in_single:
                if ch == "'":
                    in_single = False
                cleaned.append(ch)
            else:
                if ch == "#":
                    break
                if ch == '"':
                    in_double = True
                elif ch == "'":
                    in_single = True
                elif ch == "[":
                    bracket_depth += 1
                elif ch == "]":
                    bracket_depth -= 1
                    if bracket_depth < 0:
                        return False, "YAMLDecodeError"
                elif ch == "{":
                    brace_depth += 1
                elif ch == "}":
                    brace_depth -= 1
                    if brace_depth < 0:
                        return False, "YAMLDecodeError"
                cleaned.append(ch)
        if in_single or in_double:
            return False, "YAMLDecodeError"

        body = "".join(cleaned).strip()
        if not body or body in ("---", "..."):
            continue
        if not saw_top_item and bracket_depth == 0:
            saw_top_item = True
            if body.startswith("- ") or body == "-":
                return False, "ExpectedYAMLMapping"
        if ":" in body or body.startswith("{"):
            saw_mapping = True

    if bracket_depth != 0 or brace_depth != 0:
        return False, "YAMLDecodeError"
    return (True, None) if saw_mapping else (False, "ExpectedYAMLMapping")


def parse_config_syntax(path: Path, fmt: str) -> tuple[bool, str | None]:
    """Parse syntax only without exposing raw contents or any secret strings."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        return False, type(exc).__name__

    if fmt == "json":
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            return False, f"JSONDecodeError(line={exc.lineno},col={exc.colno})"
        return (isinstance(parsed, dict), None if isinstance(parsed, dict) else "ExpectedJSONObject")

    if fmt == "toml":
        try:
            parsed = tomllib.loads(raw)
        except tomllib.TOMLDecodeError:
            return False, "TOMLDecodeError"
        return (isinstance(parsed, dict), None if isinstance(parsed, dict) else "ExpectedTOMLTable")

    if fmt == "yaml":
        if yaml is None:
            return _parse_yaml_stdlib(raw)
        try:
            parsed = yaml.safe_load(raw)
        except Exception as exc:
            return False, type(exc).__name__
        return (isinstance(parsed, dict), None if isinstance(parsed, dict) else "ExpectedYAMLMapping")

    return False, "UnsupportedFormat"


def check_runtime_configs(home_dir: Path) -> tuple[list[dict[str, Any]], list[str]]:
    results: list[dict[str, Any]] = []
    errors: list[str] = []
    for name, rel_path, fmt in RUNTIME_CONFIG_SPECS:
        cfg_path = home_dir / rel_path
        if not cfg_path.is_file():
            results.append(
                {
                    "runtime": name,
                    "path": str(cfg_path),
                    "format": fmt,
                    "exists": False,
                    "parseable": False,
                    "error_type": "FileNotFoundError",
                }
            )
            errors.append(f"Missing runtime config for {name}: {cfg_path}")
            continue

        ok, err_type = parse_config_syntax(cfg_path, fmt)
        results.append(
            {
                "runtime": name,
                "path": str(cfg_path),
                "format": fmt,
                "exists": True,
                "parseable": ok,
                "error_type": err_type,
            }
        )
        if not ok:
            errors.append(f"Corrupt or invalid {fmt.upper()} runtime config for {name}: {cfg_path} ({err_type})")
    return results, errors


STRICT_WARNING = (
    "HARDSTOPS_STRICT=1 is set: the retired pre-19-Dec owner gate (prod window, per-migration OK, guard-edit approval, "
    "Option 1A changed-file merge check) is switched back on. Josh, 19 Dec 2026: agents merge any green, independently "
    "reviewed PR and deploy with backup + undo + verify. Unset HARDSTOPS_STRICT unless this is a deliberate, temporary undo."
)


def check_strict_env(env: dict[str, str] | None = None) -> list[str]:
    """The old owner gate must never come back silently: flag HARDSTOPS_STRICT=1 in the audited environment."""
    source = os.environ if env is None else env
    return [STRICT_WARNING] if str(source.get("HARDSTOPS_STRICT", "")).strip() == "1" else []


def run_audit(matrix_path: Path, home_dir: Path, permissions_md_path: Path, *, matrix_only: bool = False) -> dict[str, Any]:
    matrix_summary, matrix_errors = validate_matrix(matrix_path)
    entries_by_id = matrix_summary["entries_by_id"] if matrix_summary else None
    if matrix_only:
        perm_summary = {"path": str(permissions_md_path), "draft_only_confirmed": None, "skipped": True}
        perm_errors: list[str] = []
        config_results: list[dict[str, Any]] = []
        config_errors: list[str] = []
    else:
        perm_summary, perm_errors = check_permissions_md(permissions_md_path, entries_by_id)
        config_results, config_errors = check_runtime_configs(home_dir)

    strict_errors = check_strict_env()
    all_errors = [*matrix_errors, *perm_errors, *config_errors, *strict_errors]
    return {
        "status": "ok" if not all_errors else "failed",
        "matrix_path": str(matrix_path),
        "matrix_entries": matrix_summary["count"] if matrix_summary else 0,
        "matrix_valid": not matrix_errors,
        "permissions_md": perm_summary,
        "runtime_configs": config_results,
        "hardstops_strict": bool(strict_errors),
        "errors": all_errors,
    }


def format_text_report(report: dict[str, Any]) -> str:
    permissions = report["permissions_md"]
    permissions_status = (
        "SKIPPED (--matrix-only)" if permissions.get("skipped") else
        "OK (Draft-Only confirmed)" if permissions["draft_only_confirmed"] else "FAIL"
    )
    lines = [
        f"Permissions Audit: {report['status'].upper()}",
        f"- Matrix ({report['matrix_path']}): {'OK' if report['matrix_valid'] else 'FAIL'} ({report['matrix_entries']} entries)",
        f"- WA Health PERMISSIONS.md ({report['permissions_md']['path']}): "
        f"{permissions_status}",
    ]
    for cfg in report["runtime_configs"]:
        state = "OK" if cfg["parseable"] else f"FAIL ({cfg['error_type']})"
        lines.append(f"- Runtime config {cfg['runtime']} ({cfg['path']}): {state}")
    if report.get("hardstops_strict"):
        lines.append("WARNING: HARDSTOPS_STRICT=1 is set (retired owner gate is back on).")
    if report["errors"]:
        lines.append("Errors:")
        lines.extend(f"  * {err}" for err in report["errors"])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", type=Path, default=repo_root / "permissions-matrix.json",
                        help="Path to permissions-matrix.json")
    parser.add_argument("--home", type=Path, default=Path.home(),
                        help="Home directory containing .claude, .codex, .gemini, and AppData/Local/hermes")
    parser.add_argument("--permissions-md", type=Path, default=None,
                        help="Override path to WA Health PERMISSIONS.md")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON report")
    parser.add_argument("--check", action="store_true", help="Exit non-zero if any audit check fails")
    parser.add_argument("--matrix-only", action="store_true", help="Validate permissions-matrix.json only (CI-safe, skips local home configs)")
    args = parser.parse_args(argv)

    home_dir = args.home
    permissions_md = args.permissions_md or (home_dir / "AppData" / "Local" / "hermes" / "healthwa" / "PERMISSIONS.md")

    report = run_audit(args.matrix, home_dir, permissions_md, matrix_only=args.matrix_only)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_text_report(report))

    if report["status"] != "ok":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
