"""On-demand exception alerts with Windows toast / Telegram fallback notification."""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import health


STATE = Path('C:/Users/joshs/Tools/OpenClaw/Integrations/workflows/alerts-state.json')
_ROAMING_TRAY_SETTINGS = (
    Path(os.environ.get('APPDATA') or str(Path.home() / 'AppData/Roaming'))
    / 'OpenClawTray/settings.json'
)
_LEGACY_TRAY_SETTINGS = Path.home() / '.openclaw/OpenClawTray/settings.json'
TRAY_SETTINGS = (
    _LEGACY_TRAY_SETTINGS
    if (not _ROAMING_TRAY_SETTINGS.exists() and _LEGACY_TRAY_SETTINGS.exists())
    else _ROAMING_TRAY_SETTINGS
)
NOTIFY_JOSH = Path('C:/Users/joshs/AppData/Local/hermes/pc-control/notify-josh.ps1')
WATCHDOG_GW = Path('C:/Users/joshs/Tools/OpenClaw/CloudConnection/watchdog_gw.py')
WATCHDOG_TARGET = Path('C:/Users/joshs/Tools/OpenClaw/CloudConnection/watchdog_telegram_target.txt')
LABELS = {
    'gateway_connection': 'Gateway connection',
    'phone_gateway': 'Tailnet phone gateway',
    'native_node': 'Windows command node',
    'tray_node_mode': 'Windows Tray Node Mode',
    'browser_node': 'Windows browser node',
    'native_device_dispatch': 'Windows Tray device dispatch',
    'pc_shell_prepare': 'Windows command host preparation',
    'pc_browser_dispatch': 'Windows browser proxy dispatch',
    'pc_browser_route': 'Windows browser routing',
    'pc_expanded_commands': 'Windows browser node commands',
    'local_execution': 'Windows command execution',
    'supermemory_runtime': 'Supermemory automatic recall/save',
    'supermemory_auto_recall': 'Supermemory automatic recall setting',
    'supermemory_auto_capture': 'Supermemory automatic capture setting',
    'automatic_skill_application': 'Automatic skill application',
    'alert_state': 'Alert repeat-suppression state',
    'hosted_gateway': 'Authenticated hosted gateway',
    'global_model_chain': 'Global model chain',
    'openai_sign_in': 'OpenClaw ChatGPT sign-in',
    'supermemory_plugin': 'Supermemory plugin runtime',
    'supermemory_provider': 'Supermemory retrieval check',
    'skills_catalogue': 'Eligible skill catalogue',
    'alert_schedule': 'Local watchdog schedule',
    'alert_task_schedule': 'Integration alert schedule (daily at 09:00 Perth)',
    'openai_usage': 'OpenAI usage window',
    'pc_exec_mode': 'Windows node local exec mode',
    'hosted_memory': 'OpenClaw cloud memory (in use under 85 percent, swap under 1 GB)',
    'hosted_disk': 'OpenClaw cloud disk (/data under 85 percent and at least 3 GB free)',
    'hosted_guard': 'OpenClaw safety guard enabled and its files unchanged',
    'hosted_offsite': 'OpenClaw weekly encrypted copy reached the PC in the last 8 days',
    'agent_browser_hidden': 'OpenClaw agent browser runs hidden',
    'supermemory_legacy_config_key': 'Supermemory legacy containerTag/empty namespace config (31 Dec 2026 shutdown)',
    'supermemory_guard': 'Supermemory guard active',
    'supermemory_base_url_dead': 'Supermemory plugin baseUrl pinned to dead address (127.0.0.1:9)',
    'supermemory_raw_auto_capture': 'Supermemory raw config.autoCapture stays false (fail-safe)',
}
FEATURE_GAPS = {
    'supermemory_runtime': 'No hosted runtime receipt is accessible through this local health API.',
    'automatic_skill_application': 'No per-turn skill-selection/read receipt is accessible through this local health API.',
}
REMINDER_SECONDS = 86400
LOCAL_CHECKS = ('gateway_connection', 'phone_gateway', 'local_execution', 'pc_exec_mode', 'agent_browser_hidden')
LOCAL_DETAILS = {
    'local_execution': ('Fixed harmless command did not run on the Windows node.',
                        'Windows node command probe unavailable.'),
    'pc_exec_mode': ("Windows node local exec mode is not 'full'.",
                     'Windows node local settings file could not be read.'),
    'agent_browser_hidden': ("OpenClaw's agent browser is showing a window or is not set to run hidden.",
                             "Could not check whether OpenClaw's agent browser is hidden."),
}
RETIRED_CHECKS = {'native_node', 'native_device_dispatch'}
# Every check assess() can report, in display order (alert_state is raised only by run()).
ASSESSED = LOCAL_CHECKS + (
    'tray_node_mode',
    'hosted_gateway', 'browser_node', 'pc_shell_prepare', 'pc_browser_dispatch', 'pc_browser_route',
    'pc_expanded_commands', 'supermemory_plugin', 'supermemory_provider', 'skills_catalogue',
    'global_model_chain', 'openai_sign_in', 'openai_usage', 'alert_schedule', 'alert_task_schedule',
    'supermemory_auto_capture', 'supermemory_auto_recall', 'hosted_memory', 'hosted_guard', 'hosted_offsite')
