#!/usr/bin/env python3
"""Shared-Agent Rapid Feature Deployer.

Deploys, verifies, or uninstalls a declarative cross-agent feature bundle
(`features/<name>/feature.json`) across Antigravity, Claude Code, Codex,
Hermes (local + cloud mirror), and Grok CLI in one idempotent transaction.

Safety invariants:
- Default mode is --dry-run (zero mutations).
- Backs up every existing target file before modification.
- Writes a valid Guard Tripwire claim before touching any guarded file, and
  never auto-accepts Guard Tripwire baselines (prints the exact -Accept cmd).
- Edits Hermes config.yaml via line-targeted insertion/removal inside
  `plugins -> enabled` so comments, ordering, and secrets are untouched.
- Keeps skills-contract.json and skills-delivery-state.json aligned with
  sync_delivery.py so `sync.sh --check` stays clean.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_REPO_ROOT = Path(r"C:\Users\joshs\ai-rules")
DEFAULT_BACKUP_ROOT = Path(r"C:\Users\joshs\Backups\claude-work")
DEFAULT_GUARDS_FILE = Path(r"C:\Users\joshs\Backups\claude-work\agent-estate\tripwire\guards.json")
DEFAULT_CLAIMS_DIR = Path(r"C:\Users\joshs\Backups\claude-work\agent-estate\claims")
DEFAULT_NODE_EXE = "C:/Program Files/nodejs/node.exe"


def _normal(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n").rstrip(b"\n")


def _sha256_normal(data: bytes) -> str:
    return hashlib.sha256(_normal(data)).hexdigest()


def _safe_path(path: Path) -> None:
    """Refuse symlinks and Windows junctions/reparse points."""
    for comp in (path, *path.parents):
        try:
            st = comp.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400):
            raise ValueError(f"Reparse point or symlink refused: {comp}")


def _validate_rel(rel: str) -> None:
    p = Path(rel)
    if not rel or p == Path(".") or p.is_absolute() or p.anchor or rel[:1] in ("/", "\\") or ".." in p.parts or ":" in rel:
        raise ValueError(f"Unsafe relative path: {rel!r}")


class ProtectedCopyConflict(ValueError):
    pass


def _protected_copy_message(rel: str) -> str:
    return f"{rel}: existing hook differs or is not a regular file; owner review required (not overwritten)"


def _protected_copy_bytes(path: Path) -> bytes | None:
    _safe_path(path)
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise ProtectedCopyConflict(str(path))
    return path.read_bytes()


def _atomic_write_bytes(path: Path, data: bytes, *, create_only: bool = False) -> None:
    _safe_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".sfd-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if create_only:
            _safe_path(path)
            # Publish the complete file only if the name is still free. A late
            # local edit wins; never fall back to the replacing write.
            os.link(tmp_name, path)
        else:
            os.replace(tmp_name, path)
    finally:
        Path(tmp_name).unlink(missing_ok=True)


def _read_json(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    raw = path.read_bytes().decode("utf-8-sig")
    return json.loads(raw)


def _dump_json_bytes(obj: Any) -> bytes:
    return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _norm_win(path: Path) -> str:
    return os.path.normpath(str(path)).replace("/", "\\")


def _posix_str(path: Path) -> str:
    return str(path).replace("\\", "/")


def _validate_yaml_syntax(text: str, path: Path) -> None:
    try:
        import yaml  # type: ignore
    except ImportError:
        return
    try:
        loaded = yaml.safe_load(text)
    except Exception as exc:
        raise ValueError(f"Invalid YAML produced for {path}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise ValueError(f"Expected top-level mapping in {path}")


def _edit_hermes_config_yaml(raw_bytes: bytes, plugin_name: str, enable: bool) -> bytes:
    """Line-targeted add/remove under `plugins:` -> `enabled:` preserving all other lines."""
    crlf = b"\r\n" in raw_bytes
    nl = "\r\n" if crlf else "\n"
    text = raw_bytes.decode("utf-8")
    had_trailing_nl = text.endswith("\n")
    lines = text.splitlines()

    plugins_idx = None
    for idx, line in enumerate(lines):
        if line.rstrip() == "plugins:" or line.lstrip().startswith("plugins:") and not line[:1].isspace():
            plugins_idx = idx
            break
    if plugins_idx is None:
        if not enable:
            return raw_bytes
        raise ValueError("Could not find top-level 'plugins:' section in Hermes config.yaml")

    plugins_end = len(lines)
    for idx in range(plugins_idx + 1, len(lines)):
        line = lines[idx]
        if line and not line[0].isspace() and not line.startswith("#"):
            plugins_end = idx
            break

    enabled_idx = None
    enabled_indent = ""
    for idx in range(plugins_idx + 1, plugins_end):
        stripped = lines[idx].lstrip()
        if stripped.startswith("enabled:"):
            enabled_idx = idx
            enabled_indent = lines[idx][: len(lines[idx]) - len(stripped)]
            break
    if enabled_idx is None:
        if not enable:
            return raw_bytes
        raise ValueError("Could not find 'plugins.enabled:' section in Hermes config.yaml")

    code_part, hash_sep, comment_raw = lines[enabled_idx].partition("#")
    comment_suffix = f" #{comment_raw}" if hash_sep else ""
    after_colon = code_part.split("enabled:", 1)[1].strip()
    if after_colon.startswith("[") and after_colon.endswith("]"):
        inner = after_colon[1:-1].strip()
        flow_items = (
            [item.strip().strip("\"'") for item in inner.split(",") if item.strip().strip("\"'")]
            if inner
            else []
        )
        new_lines = list(lines)
        if enable:
            if plugin_name in flow_items:
                return raw_bytes
            new_items = list(flow_items)
            insert_pos = len(new_items)
            for pos, val in enumerate(new_items):
                if plugin_name.lower() < val.lower():
                    insert_pos = pos
                    break
            new_items.insert(insert_pos, plugin_name)
            new_lines[enabled_idx] = f"{enabled_indent}enabled:{comment_suffix}"
            for offset, val in enumerate(new_items, start=1):
                new_lines.insert(enabled_idx + offset, f"{enabled_indent}  - {val}")
        else:
            remaining = [val for val in flow_items if val != plugin_name]
            if len(remaining) == len(flow_items):
                return raw_bytes
            new_lines[enabled_idx] = f"{enabled_indent}enabled: [{', '.join(remaining)}]{comment_suffix}"
        out_text = nl.join(new_lines) + (nl if had_trailing_nl else "")
        _validate_yaml_syntax(out_text, Path("config.yaml"))
        return out_text.encode("utf-8")

    item_start = enabled_idx + 1
    item_indent = enabled_indent + "  "
    existing_items: list[tuple[int, str]] = []

    for idx in range(item_start, plugins_end):
        line = lines[idx]
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent_len = len(line) - len(line.lstrip())
        stripped = line.lstrip()
        if indent_len < len(enabled_indent):
            break
        if indent_len == len(enabled_indent) and not stripped.startswith("- "):
            break
        if stripped.startswith("- "):
            item_indent = line[:indent_len]
            val = stripped[2:].split("#", 1)[0].strip().strip("\"'")
            existing_items.append((idx, val))
        else:
            break

    if enable:
        if any(val == plugin_name for _, val in existing_items):
            return raw_bytes
        insert_at = (existing_items[-1][0] + 1) if existing_items else item_start
        for idx, val in existing_items:
            if plugin_name.lower() < val.lower():
                insert_at = idx
                break
        new_lines = list(lines)
        new_lines.insert(insert_at, f"{item_indent}- {plugin_name}")
    else:
        remove_indices = {idx for idx, val in existing_items if val == plugin_name}
        if not remove_indices:
            return raw_bytes
        new_lines = [line for idx, line in enumerate(lines) if idx not in remove_indices]

    out_text = nl.join(new_lines) + (nl if had_trailing_nl else "")
    _validate_yaml_syntax(out_text, Path("config.yaml"))
    return out_text.encode("utf-8")


def _hook_matches(entry: dict[str, Any], source_posix: str, source_leaf: str) -> bool:
    cmd = str(entry.get("command") or "")
    return source_posix in cmd or source_leaf in cmd


def _upsert_antigravity_hook(
    cfg: dict[str, Any], hook_id: str, event: str, cmd: str, timeout: int
) -> dict[str, Any]:
    out = json.loads(json.dumps(cfg))
    out[hook_id] = {
        event: [
            {
                "type": "command",
                "command": cmd,
                "timeout": timeout,
            }
        ]
    }
    return out


def _remove_antigravity_hook(cfg: dict[str, Any], hook_id: str) -> dict[str, Any]:
    if hook_id not in cfg:
        return cfg
    out = json.loads(json.dumps(cfg))
    out.pop(hook_id, None)
    return out


def _upsert_grouped_hook(
    cfg: dict[str, Any],
    event: str,
    cmd: str,
    timeout: int,
    source_posix: str,
    source_leaf: str,
    hook_id: str,
    include_windows_cmd: bool,
) -> dict[str, Any]:
    out = json.loads(json.dumps(cfg))
    hooks_map = out.setdefault("hooks", {})
    groups = hooks_map.setdefault(event, [])
    if not isinstance(groups, list):
        raise ValueError(f"Expected list for hooks.{event}")

    handler: dict[str, Any] = {
        "type": "command",
        "command": cmd,
        "timeout": timeout,
    }
    if include_windows_cmd:
        handler["commandWindows"] = f"& {cmd}"

    replaced = False
    for group in groups:
        if not isinstance(group, dict):
            continue
        inner = group.get("hooks")
        if not isinstance(inner, list):
            continue
        for i, entry in enumerate(inner):
            if isinstance(entry, dict) and _hook_matches(entry, source_posix, source_leaf):
                inner[i] = handler
                replaced = True
                break
        if replaced:
            break
    if not replaced:
        groups.append({"hooks": [handler]})
    return out


def _remove_grouped_hook(
    cfg: dict[str, Any], event: str, source_posix: str, source_leaf: str, hook_id: str
) -> dict[str, Any]:
    out = json.loads(json.dumps(cfg))
    hooks_map = out.get("hooks")
    if not isinstance(hooks_map, dict):
        return out
    groups = hooks_map.get(event)
    if not isinstance(groups, list):
        return out
    kept_groups = []
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
            kept_groups.append(group)
            continue
        kept_inner = [
            entry
            for entry in group["hooks"]
            if not (isinstance(entry, dict) and _hook_matches(entry, source_posix, source_leaf))
        ]
        if kept_inner:
            new_group = dict(group)
            new_group["hooks"] = kept_inner
            kept_groups.append(new_group)
    hooks_map[event] = kept_groups
    return out


def _has_grouped_hook(cfg: dict[str, Any], event: str, source_posix: str, source_leaf: str, hook_id: str) -> bool:
    groups = ((cfg.get("hooks") or {}).get(event)) or []
    for group in groups:
        if not isinstance(group, dict):
            continue
        for entry in group.get("hooks") or []:
            if isinstance(entry, dict) and _hook_matches(entry, source_posix, source_leaf):
                return True
    return False


def _edit_markdown_block(raw_bytes: bytes, block_id: str, body_bytes: bytes, enable: bool) -> bytes:
    """Idempotently add, update, or remove a <!-- BEGIN:<id> --> ... <!-- END:<id> --> block at EOF."""
    crlf = b"\r\n" in raw_bytes
    nl = "\r\n" if crlf else "\n"
    text = raw_bytes.decode("utf-8-sig")
    begin = f"<!-- BEGIN:{block_id} -->"
    end = f"<!-- END:{block_id} -->"
    body = body_bytes.decode("utf-8").replace("\r\n", "\n").strip("\n")
    block = f"{begin}\n{body}\n{end}"

    lines = text.splitlines()
    starts = [i for i, l in enumerate(lines) if l.strip() == begin]
    ends = [i for i, l in enumerate(lines) if l.strip() == end]
    if (starts or ends) and (len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]):
        raise ValueError(f"Invalid markers for markdown block {block_id!r}")

    if enable:
        if starts:
            before = "\n".join(lines[: starts[0]]).rstrip("\n")
            after = "\n".join(lines[ends[0] + 1 :]).strip("\n")
            parts = [p for p in (before, block, after) if p]
            out_lf = "\n\n".join(parts) + "\n"
        else:
            base = text.replace("\r\n", "\n").rstrip("\n")
            out_lf = (base + "\n\n" if base else "") + block + "\n"
    else:
        if not starts:
            return raw_bytes
        before = "\n".join(lines[: starts[0]]).rstrip("\n")
        after = "\n".join(lines[ends[0] + 1 :]).strip("\n")
        parts = [p for p in (before, after) if p]
        out_lf = ("\n\n".join(parts) + "\n") if parts else ""

    out_text = out_lf.replace("\n", nl)
    return out_text.encode("utf-8")


def _collect_hermes_plugin_files(source_dir: Path) -> list[tuple[Path, str]]:
    files: list[tuple[Path, str]] = []
    for item in sorted(source_dir.rglob("*")):
        if not item.is_file():
            continue
        if "__pycache__" in item.parts or item.suffix == ".pyc":
            continue
        rel = item.relative_to(source_dir).as_posix()
        files.append((item, rel))
    if not files:
        raise ValueError(f"Hermes plugin source directory is empty: {source_dir}")
    return files


def _validate_manifest(manifest: dict[str, Any], repo_root: Path) -> None:
    name = manifest.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Feature manifest missing 'name'")
    skill = manifest.get("skill")
    if skill:
        _validate_rel(skill["source"])
        src = repo_root / skill["source"]
        _safe_path(src)
        if not src.is_file() or not src.read_bytes().strip():
            raise ValueError(f"Skill source missing or empty: {src}")
        for rel in skill.get("targets", []):
            _validate_rel(rel)
    hook = manifest.get("hook")
    if hook:
        _validate_rel(hook["source"])
        src = repo_root / hook["source"]
        _safe_path(src)
        if not src.is_file() or not src.read_bytes().strip():
            raise ValueError(f"Hook source missing or empty: {src}")
        for hcfg in hook.get("hosts", {}).values():
            _validate_rel(hcfg["config"])
    hp = manifest.get("hermes_plugin")
    if hp:
        _validate_rel(hp["source_dir"])
        _validate_rel(hp["local_target"])
        if hp.get("cloud_mirror_target"):
            _validate_rel(hp["cloud_mirror_target"])
        _validate_rel(hp["config_yaml"])
        _collect_hermes_plugin_files(repo_root / hp["source_dir"])
    for ef in manifest.get("extra_files", []):
        _validate_rel(ef["source"])
        _validate_rel(ef["target"])
        if not isinstance(ef.get("create_only", False), bool):
            raise ValueError("extra_files create_only must be boolean")
        src = repo_root / ef["source"]
        _safe_path(src)
        if not src.is_file() or not src.read_bytes().strip():
            raise ValueError(f"Extra file source missing or empty: {src}")
    for prof in manifest.get("hermes_profiles", []):
        if not hp:
            raise ValueError("hermes_profiles requires hermes_plugin in manifest")
        _validate_rel(prof["plugin_target"])
        _validate_rel(prof["config_yaml"])
        if prof.get("skill_target"):
            _validate_rel(prof["skill_target"])
    for mb in manifest.get("markdown_blocks", []):
        if not isinstance(mb.get("id"), str) or not mb["id"].strip():
            raise ValueError("markdown_blocks entry missing 'id'")
        _validate_rel(mb["source"])
        _validate_rel(mb["target"])
        src = repo_root / mb["source"]
        _safe_path(src)
        if not src.is_file() or not src.read_bytes().strip():
            raise ValueError(f"Markdown block source missing or empty: {src}")
    for dprof in manifest.get("disabled_hermes_profiles", []):
        _validate_rel(dprof["config_yaml"])
        if dprof.get("plugin_target"):
            _validate_rel(dprof["plugin_target"])
    for pf in manifest.get("parity_files", []):
        _validate_rel(pf["source"])
        _validate_rel(pf["target"])
        src = repo_root / pf["source"]
        _safe_path(src)
        if not src.is_file() or not src.read_bytes().strip():
            raise ValueError(f"Parity file source missing or empty: {src}")
    for fmb in manifest.get("forbidden_markdown_blocks", []):
        if not isinstance(fmb.get("id"), str) or not fmb["id"].strip():
            raise ValueError("forbidden_markdown_blocks entry missing 'id'")
        _validate_rel(fmb["target"])


def _load_guarded_paths(guards_file: Path) -> set[str]:
    if not guards_file.is_file():
        return set()
    rows = _read_json(guards_file, [])
    return {_norm_win(Path(r["Path"])).lower() for r in rows if isinstance(r, dict) and r.get("Path")}


def _parse_claim_expires(raw_exp: Any) -> datetime.datetime | None:
    if not isinstance(raw_exp, str) or not raw_exp.strip():
        return None
    text = raw_exp.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(text)
    except ValueError:
        return None


def _write_live_claim(
    claims_dir: Path, feature_name: str, feature_version: str, guarded_targets: list[Path]
) -> Path:
    claims_dir.mkdir(parents=True, exist_ok=True)
    old_claims = list(claims_dir.glob(f"shared-feature-{feature_name}*.json"))
    merged_paths: list[str] = []
    seen: set[str] = set()
    for old in old_claims:
        data = _read_json(old, None)
        if not isinstance(data, dict):
            continue
        exp_dt = _parse_claim_expires(data.get("expires"))
        if exp_dt is None:
            continue
        now = datetime.datetime.now(exp_dt.tzinfo) if exp_dt.tzinfo else datetime.datetime.now()
        if exp_dt <= now:
            continue
        for raw_p in data.get("paths") or []:
            if not isinstance(raw_p, str) or not raw_p.strip():
                continue
            normed = _norm_win(Path(raw_p))
            key = normed.lower()
            if key not in seen:
                seen.add(key)
                merged_paths.append(normed)
    for p in guarded_targets:
        normed = _norm_win(p)
        key = normed.lower()
        if key not in seen:
            seen.add(key)
            merged_paths.append(normed)

    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    claim_path = claims_dir / f"shared-feature-{feature_name}-{stamp}.json"
    expires = (datetime.datetime.now() + datetime.timedelta(hours=11)).isoformat(timespec="seconds")
    payload = {
        "agent": "antigravity (shared-feature-deploy)",
        "task": f"Deploy shared feature {feature_name} ({feature_version})",
        "expires": expires,
        "paths": merged_paths,
        "reason": f"Deployed {feature_name} via shared-feature-deploy.py; pending Josh guard-tripwire -Accept",
    }
    _atomic_write_bytes(claim_path, _dump_json_bytes(payload))
    for old in old_claims:
        if old.resolve() == claim_path.resolve():
            continue
        try:
            old.unlink()
        except OSError:
            pass
    return claim_path


def _backup_existing(paths: list[Path], home: Path, repo_root: Path, backup_dir: Path) -> list[str]:
    backed_up: list[str] = []
    for p in paths:
        if not p.is_file():
            continue
        try:
            rel = p.relative_to(home)
            sub = Path("home") / rel
        except ValueError:
            try:
                rel = p.relative_to(repo_root)
                sub = Path("repo") / rel
            except ValueError:
                sub = Path("abs") / p.name
        dest = backup_dir / sub
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dest)
        backed_up.append(str(dest))
    return backed_up


def plan_apply(
    manifest: dict[str, Any],
    repo_root: Path,
    home: Path,
    node_exe: str,
    force_overwrite: bool = False,
) -> tuple[list[tuple[Path, bytes]], dict[str, str], list[str]]:
    """Return (writes[(path, new_bytes)], skill_state_updates, conflicts)."""
    writes: dict[Path, bytes] = {}
    skill_state_updates: dict[str, str] = {}
    conflicts: list[str] = []

    for pf in manifest.get("parity_files", []):
        src = repo_root / pf["source"]
        target = repo_root / pf["target"]
        _safe_path(target)
        data = src.read_bytes()
        if not target.is_file() or target.read_bytes() != data:
            writes[target] = data

    def plugin_plan(source_dir: Path) -> list[tuple[str, bytes]]:
        # The same apply must deliver the canonical bytes it plans to write in the
        # repository. Do not require a second run to copy the repaired file.
        files = {src: rel for src, rel in _collect_hermes_plugin_files(source_dir)}
        for pf in manifest.get("parity_files", []):
            target = repo_root / pf["target"]
            if target.is_relative_to(source_dir):
                files[target] = target.relative_to(source_dir).as_posix()
        result = []
        for source_path, rel in files.items():
            _safe_path(source_path)
            data = writes[source_path] if source_path in writes else source_path.read_bytes()
            result.append((rel, data))
        return result

    skill = manifest.get("skill")
    if skill:
        sk_name = skill["name"]
        sk_src_rel = skill["source"]
        sk_bytes = _normal((repo_root / sk_src_rel).read_bytes()) + b"\n"
        want_sha = _sha256_normal(sk_bytes)

        state_path = repo_root / "skills-delivery-state.json"
        state = _read_json(state_path, {}) or {}
        contract_path = repo_root / "skills-contract.json"
        contract = _read_json(contract_path, {"version": 1, "skills": []})

        existing_entry = next((s for s in contract.get("skills", []) if s.get("name") == sk_name), None)
        known_prev = list(existing_entry.get("known_previous_sha256", [])) if existing_entry else []

        for rel in skill.get("targets", []):
            target = home / rel
            _safe_path(target)
            key = f"{sk_name}|{rel}"
            if target.is_file():
                cur = target.read_bytes()
                have_sha = _sha256_normal(cur)
                if have_sha != want_sha:
                    if not force_overwrite and have_sha != state.get(key) and have_sha not in known_prev:
                        conflicts.append(f"{rel} (have {have_sha[:12]}, expected {want_sha[:12]})")
                        continue
                    writes[target] = sk_bytes.replace(b"\n", b"\r\n") if b"\r\n" in cur else sk_bytes
            else:
                writes[target] = sk_bytes
            skill_state_updates[key] = want_sha

        # Update skills-contract.json idempotently
        new_entry = {
            "name": sk_name,
            "source": sk_src_rel,
            "targets": list(skill.get("targets", [])),
            "known_previous_sha256": known_prev,
        }
        skills_list = list(contract.get("skills", []))
        idx = next((i for i, s in enumerate(skills_list) if s.get("name") == sk_name), None)
        if idx is None:
            skills_list.append(new_entry)
            contract["skills"] = skills_list
            writes[contract_path] = _dump_json_bytes(contract)
        elif skills_list[idx] != new_entry:
            skills_list[idx] = new_entry
            contract["skills"] = skills_list
            writes[contract_path] = _dump_json_bytes(contract)

        new_state = dict(state)
        new_state.update(skill_state_updates)
        if new_state != state or not state_path.is_file():
            writes[state_path] = (json.dumps(new_state, indent=2, sort_keys=True) + "\n").encode("utf-8")

    hook = manifest.get("hook")
    if hook:
        hook_id = hook["id"]
        src_path = repo_root / hook["source"]
        src_posix = _posix_str(src_path)
        src_leaf = src_path.name
        timeout = int(hook.get("timeout", 10))
        node_posix = node_exe.replace("\\", "/")

        for host, hcfg in hook.get("hosts", {}).items():
            cfg_path = home / hcfg["config"]
            _safe_path(cfg_path)
            if not cfg_path.is_file():
                raise ValueError(f"Hook config not found for {host}: {cfg_path}")
            cur_bytes = cfg_path.read_bytes()
            cur_obj = json.loads(cur_bytes.decode("utf-8-sig"))
            cmd = f'"{node_posix}" "{src_posix}" {host}'
            event = hcfg["event"]
            if host == "antigravity":
                new_obj = _upsert_antigravity_hook(cur_obj, hook_id, event, cmd, timeout)
            elif host in ("codex", "claude"):
                new_obj = _upsert_grouped_hook(
                    cur_obj,
                    event,
                    cmd,
                    timeout,
                    src_posix,
                    src_leaf,
                    hook_id,
                    include_windows_cmd=(host == "codex"),
                )
            else:
                raise ValueError(f"Unsupported hook host: {host}")
            if new_obj != cur_obj:
                writes[cfg_path] = _dump_json_bytes(new_obj)

    hp = manifest.get("hermes_plugin")
    if hp:
        p_name = hp["name"]
        src_dir = repo_root / hp["source_dir"]
        files = plugin_plan(src_dir)
        dest_roots = [home / hp["local_target"]]
        if hp.get("cloud_mirror_target"):
            dest_roots.append(home / hp["cloud_mirror_target"])
        for dest_root in dest_roots:
            for rel, data in files:
                target = dest_root / rel
                _safe_path(target)
                if not target.is_file() or target.read_bytes() != data:
                    writes[target] = data
        cfg_yaml = home / hp["config_yaml"]
        _safe_path(cfg_yaml)
        if not cfg_yaml.is_file():
            raise ValueError(f"Hermes config.yaml not found: {cfg_yaml}")
        cur_yaml = cfg_yaml.read_bytes()
        new_yaml = _edit_hermes_config_yaml(cur_yaml, p_name, enable=True)
        if new_yaml != cur_yaml:
            writes[cfg_yaml] = new_yaml

    for ef in manifest.get("extra_files", []):
        src = repo_root / ef["source"]
        target = home / ef["target"]
        _safe_path(target)
        data = src.read_bytes()
        if ef.get("create_only"):
            try:
                current = _protected_copy_bytes(target)
            except ProtectedCopyConflict:
                raise ProtectedCopyConflict(_protected_copy_message(ef["target"])) from None
            if current is None:
                writes[target] = data
            elif current != data:
                raise ProtectedCopyConflict(_protected_copy_message(ef["target"]))
        elif not target.is_file() or target.read_bytes() != data:
            writes[target] = data

    if hp and manifest.get("hermes_profiles"):
        p_name = hp["name"]
        files = plugin_plan(repo_root / hp["source_dir"])
        sk_bytes_lf = (_normal((repo_root / skill["source"]).read_bytes()) + b"\n") if skill else None
        for prof in manifest.get("hermes_profiles", []):
            p_root = home / prof["plugin_target"]
            for rel, data in files:
                target = p_root / rel
                _safe_path(target)
                if not target.is_file() or target.read_bytes() != data:
                    writes[target] = data
            if prof.get("skill_target") and sk_bytes_lf is not None:
                st = home / prof["skill_target"]
                _safe_path(st)
                if not st.is_file() or _sha256_normal(st.read_bytes()) != _sha256_normal(sk_bytes_lf):
                    writes[st] = sk_bytes_lf
            cfg_yaml = home / prof["config_yaml"]
            _safe_path(cfg_yaml)
            if not cfg_yaml.is_file():
                raise ValueError(f"Hermes profile config.yaml not found: {cfg_yaml}")
            cur_yaml = cfg_yaml.read_bytes()
            new_yaml = _edit_hermes_config_yaml(cur_yaml, p_name, enable=True)
            if new_yaml != cur_yaml:
                writes[cfg_yaml] = new_yaml

    for mb in manifest.get("markdown_blocks", []):
        src_bytes = (repo_root / mb["source"]).read_bytes()
        target = home / mb["target"]
        _safe_path(target)
        if not target.is_file():
            raise ValueError(f"Markdown target not found: {target}")
        cur_md = target.read_bytes()
        new_md = _edit_markdown_block(cur_md, mb["id"], src_bytes, enable=True)
        if new_md != cur_md:
            writes[target] = new_md

    for fmb in manifest.get("forbidden_markdown_blocks", []):
        target = home / fmb["target"]
        _safe_path(target)
        if target.is_file():
            cur_md = target.read_bytes()
            new_md = _edit_markdown_block(cur_md, fmb["id"], b"", enable=False)
            if new_md != cur_md:
                writes[target] = new_md


    if hp:
        p_name = hp["name"]
        for dprof in manifest.get("disabled_hermes_profiles", []):
            cfg_yaml = home / dprof["config_yaml"]
            _safe_path(cfg_yaml)
            if cfg_yaml.is_file():
                cur_yaml = cfg_yaml.read_bytes()
                new_yaml = _edit_hermes_config_yaml(cur_yaml, p_name, enable=False)
                if new_yaml != cur_yaml:
                    writes[cfg_yaml] = new_yaml

    return list(writes.items()), skill_state_updates, conflicts


def plan_uninstall(
    manifest: dict[str, Any], repo_root: Path, home: Path
) -> tuple[list[tuple[Path, bytes]], list[Path], list[Path]]:
    """Return (writes, delete_files, delete_dirs)."""
    writes: list[tuple[Path, bytes]] = []
    delete_files: list[Path] = []
    delete_dirs: list[Path] = []

    skill = manifest.get("skill")
    if skill:
        sk_name = skill["name"]
        for rel in skill.get("targets", []):
            p = home / rel
            _safe_path(p)
            if p.is_file():
                delete_files.append(p)
        contract_path = repo_root / "skills-contract.json"
        _safe_path(contract_path)
        if contract_path.is_file():
            contract = _read_json(contract_path, {"version": 1, "skills": []})
            filtered = [s for s in contract.get("skills", []) if s.get("name") != sk_name]
            if len(filtered) != len(contract.get("skills", [])):
                contract["skills"] = filtered
                writes.append((contract_path, _dump_json_bytes(contract)))
        state_path = repo_root / "skills-delivery-state.json"
        _safe_path(state_path)
        if state_path.is_file():
            state = _read_json(state_path, {}) or {}
            new_state = {k: v for k, v in state.items() if not k.startswith(f"{sk_name}|")}
            if new_state != state:
                writes.append((state_path, (json.dumps(new_state, indent=2, sort_keys=True) + "\n").encode("utf-8")))

    hook = manifest.get("hook")
    if hook:
        hook_id = hook["id"]
        src_path = repo_root / hook["source"]
        src_posix = _posix_str(src_path)
        src_leaf = src_path.name
        for host, hcfg in hook.get("hosts", {}).items():
            cfg_path = home / hcfg["config"]
            _safe_path(cfg_path)
            if not cfg_path.is_file():
                continue
            cur_obj = _read_json(cfg_path, {})
            event = hcfg["event"]
            if host == "antigravity":
                new_obj = _remove_antigravity_hook(cur_obj, hook_id)
            elif host in ("codex", "claude"):
                new_obj = _remove_grouped_hook(cur_obj, event, src_posix, src_leaf, hook_id)
            else:
                continue
            if new_obj != cur_obj:
                writes.append((cfg_path, _dump_json_bytes(new_obj)))

    hp = manifest.get("hermes_plugin")
    if hp:
        cfg_yaml = home / hp["config_yaml"]
        _safe_path(cfg_yaml)
        if cfg_yaml.is_file():
            cur_yaml = cfg_yaml.read_bytes()
            new_yaml = _edit_hermes_config_yaml(cur_yaml, hp["name"], enable=False)
            if new_yaml != cur_yaml:
                writes.append((cfg_yaml, new_yaml))
        for key in ("local_target", "cloud_mirror_target"):
            if hp.get(key):
                d = home / hp[key]
                _safe_path(d)
                if d.is_dir():
                    delete_dirs.append(d)

    for ef in manifest.get("extra_files", []):
        target = home / ef["target"]
        _safe_path(target)
        if target.is_file():
            delete_files.append(target)

    if hp:
        for prof in manifest.get("hermes_profiles", []):
            cfg_yaml = home / prof["config_yaml"]
            _safe_path(cfg_yaml)
            if cfg_yaml.is_file():
                cur_yaml = cfg_yaml.read_bytes()
                new_yaml = _edit_hermes_config_yaml(cur_yaml, hp["name"], enable=False)
                if new_yaml != cur_yaml:
                    writes.append((cfg_yaml, new_yaml))
            pd = home / prof["plugin_target"]
            _safe_path(pd)
            if pd.is_dir():
                delete_dirs.append(pd)
            if prof.get("skill_target"):
                st = home / prof["skill_target"]
                _safe_path(st)
                if st.is_file():
                    delete_files.append(st)

    for mb in manifest.get("markdown_blocks", []):
        target = home / mb["target"]
        _safe_path(target)
        if target.is_file():
            cur_md = target.read_bytes()
            new_md = _edit_markdown_block(cur_md, mb["id"], b"", enable=False)
            if new_md != cur_md:
                writes.append((target, new_md))

    return writes, delete_files, delete_dirs


def check_feature(manifest: dict[str, Any], repo_root: Path, home: Path) -> tuple[bool, list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []

    def add(item: str, ok: bool, detail: str = "") -> None:
        checks.append({"item": item, "ok": ok, "detail": detail})

    skill = manifest.get("skill")
    if skill:
        sk_name = skill["name"]
        want_sha = _sha256_normal((repo_root / skill["source"]).read_bytes())
        for rel in skill.get("targets", []):
            p = home / rel
            ok = p.is_file() and _sha256_normal(p.read_bytes()) == want_sha
            add(f"skill:{rel}", ok, "" if ok else "missing or differs")
        contract = _read_json(repo_root / "skills-contract.json", {}) or {}
        has_entry = any(s.get("name") == sk_name for s in contract.get("skills", []))
        add("skills-contract.json", has_entry, "" if has_entry else f"{sk_name} missing")

    hook = manifest.get("hook")
    if hook:
        hook_id = hook["id"]
        src_path = repo_root / hook["source"]
        src_posix = _posix_str(src_path)
        src_leaf = src_path.name
        add("hook-source", src_path.is_file(), "" if src_path.is_file() else "missing")
        for host, hcfg in hook.get("hosts", {}).items():
            cfg_path = home / hcfg["config"]
            if not cfg_path.is_file():
                add(f"hook:{host}", False, f"missing {cfg_path}")
                continue
            try:
                obj = _read_json(cfg_path, {})
            except Exception as exc:
                add(f"hook:{host}", False, f"invalid JSON: {exc}")
                continue
            event = hcfg["event"]
            if host == "antigravity":
                block = obj.get(hook_id)
                ok = isinstance(block, dict) and bool(block.get(event))
            else:
                ok = _has_grouped_hook(obj, event, src_posix, src_leaf, hook_id)
            add(f"hook:{host}", ok, "" if ok else f"not registered in {hcfg['config']}")

    hp = manifest.get("hermes_plugin")
    if hp:
        files = _collect_hermes_plugin_files(repo_root / hp["source_dir"])
        for key in ("local_target", "cloud_mirror_target"):
            if not hp.get(key):
                continue
            root = home / hp[key]
            all_ok = all((root / rel).is_file() and (root / rel).read_bytes() == sf.read_bytes() for sf, rel in files)
            add(f"hermes-plugin:{key}", all_ok, "" if all_ok else f"mismatch under {root}")
        cfg_yaml = home / hp["config_yaml"]
        yaml_ok = False
        if cfg_yaml.is_file():
            raw = cfg_yaml.read_bytes()
            yaml_ok = _edit_hermes_config_yaml(raw, hp["name"], enable=True) == raw
        add("hermes-config.yaml", yaml_ok, "" if yaml_ok else f"{hp['name']} not in plugins.enabled")

    for ef in manifest.get("extra_files", []):
        src = repo_root / ef["source"]
        target = home / ef["target"]
        if ef.get("create_only"):
            try:
                current = _protected_copy_bytes(target)
                ok = current == src.read_bytes()
                detail = "" if ok else "missing" if current is None else _protected_copy_message(ef["target"])
            except ProtectedCopyConflict:
                ok, detail = False, _protected_copy_message(ef["target"])
            add(f"extra:{ef['target']}", ok, detail)
            continue
        ok = target.is_file() and target.read_bytes() == src.read_bytes()
        add(f"extra:{ef['target']}", ok, "" if ok else "missing or differs")

    if hp:
        files = _collect_hermes_plugin_files(repo_root / hp["source_dir"])
        want_skill_sha = _sha256_normal((repo_root / skill["source"]).read_bytes()) if skill else None
        for prof in manifest.get("hermes_profiles", []):
            pname = prof["name"]
            p_root = home / prof["plugin_target"]
            p_ok = all((p_root / rel).is_file() and (p_root / rel).read_bytes() == sf.read_bytes() for sf, rel in files)
            add(f"hermes-profile-plugin:{pname}", p_ok, "" if p_ok else f"mismatch under {p_root}")
            if prof.get("skill_target") and want_skill_sha:
                st = home / prof["skill_target"]
                s_ok = st.is_file() and _sha256_normal(st.read_bytes()) == want_skill_sha
                add(f"hermes-profile-skill:{pname}", s_ok, "" if s_ok else f"missing or differs at {st}")
            cfg_yaml = home / prof["config_yaml"]
            y_ok = False
            if cfg_yaml.is_file():
                raw = cfg_yaml.read_bytes()
                y_ok = _edit_hermes_config_yaml(raw, hp["name"], enable=True) == raw
            add(f"hermes-profile-config:{pname}", y_ok, "" if y_ok else f"{hp['name']} not in plugins.enabled")

    for mb in manifest.get("markdown_blocks", []):
        src_bytes = (repo_root / mb["source"]).read_bytes()
        target = home / mb["target"]
        m_ok = False
        if target.is_file():
            cur_md = target.read_bytes()
            try:
                m_ok = _edit_markdown_block(cur_md, mb["id"], src_bytes, enable=True) == cur_md
            except ValueError:
                m_ok = False
        add(f"markdown-block:{mb['target']}", m_ok, "" if m_ok else "missing or differs")

    for fmb in manifest.get("forbidden_markdown_blocks", []):
        target = home / fmb["target"]
        f_ok = True
        if target.is_file():
            cur_md = target.read_bytes()
            f_ok = f"<!-- BEGIN:{fmb['id']}" not in cur_md.decode("utf-8-sig", errors="replace")
        add(f"forbidden-markdown:{fmb['target']}:{fmb['id']}", f_ok, "" if f_ok else "forbidden block present")

    for pf in manifest.get("parity_files", []):
        src = repo_root / pf["source"]
        target = repo_root / pf["target"]
        p_ok = src.is_file() and target.is_file() and _sha256_normal(src.read_bytes()) == _sha256_normal(target.read_bytes())
        add(f"parity:{pf['target']}", p_ok, "" if p_ok else "differs from canonical source")

    if hp:
        for dprof in manifest.get("disabled_hermes_profiles", []):
            pname = dprof["name"]
            cfg_yaml = home / dprof["config_yaml"]
            d_ok = True
            if cfg_yaml.is_file():
                raw = cfg_yaml.read_bytes()
                d_ok = _edit_hermes_config_yaml(raw, hp["name"], enable=False) == raw
            add(f"hermes-profile-disabled:{pname}", d_ok, "" if d_ok else f"{hp['name']} still enabled")

    return all(c["ok"] for c in checks), checks


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src_group = ap.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--feature", help="Feature folder name under <repo-root>/features/<name>/feature.json")
    src_group.add_argument("--manifest", help="Explicit path to a feature.json manifest")

    mode_group = ap.add_mutually_exclusive_group()
    mode_group.add_argument("--dry-run", action="store_true", help="Plan only (default)")
    mode_group.add_argument("--apply", action="store_true", help="Back up, claim guarded targets, and deploy")
    mode_group.add_argument("--check", action="store_true", help="Read-only parity check across all targets")
    mode_group.add_argument("--uninstall", action="store_true", help="Back up and cleanly remove this feature")

    ap.add_argument("--repo-root", default=str(DEFAULT_REPO_ROOT))
    ap.add_argument("--home", default=os.environ.get("HOME") or os.environ.get("USERPROFILE") or str(Path.home()))
    ap.add_argument("--backup-root", default=str(DEFAULT_BACKUP_ROOT))
    ap.add_argument("--guards-file", default=str(DEFAULT_GUARDS_FILE))
    ap.add_argument("--claims-dir", default=str(DEFAULT_CLAIMS_DIR))
    ap.add_argument("--node-exe", default=DEFAULT_NODE_EXE)
    ap.add_argument("--force-overwrite", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    repo_root = Path(args.repo_root).resolve()
    home = Path(args.home).resolve()
    manifest_path = Path(args.manifest) if args.manifest else repo_root / "features" / args.feature / "feature.json"
    if not manifest_path.is_file():
        print(f"ERROR: feature manifest not found: {manifest_path}", file=sys.stderr)
        return 2

    manifest = _read_json(manifest_path)
    _validate_manifest(manifest, repo_root)
    feature_name = manifest["name"]
    feature_version = str(manifest.get("version", "1.0.0"))

    if args.check:
        ok, checks = check_feature(manifest, repo_root, home)
        if args.json:
            print(json.dumps({"feature": feature_name, "mode": "check", "ok": ok, "checks": checks}, indent=2))
        else:
            for c in checks:
                status = "OK  " if c["ok"] else "FAIL"
                suffix = f" ({c['detail']})" if c["detail"] else ""
                print(f"{status} {c['item']}{suffix}")
        return 0 if ok else 1

    guarded_set = _load_guarded_paths(Path(args.guards_file))

    if args.uninstall:
        if any(ef.get("create_only") for ef in manifest.get("extra_files", [])):
            error = "Feature has a protected copy; uninstall requires owner review"
            if args.json:
                print(json.dumps({"mode": "uninstall", "feature": feature_name, "error": error}))
            else:
                print(error, file=sys.stderr)
            return 1
        writes, delete_files, delete_dirs = plan_uninstall(manifest, repo_root, home)
        for p, _ in writes:
            _safe_path(p)
        for p in delete_files:
            _safe_path(p)
        for d in delete_dirs:
            _safe_path(d)
        dir_entries: list[Path] = []
        for d in delete_dirs:
            for entry in d.rglob("*"):
                _safe_path(entry)
                dir_entries.append(entry)
        dir_files = [e for e in dir_entries if e.is_file()]
        touched_paths = [p for p, _ in writes] + delete_files + dir_files
        guarded_hits = [p for p in touched_paths if _norm_win(p).lower() in guarded_set]
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_dir = Path(args.backup_root) / f"shared-feature-{feature_name}-uninstall-{stamp}"
        backed_up = _backup_existing(touched_paths, home, repo_root, backup_dir)
        claim_path = None
        if guarded_hits:
            claim_path = _write_live_claim(Path(args.claims_dir), feature_name, feature_version, guarded_hits)
        for p, data in writes:
            _atomic_write_bytes(p, data)
        for p in delete_files:
            _safe_path(p)
            p.unlink(missing_ok=True)
        for d in delete_dirs:
            _safe_path(d)
            shutil.rmtree(d, ignore_errors=True)
        summary = {
            "feature": feature_name,
            "mode": "uninstall",
            "written": [str(p) for p, _ in writes],
            "deleted_files": [str(p) for p in delete_files],
            "deleted_dirs": [str(d) for d in delete_dirs],
            "backup_dir": str(backup_dir) if backed_up else None,
            "claim_file": str(claim_path) if claim_path else None,
            "guarded_modified": [_norm_win(p) for p in guarded_hits],
        }
        if args.json:
            print(json.dumps(summary, indent=2))
        else:
            print(f"Uninstalled {feature_name}: {len(writes)} file(s) updated, {len(delete_files)} file(s) removed, {len(delete_dirs)} dir(s) removed.")
            if guarded_hits:
                joined = ";".join(_norm_win(p) for p in guarded_hits)
                print(f'Tripwire -Accept cmd: powershell -NoProfile -ExecutionPolicy Bypass -File C:\\Users\\joshs\\ai-rules\\guard-tripwire.ps1 -Accept "{joined}" -ApprovedBy "Josh"')
        return 0

    try:
        writes, _, conflicts = plan_apply(
            manifest, repo_root, home, node_exe=args.node_exe, force_overwrite=args.force_overwrite
        )
    except ProtectedCopyConflict as exc:
        if args.json:
            print(json.dumps({"feature": feature_name, "mode": "apply" if args.apply else "dry-run",
                              "conflicts": [str(exc)]}, indent=2))
        else:
            print(f"UPDATE FAILED    {exc}", file=sys.stderr)
        return 1
    if conflicts:
        msg = {"feature": feature_name, "mode": "apply" if args.apply else "dry-run", "conflicts": conflicts}
        if args.json:
            print(json.dumps(msg, indent=2))
        else:
            print("CONFLICT detected (refusing to overwrite modified skill files):", file=sys.stderr)
            for c in conflicts:
                print(f"  - {c}", file=sys.stderr)
        return 1

    write_paths = [p for p, _ in writes]
    create_only = {home / ef["target"]: ef["target"] for ef in manifest.get("extra_files", []) if ef.get("create_only")}
    guarded_hits = [p for p in write_paths if _norm_win(p).lower() in guarded_set]

    if not args.apply:
        summary = {
            "feature": feature_name,
            "mode": "dry-run",
            "planned_writes": [str(p) for p in write_paths],
            "guarded_targets": [_norm_win(p) for p in guarded_hits],
        }
        if args.json:
            print(json.dumps(summary, indent=2))
        else:
            print(f"[DRY-RUN] {feature_name}: {len(write_paths)} file(s) would be written.")
            for p in write_paths:
                tag = " [GUARDED]" if _norm_win(p).lower() in guarded_set else ""
                print(f"  -> {p}{tag}")
        return 0

    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_dir = Path(args.backup_root) / f"shared-feature-{feature_name}-{stamp}"
    backed_up = _backup_existing([p for p in write_paths if p not in create_only], home, repo_root, backup_dir)

    claim_path = None
    if guarded_hits:
        claim_path = _write_live_claim(Path(args.claims_dir), feature_name, feature_version, guarded_hits)

    for p, data in writes:
        if p in create_only:
            try:
                _atomic_write_bytes(p, data, create_only=True)
            except (OSError, ValueError) as exc:
                if isinstance(exc, FileExistsError):
                    detail = f"{create_only[p]} appeared during install; owner review required (not overwritten)"
                else:
                    detail = f"create-only install failed for {create_only[p]}: {exc}"
                if args.json:
                    print(json.dumps({"feature": feature_name, "mode": "apply", "error": detail}, indent=2))
                else:
                    print(f"UPDATE FAILED    {detail}", file=sys.stderr)
                return 1
        else:
            _atomic_write_bytes(p, data)

    accept_cmd = None
    if guarded_hits:
        joined = ";".join(_norm_win(p) for p in guarded_hits)
        today = datetime.datetime.now().strftime("%d %b %Y")
        accept_cmd = (
            'powershell -NoProfile -ExecutionPolicy Bypass -File '
            f'C:\\Users\\joshs\\ai-rules\\guard-tripwire.ps1 -Accept "{joined}" -ApprovedBy "Josh, {today}"'
        )

    summary = {
        "feature": feature_name,
        "mode": "apply",
        "written": [str(p) for p in write_paths],
        "backup_dir": str(backup_dir) if backed_up else None,
        "claim_file": str(claim_path) if claim_path else None,
        "guarded_modified": [_norm_win(p) for p in guarded_hits],
        "tripwire_accept_cmd": accept_cmd,
    }
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"Applied {feature_name}: {len(write_paths)} file(s) written.")
        if backed_up:
            print(f"Backups saved in: {backup_dir}")
        if claim_path:
            print(f"Live claim written: {claim_path}")
        if accept_cmd:
            print(f"Next (for Josh to accept guarded baseline):\n  {accept_cmd}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
