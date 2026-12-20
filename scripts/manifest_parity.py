#!/usr/bin/env python3
"""Lightweight read-only agent/manifest parity writer for alignment-check.py (area: agent_parity).

Verifies sync-contract.json, skills-contract.json, adapter-manifest.json, permissions-matrix.json,
delivered rule markers on disk, and 1password MCP containment parity. Never prints secrets.
Exit codes: 0 = green, 1 = amber, 2 = red.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_json(path: Path) -> dict | list:
    return json.loads(path.read_text(encoding='utf-8-sig'))


def _check_onepassword_disabled(home: Path) -> list[str]:
    enabled_in: list[str] = []
    # Antigravity (root + settings + plugin mcp_config.json) & Claude JSON configs
    json_targets: list[tuple[str, Path, str]] = [
        ('antigravity', home / '.gemini/config/mcp_config.json', 'mcpServers'),
        ('antigravity-settings', home / '.gemini/settings.json', 'mcpServers'),
        ('claude-cli', home / '.claude.json', 'mcpServers'),
        ('claude-desktop', home / 'AppData/Roaming/Claude/claude_desktop_config.json', 'mcpServers'),
    ]
    plugins_dir = home / '.gemini/config/plugins'
    if plugins_dir.is_dir():
        for p_mcp in sorted(plugins_dir.glob('*/mcp_config.json')):
            json_targets.append((f'antigravity-plugin:{p_mcp.parent.name}', p_mcp, 'mcpServers'))

    for label, p, key in json_targets:
        if not p.is_file():
            continue
        try:
            data = _load_json(p)
            servers = data.get(key) if isinstance(data, dict) else None
            if isinstance(servers, dict) and '1password' in servers:
                entry = servers['1password']
                if isinstance(entry, dict) and entry.get('disabled') is not True:
                    enabled_in.append(label)
        except (OSError, json.JSONDecodeError):
            enabled_in.append(f'{label}(unreadable)')

    # Hermes default & joshmail YAML (check only mcp_servers.onepassword enabled flag)
    for label, rel in (
        ('hermes-default', 'AppData/Local/hermes/config.yaml'),
        ('hermes-joshmail', 'AppData/Local/hermes/profiles/joshmail/config.yaml'),
    ):
        p = home / rel
        if not p.is_file():
            continue
        try:
            text = p.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            enabled_in.append(f'{label}(unreadable)')
            continue
        m = re.search(r'(?ms)^mcp_servers:\s*\n(.*?)(?=^\S|\Z)', text)
        if not m:
            continue
        block = m.group(1)
        m_op = re.search(r'(?ms)^  onepassword:\s*\n(.*?)(?=^  \S|\Z)', block)
        if m_op and re.search(r'^\s+enabled:\s*true\b', m_op.group(1), re.M | re.I):
            enabled_in.append(label)
    return enabled_in


def main() -> int:
    dry = '--dry-run' in sys.argv
    home = Path(os.environ.get('ALIGNMENT_HOME', r'C:\Users\joshs'))
    est = Path(os.environ.get('ESTATE', r'C:\Users\joshs\Backups\claude-work\agent-estate'))
    area_dir = Path(os.environ.get('ALIGNMENT_AREA_DIR', str(est / 'alignment' / 'areas')))
    area_file = area_dir / 'agent_parity.json'

    red_issues: list[str] = []
    amber_issues: list[str] = []

    try:
        sync_c = _load_json(ROOT / 'sync-contract.json')
        skills_c = _load_json(ROOT / 'skills-contract.json')
        manifest = _load_json(ROOT / 'adapter-manifest.json')
        matrix = _load_json(ROOT / 'permissions-matrix.json')
    except (OSError, json.JSONDecodeError) as exc:
        red_issues.append(f'manifest load error: {type(exc).__name__}')
        sync_c = skills_c = manifest = matrix = None

    checked_targets = 0
    if isinstance(sync_c, dict):
        blocks = sync_c.get('blocks', [])
        if len(blocks) != sync_c.get('expected_block_count'):
            red_issues.append('sync-contract expected_block_count mismatch')
        missing_targets = []
        missing_markers = []
        for row in blocks:
            target = home / row['target']
            if not target.is_file():
                if not row.get('optional'):
                    missing_targets.append(row['target'])
                continue
            checked_targets += 1
            txt = target.read_text(encoding='utf-8', errors='replace')
            if f"<!-- BEGIN:{row['name']} " not in txt or f"<!-- END:{row['name']} -->" not in txt:
                missing_markers.append(f"{row['target']}:{row['name']}")
        if missing_targets:
            amber_issues.append(f"{len(missing_targets)} sync target(s) missing")
        if missing_markers:
            amber_issues.append(f"{len(missing_markers)} marker(s) missing")

    if isinstance(skills_c, dict) and not skills_c.get('skills'):
        red_issues.append('skills-contract empty')
    if isinstance(manifest, dict) and not manifest.get('tracked_files'):
        red_issues.append('adapter-manifest missing tracked_files')
    if isinstance(matrix, dict) and not matrix.get('entries'):
        red_issues.append('permissions-matrix missing entries')

    op_enabled = _check_onepassword_disabled(home)
    if op_enabled:
        amber_issues.append('1password MCP enabled in ' + ', '.join(op_enabled))

    if red_issues:
        state = 'red'
        line = '; '.join(red_issues)
    elif amber_issues:
        state = 'amber'
        line = '; '.join(amber_issues)
    else:
        state = 'green'
        line = f'contracts valid; {checked_targets} block targets & 1password containment aligned'

    obj = {
        'state': state,
        'line': line[:158],
        'updated_at': datetime.now().isoformat(timespec='seconds'),
        'source': 'scripts/manifest_parity.py',
    }
    if dry:
        print(json.dumps(obj, indent=2))
    else:
        area_dir.mkdir(parents=True, exist_ok=True)
        tmp = area_file.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(obj, indent=2), encoding='utf-8', newline='\n')
        os.replace(tmp, area_file)
        print(f"{state} - {obj['line']}")
    return {'green': 0, 'amber': 1, 'red': 2}[state]


if __name__ == '__main__':
    raise SystemExit(main())