# Optional checks emitted by assess()/status_checks() when reported as booleans (or kept open after an incident).
OPTIONAL_ALERT_CHECKS = {
    'hosted_disk': (lambda h: h.get('hosted_disk_ok'), True),
    'supermemory_legacy_config_key': (lambda h: h.get('supermemory_legacy_config_key'), False),
    'supermemory_guard': (lambda h: h.get('supermemory_guard_ok'), True),
    'supermemory_base_url_dead': (lambda h: h.get('supermemory_base_url_dead'), True),
    'supermemory_raw_auto_capture': (lambda h: h.get('supermemory_raw_auto_capture'), False),
}
# Task name, expected program, expected argument pattern, expected repeat interval.
WATCHDOG_TASK = ('Hermes-Always-On-Watchdog', r'C:\Windows\System32\wscript.exe',
                 '*Run-HiddenPs1.vbs*watchdog.ps1*', 'PT5M')
ALERT_TASK = ('OpenClaw Integration Health Alerts',
              r'C:\Users\joshs\AppData\Local\Programs\Python\Python312\pythonw.exe',
              r'*\Integrations\workflows\alerts.py*', 'P1D')
SDK_IMPORT_DETAIL = 'Local OpenClaw gateway SDK could not load.'
OUTPUT_TOO_LARGE_DETAIL = 'Hosted collector output exceeded 8192 bytes.'


def _valid_schedule_entry(value):
    flags = ('enabled', 'action_matches', 'repeat_matches', 'time_matches', 'future_run')
    return (isinstance(value, dict) and all(type(value.get(key)) is bool for key in flags)
            and type(value.get('last_result')) is int)


def _ps_quote(text):
    return "'" + str(text).replace("'", "''") + "'"


def _ps_task_snippet(spec, key):
    name, execute, arguments, interval = spec
    return (
        f"try {{ "
        f"$task=Get-ScheduledTask -TaskName {_ps_quote(name)}; "
        f"$info=$task|Get-ScheduledTaskInfo; "
        f"$actions=@($task.Actions); "
        f"$triggers=@($task.Triggers); "
        f"$match=$actions.Count -eq 1 -and $actions[0].Execute -ieq {_ps_quote(execute)} -and $actions[0].Arguments -like {_ps_quote(arguments)}; "
        f"$timeTrigger=$triggers | Where-Object {{ $_.Enabled -and $_.CimClass.CimClassName -ceq 'MSFT_TaskTimeTrigger' -and $_.Repetition.Interval -ceq {_ps_quote(interval)} }} | Select-Object -First 1; "
        f"$repeat=$null -ne $timeTrigger; "
        f"$noDelay=$false; "
        f"if ($repeat) {{ "
        f"$delay=$timeTrigger.RandomDelay; "
        f"$noDelay=[string]::IsNullOrEmpty($delay); "
        f"if (-not $noDelay) {{ try {{ $noDelay=[System.Xml.XmlConvert]::ToTimeSpan($delay) -eq [TimeSpan]::Zero }} catch {{ $noDelay=$false }} }} "
        f"}}; "
        f"$out[{_ps_quote(key)}]=@{{enabled=[bool]$task.Settings.Enabled;action_matches=[bool]$match;repeat_matches=[bool]$repeat;time_matches=[bool]$noDelay;future_run=($info.NextRunTime -gt (Get-Date));last_result=[int64]$info.LastTaskResult;state=$task.State.ToString()}} "
        f"}} catch {{ $out[{_ps_quote(key)}]=@{{error='Windows Task Scheduler query failed.'}} }}"
    )


