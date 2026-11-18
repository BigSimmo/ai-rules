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
NOTIFY_JOSH = Path('C:/Users/joshs/AppData/Local/hermes/pc-control/notify-josh.ps1')
WATCHDOG_GW = Path('C:/Users/joshs/Tools/OpenClaw/CloudConnection/watchdog_gw.py')
WATCHDOG_TARGET = Path('C:/Users/joshs/Tools/OpenClaw/CloudConnection/watchdog_telegram_target.txt')
LABELS = {
    'gateway_connection': 'Gateway connection',
    'phone_gateway': 'Tailnet phone gateway',
    'native_node': 'Windows command node',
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
}
FEATURE_GAPS = {
    'supermemory_runtime': 'No hosted runtime receipt is accessible through this local health API.',
    'automatic_skill_application': 'No per-turn skill-selection/read receipt is accessible through this local health API.',
}
REMINDER_SECONDS = 86400
LOCAL_CHECKS = ('gateway_connection', 'phone_gateway')
RETIRED_CHECKS = {'local_execution', 'native_node', 'native_device_dispatch'}
SDK_IMPORT_DETAIL = 'Local OpenClaw gateway SDK could not load.'


def collect_schedule():
    command = r"""
$ErrorActionPreference='Stop'
$task=Get-ScheduledTask -TaskName 'Hermes-Always-On-Watchdog'
$info=$task|Get-ScheduledTaskInfo
$actions=@($task.Actions)
$triggers=@($task.Triggers)
$match=$actions.Count -eq 1 -and $actions[0].Execute -ieq 'C:\Windows\System32\wscript.exe' -and $actions[0].Arguments -like '*Run-HiddenPs1.vbs*watchdog.ps1*'
$timeTrigger=$triggers | Where-Object { $_.Enabled -and $_.CimClass.CimClassName -ceq 'MSFT_TaskTimeTrigger' -and $_.Repetition.Interval -ceq 'PT5M' } | Select-Object -First 1
$repeat=$null -ne $timeTrigger
$noDelay=$false
if ($repeat) {
    $delay=$timeTrigger.RandomDelay
    $noDelay=[string]::IsNullOrEmpty($delay)
    if (-not $noDelay) {
        try { $noDelay=[System.Xml.XmlConvert]::ToTimeSpan($delay) -eq [TimeSpan]::Zero }
        catch { $noDelay=$false }
    }
}
[pscustomobject]@{enabled=[bool]$task.Settings.Enabled;action_matches=[bool]$match;repeat_matches=[bool]$repeat;time_matches=[bool]$noDelay;future_run=($info.NextRunTime -gt (Get-Date));last_result=[int]$info.LastTaskResult;state=$task.State.ToString()}|ConvertTo-Json -Compress
"""
    for _ in range(2):
        try:
            result = subprocess.run(['C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe',
                                     '-NoProfile', '-NonInteractive', '-Command', command],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15,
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
        flags = ('enabled', 'action_matches', 'repeat_matches', 'time_matches', 'future_run')
        if (not isinstance(value, dict) or not all(type(value.get(key)) is bool for key in flags)
                or type(value.get('last_result')) is not int):
            detail = 'Windows Task Scheduler returned invalid metadata.'
            continue
        return value
    return {'error': detail}


def collect_hosted():
    try:
        result = subprocess.run(
            ['C:/Users/joshs/Tools/OpenClaw/BrowserNode/runtime/node.exe',
             str(Path(__file__).with_name('hosted_health.mjs')), health.NATIVE_NODE, health.BROWSER_NODE],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120,
            encoding='utf-8', errors='strict', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode != 0 or len(result.stdout) > 8192:
            return {}
        value = json.loads(result.stdout)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, UnicodeError, subprocess.TimeoutExpired):
        return {}


def scheduling(report):
    schedule = report.get('schedule', {})
    if not schedule or schedule.get('error'):
        return 'unverified'
    if not all(schedule.get(key) is True for key in ('enabled', 'action_matches', 'repeat_matches', 'time_matches', 'future_run')):
        return 'disabled_or_misconfigured'
    if schedule.get('last_result') == 267011:
        return 'not_yet_run'
    return 'enabled' if schedule.get('last_result') in (0, 1, 267009) else 'failed_last_run'


def scheduling_coverage(report):
    """Watchdog metadata certifies only its narrower local monitoring route."""
    return {
        'automatic_scheduling': 'on_demand',
        'hosted_integration_scheduling': 'on_demand',
        'watchdog_scheduling': scheduling(report),
        'scheduled_coverage': ['local_relay', 'desktop_after_gateway_task', 'tailscale_service'],
    }


def assess(report):
    """Missing evidence stays visible. Local connectivity never certifies cloud features."""
    report = report if isinstance(report, dict) else {}
    checks = report.get('checks', {})
    issues = {}
    for key in LOCAL_CHECKS:
        observed = checks.get(key)
        if observed is not True:
            issues[key] = {'state': 'failed' if observed is False else 'unverified',
                           'detail': 'Local check failed.' if observed is False else 'Local check unavailable.'}
    hosted = report.get('hosted', {})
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
    }.items():
        if value is not True:
            issues[key] = {'state': 'failed' if value is False else 'unverified',
                           'detail': 'Hosted metadata check failed.' if value is False else 'Hosted metadata unavailable.'}
    if 'hosted_gateway' in issues and hosted.get('gateway_ok') is None and hosted.get('collector_error') == 'sdk_import_failed':
        issues['hosted_gateway']['detail'] = SDK_IMPORT_DETAIL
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
    schedule_status = scheduling(report)
    if schedule_status == 'unverified':
        issues['alert_schedule'] = {'state': 'unverified', 'detail': report.get('schedule', {}).get(
            'error', 'Windows Task Scheduler metadata unavailable.')}
    elif schedule_status != 'enabled':
        issues['alert_schedule'] = {'state': 'failed', 'detail': 'Windows Task Scheduler check failed.'}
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


