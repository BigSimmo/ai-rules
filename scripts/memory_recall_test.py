#!/usr/bin/env python3
"""Weekly memory recall test: does Supermemory return Josh's CURRENT rules first?

For each question in memory/recall-questions.json, search the namespace and check
that a hit containing a current marker ranks above every hit containing a stale marker.

Exit codes: 0 all pass, 1 any fail, 2 unverified (no key, or API errors).
Stdlib only. The API key is read from the SUPERMEMORY_API_KEY environment variable.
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
        if pf is not None:
            blob = json.dumps(q, ensure_ascii=False)
            res = pf.check_core_content(blob)
            if res.get('blocked'):
                raise ValueError(f'question {qid}: patient-looking or secret content rejected ({res.get("reasons")})')
        out.append(q)
    return out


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
    texts = []
    for item in parsed.get('results') or []:
        if not isinstance(item, dict) or item.get('isLatest') is False:
            continue
        txt = item.get('memory')
        if not (isinstance(txt, str) and txt.strip()):
            txt = next((item.get(f) for f in ('content', 'text') if isinstance(item.get(f), str) and item[f].strip()), None)
        if txt:
            texts.append(txt.strip())
    return texts[:k]


def _has(text: str, markers) -> bool:
    low = text.lower()
    return any(m.lower() in low for m in markers)


def evaluate(hits: list[str], current_markers, stale_markers) -> tuple[str, str]:
    """PASS when a current hit ranks above every stale hit; else FAIL with a reason."""
    cur_idx = next((i for i, h in enumerate(hits) if _has(h, current_markers)), None)
    stale_idx = next((i for i, h in enumerate(hits) if not _has(h, current_markers) and _has(h, stale_markers)), None)
    if cur_idx is None:
        return 'FAIL', 'stale hit first, no current hit in top-k' if stale_idx is not None else 'no current hit in top-k'
    if stale_idx is not None and stale_idx < cur_idx:
        return 'FAIL', f'stale hit ranks {stale_idx + 1}, above current hit at {cur_idx + 1}'
    return 'PASS', f'current hit at rank {cur_idx + 1}'


def run(questions, namespace, k, api_key, search_fn=None) -> dict:
    search_fn = search_fn or search
    results = []
    for q in questions:
        try:
            hits = search_fn(api_key, namespace, q['question'], k)
        except Unverified as exc:
            return {'status': 'UNVERIFIED', 'reason': str(exc), 'namespace': namespace, 'k': k, 'results': results}
        status, reason = evaluate(hits, q['current_markers'], q.get('stale_markers', []))
        results.append({'id': q['id'], 'question': q['question'], 'status': status, 'reason': reason,
                        'source': q['source'], 'top_hits': [h[:200] for h in hits]})
    failed = sum(r['status'] == 'FAIL' for r in results)
    return {'status': 'FAIL' if failed else 'PASS', 'namespace': namespace, 'k': k,
            'passed': len(results) - failed, 'failed': failed, 'total': len(results), 'results': results}


def format_table(report: dict) -> str:
    lines = [f'{"ID":<30} {"RESULT":<7} REASON']
    for r in report.get('results', []):
        lines.append(f'{r["id"]:<30} {r["status"]:<7} {r["reason"]}')
    lines.append(f'Overall: {report["status"]}' + (f' ({report.get("reason")})' if report.get('reason') else ''))
    return '\n'.join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--namespace', default='josh_preferences')
    ap.add_argument('-k', type=int, default=3)
    ap.add_argument('--questions', default=str(DEFAULT_QUESTIONS))
    ap.add_argument('--out', default='./memory-recall-report.json')
    ap.add_argument('--dry-run', action='store_true', help='list questions without calling the API')
    args = ap.parse_args(argv)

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

    api_key = os.environ.get(KEY_ENV, '').strip()
    if not api_key:
        report = {'status': 'UNVERIFIED', 'reason': f'{KEY_ENV} not set', 'namespace': args.namespace, 'k': args.k, 'results': []}
    else:
        report = run(questions, args.namespace, args.k, api_key)
    pathlib.Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(format_table(report))
    return {'PASS': EXIT_PASS, 'FAIL': EXIT_FAIL}.get(report['status'], EXIT_UNVERIFIED)


if __name__ == '__main__':
    sys.exit(main())