def collect_schedules(watchdog_spec=WATCHDOG_TASK, alert_spec=ALERT_TASK):
    """Read both fixed scheduled tasks in a single PowerShell call with one bounded retry."""
    command = (
        "$ErrorActionPreference='Stop'; $out=@{}; "
        + _ps_task_snippet(watchdog_spec, 'schedule') + "; "
        + _ps_task_snippet(alert_spec, 'alert_task') + "; "
        + "$out | ConvertTo-Json -Depth 4 -Compress"
    )
    detail = 'Windows Task Scheduler query failed.'
    for _ in range(2):
        try:
            result = subprocess.run(['C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe',
                                     '-NoProfile', '-NonInteractive', '-Command', command],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=45,  # lane E 22 Nov: PowerShell start can exceed 15 s here
                                    encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            if result.returncode != 0:
                detail = 'Windows Task Scheduler query failed.'
                continue
            value = json.loads(result.stdout)
        except subprocess.TimeoutExpired:
            detail = 'Windows Task Scheduler query timed out.'
            continue
        except OSError:
            detail = 'Windows Task Scheduler query could not start.'
            continue
        except ValueError:
            detail = 'Windows Task Scheduler returned invalid metadata.'
            continue
        if not isinstance(value, dict):
            detail = 'Windows Task Scheduler returned invalid metadata.'
            continue
        parsed = {}
        invalid = False
        for key in ('schedule', 'alert_task'):
            entry = value.get(key)
            if isinstance(entry, dict) and isinstance(entry.get('error'), str):
                parsed[key] = {'error': 'Windows Task Scheduler query failed.'}
            elif _valid_schedule_entry(entry):
                parsed[key] = entry
            else:
                invalid = True
                break
        if invalid:
            detail = 'Windows Task Scheduler returned invalid metadata.'
            continue
        return parsed
    err = {'error': detail}
    return {'schedule': dict(err), 'alert_task': dict(err)}


def collect_schedule(spec=WATCHDOG_TASK):
    """Read one fixed task: enabled, expected action, expected repeat interval, no random delay, future run."""
    command = (
        "$ErrorActionPreference='Stop'; $out=@{}; "
        + _ps_task_snippet(spec, 'schedule') + "; "
        + "$out['schedule'] | ConvertTo-Json -Compress"
    )
    for _ in range(2):
        try:
            result = subprocess.run(['C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe',
                                     '-NoProfile', '-NonInteractive', '-Command', command],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=45,  # lane E 22 Nov: PowerShell start can exceed 15 s here
                                    encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            if result.returncode != 0:
                detail = 'Windows Task Scheduler query failed.'
                continue
            value = json.loads(result.stdout)
        except subprocess.TimeoutExpired:
            detail = 'Windows Task Scheduler query timed out.'
            continue
        except OSError:
            detail = 'Windows Task Scheduler query could not start.'
            continue
        except ValueError:
            detail = 'Windows Task Scheduler returned invalid metadata.'
            continue
        if isinstance(value, dict) and isinstance(value.get('error'), str):
            return {'error': 'Windows Task Scheduler query failed.'}
        if not _valid_schedule_entry(value):
            detail = 'Windows Task Scheduler returned invalid metadata.'
            continue
        return value
    return {'error': detail}


def collect_hosted(include_node_health=True):
    cmd = ['C:/Users/joshs/Tools/OpenClaw/BrowserNode/runtime/node.exe',
           str(Path(__file__).with_name('hosted_health.mjs')), health.NATIVE_NODE, health.BROWSER_NODE]
    if include_node_health:
        cmd.append('--include-node-health')
    try:
        result = subprocess.run(
            cmd,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120,
            encoding='utf-8', errors='strict', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode != 0:
            return {}
        if len(result.stdout) > 8192 or len(result.stdout.encode('utf-8')) > 8192:
            return {'collector_error': 'output_too_large'}
        value = json.loads(result.stdout)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, UnicodeError, subprocess.TimeoutExpired):
        return {}


def scheduling(report, key='schedule'):
    schedule = report.get(key, {})
    if not schedule or schedule.get('error'):
        return 'unverified'
    if not all(schedule.get(key) is True for key in ('enabled', 'action_matches', 'repeat_matches', 'time_matches', 'future_run')):
        return 'disabled_or_misconfigured'
    result = schedule.get('last_result')
    if type(result) is not int:
        return 'unverified'
    if result == 267011:
        return 'not_yet_run'
    return 'enabled' if result in (0, 267009) else 'failed_last_run'


def scheduling_coverage(report):
    """Watchdog metadata certifies only its narrower local route; the daily alert task is read separately."""
    return {
        'automatic_scheduling': 'on_demand',
        'hosted_integration_scheduling': scheduling(report, 'alert_task'),
        'watchdog_scheduling': scheduling(report),
        'scheduled_coverage': ['local_relay', 'desktop_after_gateway_task', 'tailscale_service'],
    }


def collect_tray_node_mode(path=TRAY_SETTINGS):
    try:
        settings = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return None
    enabled = settings.get('EnableNodeMode') if isinstance(settings, dict) else None
    return enabled if isinstance(enabled, bool) else None


def assess(report):
    """Missing evidence stays visible. Local connectivity never certifies cloud features."""
    report = report if isinstance(report, dict) else {}
    checks = report.get('checks', {})
    issues = {}
    for key in LOCAL_CHECKS:
        observed = checks.get(key)
        if observed is not True:
            failed, unknown = LOCAL_DETAILS.get(key, ('Local check failed.', 'Local check unavailable.'))
            issues[key] = {'state': 'failed' if observed is False else 'unverified',
                           'detail': failed if observed is False else unknown}
    hosted = report.get('hosted', {})
    tray_mode = checks.get('tray_node_mode_enabled')
    tray_connected = hosted.get('native_node')
    if not isinstance(tray_mode, bool) or not isinstance(tray_connected, bool):
        issues['tray_node_mode'] = {
            'state': 'unverified',
            'detail': 'Could not verify both the saved Tray setting and its gateway connection.',
        }
    elif tray_mode is True and tray_connected is False:
        issues['tray_node_mode'] = {
            'state': 'failed',
            'detail': 'Windows Tray Node Mode is enabled, but Windows Node (JOSH) is disconnected.',
        }
    elif tray_mode is False:
        issues['tray_node_mode'] = {
            'state': 'failed',
            'detail': 'Windows Tray is connected as a node while Node Mode is disabled.'
            if tray_connected is True else 'Windows Tray Node Mode is disabled.',
        }
    for key, value in {
        'hosted_gateway': hosted.get('gateway_ok'),
        'browser_node': hosted.get('browser_node'),
        'pc_shell_prepare': hosted.get('pc_shell_prepare'),
        'pc_browser_dispatch': hosted.get('pc_browser_dispatch'),
        'pc_browser_route': hosted.get('pc_browser_route'),
        'pc_expanded_commands': hosted.get('pc_expanded_commands'),
        'supermemory_plugin': hosted.get('supermemory_active'),
        'supermemory_provider': hosted.get('supermemory_recall_ok'),
        'skills_catalogue': None if hosted.get('eligible_skills') is None else hosted['eligible_skills'] > 0,
        'hosted_memory': hosted.get('hosted_memory_ok'),
        'hosted_guard': hosted.get('hosted_guard_ok'),
        'hosted_offsite': hosted.get('hosted_offsite_ok'),
    }.items():
        if value is not True:
            issues[key] = {'state': 'failed' if value is False else 'unverified',
                           'detail': 'Hosted metadata check failed.' if value is False else 'Hosted metadata unavailable.'}
    if 'hosted_gateway' in issues and hosted.get('gateway_ok') is None:
        if hosted.get('collector_error') == 'sdk_import_failed':
            issues['hosted_gateway']['detail'] = SDK_IMPORT_DETAIL
        elif hosted.get('collector_error') == 'output_too_large':
            issues['hosted_gateway']['detail'] = OUTPUT_TOO_LARGE_DETAIL
    model_chain = hosted.get('global_model_chain_ok')
    if model_chain is not True:
        issues['global_model_chain'] = {
            'state': 'failed' if model_chain is False else 'unverified',
            'detail': 'Configured global primary, fallbacks or allowlist differ from the expected chain.'
            if model_chain is False else 'Global model configuration could not be verified.',
        }
    auth = hosted.get('openai_auth_ok')
    if auth is not True:
        issues['openai_sign_in'] = {
            'state': 'failed' if auth is False else 'unverified',
            'detail': 'OpenClaw ChatGPT sign-in has failed or expires within 3 days; sign in again from the OpenClaw app.'
            if auth is False else 'OpenClaw ChatGPT sign-in status could not be verified.',
        }
    # Unknown usage is shown under observations but never alerts: the usage read is too irregular to page on.
    if hosted.get('openai_usage_ok') is False:
        issues['openai_usage'] = {'state': 'failed', 'detail': 'An OpenAI usage window is at or above 80%.'}
    # Optional /data disk telemetry: omit cleanly when None (backward-compatible before telemetry update).
    if hosted.get('hosted_disk_ok') is False:
        pct = hosted.get('hosted_disk_percent')
        avail = hosted.get('hosted_disk_avail_gb')
        metrics = []
        if isinstance(pct, (int, float)) and not isinstance(pct, bool):
            metrics.append(f'{pct}% used')
        if isinstance(avail, (int, float)) and not isinstance(avail, bool):
            metrics.append(f'{avail} GB free')
        suffix = f" ({', '.join(metrics)})." if metrics else '.'
        issues['hosted_disk'] = {'state': 'failed', 'detail': f'OpenClaw cloud /data disk threshold breached{suffix}'}
    if hosted.get('supermemory_legacy_config_key') is True:
        issues['supermemory_legacy_config_key'] = {
            'state': 'failed',
            'detail': 'Plugin config uses legacy containerTag or empty namespace; migrate to namespace before 31 Dec 2026.',
        }
    if hosted.get('supermemory_guard_ok') is False:
        issues['supermemory_guard'] = {
            'state': 'failed',
            'detail': 'Supermemory guard check failed or baseUrl is not pinned to http://127.0.0.1:9.',
        }
    if hosted.get('supermemory_base_url_dead') is False:
        issues['supermemory_base_url_dead'] = {
            'state': 'failed',
            'detail': 'Plugin baseUrl is not http://127.0.0.1:9; unfiltered bypass risk if guard drops.',
        }
    if hosted.get('supermemory_raw_auto_capture') is True:
        issues['supermemory_raw_auto_capture'] = {
            'state': 'failed',
            'detail': 'Raw config.autoCapture is true; keep it false and control capture via filter-switches.json.',
        }
    for issue, key in (('alert_schedule', 'schedule'), ('alert_task_schedule', 'alert_task')):
        schedule_status = scheduling(report, key)
        if schedule_status == 'unverified':
            issues[issue] = {'state': 'unverified', 'detail': report.get(key, {}).get(
                'error', 'Windows Task Scheduler metadata unavailable.')}
        elif schedule_status != 'enabled':
            issues[issue] = {'state': 'failed', 'detail': 'Windows Task Scheduler check failed.'}
    for key in ('supermemory_auto_capture', 'supermemory_auto_recall'):
        value = hosted.get(key)
        if value is not True:
            issues[key] = {'state': 'failed' if value is False else 'unverified',
                           'detail': 'Expected setting is disabled.' if value is False
                           else 'Current setting could not be verified.'}
    return issues


def limitations(report):
    """Absent per-turn receipts are diagnostic limits, not observed service outages."""
    return {key: {'state': 'unverified', 'detail': detail}
            for key, detail in FEATURE_GAPS.items()}


def valid_state(value):
    return (isinstance(value, dict) and set(value) == {'version', 'issues', 'last_notice'}
            and value['version'] == 1 and isinstance(value['issues'], dict)
            and all(k in LABELS and v in ('failed', 'unverified') for k, v in value['issues'].items())
            and type(value['last_notice']) in (int, float)
            and math.isfinite(value['last_notice']) and value['last_notice'] >= 0)


def plan(issues, previous, now, report=None):
    old = previous.get('issues', {})
    current = {key: value['state'] for key, value in issues.items()}
    # Optional checks are omitted when healthy or absent; after a known incident,
    # only an explicit safe boolean reading confirms recovery.
    hosted = report.get('hosted') if isinstance(report, dict) else None
    hosted = hosted if isinstance(hosted, dict) else {}
    for opt_key, (getter, safe_value) in OPTIONAL_ALERT_CHECKS.items():
        if opt_key in old and opt_key not in current:
            if getter(hosted) is not safe_value:
                current[opt_key] = 'unverified'
    # Keep a confirmed failure open while the current reading is unverified.
    for key, state in old.items():
        if state == 'failed' and current.get(key) == 'unverified':
            current[key] = state
    recovered = [key for key, state in old.items()
                 if state == 'failed' and key not in current and key not in RETIRED_CHECKS]
    changed = current != old
    last = previous.get('last_notice', 0)
    remind = bool(issues) and (now - last >= REMINDER_SECONDS or now < last)
    notify = bool(issues or recovered) and (changed or remind)
    return {'notify': notify, 'recovered': recovered,
            'next_state': {'version': 1, 'issues': current, 'last_notice': now if notify else last}}


def notification_body(issues, recovered):
    # detail values in assess()/run() must remain static hardcoded or bounded numeric strings only (no secrets/PHI).
    lines = []
    for key, value in issues.items():
        state = 'FAILED' if value['state'] == 'failed' else 'UNVERIFIED'
        detail = value.get('detail')
        if isinstance(detail, str) and detail.strip():
            lines.append(f"{LABELS[key]}: {state} - {detail}")
        else:
            lines.append(f"{LABELS[key]}: {state}")
    lines.extend('Recovered: ' + LABELS[key] for key in recovered)
    lines.append('Run workflows.py alerts --status for details.')
    return '\n'.join(lines)


def write_state(path, value):
    """Atomic replacement; state contains fixed categories and one timestamp only."""
    path = Path(path)
    fd, name = tempfile.mkstemp(prefix='alerts-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, separators=(',', ':'))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def run(report, path, sender, now=None):
    now = time.time() if now is None else now
    issues = assess(report)
    previous = {}
    try:
        if Path(path).exists():
            if Path(path).stat().st_size > 8192:
                raise ValueError('state too large')
            previous = json.loads(Path(path).read_text(encoding='utf-8'))
            if not valid_state(previous):
                raise ValueError('invalid state')
    except (OSError, ValueError, UnicodeError, OverflowError):
        previous = {}
        issues['alert_state'] = {'state': 'unverified', 'detail': 'Repeat-suppression state unreadable; no incidents assumed resolved.'}
    decision = plan(issues, previous, now, report=report)
    result = {'issues': issues, 'limitations': limitations(report), 'recovered': decision['recovered'], 'delivery': 'quiet',
              **scheduling_coverage(report),
              'scope': 'Local relay/phone, one fixed harmless Windows node command, authenticated hosted checks, one existing synthetic retrieval fixture; no save, model call or repair.'}
    if decision['notify']:
        try:
            if sender('OpenClaw health alert', notification_body(issues, decision['recovered'])) is not True:
                raise ValueError('notification not acknowledged')
        except Exception:
            result['delivery'] = 'failed'
            return result
        result['delivery'] = 'acknowledged'
    if decision['notify'] or previous.get('issues', {}) != decision['next_state']['issues']:
        try:
            write_state(path, decision['next_state'])
        except (OSError, ValueError):
            result['delivery'] = 'acknowledged_state_write_failed' if decision['notify'] else 'state_write_failed'
    return result


def send_toast(title, body, runner=subprocess.run):
    ps = (
        "$ErrorActionPreference='Stop';"
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
        "$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
        "[Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        "$t = $x.GetElementsByTagName('text');"
        "$t.Item(0).AppendChild($x.CreateTextNode($env:OPENCLAW_ALERT_TITLE)) | Out-Null;"
        "$t.Item(1).AppendChild($x.CreateTextNode($env:OPENCLAW_ALERT_BODY)) | Out-Null;"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
        "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe').Show("
        "[Windows.UI.Notifications.ToastNotification]::new($x))"
    )
    env = {**os.environ, 'OPENCLAW_ALERT_TITLE': str(title)[:200], 'OPENCLAW_ALERT_BODY': str(body)[:1000]}
    result = runner(
        ['C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe',
         '-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-Command', ps],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, env=env,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    return result.returncode == 0


def send_telegram_fallback(title, body, runner=subprocess.run):
    message = f'{title}\n{body}'
    if NOTIFY_JOSH.is_file():
        result = runner(
            ['C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe',
             '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden',
             '-File', str(NOTIFY_JOSH), message],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=65,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        if result.returncode == 0:
            return True
    target = WATCHDOG_TARGET.read_text(encoding='utf-8').strip() if WATCHDOG_TARGET.is_file() else ''
    if target and WATCHDOG_GW.is_file():
        result = runner(
            [sys.executable, '-B', str(WATCHDOG_GW), '--send-stdin'],
            input=json.dumps([target, message]), text=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        return result.returncode == 0
    return False


def send_notification(title, body):
    """Attempt Windows toast and always send Telegram regardless of toast exit code (locked/unattended PCs)."""
    toast_ok = False
    try:
        toast_ok = bool(send_toast(title, body))
    except Exception:
        pass
    telegram_ok = False
    try:
        telegram_ok = bool(send_telegram_fallback(title, body))
    except Exception:
        pass
    return toast_ok or telegram_ok


def status_checks(report, issues=None):
    issues = assess(report) if issues is None else issues
    checks = {key: issues[key]['state'] if key in issues else 'ok' for key in ASSESSED}
    hosted = report.get('hosted') if isinstance(report, dict) else None
    hosted = hosted if isinstance(hosted, dict) else {}
    for opt_key, (getter, safe_value) in OPTIONAL_ALERT_CHECKS.items():
        val = getter(hosted)
        if isinstance(val, bool):
            checks[opt_key] = issues[opt_key]['state'] if opt_key in issues else ('ok' if val is safe_value else 'failed')
    return checks


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv not in ([], ['--status']):
        print('Usage: alerts.py [--status]', file=sys.stderr)
        return 2
    hosted = collect_hosted()
    local_execution = hosted.get('local_execution')
    if not isinstance(local_execution, bool):
        local_execution = None
    report = {'checks': {'gateway_connection': health.collect_gateway_connection(),
                         'phone_gateway': health.collect_phone_health(),
                         # Folded into collect_hosted() so alerts uses a single gateway session.
                         'local_execution': local_execution,
                         'pc_exec_mode': health.collect_pc_exec_mode(),
                         'tray_node_mode_enabled': collect_tray_node_mode(),
                         'agent_browser_hidden': health.collect_agent_browser_hidden()}}
    report['hosted'] = hosted
    schedules = collect_schedules()
    report['schedule'] = schedules['schedule']
    report['alert_task'] = schedules['alert_task']
    if argv:
        issues = assess(report)
        result = {'issues': issues, 'limitations': limitations(report), 'delivery': 'not_requested',
                  'checks': status_checks(report, issues),
                  **scheduling_coverage(report), 'observations': report['hosted'],
                  'schedule': report['schedule'], 'alert_task': report['alert_task']}
    else:
        result = run(report, STATE, send_notification)
    if sys.stdout is not None:
        print(json.dumps(result, separators=(',', ':')))
    if result['delivery'] in ('failed', 'acknowledged_state_write_failed', 'state_write_failed'):
        return 2
    return 1 if argv and result['issues'] else 0


if __name__ == '__main__':
    sys.exit(main())
