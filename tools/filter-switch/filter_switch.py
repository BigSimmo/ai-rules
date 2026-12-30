#!/usr/bin/env python3
"""Unified plain-English ON/OFF switch CLI for Josh's estate filters.

Commands:
  filters [status] [--json] [--local-only]
  filters on <name> [--local-only] [--no-ledger]
  filters off <name> [--local-only] [--no-ledger]
  filters preset <josh-default|all-on|paperclip-off> [--local-only] [--no-ledger]

Hard lines (mail_wa_health_draft_only, outbound_secret_filter) are LOCKED ON. This
tool refuses to turn them off, and every reader treats them as on whatever the
file says. A hard line only changes in code, with Josh's own words.
--confirm-hardline is still accepted so older callers do not break, but it no
longer unlocks anything.

Works both inside BigSimmo/ai-rules (tools/filter-switch/) and when installed
standalone with sibling filter_switches.py. Zero third-party dependencies.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import pathlib
import shlex
import subprocess
import sys
import tempfile
from typing import Any

HERE = pathlib.Path(__file__).resolve().parent


def _load_filter_switches():
    candidates = [
        HERE / 'filter_switches.py',
        HERE.parents[1] / 'shared-safety' / 'filter_switches.py' if len(HERE.parents) > 1 else HERE / 'filter_switches.py',
    ]
    for path in candidates:
        if path.is_file():
            spec = importlib.util.spec_from_file_location('josh_filter_switches', str(path))
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
    raise RuntimeError('filter_switches.py not found next to filter_switch.py or in shared-safety/')


FS = _load_filter_switches()
DEFAULT_SWITCHES: dict[str, bool] = dict(FS.DEFAULT_SWITCHES)
HARDLINE_SWITCHES: frozenset[str] = frozenset(FS.HARDLINE_SWITCHES)
SWITCH_KEYS: tuple[str, ...] = tuple(DEFAULT_SWITCHES.keys())

LABELS: dict[str, str] = {
    'paperclip_privacy_filter': 'Paperclip privacy filter',
    'paperclip_secret_filter': 'Paperclip secret filter',
    'paperclip_upload_scan': 'Paperclip upload scan',
    'memory_auto_capture': 'Memory auto-capture (non-WA-Health)',
    'memory_patient_filter': 'Memory patient filter',
    'documents_cloud_privacy_gate': 'Docs cloud privacy gate (keeps B3 local)',
    'documents_unlabelled_strict': 'Docs unlabelled strict mode',
    'documents_colab_filter': 'Docs Colab filter',
    'mail_wa_health_draft_only': 'WA Health mail draft-only',
    'outbound_secret_filter': 'Outbound secret filter',
}

ALIASES: dict[str, list[str]] = {
    'paperclip': ['paperclip_privacy_filter'],
    'paperclip-privacy': ['paperclip_privacy_filter'],
    'paperclip-all': ['paperclip_privacy_filter', 'paperclip_secret_filter', 'paperclip_upload_scan'],
    'paperclip-secrets': ['paperclip_secret_filter'],
    'paperclip-uploads': ['paperclip_upload_scan'],
    'memory-save': ['memory_auto_capture'],
    'memory-filter': ['memory_patient_filter'],
    'docs-cloud': ['documents_cloud_privacy_gate'],
    'docs-strict': ['documents_unlabelled_strict'],
    'docs-colab': ['documents_colab_filter'],
    'wa-mail': ['mail_wa_health_draft_only'],
    'outbound-secrets': ['outbound_secret_filter'],
}

PRIMARY_ALIAS: dict[str, str] = {
    'paperclip_privacy_filter': 'paperclip',
    'paperclip_secret_filter': 'paperclip-secrets',
    'paperclip_upload_scan': 'paperclip-uploads',
    'memory_auto_capture': 'memory-save',
    'memory_patient_filter': 'memory-filter',
    'documents_cloud_privacy_gate': 'docs-cloud',
    'documents_unlabelled_strict': 'docs-strict',
    'documents_colab_filter': 'docs-colab',
    'mail_wa_health_draft_only': 'wa-mail',
    'outbound_secret_filter': 'outbound-secrets',
}

DEFAULT_REMOTE_HOSTS: list[dict[str, str]] = [
    {
        'id': 'paperclip-vm',
        'label': 'VM',
        'env_host': 'JOSH_FILTERS_HOST_PAPERCLIP',
        'host': 'paperclip-vm',
        'path': '/etc/paperclip/filter-switches.json',
    },
    {
        'id': 'hermes-cloud',
        'label': 'Hermes',
        'env_host': 'JOSH_FILTERS_HOST_HERMES',
        'host': 'hermes-cloud',
        'path': '/opt/data/filter-switches.json',
    },
    {
        'id': 'openclaw-cloud',
        'label': 'OpenClaw',
        'env_host': 'JOSH_FILTERS_HOST_OPENCLAW',
        'host': 'openclaw-cloud',
        'path': '/data/.openclaw/filter-switches.json',
    },
]


def resolve_target_keys(name: str) -> list[str]:
    norm = name.strip().lower()
    if norm in ALIASES:
        return list(ALIASES[norm])
    exact = norm.replace('-', '_')
    if exact in DEFAULT_SWITCHES:
        return [exact]
    valid = ', '.join(sorted(ALIASES.keys()))
    raise ValueError(f'Unknown filter switch {name!r}. Try one of: {valid}')


def load_remote_hosts() -> list[dict[str, str]]:
    hosts_file = pathlib.Path(
        os.environ.get('JOSH_FILTERS_HOSTS_PATH')
        or (pathlib.Path.home() / '.config' / 'josh-filters' / 'hosts.json')
    )
    overrides: dict[str, Any] = {}
    if hosts_file.is_file():
        try:
            loaded = json.loads(hosts_file.read_text(encoding='utf-8-sig'))
            if isinstance(loaded, dict):
                overrides = loaded
            else:
                print(f'WARNING: ignoring {hosts_file}: expected JSON object', file=sys.stderr)
        except Exception as exc:
            print(f'WARNING: ignoring corrupt hosts file {hosts_file}: {exc}', file=sys.stderr)
            overrides = {}

    result: list[dict[str, str]] = []
    for entry in DEFAULT_REMOTE_HOSTS:
        item = dict(entry)
        env_val = os.environ.get(item['env_host'], '').strip()
        cfg = overrides.get(item['id'])
        if isinstance(cfg, dict):
            if isinstance(cfg.get('host'), str) and cfg['host'].strip():
                item['host'] = cfg['host'].strip()
            if isinstance(cfg.get('path'), str) and cfg['path'].strip():
                item['path'] = cfg['path'].strip()
            if isinstance(cfg.get('label'), str) and cfg['label'].strip():
                item['label'] = cfg['label'].strip()
        if env_val:
            item['host'] = env_val
        result.append(item)
    return result


def read_local_state(path: pathlib.Path) -> tuple[str, dict[str, bool] | None]:
    if not path.is_file():
        return 'MISSING', None
    try:
        raw = json.loads(path.read_text(encoding='utf-8-sig'))
        if not isinstance(raw, dict):
            return 'INVALID', None
        return 'OK', FS.normalize_switches(raw)
    except Exception:
        return 'INVALID', None


def _ordered(data: dict[str, bool]) -> dict[str, bool]:
    """Every key in spec order; hard lines always written as true."""
    return {k: True if k in HARDLINE_SWITCHES else bool(data.get(k, DEFAULT_SWITCHES[k])) for k in SWITCH_KEYS}


def write_json_atomic(path: pathlib.Path, data: dict[str, bool]) -> None:
    ordered = _ordered(data)
    payload = json.dumps(ordered, indent=2) + '\n'
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix='.switches-', suffix='.tmp', dir=str(path.parent))
    tmp_path = pathlib.Path(tmp_name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(payload)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _ssh_base(host: str) -> list[str]:
    return [
        'ssh',
        '-o', 'BatchMode=yes',
        '-o', 'ConnectTimeout=4',
        '-o', 'StrictHostKeyChecking=accept-new',
        host,
    ]


def read_remote_state(host_cfg: dict[str, str]) -> tuple[str, dict[str, bool] | None]:
    rpath = shlex.quote(host_cfg['path'])
    cmd = _ssh_base(host_cfg['host']) + [f"cat {rpath} 2>/dev/null || echo '__MISSING__'"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=8, encoding='utf-8', errors='replace')
    except (OSError, subprocess.TimeoutExpired):
        return 'OFFLINE', None
    if proc.returncode != 0:
        return 'OFFLINE', None
    out = proc.stdout.strip()
    if not out or out == '__MISSING__':
        return 'MISSING', None
    try:
        raw = json.loads(out)
        if not isinstance(raw, dict):
            return 'INVALID', None
        return 'OK', FS.normalize_switches(raw)
    except Exception:
        return 'INVALID', None


def sync_remote_state(host_cfg: dict[str, str], data: dict[str, bool]) -> tuple[str, str]:
    ordered = _ordered(data)
    payload = json.dumps(ordered, indent=2) + '\n'
    rpath = host_cfg['path']
    rdir = os.path.dirname(rpath).replace('\\', '/') or '.'
    remote_cmd = (
        f'mkdir -p {shlex.quote(rdir)} '
        f'&& tmp="$(mktemp {shlex.quote(rpath)}.XXXXXX)" '
        f'&& trap \'rm -f "$tmp"\' EXIT '
        f'&& cat > "$tmp" '
        f'&& chmod 644 "$tmp" '
        f'&& mv -f "$tmp" {shlex.quote(rpath)} '
        f'&& trap - EXIT '
        f'&& cat {shlex.quote(rpath)}'
    )
    cmd = _ssh_base(host_cfg['host']) + [remote_cmd]
    try:
        proc = subprocess.run(
            cmd,
            input=payload,
            capture_output=True,
            text=True,
            timeout=10,
            encoding='utf-8',
            errors='replace',
        )
    except subprocess.TimeoutExpired:
        return 'OFFLINE', 'timed out'
    except OSError as exc:
        return 'OFFLINE', str(exc)
    if proc.returncode != 0:
        stderr = (proc.stderr or '').strip().splitlines()
        msg = stderr[0] if stderr else f'ssh exit {proc.returncode}'
        if 'could not resolve' in msg.lower() or 'connection refused' in msg.lower() or 'timed out' in msg.lower() or 'no route' in msg.lower():
            return 'OFFLINE', msg
        return 'FAILED', msg
    try:
        readback = FS.normalize_switches(json.loads(proc.stdout.strip()))
    except Exception:
        return 'FAILED', 'readback JSON invalid'
    if readback != ordered:
        return 'FAILED', 'readback mismatch'
    return 'SYNCED', 'verified'


def _default_ledger_script() -> pathlib.Path:
    env_path = os.environ.get('JOSH_ESTATE_LEDGER_PATH')
    if env_path:
        return pathlib.Path(env_path)
    if len(HERE.parents) > 1:
        repo_ledger = HERE.parents[1] / 'ledger' / 'estate_ledger.py'
        if repo_ledger.is_file():
            return repo_ledger
    return pathlib.Path.home() / 'ai-rules' / 'ledger' / 'estate_ledger.py'


def _build_rollback_cmd(
    previous: dict[str, bool] | None,
    updated: dict[str, bool],
    local_only: bool = False,
) -> str:
    suffix = ' --local-only' if local_only else ''
    if previous is None:
        return f'filters preset josh-default{suffix}'
    restore = [
        f'filters {"on" if previous.get(k, DEFAULT_SWITCHES[k]) else "off"} {PRIMARY_ALIAS[k]}{suffix}'
        for k, new_val in updated.items()
        if k not in HARDLINE_SWITCHES and bool(previous.get(k, DEFAULT_SWITCHES[k])) != bool(new_val)
    ]
    # Nothing changed: the rollback must change nothing either (a preset would reset switches Josh had set himself).
    return ' && '.join(restore) if restore else f'filters status{suffix}'


def log_to_estate_ledger(
    summary: str,
    target_path: pathlib.Path,
    change_detail: str,
    *,
    actor: str = 'unknown',
    rollback_cmd: str = 'filters preset josh-default',
) -> str | None:
    ledger_script = _default_ledger_script()
    if not ledger_script.is_file():
        return None
    cmd = [
        sys.executable,
        '-B',
        str(ledger_script),
        'add',
        '--actor', actor or 'unknown',
        '--component-type', 'script',
        '--task-ids', 'filter-switches',
        '--machine', 'pc',
        '--summary', f'{summary} ({change_detail})',
        '--files-touched', str(target_path),
        '--services-affected', 'filter-switches',
        '--approval-ref', 'Josh 2026-12-23 17:48 AWST unified filter switch',
        '--e2e-verified', 'local readback verified',
        '--rollback-cmd', rollback_cmd,
        '--status', 'verified',
        '--no-render',
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10, encoding='utf-8', errors='replace')
    except Exception:
        return None
    if proc.returncode == 0:
        out = proc.stdout.strip()
        return out.splitlines()[-1] if out else 'logged'
    return None


def _fmt_val(state: str, data: dict[str, bool] | None, key: str) -> str:
    if key in HARDLINE_SWITCHES:
        return 'ON'  # every reader treats a hard line as on, whatever a file says
    if state == 'OK' and data is not None:
        return 'ON' if data.get(key, False) else 'OFF'
    return state


def detect_drift(host_states: list[tuple[str, str, dict[str, bool] | None]]) -> list[str]:
    drifted: list[str] = []
    for key in SWITCH_KEYS:
        vals = {data[key] for _label, st, data in host_states if st == 'OK' and data is not None}
        if len(vals) > 1:
            drifted.append(key)
    return drifted


def cmd_status(args: argparse.Namespace) -> int:
    local_path = FS.default_switches_path()
    local_state, local_data = read_local_state(local_path)
    host_states: list[tuple[str, str, dict[str, bool] | None]] = [('PC', local_state, local_data)]
    if not args.local_only:
        for hcfg in load_remote_hosts():
            st, data = read_remote_state(hcfg)
            host_states.append((hcfg['label'], st, data))

    drifted = detect_drift(host_states)
    if args.json:
        payload = {
            'path': str(local_path),
            'hosts': {
                label: {'state': st, 'switches': data}
                for label, st, data in host_states
            },
            'drift': drifted,
            'locked': sorted(HARDLINE_SWITCHES),
        }
        print(json.dumps(payload, indent=2))
        return 0

    if local_state == 'MISSING':
        print(f'Note: local switch file not created yet ({local_path}); showing safe defaults when read.')
    if drifted:
        print(f'DRIFT DETECTED on {len(drifted)} switch(es): ' + ', '.join(drifted))
    else:
        print('All reachable hosts are in sync.')

    labels = [h[0] for h in host_states]
    col_widths = [max(len(lbl), 7) for lbl in labels]
    header = f'{"Filter":<39} {"Alias":<17} ' + ' '.join(f'{lbl:<{w}}' for lbl, w in zip(labels, col_widths)) + ' Notes'
    print(header)
    print('-' * len(header))
    for key in SWITCH_KEYS:
        note_parts: list[str] = []
        if key in HARDLINE_SWITCHES:
            note_parts.append('LOCKED')
        if key in drifted:
            note_parts.append('DRIFT')
        cells = ' '.join(
            f'{_fmt_val(st, data, key):<{w}}'
            for (_lbl, st, data), w in zip(host_states, col_widths)
        )
        print(f'{LABELS[key]:<39} {PRIMARY_ALIAS[key]:<17} {cells} {" ".join(note_parts)}'.rstrip())
    return 0


HARDLINE_REFUSAL = (
    'REFUSED: {names} is a hard line and stays ON. This tool cannot turn it off, with or without any flag.\n'
    'A hard line only changes in code, with Josh\'s own words.'
)
CONFIRM_HARDLINE_NOTE = 'Note: --confirm-hardline no longer unlocks anything. Hard lines stay ON.'


def _apply_changes(
    updates: dict[str, bool],
    *,
    confirm_hardline: bool,
    local_only: bool,
    no_ledger: bool,
    action_label: str,
    actor: str = 'unknown',
    reset: bool = False,
) -> int:
    if confirm_hardline:
        print(CONFIRM_HARDLINE_NOTE, file=sys.stderr)
    blocked = [k for k, v in updates.items() if k in HARDLINE_SWITCHES and v is False]
    if blocked:
        print(HARDLINE_REFUSAL.format(names=', '.join(blocked)), file=sys.stderr)
        return 2

    local_path = FS.default_switches_path()
    state, current = read_local_state(local_path)
    if state == 'INVALID' and not reset:
        print(
            f'REFUSED: local switch file {local_path} is corrupt/invalid; refusing to overwrite without --reset.',
            file=sys.stderr,
        )
        return 1
    next_data = dict(current if current is not None else DEFAULT_SWITCHES)
    next_data.update({k: bool(v) for k, v in updates.items()})
    next_data.update({k: True for k in HARDLINE_SWITCHES})
    rollback_cmd = _build_rollback_cmd(
        current if state == 'OK' else None,
        next_data,
        local_only=local_only,
    )

    write_json_atomic(local_path, next_data)
    FS.clear_switches_cache()
    readback_state, readback = read_local_state(local_path)
    if readback_state != 'OK' or readback != next_data:
        print(f'ERROR: local readback check failed for {local_path}', file=sys.stderr)
        return 1

    changed_desc = ', '.join(f'{k}={"ON" if v else "OFF"}' for k, v in updates.items())
    print(f'PC: UPDATED ({local_path}) -> {changed_desc}')

    receipts: list[str] = ['PC=UPDATED']
    exit_code = 0
    if not local_only:
        for hcfg in load_remote_hosts():
            st, msg = sync_remote_state(hcfg, next_data)
            print(f'{hcfg["label"]}: {st} ({msg})')
            receipts.append(f'{hcfg["label"]}={st}')
            if st == 'FAILED':
                exit_code = 1

    if not local_only and not no_ledger:
        ledger_out = log_to_estate_ledger(
            f'Filter switch {action_label}: {changed_desc}',
            local_path,
            '; '.join(receipts),
            actor=actor,
            rollback_cmd=rollback_cmd,
        )
        if ledger_out:
            print(f'Ledger: {ledger_out}')

    return exit_code


def _resolve_actor(args: argparse.Namespace) -> str:
    val = getattr(args, 'actor', None) or os.environ.get('JOSH_FILTERS_ACTOR') or 'unknown'
    return str(val).strip() or 'unknown'


def cmd_toggle(args: argparse.Namespace, value: bool) -> int:
    try:
        keys = resolve_target_keys(args.name)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    updates = {k: value for k in keys}
    return _apply_changes(
        updates,
        confirm_hardline=bool(getattr(args, 'confirm_hardline', False)),
        local_only=bool(args.local_only),
        no_ledger=bool(args.no_ledger),
        action_label=f'{"on" if value else "off"} {args.name}',
        actor=_resolve_actor(args),
        reset=bool(getattr(args, 'reset', False)),
    )


def cmd_preset(args: argparse.Namespace) -> int:
    preset = args.preset.strip().lower()
    local_path = FS.default_switches_path()
    state, current = read_local_state(local_path)
    if state == 'INVALID' and not bool(getattr(args, 'reset', False)):
        print(
            f'REFUSED: local switch file {local_path} is corrupt/invalid; refusing to overwrite without --reset.',
            file=sys.stderr,
        )
        return 1
    if preset == 'josh-default':
        updates = dict(DEFAULT_SWITCHES)
    elif preset == 'all-on':
        updates = {k: True for k in SWITCH_KEYS}
    elif preset == 'paperclip-off':
        updates = dict(current if current is not None else DEFAULT_SWITCHES)
        updates['paperclip_privacy_filter'] = False
        updates['paperclip_secret_filter'] = False
        updates['paperclip_upload_scan'] = False
    else:
        print(f'Unknown preset {args.preset!r}. Choose: josh-default, all-on, paperclip-off', file=sys.stderr)
        return 2

    return _apply_changes(
        updates,
        confirm_hardline=bool(args.confirm_hardline),
        local_only=bool(args.local_only),
        no_ledger=bool(args.no_ledger),
        action_label=f'preset {preset}',
        actor=_resolve_actor(args),
        reset=bool(getattr(args, 'reset', False)),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='filters',
        description='Simple ON/OFF switch for all estate filters (memory, docs, Paperclip, outbound).',
    )
    parser.add_argument('--local-only', action='store_true', help='Only read/update local PC switches.json (no SSH or ledger).')
    parser.add_argument('--json', action='store_true', help='Emit machine-readable JSON for status.')
    parser.add_argument('--actor', default='', help='Actor name for estate ledger logging (default: $JOSH_FILTERS_ACTOR or unknown).')
    parser.add_argument('--reset', action='store_true', help='Allow overwriting a corrupt/invalid local switches.json.')
    # The same flags after the command use SUPPRESS, so a subparser default never resets one given before the command
    # (`filters --local-only off paperclip` must stay local, not sync to the cloud hosts).
    local_only = {'action': 'store_true', 'default': argparse.SUPPRESS}
    actor_kw = {'default': argparse.SUPPRESS, 'help': 'Actor name for estate ledger logging.'}
    reset_kw = {'action': 'store_true', 'default': argparse.SUPPRESS, 'help': 'Allow overwriting an invalid local switches.json.'}

    sub = parser.add_subparsers(dest='command')

    p_status = sub.add_parser('status', help='Show ON/OFF status across PC and cloud hosts.')
    p_status.add_argument('--json', action='store_true', default=argparse.SUPPRESS, help='Emit machine-readable JSON.')
    p_status.add_argument('--local-only', help='Check local PC only.', **local_only)

    p_on = sub.add_parser('on', help='Turn a filter switch (or alias) ON.')
    p_on.add_argument('name', help='Switch key or alias (e.g. paperclip, memory-filter, docs-cloud).')
    p_on.add_argument('--local-only', **local_only)
    p_on.add_argument('--no-ledger', action='store_true')
    p_on.add_argument('--actor', **actor_kw)
    p_on.add_argument('--reset', **reset_kw)

    p_off = sub.add_parser('off', help='Turn a filter switch (or alias) OFF.')
    p_off.add_argument('name', help='Switch key or alias.')
    p_off.add_argument('--confirm-hardline', action='store_true', help='Kept for older callers. Unlocks nothing: hard lines stay ON.')
    p_off.add_argument('--local-only', **local_only)
    p_off.add_argument('--no-ledger', action='store_true')
    p_off.add_argument('--actor', **actor_kw)
    p_off.add_argument('--reset', **reset_kw)

    p_preset = sub.add_parser('preset', help='Apply a named preset (josh-default, all-on, paperclip-off).')
    p_preset.add_argument('preset', choices=('josh-default', 'all-on', 'paperclip-off'))
    p_preset.add_argument('--confirm-hardline', action='store_true', help='Kept for older callers. Unlocks nothing: hard lines stay ON.')
    p_preset.add_argument('--local-only', **local_only)
    p_preset.add_argument('--no-ledger', action='store_true')
    p_preset.add_argument('--actor', **actor_kw)
    p_preset.add_argument('--reset', **reset_kw)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None or args.command == 'status':
        return cmd_status(args)
    if args.command == 'on':
        return cmd_toggle(args, True)
    if args.command == 'off':
        return cmd_toggle(args, False)
    if args.command == 'preset':
        return cmd_preset(args)
    parser.error(f'Unknown command: {args.command}')
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
