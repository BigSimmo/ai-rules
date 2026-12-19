#!/usr/bin/env python3
"""Differential check for the B3 K8 regex fix (JOSA-1166): old vs new patient_filter.py and cloud_dispatch_labels.py.

Loads the OLD copies from a git ref (default origin/main, or the merge base with it), then compares them with the working
tree over (a) every string in the fixtures and test files, (b) generated combinations of made-up names, ids, secrets,
bank and tax numbers, separators and unusual characters, (c) every rewritten regex match by match, and (d) the cloud
dispatch name veto. Made-up data only.

A verdict change is allowed only when it is stricter (old: not blocked or fewer reasons; new: blocked or more reasons).
Anything else, and any span, redaction or per-regex change, is printed and makes the exit code 1.

Usage: python3 scripts/diff-b3-k8-regex.py [--old-ref REF] [--combos N] [--seed N]
"""
from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import os
import pathlib
import random
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load_module(name: str, directory: pathlib.Path, filename: str):
    spec = importlib.util.spec_from_file_location(name, str(directory / filename))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def export_old(ref: str, dest: pathlib.Path) -> None:
    archive = subprocess.run(['git', '-C', str(ROOT), 'archive', ref], check=True, capture_output=True).stdout
    subprocess.run(['tar', '-x', '-C', str(dest)], input=archive, check=True)


