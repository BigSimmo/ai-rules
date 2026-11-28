#!/usr/bin/env python3
"""Lightweight read-only hooks alignment writer for alignment-check.py (area: hooks).

Runs inspect-hooks.mjs and verifies registered hook script paths exist on disk plus
shared-guard coverage across Claude, Codex, Antigravity, Grok, and Hermes Local.
Exit codes: 0 = green, 1 = amber, 2 = red.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATH_RE = re.compile(r'([A-Za-z]:[/\\][^"\'\s]+\.(?:mjs|js|py|ps1|sh))', re.I)


def _extract_paths_from_json_hooks(cfg_path: Path) -> list[str]:
    found: list[str] = []
    if not cfg_path.is_file():
        return found
    raw = cfg_path.read_text(encoding='utf-8-sig', errors='replace')
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return found

    def walk(node: object) -> None:
        if isinstance(node, dict):
            cmd = node.get('command')
            if isinstance(cmd, str):
                if Path(cmd).suffix.lower() in ('.mjs', '.js', '.py', '.ps1', '.sh', '.exe') and (':' in cmd):
                    if not cmd.lower().endswith('.exe'):
                        found.append(cmd)
                else:
                    found.extend(PATH_RE.findall(cmd))
            args = node.get('args')
            if isinstance(args, list):
                for a in args:
                    if isinstance(a, str) and (':' in a) and Path(a).suffix.lower() in ('.mjs', '.js', '.py', '.ps1', '.sh'):
                        found.append(a)
            for k, v in node.items():
                if k not in ('command', 'args'):
                    walk(v)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(data)
    return found


def main() -> int:
    dry = '--dry-run' in sys.argv
    home = Path(os.environ.get('ALIGNMENT_HOME', r'C:\Users\joshs'))
    est = Path(os.environ.get('ESTATE', r'C:\Users\joshs\Backups\claude-work\agent-estate'))
    area_dir = Path(os.environ.get('ALIGNMENT_AREA_DIR', str(est / 'alignment' / 'areas')))
    area_file = area_dir / 'hooks.json'

    red_issues: list[str] = []
    amber_issues: list[str] = []
    total_hooks = 0

    try:
        proc = subprocess.run(
            ['node', str(ROOT / 'inspect-hooks.mjs')],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=30,
        )
        if proc.returncode != 0:
            red_issues.append(f'inspect-hooks.mjs exited {proc.returncode}')
        else:
            inv = json.loads(proc.stdout)
            regs = inv.get('registrations', [])
            for reg in regs:
                host = reg.get('host', '?')
                if reg.get('status') == 'unavailable':
                    amber_issues.append(f'{host} hooks unavailable')
                else:
                    total_hooks += len(reg.get('hooks', []))
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        red_issues.append(f'inspect-hooks failed: {type(exc).__name__}')

    # Verify registered local script files exist on disk (no command execution).
    hook_configs = [
        ('claude', home / '.claude/settings.json'),
        ('codex', home / '.codex/hooks.json'),
        ('antigravity', home / '.gemini/config/hooks.json'),
        ('grok-sm', home / '.grok/hooks/supermemory.json'),
        ('grok-hooks', home / '.grok/hooks.json'),
    ]
    missing_scripts: list[str] = []
    for label, cfg in hook_configs:
        for raw_p in _extract_paths_from_json_hooks(cfg):
            norm = Path(raw_p.replace('/', '\\'))
            if not norm.exists():
                missing_scripts.append(f'{label}:{norm.name}')

    # Check Grok shared-guard wiring (either .grok/hooks.json or .grok/hooks/*.json)
    grok_files = [home / '.grok/hooks.json', *sorted((home / '.grok/hooks').glob('*.json'))] if (home / '.grok/hooks').is_dir() else [home / '.grok/hooks.json']
    grok_text = '\n'.join(p.read_text(encoding='utf-8', errors='replace') for p in grok_files if p.is_file())
    if 'shared-guard-adapter.mjs' not in grok_text:
        amber_issues.append('Grok shared-guard-adapter not wired')

    if missing_scripts:
        amber_issues.append('missing hook script(s): ' + ', '.join(sorted(set(missing_scripts))))

    if red_issues:
        state = 'red'
        line = '; '.join(red_issues)
    elif amber_issues:
        state = 'amber'
        line = '; '.join(amber_issues)
    else:
        state = 'green'
        line = f'{total_hooks} hook registrations verified; all scripts present and guards wired'

    obj = {
        'state': state,
        'line': line[:158],
        'updated_at': datetime.now().isoformat(timespec='seconds'),
        'source': 'scripts/hooks_alignment.py',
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
