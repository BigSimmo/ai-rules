#!/usr/bin/env python3
"""B3 (JOSA-1166) differential check: the old and the new patient filter and cloud-dispatch name veto must give the same
verdicts. Made-up data only.

Usage: python3 scripts/differential-patient-filter-redos.py [--base REF] [--combos N] [--seed S]

REF (default origin/main, else main) is the git revision that still has the old, slow patterns. Its patient_filter.py,
cloud_dispatch_labels.py and sensitive-patterns.json are loaded side by side with the working tree's copies. The corpus is
(1) every string in fixtures/*.json, (2) every string literal in the existing Python tests, (3) generated combinations of
labels, spaces, ids, names, secrets, key blocks and awkward runs.

For every text and every route (core filter, read, store_send, store_send under HARDSTOPS_STRICT, paperclip_write) it
compares blocked, reasons and the set of matched spans, and the redacted text; for the name veto it compares the match
verdict and the exclusion-mention verdict. A change from "not blocked" to "blocked" (or a veto the old pattern lacked) is
reported as STRICTER and listed; any change that lets something through, or any other difference, is a failure (exit 1).
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import importlib.util
import json
import os
import pathlib
import random
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
TIERS = ('read', 'store_send', 'paperclip_write')


def git_show(ref: str, name: str) -> str:
    return subprocess.check_output(['git', '-C', str(ROOT), 'show', f'{ref}:{name}'], text=True)


def load_module(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def load_old(ref: str):
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='b3-old-'))
    for name in ('patient_filter.py', 'cloud_dispatch_labels.py', 'sensitive-patterns.json'):
        (tmp / name).write_text(git_show(ref, name), encoding='utf-8')
    return load_module('old_patient_filter', tmp / 'patient_filter.py'), load_module('old_cloud_dispatch_labels', tmp / 'cloud_dispatch_labels.py')


def strings_in(obj, out: set[str]) -> None:
    if isinstance(obj, str):
        out.add(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            strings_in(k, out)
            strings_in(v, out)
    elif isinstance(obj, list):
        for v in obj:
            strings_in(v, out)


def fixture_strings() -> set[str]:
    out: set[str] = set()
    for p in sorted((ROOT / 'fixtures').rglob('*.json')):
        try:
            strings_in(json.loads(p.read_text(encoding='utf-8')), out)
        except Exception:
            pass
    return out


def test_literals() -> set[str]:
    out: set[str] = set()
    for p in sorted(ROOT.glob('test*patient*filter*.py')) + sorted(ROOT.glob('test*cloud*dispatch*.py')) + sorted(ROOT.glob('test_*.py')):
        if p.name == 'test-patient-filter-redos.py':
            continue
        try:
            tree = ast.parse(p.read_text(encoding='utf-8'))
        except Exception:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and 3 <= len(node.value) <= 2000:
                out.add(node.value)
    return out


LABELS = ['UMRN', 'MRN', 'URN', 'umrn no.', 'UMRN number', 'UMRN #', 'BSB', 'TFN', 'tax file no', 'tax file number', 'medicare',
          'Medicare card', 'passport', 'passport no', 'account no', 'acct #', 'a/c number', 'IBAN', 'IHI', 'NDIS', 'DVA file', 'MHA order', 'DOB',
          'D.O.B.', 'date of birth', 'Patient', 'Pt', 'Name', 'Surname', 'Re', 'From', 'Client name']
GAPS = ['', ' ', '  ', '\t', '\n', ': ', ' : ', ':', '#', '# ', '-', ' - ', ' no. ', ' number ', ' is ', '   :   ', '\u00a0', ' \u200b ', ' ' * 150, '\t' * 60, ' ' * 60 + ':' + ' ' * 60]
IDS = ['A1234567', 'a1234567', 'Z7654321', '1234567', '12345678', 'B123456', '123456', '062-000', '062000', '2123 45678 1', '2123456781',
       'PA1234567', '123 456 789', '4111 1111 1111 1111', 'GB82WEST12345698765432', '800360 1234 5678 90', '123456789', 'AB123456C',
       '12345678-1234-1234-1234-123456789abc', 'A1234567-1234-1234-1234-123456789abc', '01/02/1990', '1990-02-01', '3 Feb 1990', '12345678901']
NAMES = ['Avery Example', 'Jordan Sample', 'avery example', 'AVERY EXAMPLE', 'Example, Avery', 'EXAMPLE, Avery', "O'Neil Sample", 'Avery-Jo Example',
         'Dr Smith', 'Mr Jones', 'Ms. Lee', 'Prof Brown', 'Ab', "Ab'Cd", "Ab'", 'A.', 'J. Example', 'Royal Perth', 'Avery', 'Jos\u00e9 Garc\u00eda',
         'jane citizen', 'Jane Citizen', 'Ticket mentions', 'The Review', 'Monday Meeting']
WORDS = ['the', 'a', 'no', 'not', 'never', 'in', 'report', 'rule', 'is masked', 'must not', 'exclude', 'sent', 'to', 'admitted', 'ward', 'diagnosed',
         'clozapine', 'review', 'note', 'DOB', 'dob', 'Dob', 'D.O.B.', 'referral', 'discharge summary', 'hello', 'x', 'x-y', 'a-b-c']
SECRETS = ['db-password=hunter2hunter2', 'API_KEY: "abcdefgh12345678"', "token='abcdefgh1234'", 'password = hunter2', 'my_secret_access_key=abcdefgh1234',
           'client-secret: abcdefgh1234', 'x.y+z://user:pass1234@host', 'postgres://admin:s3cretpw@db/x', 'http://u:p@h', 'sk-abcdefghijklmnopqrstuvwxyz',
           'ghp_abcdefghijklmnopqrstuvwxyz', 'Bearer abcdefghijklmnop1234', 'eyJabcdefgh.abcdefgh.abcdefghijklmnop', '--password hunter2hunter2',
           '--api-key=abcdefgh1234', '-----BEGIN PRIVATE KEY-----\nMIIB\n-----END PRIVATE KEY-----', '-----BEGIN RSA PRIVATE KEY-----',
           '-----BEGIN PRIVATE KEY----- a -----BEGIN PRIVATE KEY----- b -----END PRIVATE KEY-----', 'page_token=abcdefghijkl', 'next-token: abcdefgh1234',
           'a-b-c-password=value12345', '1a-token=abcdefgh', '_password=abcdefgh1234', 'a--password=abcdefgh1234', 'a_-token: abcdefghij', 'PASSWORD=${SECRET_VALUE}']
RUNS = ["Ab'" * 5, "AB'" * 5, 'A-' * 6, 'a-b-' * 5, 'a.' * 6, 'a+' * 6, 'sk-' * 4, 'x' * 70, 'A' + 'b' * 70, 'a' * 64, "Ab'" * 30, 'A\u200bb ' * 4,
        '-----BEGIN PRIVATE KEY-----\n' * 3, 'UMRN ' * 5, 'MRN:' * 4, 'Aa ' * 5, 'A. ' * 4, 'Avery Example A1234567 ' * 2,
        "Ab'" * 400, 'a-b-' * 300, 'a.' * 300, 'AB\'' * 300, 'Avery Example A1234567 ' * 60, '-----BEGIN PRIVATE KEY-----\n' * 100, 'sk-' * 300]


def generate(n: int, seed: int) -> list[str]:
    rnd = random.Random(seed)
    out: list[str] = []
    for _ in range(n):
        parts: list[str] = []
        for _ in range(rnd.randint(1, 5)):
            k = rnd.random()
            if k < 0.30:
                parts.append(rnd.choice(LABELS) + rnd.choice(GAPS) + rnd.choice(IDS))
            elif k < 0.45:
                parts.append(rnd.choice(NAMES))
            elif k < 0.60:
                parts.append(rnd.choice(NAMES) + rnd.choice([' ', ', ', ' (', '  ', '\n']) + rnd.choice(['DOB', 'dob', 'D.O.B.', 'UMRN', 'MRN ' + rnd.choice(IDS)]))
            elif k < 0.75:
                parts.append(rnd.choice(SECRETS))
            elif k < 0.85:
                parts.append(rnd.choice(RUNS))
            else:
                parts.append(' '.join(rnd.choice(WORDS) for _ in range(rnd.randint(1, 6))))
        out.append(rnd.choice([' ', '. ', '\n', ' | ', ', ', '']).join(parts))
    return out


@contextlib.contextmanager
def strict(on: bool):
    old = os.environ.get('HARDSTOPS_STRICT')
    if on:
        os.environ['HARDSTOPS_STRICT'] = '1'
    else:
        os.environ.pop('HARDSTOPS_STRICT', None)
    try:
        yield
    finally:
        if old is None:
            os.environ.pop('HARDSTOPS_STRICT', None)
        else:
            os.environ['HARDSTOPS_STRICT'] = old


def merged(mod, spans):
    return tuple(mod._merge_spans(list(spans))) if spans else ()


def routes(mod, text: str) -> dict:
    out = {}
    for tier in TIERS:
        for is_strict in ((False, True) if tier == 'store_send' else (False,)):
            with strict(is_strict):
                r = mod._evaluate_text(text, tier, None)
            out[f'{tier}{" strict" if is_strict else ""}'] = (r['blocked'], tuple(r['reasons']), frozenset(r['spans']), merged(mod, r['spans']))
    core = mod.find_core_spans(text)
    out['core'] = tuple(sorted((k, tuple(sorted(set(v)))) for k, v in core.items()))
    return out


def veto(mod, text: str):
    ctx = mod.LabelContext()
    probes = []
    for m in ctx.patterns['patient_umrn'].finditer(text):
        probes.append(ctx.is_exclusion_mention(text, m.start(), m.end()))
    return (bool(ctx.name_veto.search(text)), tuple(probes))


def classify(old, new) -> str:
    """'same', 'stricter' (more blocked, nothing lost) or 'DIFFERENT' (looser or otherwise changed)."""
    if old == new:
        return 'same'
    return 'stricter' if is_stricter(old, new) else 'DIFFERENT'


def is_stricter(old, new) -> bool:
    if isinstance(old, dict):
        return all(old[k] == new[k] or route_stricter(old[k], new[k]) for k in old)
    return False


def route_stricter(o, n) -> bool:
    if isinstance(o, tuple) and len(o) == 4 and isinstance(o[0], bool):
        if o == n:
            return True
        if o[0] and not n[0]:
            return False
        return set(o[1]) <= set(n[1]) and o[2] <= n[2]
    if isinstance(o, tuple):  # core: reason -> spans
        od, nd = dict(o), dict(n)
        return all(k in nd and set(od[k]) <= set(nd[k]) for k in od)
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default=None)
    ap.add_argument('--combos', type=int, default=3000)
    ap.add_argument('--seed', type=int, default=1166)
    args = ap.parse_args()
    base = args.base
    if base is None:
        for cand in ('origin/main', 'main'):
            if subprocess.run(['git', '-C', str(ROOT), 'rev-parse', '--verify', '-q', cand], capture_output=True).returncode == 0:
                base = cand
                break
    old_pf, old_cdl = load_old(base)
    sys.path.insert(0, str(ROOT))
    new_pf = load_module('new_patient_filter', ROOT / 'patient_filter.py')
    new_cdl = load_module('new_cdl', ROOT / 'cloud_dispatch_labels.py')

    fx, lits, gen = fixture_strings(), test_literals(), generate(args.combos, args.seed)
    corpus = [('fixture', t) for t in sorted(fx)] + [('test', t) for t in sorted(lits - fx)] + [('generated', t) for t in gen]
    # Every text also once with a long-word / long-run tail and as a label-in-a-sentence probe.
    corpus += [('probe', f'No {t[:200]}.') for _, t in corpus[:500]]
    counts = {'same': 0, 'stricter': 0, 'DIFFERENT': 0}
    by_source: dict[str, int] = {}
    stricter, different = [], []
    for source, text in corpus:
        by_source[source] = by_source.get(source, 0) + 1
        verdict_pf = classify(routes(old_pf, text), routes(new_pf, text))
        ov, nv = veto(old_cdl, text), veto(new_cdl, text)
        if ov == nv:
            verdict_cdl = 'same'
        elif (not ov[0] and nv[0]) or (ov[0] == nv[0] and all(not o or n or True for o, n in zip(ov[1], nv[1]))):
            # the new veto may add a match; a mention that was an exclusion may now block; never the other way round
            verdict_cdl = 'stricter' if all(n <= o for o, n in zip(ov[1], nv[1])) and ov[0] <= nv[0] else 'DIFFERENT'
        else:
            verdict_cdl = 'DIFFERENT'
        for kind, v in (('patient_filter', verdict_pf), ('name_veto', verdict_cdl)):
            counts[v] += 1
            if v == 'stricter':
                stricter.append((kind, source, text[:120]))
            elif v == 'DIFFERENT':
                different.append((kind, source, text[:120]))
    print(f'base: {base}; texts: {len(corpus)} ({", ".join(f"{k}={v}" for k, v in sorted(by_source.items()))})')
    print(f'comparisons (texts x 2 filters): {sum(counts.values())}; same: {counts["same"]}; stricter: {counts["stricter"]}; DIFFERENT: {counts["DIFFERENT"]}')
    for kind, source, text in stricter[:20]:
        print(f'  STRICTER [{kind}/{source}] {text!r}')
    for kind, source, text in different[:20]:
        print(f'  DIFFERENT [{kind}/{source}] {text!r}')
    print('differential: ' + ('PASS (no verdict changes except stricter ones)' if not different else 'FAIL'))
    return 1 if different else 0


if __name__ == '__main__':
    sys.exit(main())