def plan(issues, previous, now):
    old = previous.get('issues', {})
    current = {key: value['state'] for key, value in issues.items()}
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
    lines = [f"{LABELS[key]}: {'FAILED' if value['state'] == 'failed' else 'UNVERIFIED'}"
             for key, value in issues.items()]
    lines.extend('Recovered: ' + LABELS[key] for key in recovered)
    if issues.get('hosted_gateway', {}).get('detail') == SDK_IMPORT_DETAIL:
        lines.append(SDK_IMPORT_DETAIL)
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
    decision = plan(issues, previous, now)
    result = {'issues': issues, 'limitations': limitations(report), 'recovered': decision['recovered'], 'delivery': 'quiet',
              **scheduling_coverage(report),
              'scope': 'Local relay/phone and authenticated hosted checks, one existing synthetic retrieval fixture; no save, model call or repair.'}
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
    try:
        if send_toast(title, body):
            return True
    except Exception:
        pass
    try:
        return bool(send_telegram_fallback(title, body))
    except Exception:
        return False


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv not in ([], ['--status']):
        print('Usage: alerts.py [--status]', file=sys.stderr)
        return 2
    report = {'checks': {'gateway_connection': health.collect_gateway_connection(),
                         'phone_gateway': health.collect_phone_health()}}
    report['hosted'] = collect_hosted()
    report['schedule'] = collect_schedule()
    if argv:
        result = {'issues': assess(report), 'limitations': limitations(report), 'delivery': 'not_requested',
                  **scheduling_coverage(report), 'observations': report['hosted'],
                  'schedule': report['schedule']}
    else:
        result = run(report, STATE, send_notification)
    print(json.dumps(result, separators=(',', ':')))
    if result['delivery'] in ('failed', 'acknowledged_state_write_failed', 'state_write_failed'):
        return 2
    return 1 if argv and result['issues'] else 0


if __name__ == '__main__':
    sys.exit(main())
