"""On-demand exception alerts through the existing OpenClaw Windows notification API."""
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time

import health


STATE = Path('C:/Users/joshs/Tools/OpenClaw/Integrations/workflows/alerts-state.json')
LABELS = {
    'gateway_connection': 'Gateway connection',
    'native_node': 'Windows command node',
    'browser_node': 'Windows browser node',
    'local_execution': 'Windows command execution',
    'supermemory_runtime': 'Supermemory automatic recall/save',
    'automatic_skill_application': 'Automatic skill application',
    'alert_state': 'Alert repeat-suppression state',
}
FEATURE_GAPS = {
    'supermemory_runtime': 'No hosted runtime receipt is accessible through this local health API.',
    'automatic_skill_application': 'No per-turn skill-selection/read receipt is accessible through this local health API.',
}
REMINDER_SECONDS = 86400


def assess(report):
    """Missing evidence stays visible. Local connectivity never certifies cloud features."""
    checks = report.get('checks', {}) if isinstance(report, dict) else {}
    issues = {}
    for key in LABELS:
        if key in FEATURE_GAPS or key == 'alert_state':
            continue
        observed = checks.get(key)
        if observed is not True:
            issues[key] = {'state': 'failed' if observed is False else 'unverified',
                           'detail': 'Local check failed.' if observed is False else 'Local check unavailable.'}
    for key, detail in FEATURE_GAPS.items():
        issues[key] = {'state': 'unverified', 'detail': detail}
    return issues


def valid_state(value):
    return (isinstance(value, dict) and set(value) == {'version', 'issues', 'last_notice'}
            and value['version'] == 1 and isinstance(value['issues'], dict)
            and all(k in LABELS and v in ('failed', 'unverified') for k, v in value['issues'].items())
            and type(value['last_notice']) in (int, float)
            and math.isfinite(value['last_notice']) and value['last_notice'] >= 0)


def plan(issues, previous, now):
    old = previous.get('issues', {})
    current = {key: value['state'] for key, value in issues.items()}
    recovered = [key for key, state in old.items() if state == 'failed' and key not in current]
    changed = current != old
    last = previous.get('last_notice', 0)
    remind = bool(issues) and (now - last >= REMINDER_SECONDS or now < last)
    notify = changed or remind
    return {'notify': notify, 'recovered': recovered,
            'next_state': {'version': 1, 'issues': current, 'last_notice': now if notify else last}}


def notification_body(issues, recovered):
    lines = [f"{LABELS[key]}: {'FAILED' if value['state'] == 'failed' else 'UNVERIFIED'}"
             for key, value in issues.items()]
    lines.extend('Recovered: ' + LABELS[key] for key in recovered)
    lines.append('Run workflows.py alerts --status for details. This is an on-demand check.')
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
    except (OSError, ValueError, UnicodeError):
        previous = {}
        issues['alert_state'] = {'state': 'unverified', 'detail': 'Repeat-suppression state unreadable; no incidents assumed resolved.'}
    decision = plan(issues, previous, now)
    result = {'issues': issues, 'recovered': decision['recovered'], 'delivery': 'quiet',
              'automatic_scheduling': 'not_installed',
              'scope': 'Local checks plus explicit gaps in hosted feature monitoring. No memory/model calls or repair.'}
    if decision['notify']:
        try:
            if sender('OpenClaw health alert', notification_body(issues, decision['recovered'])) is not True:
                raise ValueError('notification not acknowledged')
        except Exception:
            result['delivery'] = 'failed'
            return result
        result['delivery'] = 'acknowledged'
        try:
            write_state(path, decision['next_state'])
        except (OSError, ValueError):
            result['delivery'] = 'acknowledged_state_write_failed'
    return result


def send_notification(title, body):
    # Existing app route; an acknowledgement does not prove the toast was seen.
    result = health.call_tool('system.notify', {'title': title, 'body': body, 'sound': True})
    return isinstance(result, dict) and result.get('sent') is True


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv not in ([], ['--status']):
        print('Usage: alerts.py [--status]', file=sys.stderr)
        return 2
    report = health.collect_checks()
    if argv:
        result = {'issues': assess(report), 'delivery': 'not_requested',
                  'automatic_scheduling': 'not_installed'}
    else:
        result = run(report, STATE, send_notification)
    print(json.dumps(result, separators=(',', ':')))
    if result['delivery'] in ('failed', 'acknowledged_state_write_failed'):
        return 2
    return 1 if result['issues'] else 0


if __name__ == '__main__':
    sys.exit(main())
