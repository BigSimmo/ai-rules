#!/usr/bin/env python3
"""Pass/fail gate: did every required host report, from inside a live session, the expected rules manifest?

A fingerprint file on disk is not proof; only a report with source "session" counts.
Exit 0 all pass, 1 any fail, 3 only pending, 2 bad arguments.

Inside the lag window after --changed-utc, a host that is still on the old manifest, is waiting for the
canary (status waiting-canary) or has not reported since the change is PENDING, not FAIL. After the window
those are FAIL. A held host, a bad status or a report that is not from a session fails at any time.
Every timestamp must carry Z or an offset; a report dated in the future is ignored as invalid.
"""
import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone

OK_STATUS = ('installed', 'unchanged')
WAITING = 'waiting-canary'
FUTURE_SLACK = timedelta(minutes=5)


def ts(s):
    """Parse an ISO time that names its zone (Z or +hh:mm); a naive time raises ValueError."""
    if not isinstance(s, str):
        raise ValueError('not a string')
    d = datetime.fromisoformat(s.replace('Z', '+00:00'))
    if d.tzinfo is None:
        raise ValueError(f'{s!r} has no time zone (add Z or an offset)')
    return d.astimezone(timezone.utc)


def judge(host, reports, a, now, changed, lag):
    in_window = now - changed <= lag
    mine = []
    for r in reports:
        try:
            if r.get('host') == host:
                when = ts(r['reported_utc'])
                if when > now + FUTURE_SLACK:
                    continue  # a report from the future is invalid, not fresh
                mine.append((when, r))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    if not mine:
        return 'FAIL', 'no report'
    when, r = max(mine, key=lambda x: x[0])
    if r.get('source') != 'session':
        return 'FAIL', f"source is {r.get('source')!r}; a file on disk is not proof"
    if r.get('hold'):
        return 'FAIL', f"hold={r.get('hold')} status={r.get('status')}"
    if r.get('status') == WAITING:
        if in_window:
            return 'PENDING', 'waiting for the canary, within the lag window'
        return 'FAIL', 'still waiting for the canary after the lag window'
    if r.get('status') not in OK_STATUS:
        return 'FAIL', f"hold={r.get('hold')} status={r.get('status')}"
    if now - when > lag:
        if in_window:
            return 'PENDING', f'no report since {when:%Y-%m-%dT%H:%M:%SZ}, within the lag window'
        return 'FAIL', f'report is stale ({when:%Y-%m-%dT%H:%M:%SZ})'
    if r.get('manifest_sha256') != a.expected_manifest:
        if not in_window:
            return 'FAIL', f"manifest {str(r.get('manifest_sha256'))[:12]} differs after the lag window"
        return 'PENDING', f"manifest {str(r.get('manifest_sha256'))[:12]} differs, within the lag window"
    return 'PASS', f"manifest {a.expected_manifest[:12]} commit {r.get('commit')}"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--reports', required=True, help='JSON list file, or - for stdin')
    p.add_argument('--expected-manifest', required=True, help='64 lowercase hex characters')
    p.add_argument('--changed-utc', required=True, help='when main last changed the rules, with Z or an offset')
    p.add_argument('--hosts', required=True)
    p.add_argument('--max-lag-hours', type=float, default=2)
    p.add_argument('--now', help='with Z or an offset (tests)')
    p.add_argument('--json', action='store_true')
    a = p.parse_args(argv)
    if not re.fullmatch(r'[0-9a-f]{64}', a.expected_manifest):
        p.error('--expected-manifest must be 64 lowercase hex characters')
    try:
        changed = ts(a.changed_utc)
        now = ts(a.now) if a.now else datetime.now(timezone.utc)
    except ValueError as e:
        p.error(f'bad time: {e}')
    if not a.max_lag_hours > 0:
        p.error('--max-lag-hours must be positive')
    raw = sys.stdin.read() if a.reports == '-' else open(a.reports, encoding='utf-8').read()
    reports = json.loads(raw)
    if not isinstance(reports, list):
        p.error('--reports must be a JSON list')
    lag = timedelta(hours=a.max_lag_hours)
    hosts = [h.strip() for h in a.hosts.split(',') if h.strip()]
    rows = [(h, *judge(h, reports, a, now, changed, lag)) for h in hosts]
    fails = [r for r in rows if r[1] == 'FAIL']
    pend = [r for r in rows if r[1] == 'PENDING']
    stamp = f'{now:%Y-%m-%dT%H:%M:%SZ}'
    npass = len(rows) - len(fails) - len(pend)
    if fails:
        result, code = 'FAIL', 1
        final = f'RESULT: FAIL {len(fails)}/{len(rows)} hosts failed: ' + ','.join(r[0] for r in fails)
    elif pend:
        result, code = 'PENDING', 3
        final = f'RESULT: PENDING {len(pend)}/{len(rows)} hosts not yet on the new manifest: ' + ','.join(r[0] for r in pend)
    else:
        result, code = 'PASS', 0
        final = f'[PROOF] rules-fleet-check: {npass}/{len(rows)} hosts on manifest {a.expected_manifest[:12]} (checked {stamp})'
    if a.json:
        print(json.dumps({'result': result, 'checked_utc': stamp, 'expected_manifest': a.expected_manifest,
                          'hosts': [{'host': h, 'verdict': v, 'reason': why} for h, v, why in rows],
                          'summary': final}, indent=2))
    else:
        for h, v, why in rows:
            print(f'{v} {h} {why}')
        print(final)
    return code


if __name__ == '__main__':
    sys.exit(main())
