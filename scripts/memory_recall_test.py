#!/usr/bin/env python3
"""Weekly memory recall test: does Supermemory return Josh's CURRENT rules first?

For each question in memory/recall-questions.json, search the namespace (or read saved
search results with --from-file) and check that a hit containing a current marker ranks
above every hit containing a stale marker.

Exit codes: 0 all pass, 1 any fail, 2 unverified (no key, API errors, or invalid input).
Stdlib only. The API key is read from the SUPERMEMORY_API_KEY environment variable,
falling back on Windows to WindowsCredentialStore when the env var is unset.
Endpoint: POST {SUPERMEMORY_API_URL or https://api.supermemory.ai}/ns/<namespace>/search
(the same endpoint and body shape hooks-src/supermemory_hook.py uses).
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import urllib.error
import urllib.parse
import urllib.request

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

KEY_ENV = 'SUPERMEMORY_API_KEY'
BASE_URL = os.environ.get('SUPERMEMORY_API_URL', 'https://api.supermemory.ai').rstrip('/')
DEFAULT_QUESTIONS = REPO / 'memory' / 'recall-questions.json'
TIMEOUT_SEC = 15
EXIT_PASS, EXIT_FAIL, EXIT_UNVERIFIED = 0, 1, 2


class Unverified(Exception):
    pass


def _patient_filter():
    try:
        import patient_filter
        return patient_filter
    except Exception:
        return None


def load_questions(path) -> list[dict]:
    """Load and validate the question file; reject entries with patient-looking content."""
    data = json.loads(pathlib.Path(path).read_text(encoding='utf-8'))
    items = data.get('questions') if isinstance(data, dict) else None
    if not isinstance(items, list) or not items:
        raise ValueError('question file needs a non-empty "questions" list')
    pf = _patient_filter()
    seen, out = set(), []
    for i, q in enumerate(items):
        if not isinstance(q, dict):
            raise ValueError(f'question {i}: not an object')
        qid = str(q.get('id') or '').strip()
        text = str(q.get('question') or '').strip()
        cur = q.get('current_markers')
        stale = q.get('stale_markers', [])
        if not qid or not text:
            raise ValueError(f'question {i}: id and question are required')
        if qid in seen:
            raise ValueError(f'question {qid}: duplicate id')
        seen.add(qid)
        if not isinstance(cur, list) or not cur or not all(isinstance(m, str) and m.strip() for m in cur):
            raise ValueError(f'question {qid}: current_markers must be a non-empty list of strings')
        if not isinstance(stale, list) or not all(isinstance(m, str) and m.strip() for m in stale):
            raise ValueError(f'question {qid}: stale_markers must be a list of strings')
        if not str(q.get('source') or '').strip():
            raise ValueError(f'question {qid}: source is required')
        if 'lane' in q and q['lane'] not in ('personal', 'work', 'projects', 'system'):
            raise ValueError(f'question {qid}: lane must be personal, work, projects or system')
        if pf is not None:
            blob = json.dumps(q, ensure_ascii=False)
            res = pf.check_core_content(blob)
            if res.get('blocked'):
                raise ValueError(f'question {qid}: patient-looking or secret content rejected ({res.get("reasons")})')
        out.append(q)
    return out


HIT_TEXT_FIELDS = ('memory', 'content', 'text', 'chunk')


def _check_error(obj: dict, label: str) -> None:
    if 'error' in obj and obj['error'] is not None:
        detail = str(obj['error'])[:200] or 'present'
        raise Unverified(f'{label}: {detail}')
    if 'isError' in obj:
        if not isinstance(obj['isError'], bool):
            raise Unverified(f'{label}: non-boolean isError')
        if obj['isError']:
            raise Unverified(f'{label}: isError=true')


def _check_namespace_tags(item: dict, namespace: str | None) -> None:
    if namespace is None:
        return
    for field in ('containerTags', 'containerTag', 'namespace'):
        val = item.get(field)
        if val is None:
            continue
        tags = [val] if isinstance(val, str) else val
        if not isinstance(tags, list) or namespace not in tags:
            raise Unverified(f'hit outside namespace {namespace!r}')


def extract_hits(raw, k: int, *, namespace: str | None = None, strict: bool = False) -> list[str]:
    """Normalise ranked hit texts from an API/MCP search response or hit list, sliced to top-k."""
    if k < 1:
        raise Unverified('k must be at least 1')
    if isinstance(raw, dict):
        if strict:
            _check_error(raw, 'saved search error')
            _check_namespace_tags(raw, namespace)
        sc = raw.get('structuredContent')
        if isinstance(sc, dict) and any(key in sc for key in ('results', 'memories', 'error', 'isError')):
            raw = sc
            if strict:
                _check_error(raw, 'saved search error')
                _check_namespace_tags(raw, namespace)
        keys = ('results', 'memories', 'hits') if strict else ('results',)
        found_key = next((key for key in keys if key in raw), None)
        if found_key is None:
            if strict:
                raise Unverified('result object missing "results", "memories", or "hits"')
            items = []
        else:
            items = raw[found_key]
            if items is None and not strict:
                items = []
        if not isinstance(items, list):
            raise Unverified('results must be a list')
    elif isinstance(raw, list):
        items = raw
    else:
        raise Unverified('hits must be a list or search response object')

    texts = []
    for item in items:
        if isinstance(item, str):
            if item.strip():
                texts.append(item.strip())
            continue
        if not isinstance(item, dict):
            if strict:
                raise Unverified(f'unexpected hit type: {type(item).__name__}')
            continue
        if strict:
            _check_error(item, 'saved hit error')
            _check_namespace_tags(item, namespace)
            if 'isLatest' in item and not isinstance(item['isLatest'], bool):
                raise Unverified('unexpected isLatest value (expected boolean)')
        if item.get('isLatest') is False:
            continue
        txt = next((item.get(f) for f in HIT_TEXT_FIELDS if isinstance(item.get(f), str) and item[f].strip()), None)
        if txt:
            texts.append(txt.strip())
        elif strict and not any(isinstance(item.get(f), str) for f in HIT_TEXT_FIELDS):
            raise Unverified('unexpected hit shape (missing memory/content/text/chunk)')
    return texts[:k]


def _no_dup_pairs(pairs):
    obj = {}
    for key, val in pairs:
        if key in obj:
            raise Unverified(f'duplicate JSON key in saved results: {key}')
        obj[key] = val
    return obj


def load_saved_results(path, namespace: str, k: int) -> dict[str, list[str]]:
    """Load saved per-question search results (MCP or API export) and normalise hits."""
    if k < 1:
        raise Unverified('k must be at least 1')
    if not str(path).strip():
        raise Unverified('empty --from-file path')
    try:
        data = json.loads(pathlib.Path(path).read_text(encoding='utf-8'), object_pairs_hook=_no_dup_pairs)
    except Unverified:
        raise
    except (OSError, UnicodeError, ValueError) as exc:
        raise Unverified(f'cannot read saved results ({type(exc).__name__})') from None

    payload = data
    if isinstance(data, dict):
        has_ns_meta = any(f in data for f in ('namespace', 'containerTag', 'containerTags'))
        is_envelope = False
        if 'results' in data:
            res = data['results']
            siblings_meta = all(
                key in ('meta', 'metadata', 'containerTags') or not isinstance(v, (list, dict))
                for key, v in data.items() if key != 'results'
            )
            if has_ns_meta:
                is_envelope = True
            elif siblings_meta and isinstance(res, dict):
                is_envelope = True
            elif siblings_meta and isinstance(res, list) and (
                not res
                or (isinstance(res[0], dict) and 'id' in res[0]
                    and any(f in res[0] for f in ('hits', 'results', 'memories', 'error', 'isError')))
            ):
                is_envelope = True
        elif has_ns_meta:
            raise Unverified('saved results envelope missing "results"')

        if is_envelope:
            _check_error(data, 'saved results error')
            _check_namespace_tags(data, namespace)
            payload = data['results']
            if not isinstance(payload, (dict, list)):
                raise Unverified('saved results "results" must be an object or list')

    if isinstance(payload, dict):
        if not payload:
            raise Unverified('saved results file is empty')
        out = {}
        for qid, raw_hits in payload.items():
            if not isinstance(qid, str) or not qid.strip():
                raise Unverified('saved results contains an empty question id')
            key = qid.strip()
            if key in out:
                raise Unverified(f'duplicate question id in saved results: {key}')
            out[key] = extract_hits(raw_hits, k, namespace=namespace, strict=True)
        return out

    if isinstance(payload, list):
        if not payload:
            raise Unverified('saved results file is empty')
        out = {}
        for i, entry in enumerate(payload):
            if not isinstance(entry, dict):
                raise Unverified(f'saved result entry {i} is not an object')
            qid = entry.get('id')
            if not isinstance(qid, str) or not qid.strip():
                raise Unverified(f'saved result entry {i} missing question id')
            qid = qid.strip()
            if qid in out:
                raise Unverified(f'duplicate question id in saved results: {qid}')
            _check_error(entry, f'saved error for {qid}')
            _check_namespace_tags(entry, namespace)
            raw_key = next((f for f in ('hits', 'results', 'memories') if f in entry), None)
            if raw_key is None:
                raise Unverified(f'question {qid} missing hits/results/memories')
            out[qid] = extract_hits(entry[raw_key], k, namespace=namespace, strict=True)
        return out

    raise Unverified('saved results must be a JSON object or list')


def search(api_key: str, namespace: str, query: str, k: int, timeout: float = TIMEOUT_SEC) -> list[str]:
    """Return memory texts in rank order. Raises Unverified on any API error."""
    url = f'{BASE_URL}/ns/{urllib.parse.quote(namespace, safe="")}/search'
    body = {'query': query, 'searchMode': 'memories', 'limit': k, 'rerank': 'order', 'rewriteQuery': False}
    req = urllib.request.Request(
        url, data=json.dumps(body).encode('utf-8'), method='POST',
        headers={'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json',
                 'x-sm-source': 'memory-recall-test'},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            parsed = json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        raise Unverified(f'http_error:{exc.code}') from None
    except Exception as exc:
        raise Unverified(type(exc).__name__) from None
    if not isinstance(parsed, dict):
        raise Unverified('non_dict_json')
    return extract_hits(parsed, k, strict=False)


def _has(text: str, markers) -> bool:
    low = text.lower()
    return any(m.lower() in low for m in markers)


def evaluate(hits: list[str], current_markers, stale_markers) -> tuple[str, str]:
    """PASS when a current hit ranks above every stale hit; else FAIL with a reason.

    A hit holding both current and stale wording proves nothing by itself, so it never counts as current.
    """
    cur_idx = next((i for i, h in enumerate(hits)
                    if _has(h, current_markers) and not _has(h, stale_markers)), None)
    mixed_idx = next((i for i, h in enumerate(hits)
                      if _has(h, current_markers) and _has(h, stale_markers)), None)
    stale_idx = next((i for i, h in enumerate(hits) if not _has(h, current_markers) and _has(h, stale_markers)), None)
    if cur_idx is None and mixed_idx is not None and (stale_idx is None or mixed_idx < stale_idx):
        return 'FAIL', f'hit {mixed_idx + 1} holds both current and stale wording; read it to decide'
    if cur_idx is None:
        return 'FAIL', 'stale hit first, no current hit in top-k' if stale_idx is not None else 'no current hit in top-k'
    if stale_idx is not None and stale_idx < cur_idx:
        return 'FAIL', f'stale hit ranks {stale_idx + 1}, above current hit at {cur_idx + 1}'
    return 'PASS', f'current hit at rank {cur_idx + 1}'


def _score(questions, namespace: str, k: int, fetch_hits) -> dict:
    if k < 1:
        return {'status': 'UNVERIFIED', 'reason': 'k must be at least 1', 'namespace': namespace, 'k': k, 'results': []}
    results = []
    for q in questions:
        try:
            hits = fetch_hits(q)
        except Unverified as exc:
            return {'status': 'UNVERIFIED', 'reason': str(exc), 'namespace': namespace, 'k': k, 'results': results}
        status, reason = evaluate(hits, q['current_markers'], q.get('stale_markers', []))
        results.append({'id': q['id'], 'question': q['question'], 'status': status, 'reason': reason,
                        'source': q['source'], 'top_hits': [h[:200] for h in hits]})
    failed = sum(r['status'] == 'FAIL' for r in results)
    return {'status': 'FAIL' if failed else 'PASS', 'namespace': namespace, 'k': k,
            'passed': len(results) - failed, 'failed': failed, 'total': len(results), 'results': results}


def run(questions, namespace, k, api_key, search_fn=None) -> dict:
    search_fn = search_fn or search
    return _score(questions, namespace, k, lambda q: search_fn(api_key, namespace, q['question'], k))


def run_from_file(questions, path, namespace: str, k: int) -> dict:
    """Score saved per-question search results through the same scorer as live API runs."""
    try:
        by_id = load_saved_results(path, namespace, k)
    except Unverified as exc:
        return {'status': 'UNVERIFIED', 'reason': str(exc), 'namespace': namespace, 'k': k, 'results': []}
    missing = [q['id'] for q in questions if q['id'] not in by_id]
    if missing:
        return {'status': 'UNVERIFIED', 'reason': f'missing saved results for: {", ".join(missing)}',
                'namespace': namespace, 'k': k, 'results': []}
    return _score(questions, namespace, k, lambda q: by_id[q['id']])


def format_table(report: dict) -> str:
    lines = [f'{"ID":<30} {"RESULT":<7} REASON']
    for r in report.get('results', []):
        lines.append(f'{r["id"]:<30} {r["status"]:<7} {r["reason"]}')
    lines.append(f'Overall: {report["status"]}' + (f' ({report.get("reason")})' if report.get('reason') else ''))
    return '\n'.join(lines)


def _load_stored_api_key() -> str:
    """Optionally load the Supermemory key from Windows Credential Store."""
    if sys.platform != 'win32':
        return ''
    runtime_dir = str(REPO / 'curated-memory' / 'runtime')
    try:
        if runtime_dir not in sys.path:
            sys.path.insert(0, runtime_dir)
        from credential_store import WindowsCredentialStore
        stored = WindowsCredentialStore().load()
        return stored.strip() if isinstance(stored, str) else ''
    except Exception:
        return ''


def resolve_api_key() -> str:
    return os.environ.get(KEY_ENV, '').strip() or _load_stored_api_key()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--namespace', default='josh_preferences')
    ap.add_argument('-k', type=int, default=3)
    ap.add_argument('--questions', default=str(DEFAULT_QUESTIONS))
    ap.add_argument('--out', default='./memory-recall-report.json')
    ap.add_argument('--from-file', help='score saved JSON of search results per question (no API call or key needed)')
    ap.add_argument('--dry-run', action='store_true', help='list questions without calling the API')
    args = ap.parse_args(argv)

    if args.k < 1:
        print('Argument error: -k must be at least 1', file=sys.stderr)
        return EXIT_UNVERIFIED

    try:
        questions = load_questions(args.questions)
    except (OSError, ValueError) as exc:
        print(f'Question file error: {exc}', file=sys.stderr)
        return EXIT_UNVERIFIED
    if args.dry_run:
        for q in questions:
            print(f'{q["id"]}: {q["question"]}')
        print(f'{len(questions)} questions (dry run, no API call)')
        return EXIT_PASS

    if args.from_file is not None:
        report = run_from_file(questions, args.from_file, args.namespace, args.k)
    else:
        api_key = resolve_api_key()
        if not api_key:
            report = {'status': 'UNVERIFIED', 'reason': f'{KEY_ENV} not set', 'namespace': args.namespace, 'k': args.k, 'results': []}
        else:
            report = run(questions, args.namespace, args.k, api_key)
    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(format_table(report))
    return {'PASS': EXIT_PASS, 'FAIL': EXIT_FAIL}.get(report['status'], EXIT_UNVERIFIED)


if __name__ == '__main__':
    sys.exit(main())