def fixture_strings() -> list[str]:
    out: set[str] = set()

    def walk(x):
        if isinstance(x, str):
            out.add(x)
        elif isinstance(x, dict):
            for k, v in x.items():
                out.add(str(k))
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    for f in sorted((ROOT / 'fixtures').glob('*.json')) + [ROOT / 'sensitive-patterns.json']:
        try:
            walk(json.loads(f.read_text(encoding='utf-8-sig')))
        except Exception:
            pass
    for f in sorted(ROOT.glob('test*patient*.py')) + sorted(ROOT.glob('test*cloud*dispatch*.py')) + sorted((ROOT / 'tests').glob('*.py')):
        try:
            for node in ast.walk(ast.parse(f.read_text(encoding='utf-8'))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    out.add(node.value)
        except Exception:
            pass
    for f in sorted(ROOT.glob('test-patient-filter.mjs')):
        text = f.read_text(encoding='utf-8')
        out.update(m.group(2) for m in re.finditer(r"""(['"`])((?:\\.|(?!\1).){3,400})\1""", text))
    return sorted(s for s in out if 0 < len(s) <= 2000)


NAMES = ['Jane', 'Citizen', 'JANE', 'CITIZEN', 'jane', 'citizen', "O'Neil", 'García', 'Ab', "Ab'", 'Re', 'Mr', 'Dr', 'Patient', 'Pt',
         'Name', 'Surname', 'Given', 'Smith,', 'SMITH,', 'John', 'The', 'Draft', 'Monday', 'MRI', 'Éloïse']
IDS = ['A1234567', 'a1234567', 'D6628497', 'd6628497', 'UMRN', 'umrn', 'MRN:', 'URN #', 'UMRN no. 1234567', 'MRN 1234567', 'DOB', 'D.O.B.',
       'DOB: 01/02/1980', 'date of birth 1980-02-03', 'UMRN: Z7654321', 'MHA order ref: AB-12345', 'Form 1A', 'IHI 8003601234567890',
       'NDIS participant no 123456789', 'DVA file NSW12345', 'medicare no. 2123 45670 1', 'medicare 2123456701']
SECRETS = ['pass' + 'word=hunter2hunter2', 'api_' + 'key: "abcdefgh12345"', 'tok' + "en='abcdefghijkl'", 'my-db-pass' + 'word = xyzxyzxyz1', 'a-b-c_tok' + 'en=qqqqqqqqqq',
           'client_sec' + 'ret: s3cr3tvalue99', 'https://user:' + 'pw123@host.example', 'ftp://a.b:' + 'secret@h', 'Bear' + 'er abcdefghijklmnop1234',
           '-----BEGIN ' + 'PRIVATE KEY-----', '-----END ' + 'PRIVATE KEY-----', '-----BEGIN RSA ' + 'PRIVATE KEY-----', 'ghp_' + 'a' * 24, 'AKIA' + 'A' * 16,
           '--pass' + 'word hunter2hunter', 'next_page_tok' + 'en=abcdefghijk', 'secret_access_' + 'key=ABCDEFGHIJ12', 'x_access-' + 'key_id: "ABCDEFGHIJ"']
NUMBERS = ['BSB 123-456', 'BSB no: 123456', 'TFN 123 456 782', 'tax file number is 123456782', 'account no 12345678', 'bank account # 123-456-789',
           'IBAN GB82 WEST 1234 5698 7654 32', 'passport no. N1234567', 'passport PA123456', '4111 1111 1111 1111', '5500 0000 0000 0004']
SEPS = [' ', ' ', ' ', '  ', '\n', ', ', ' | ', '\t', ': ', '-', "'", '’', '_', '', '\u00a0', '\u200b', '/', '(', ')', '=', '"', ' - ', ';']
ODD = ['é', 'İ', 'ß', '٣', '​', 'Å', '’', "'", '-', '_', '.', '🙂']


def gen(rng: random.Random, n: int):
    pools = [NAMES, IDS, SECRETS, NUMBERS, ODD]
    weights = [5, 5, 3, 2, 1]
    for _ in range(n):
        k = rng.randint(2, 12)
        parts = []
        for _ in range(k):
            pool = rng.choices(pools, weights)[0]
            parts.append(rng.choice(pool))
            parts.append(rng.choice(SEPS))
        text = ''.join(parts)
        if rng.random() < 0.3:  # mutate a few characters
            chars = list(text)
            for _ in range(rng.randint(1, 3)):
                if chars:
                    chars[rng.randrange(len(chars))] = rng.choice("aA1 -_'’:=\n#.,(Z")
            text = ''.join(chars)
        yield text


def dense(rng: random.Random, n: int):
    """Short strings from a tiny alphabet, to hit boundary and run-edge cases in the code-scanned patterns."""
    alphabets = [
        "aAbB'-_ :=\n1", "AbDOBdob ,(\n'", "token_-aA=: \n\"'1", "a-://:@x. 1Ab", "-BEGINPRIVATEKEYEND\n ", "AB' \u00e9\u00a0é-",
        "Aa'’ -\t\u00a0,(", "_-aAtTokenKey=: ",
    ]
    for _ in range(n):
        alpha = rng.choice(alphabets)
        yield ''.join(rng.choice(alpha) for _ in range(rng.randint(1, 40)))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--old-ref', default=None)
    ap.add_argument('--combos', type=int, default=3000)
    ap.add_argument('--dense', type=int, default=30000)
    ap.add_argument('--seed', type=int, default=1166)
    args = ap.parse_args()

    ref = args.old_ref
    if ref is None:
        for cand in ('origin/main', 'main'):
            if subprocess.run(['git', '-C', str(ROOT), 'rev-parse', '--verify', cand], capture_output=True).returncode == 0:
                ref = subprocess.run(['git', '-C', str(ROOT), 'merge-base', 'HEAD', cand], capture_output=True, text=True).stdout.strip() or cand
                break
    with tempfile.TemporaryDirectory() as tmp:
        old_dir = pathlib.Path(tmp)
        export_old(ref, old_dir)
        os.environ.pop('HARDSTOPS_STRICT', None)
        old_pf = load_module('pf_old', old_dir, 'patient_filter.py')
        new_pf = load_module('pf_new', ROOT, 'patient_filter.py')
        old_cd = load_module('cd_old', old_dir, 'cloud_dispatch_labels.py')
        new_cd = load_module('cd_new', ROOT, 'cloud_dispatch_labels.py')

        rng = random.Random(args.seed)
        corpus = fixture_strings()
        n_fix = len(corpus)
        corpus += list(gen(rng, args.combos))
        corpus += list(dense(rng, args.dense))
        # Also each fixture twice with a different neighbour, so tokens meet new context.
        corpus += [a + sep + b for a, b, sep in ((rng.choice(corpus[:n_fix]), rng.choice(corpus[:n_fix]), rng.choice(SEPS)) for _ in range(1500))] if n_fix else []

        stricter: list[str] = []
        bad: list[str] = []
        compared = 0
        tiers = [('read', False), ('store_send', False), ('paperclip_write', False), ('store_send', True)]

        def spans_of(res):
            return old_pf._merge_spans(res['spans'])

        for text in corpus:
            for tier, strict in tiers:
                if strict:
                    os.environ['HARDSTOPS_STRICT'] = '1'
                else:
                    os.environ.pop('HARDSTOPS_STRICT', None)
                o = old_pf._evaluate_text(text, tier, None)
                nw = new_pf._evaluate_text(text, tier, None)
                compared += 1
                if (o['blocked'], o['reasons']) != (nw['blocked'], nw['reasons']):
                    if (not o['blocked'] and nw['blocked']) or (set(o['reasons']) < set(nw['reasons'])):
                        stricter.append(f'{tier}{" strict" if strict else ""}: {text!r}: {o["reasons"]} -> {nw["reasons"]}')
                    else:
                        bad.append(f'VERDICT {tier}{" strict" if strict else ""}: {text!r}: {o["reasons"]} -> {nw["reasons"]}')
                elif old_pf._merge_spans(o['spans']) != new_pf._merge_spans(nw['spans']):
                    bad.append(f'SPANS {tier}{" strict" if strict else ""}: {text!r}')
                elif old_pf.redact_patient_data(text, tier=tier) != new_pf.redact_patient_data(text, tier=tier):
                    bad.append(f'REDACT {tier}{" strict" if strict else ""}: {text!r}')
            os.environ.pop('HARDSTOPS_STRICT', None)
            oc, nc = old_pf.find_core_spans(text), new_pf.find_core_spans(text)
            compared += 1
            if {k: old_pf._merge_spans(v) for k, v in oc.items()} != {k: new_pf._merge_spans(v) for k, v in nc.items()}:
                bad.append(f'CORE SPANS: {text!r}')
            on, nn = old_pf._paperclip_name_spans(text, None), new_pf._paperclip_name_spans(text, None)
            compared += 1
            if old_pf._merge_spans(on) != new_pf._merge_spans(nn):
                bad.append(f'NAME SPANS: {text!r}')
            # Per-regex: every rewritten pattern, match by match.
            for attr in ('_CORE_BSB_RE', '_CORE_ACCOUNT_RE', '_CORE_IBAN_RE', '_CORE_TFN_RE', '_CORE_MEDICARE_RE', '_CORE_PASSPORT_RE'):
                a = [(m.start(), m.end()) for m in getattr(old_pf, attr).finditer(text)]
                b = [(m.start(), m.end()) for m in getattr(new_pf, attr).finditer(text)]
                compared += 1
                if a != b:
                    bad.append(f'REGEX {attr}: {text!r}')
            so, sn = old_pf.load_patient_spec(), new_pf.load_patient_spec()
            co, cn = old_pf._compile_spec(so), new_pf._compile_spec(sn)
            for key in ('umrn_re', 'labelled_umrn_re'):
                a = [(m.start(), m.end()) for m in co[key].finditer(text)]
                b = [(m.start(), m.end()) for m in cn[key].finditer(text)]
                compared += 1
                if a != b:
                    bad.append(f'REGEX {key}: {text!r}')
            for po, pn in zip(co['patterns'], cn['patterns']):
                a = [(m.start(), m.end()) for m in po['re'].finditer(text)]
                b = [(m.start(), m.end()) for m in pn['re'].finditer(text)]
                compared += 1
                if a != b:
                    bad.append(f'REGEX {po["id"]}: {text!r}')
            for ro, rn in zip(co['cooccurrence_rules'], cn['cooccurrence_rules']):
                for key in ('a_re', 'b_re'):
                    a = [(m.start(), m.end()) for m in ro[key].finditer(text)]
                    b = [(m.start(), m.end()) for m in rn[key].finditer(text)]
                    compared += 1
                    if a != b:
                        bad.append(f'REGEX {ro["id"]}.{key}: {text!r}')
            # Cloud dispatch name veto.
            compared += 1
            vo = bool(old_cd.LabelContext().name_veto.search(text))
            vn = bool(new_cd.LabelContext().name_veto.search(text))
            if vo != vn:
                bad.append(f'NAME VETO: {text!r}: {vo} -> {vn}')

        # Whole-label decision of the cloud dispatch check (is_exclusion_mention) over the fixture cases.
        oc_ctx, nc_ctx = old_cd.LabelContext(), new_cd.LabelContext()
        for text in corpus:
            for m in re.finditer(r'umrn|UMRN', text):
                compared += 1
                if oc_ctx.is_exclusion_mention(text, m.start(), m.end()) != nc_ctx.is_exclusion_mention(text, m.start(), m.end()):
                    bad.append(f'EXCLUSION: {text!r}')

    print(f'old ref: {ref}')
    print(f'texts: {len(corpus)} (fixture/test strings {n_fix}, generated combos {args.combos}, dense {args.dense}, joined 1500)')
    print(f'comparisons: {compared}')
    print(f'stricter verdict changes: {len(stricter)}')
    for line in stricter[:40]:
        print('  STRICTER', line)
    print(f'other differences: {len(bad)}')
    for line in bad[:40]:
        print('  ', line)
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
