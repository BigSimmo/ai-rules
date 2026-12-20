#!/usr/bin/env python3
"""Retire exact-duplicate and replaced-decision notes in Supermemory (dry run first).

Josh approved (19 Dec 2026 14:39 AWST) forgetting ONLY:
  1. exact duplicates (same text after lowercasing, stripping punctuation, collapsing whitespace):
     the newest copy is kept, the rest are listed;
  2. replaced decisions named in memory/supersede-map.json: a memory is selected only if it matches a
     stale marker AND a newer memory in the same namespace matches a current marker.
Everything else is kept. Dry run is the default and makes no write calls. `--apply --plan <file>` forgets
only the ids in a plan written by a dry run (younger than 24h, same namespace, text unchanged), at most
--max of them, logging each forget (id, namespace, reason, kept_id, timestamp, sha256 of text; never the text).

Stdlib only. API key from SUPERMEMORY_API_KEY, base URL from SUPERMEMORY_API_URL (same names as
hooks-src/supermemory_hook.py). Plans contain memory text (needed to re-save): keep them out of git.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BASE_URL = os.environ.get('SUPERMEMORY_API_URL', 'https://api.supermemory.ai').rstrip('/')
API_KEY_ENV = 'SUPERMEMORY_API_KEY'
DEFAULT_NAMESPACE = 'josh_preferences'
# Enforced in code, not configurable: retirement was approved for this one namespace and at most this many forgets per run.
ALLOWED_NAMESPACE = 'josh_preferences'
MAX_FORGETS = 50
NAMESPACE_RE = re.compile(r'[A-Za-z0-9_-]+')

# Live fetch uses the memory-level list route (not the document list, whose items are documents and
# made the dry run stop with "unexpected memory shape"). Source, Supermemory current API docs:
#   https://supermemory.ai/docs/ingestion/document-operations  (POST /ns/{namespace}/list/{type},
#   type = documents | chunks | memories; limit max 100, page, sort, order as query parameters)
#   https://supermemory.ai/docs/llms.txt  (operations table)
# Memory items carry {id, memory, ...}; pagination.totalPages / hasMore / nextCursor. Both the
# {"memories": [...]} and {"items": [...]} envelopes are accepted; a documents payload is refused.
LIST_PATH_TEMPLATE = '/ns/{namespace}/list/memories'
LIST_PATH = LIST_PATH_TEMPLATE  # kept for callers/tests that match the route family
# Forget uses the v5 exact-ID route (the legacy /v3/documents/{id} route is retired by Supermemory on
# 31 Dec 2026). Source: https://supermemory.ai/docs/v5/api-reference/content-management/forget-memories-by-id.md
#   DELETE /ns/{namespace}/memories with JSON body {"ids": ["<memory id>"]} (1-500 ids); the namespace is in
#   the URL, the id is in the body. A 200 reply is {count, errors[{id, error}], matches[{id, memory}]} and
#   per-id failures are reported in errors[] with HTTP 200, so the caller must check them.
# TODO-verify: the route and body are taken from the docs only; confirm live (one id, a throwaway memory in
# the asked namespace) that it forgets exactly that memory and returns count 1 and no errors, then flip
# ROUTES_VERIFIED in a reviewed commit that records the check. That live check is a separate PC step.
FORGET_METHOD = 'DELETE'
FORGET_PATH_TEMPLATE = '/ns/{namespace}/memories'
# --apply stays refused until a live check confirms LIST_PATH returns memory-level ids in the asked
# namespace and FORGET removes only that one item (DELETE on a document may remove several memories).
# Flip this in a reviewed commit that records the live check.
ROUTES_VERIFIED = False

PAGE_SIZE = 100
MAX_PAGES = 200
PLAN_MAX_AGE = timedelta(hours=24)
DEFAULT_MAX = 50
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_MAP = os.path.join(ROOT, 'memory', 'supersede-map.json')
DEFAULT_LOG = os.path.join(ROOT, 'memory', 'retire-log.jsonl')
DEFAULT_PLAN_DIR = os.path.join(ROOT, 'memory', 'plans')


class RetireError(Exception):
    pass


def check_namespace(namespace):
    if not isinstance(namespace, str) or not NAMESPACE_RE.fullmatch(namespace):
        raise RetireError('namespace must match [A-Za-z0-9_-]+')
    if namespace != ALLOWED_NAMESPACE:
        raise RetireError(f'refusing namespace {namespace!r}: only {ALLOWED_NAMESPACE} may be retired')


def check_max(max_n):
    if max_n < 1:
        raise RetireError('--max must be at least 1')
    if max_n > MAX_FORGETS:
        raise RetireError(f'--max {max_n} is above the hard cap of {MAX_FORGETS}')


def normalise(text):
    text = re.sub(r'[^\w\s]', ' ', str(text).lower())
    return re.sub(r'\s+', ' ', text).strip()


def sha256(text):
    return hashlib.sha256(str(text).encode('utf-8')).hexdigest()


def parse_time(value):
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError as exc:
        raise RetireError(f'bad timestamp: {value!r}') from exc
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def default_http(method, path, body=None):
    key = os.environ.get(API_KEY_ENV, '').strip()
    if not key:
        raise RetireError(f'{API_KEY_ENV} is not set')
    data = None if body is None else json.dumps(body).encode('utf-8')
    req = urllib.request.Request(BASE_URL + path, data=data, method=method, headers={
        'Authorization': f'Bearer {key}', 'Content-Type': 'application/json', 'x-sm-source': 'memory-retire'})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode('utf-8')
            return int(resp.status), (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        return int(exc.code), {}
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise RetireError(f'request failed: {type(exc).__name__}') from exc


def _item_time(it):
    system = it.get('system') if isinstance(it.get('system'), dict) else {}
    return parse_time(it.get('createdAt') or it.get('created_at') or system.get('createdAt') or it.get('updatedAt'))


def normalise_page(body, namespace):
    """Normalise one memory-level list response into [{id, text, created}]. Refuses document-shaped payloads."""
    if not isinstance(body, dict):
        raise RetireError('list response is not an object')
    items = None
    for key in ('memories', 'items'):
        if isinstance(body.get(key), list):
            items = body[key]
            break
    if items is None or (not items and isinstance(body.get('documents'), list) and body['documents']):
        if isinstance(body.get('documents'), list):
            raise RetireError('list returned documents, not memory-level items: refusing (use the memories list route)')
        raise RetireError('list response has no memories array')
    out = []
    for it in items:
        if not isinstance(it, dict) or not it.get('id'):
            raise RetireError('unexpected memory shape')
        if 'memory' not in it and any(k in it for k in ('system', 'summary', 'title', 'docId', 'documentId')):
            raise RetireError('list returned document-shaped items, not memory-level items: refusing')
        text = next((it[k] for k in ('memory', 'content', 'text') if isinstance(it.get(k), str)), None)
        if text is None:
            raise RetireError('unexpected memory shape')
        tags = it.get('containerTags', [it['containerTag']] if it.get('containerTag') else it.get('namespace'))
        if isinstance(tags, str):
            tags = [tags]
        if tags is not None and (not isinstance(tags, list) or namespace not in tags):
            raise RetireError('list returned an item outside the asked namespace: refusing')
        out.append({'id': str(it['id']), 'text': text, 'created': _item_time(it)})
    return out


def fetch_memories(http, namespace):
    """List every memory in the namespace via the memory-level list route. Any API problem raises (fail closed)."""
    check_namespace(namespace)
    out, page = [], 1
    path = LIST_PATH_TEMPLATE.format(namespace=namespace)
    while page <= MAX_PAGES:
        status, body = http('POST', f'{path}?page={page}&limit={PAGE_SIZE}&sort=createdAt&order=desc', {})
        if status != 200 or not isinstance(body, dict):
            raise RetireError(f'list failed (HTTP {status})')
        got = normalise_page(body, namespace)
        out.extend(got)
        total = (body.get('pagination') or {}).get('totalPages', 1)
        if page >= int(total or 1) or not got:
            if len({m['id'] for m in out}) != len(out):
                raise RetireError('duplicate ids in list')
            return out
        page += 1
    raise RetireError('too many pages')


def load_export(path, namespace):
    """Memory-level export (e.g. saved from the Supermemory MCP list_memories tool): a JSON list, or
    {"namespace": ..., "memories": [...]}, of {id, memory|text|content, createdAt}. Same checks as the API path."""
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        raise RetireError(f'cannot read export: {path}') from exc
    if isinstance(data, dict):
        if data.get('namespace') not in (None, namespace):
            raise RetireError('export namespace differs from --namespace')
        data = data.get('memories', data.get('results'))
    if not isinstance(data, list) or not data:
        raise RetireError('export has no memories')
    out = []
    for it in data:
        text = next((it.get(k) for k in ('memory', 'text', 'content') if isinstance(it, dict) and isinstance(it.get(k), str)), None)
        if not isinstance(it, dict) or not it.get('id') or text is None:
            raise RetireError('unexpected memory shape in export')
        tags = it.get('containerTags', it.get('namespace'))
        if isinstance(tags, str):
            tags = [tags]
        if tags is not None and namespace not in tags:
            raise RetireError('export item outside the asked namespace: refusing')
        out.append({'id': str(it['id']), 'text': text, 'created': parse_time(it.get('createdAt') or it.get('created_at') or it.get('updatedAt'))})
    if len({m['id'] for m in out}) != len(out):
        raise RetireError('duplicate ids in export')
    return out


def load_map(path):
    try:
        with open(path, encoding='utf-8') as f:
            entries = json.load(f)['entries']
    except (OSError, ValueError, KeyError) as exc:
        raise RetireError(f'cannot read supersede map: {path}') from exc
    for e in entries:
        if not (e.get('stale_markers') and e.get('current_markers') and e.get('source')):
            raise RetireError('supersede entry needs stale_markers, current_markers and source')
    return entries


def _newest_first(m):
    return (m['created'], m['id'])


def select(memories, entries):
    """Return selections (dicts: id, reason, kept_id, rule). Nothing outside the two rules is ever selected."""
    chosen = {}
    groups = {}
    for m in memories:
        key = normalise(m['text'])
        if key:
            groups.setdefault(key, []).append(m)
    for group in groups.values():
        if len(group) > 1:
            group.sort(key=_newest_first, reverse=True)
            for m in group[1:]:
                chosen[m['id']] = {'id': m['id'], 'reason': 'exact_duplicate', 'kept_id': group[0]['id'], 'rule': 'exact_duplicate'}
    norm = {m['id']: normalise(m['text']) for m in memories}

    def hit(mid, markers):
        return any(normalise(x) and normalise(x) in norm[mid] for x in markers)

    for e in entries:
        for m in memories:
            if m['id'] in chosen or not hit(m['id'], e['stale_markers']) or hit(m['id'], e['current_markers']):
                continue
            newer = [c for c in memories if c['id'] != m['id'] and c['created'] > m['created'] and hit(c['id'], e['current_markers'])]
            if newer:
                newest = max(newer, key=_newest_first)
                chosen[m['id']] = {'id': m['id'], 'reason': 'replaced_decision', 'kept_id': newest['id'], 'rule': e.get('id', '')}
    by_id = {m['id']: m for m in memories}
    # Oldest first so a capped run retires the oldest notes first.
    return sorted(chosen.values(), key=lambda s: (by_id[s['id']]['created'], s['id']))


def build_plan(namespace, memories, entries, max_n, now):
    check_namespace(namespace)
    check_max(max_n)
    by_id = {m['id']: m for m in memories}
    sel = select(memories, entries)
    total = len(sel)
    out = []
    for s in sel[:max_n]:
        m = by_id[s['id']]
        out.append({**s, 'sha256': sha256(m['text']), 'text': m['text']})
    return {'version': 1, 'namespace': namespace, 'created_at': now.isoformat(), 'max': max_n,
            'candidates_total': total, 'truncated': total > max_n, 'selections': out}


def log_forget(path, record):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps(record, sort_keys=True) + '\n')
        f.flush()
        os.fsync(f.fileno())


def apply_plan(http, plan, namespace, max_n, log_path, now, entries):
    check_namespace(namespace)
    check_max(max_n)
    if not ROUTES_VERIFIED:
        raise RetireError('--apply is disabled until the list/forget routes are verified live (see ROUTES_VERIFIED)')
    if plan.get('version') != 1 or not isinstance(plan.get('selections'), list):
        raise RetireError('not a memory_retire plan')
    if plan.get('namespace') != namespace:
        raise RetireError(f"plan namespace {plan.get('namespace')!r} != {namespace!r}")
    age = now - parse_time(plan.get('created_at'))
    if age > PLAN_MAX_AGE or age < timedelta(minutes=-5):
        raise RetireError('plan is older than 24h (or from the future): run a fresh dry run')
    sels = plan['selections']
    if len(sels) > max_n:
        raise RetireError(f'plan lists {len(sels)} ids, above --max {max_n}')
    live_list = fetch_memories(http, namespace)
    live = {m['id']: m for m in live_list}
    fresh = {x['id']: x for x in select(live_list, entries)}
    planned_ids = {s.get('id') for s in sels}
    for s in sels:  # verify everything before the first write
        m = live.get(s['id'])
        if m is None or sha256(m['text']) != s['sha256']:
            raise RetireError('a planned memory is gone or changed since the dry run: run a fresh dry run')
        if s['kept_id'] not in live or s['kept_id'] == s['id']:
            raise RetireError('the memory a plan entry keeps is gone: run a fresh dry run')
        if s['kept_id'] in planned_ids:
            raise RetireError('a plan entry keeps a memory the same plan forgets: refusing')
        f = fresh.get(s['id'])
        if f is None or f['kept_id'] != s['kept_id'] or f['reason'] != s.get('reason'):
            raise RetireError('a planned id is not a duplicate or replaced note under the current rules: refusing')
    done = 0
    for s in sels:
        status, resp = http(FORGET_METHOD, FORGET_PATH_TEMPLATE.format(namespace=namespace), {'ids': [str(s['id'])]})
        if not 200 <= status < 300:
            raise RetireError(f'forget failed for {s["id"]} (HTTP {status}); stopped after {done} forgotten')
        if isinstance(resp, dict) and (resp.get('errors') or resp.get('count') == 0):
            raise RetireError(f'forget reported an error for {s["id"]}; stopped after {done} forgotten')
        log_forget(log_path, {'id': s['id'], 'namespace': namespace, 'reason': s['reason'], 'kept_id': s['kept_id'],
                              'timestamp': now.isoformat(), 'sha256': s['sha256']})
        done += 1
    return done


def main(argv=None, http=None, now=None):
    ap = argparse.ArgumentParser(description='Retire exact-duplicate and replaced Supermemory notes. Dry run by default.')
    ap.add_argument('--namespace', default=DEFAULT_NAMESPACE)
    ap.add_argument('--apply', action='store_true', help='forget the ids in --plan (needs a plan from a dry run)')
    ap.add_argument('--plan', help='plan file written by a dry run (required with --apply)')
    ap.add_argument('--out', help='where a dry run writes its plan (default memory/plans/, git-ignored)')
    ap.add_argument('--max', type=int, default=DEFAULT_MAX, dest='max_n', help='hard cap on forgets (default 50, never above 50)')
    ap.add_argument('--map', default=DEFAULT_MAP)
    ap.add_argument('--log', default=DEFAULT_LOG)
    ap.add_argument('--from-file', help='dry run from a memory-level export instead of the API (plan only; never applies)')
    args = ap.parse_args(argv)
    http = http or default_http
    now = now or datetime.now(timezone.utc)
    try:
        check_namespace(args.namespace)
        check_max(args.max_n)
        if args.from_file and args.apply:
            raise RetireError('--from-file is for dry runs only')
        if args.apply:
            if not args.plan:
                raise RetireError('--apply requires --plan <file from a dry run>')
            with open(args.plan, encoding='utf-8') as f:
                plan = json.load(f)
            n = apply_plan(http, plan, args.namespace, args.max_n, args.log, now, load_map(args.map))
            print(f'forgot {n} memories in {args.namespace}; log: {args.log}')
            return 0
        memories = load_export(args.from_file, args.namespace) if args.from_file else fetch_memories(http, args.namespace)
        plan = build_plan(args.namespace, memories, load_map(args.map), args.max_n, now)
        out = args.out or os.path.join(DEFAULT_PLAN_DIR, f'retire-plan-{args.namespace}-{now.strftime("%Y%m%dT%H%M%SZ")}.json')
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, 'w', encoding='utf-8') as f:
            json.dump(plan, f, indent=2)
        kinds = {}
        for s in plan['selections']:
            kinds[s['reason']] = kinds.get(s['reason'], 0) + 1
        print(f'DRY RUN {args.namespace}: {len(memories)} memories, {len(plan["selections"])} planned '
              f'({", ".join(f"{k} {v}" for k, v in sorted(kinds.items())) or "nothing to retire"})'
              f'{"; truncated by --max, " + str(plan["candidates_total"]) + " candidates" if plan["truncated"] else ""}')
        print(f'plan: {out} (holds memory text: keep out of git; valid 24h). Apply: --apply --plan {out}')
        return 0
    except (RetireError, OSError, ValueError) as exc:
        print(f'memory_retire: refused: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
