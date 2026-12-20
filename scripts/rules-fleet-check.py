#!/usr/bin/env python3
"""Pass/fail gate: did every required host report, from inside a live session, the expected rules manifest?

A fingerprint file on disk is not proof; only a report with source "session" counts.
Exit 0 all pass, 1 any fail, 2 bad arguments, 3 only pending. Inside the lag window after main's rules changed,
a host that is stale or still waiting-canary is pending, not failed; a held, refused or rolled-back host fails.
All timestamps must carry Z or an offset: a naive time is rejected, never read as local time. A report dated
more than 5 minutes after --now is invalid (ignored), so a skewed clock cannot make a host look fresh.
"""
import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone

OK_STATUS = ('installed', 'unchanged')
FUTURE_SLACK = timedelta(minutes=5)


def ts(s):
    d = datetime.fromisoformat(s.replace('Z', '+00:00'))
    if d.tzinfo is None:
        raise ValueError(f'timestamp {s!r} has no Z or UTC offset')
    return d.astimezone(timezone.utc)


def judge(host, reports, a, now, changed, lag):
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
    in_window = now - changed <= lag  # main's rules changed recently: hosts are still catching up
    if r.get('hold') or r.get('status') not in OK_STATUS:
        if in_window and not r.get('hold') and r.get('status') == 'waiting-canary':
            return 'PENDING', 'waiting for the canary, within the lag window'
        return 'FAIL', f"hold={r.get('hold')} status={r.get('status')}"
    if now - when > lag:
        if in_window:
            return 'PENDING', f'report is stale ({when:%Y-%m-%dT%H:%M:%SZ}), within the lag window'
        return 'FAIL', f'report is stale ({when:%Y-%m-%dT%H:%M:%SZ})'
    if r.get('manifest_sha256') != a.expected_manifest:
        if not in_window:
            return 'FAIL', f"manifest {str(r.get('manifest_sha256'))[:12]} differs after the lag window"
        return 'PENDING', f"manifest {str(r.get('manifest_sha256'))[:12]} differs, within the lag window"
    return 'PASS', f"manifest {a.expected_manifest[:12]} commit {r.get('commit')}"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--reports', required=True, help='JSON list file, or - for stdin')
    p.add_argument('--expected-manifest', required=True, help='64 lowercase hex characters')
    p.add_argument('--changed-utc', required=True)
    p.add_argument('--hosts', required=True)
    p.add_argument('--max-lag-hours', type=float, default=2)
    p.add_argument('--now')
    p.add_argument('--json', action='store_true')
    a = p.parse_args(argv)
    if not re.fullmatch(r'[0-9a-f]{64}', a.expected_manifest):
        p.error('--expected-manifest must be 64 lowercase hex characters')
    if not a.max_lag_hours > 0:
        p.error('--max-lag-hours must be positive')
    raw = sys.stdin.read() if a.reports == '-' else open(a.reports, encoding='utf-8').read()
    reports = json.loads(raw)
    if not isinstance(reports, list):
        p.error('--reports must be a JSON list')
    try:
        now = ts(a.now) if a.now else datetime.now(timezone.utc)
        changed = ts(a.changed_utc)
    except ValueError as e:
        p.error(f'{e}; use a UTC time such as 2026-12-19T06:00:00Z')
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
