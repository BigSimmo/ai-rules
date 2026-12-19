#!/usr/bin/env python3
"""Proof that _core_url_password_matches and _paperclip_dob_name_spans (patient_filter.py) are exact, linear-time
rewrites of the old _CORE_URL_PASSWORD_RE and the old DOB-adjacent paperclip name regex.

The old regexes are kept here only, as the reference. Differential: every string in the repo's patient/secret fixtures
plus a seeded fuzz of 120,000 strings per rule must give the same matches (URL: start, end, password; DOB: spans).
Timing: inputs that took seconds with the old regexes ('secret-' * 30000 + '='; "Aa-" * 20000 about 2.5 s) must take
< 100 ms. Twin of test-patient-filter-url-dob-linear.mjs.
"""
from __future__ import annotations

import json
import pathlib
import random
import re
import sys
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import patient_filter as pf  # noqa: E402

REFERENCE_RE = re.compile(r'\b[a-z][a-z0-9+.-]*://[^\s/@:<>"\'`]*:([^\s/@<>"\'`]+)@', re.I | re.ASCII)

DOB_REFERENCE_RE = re.compile(
    r"\b(?!(?:[Uu][Mm][Rr][Nn]|[Mm][Rr][Nn]|[Uu][Rr][Nn]|[Dd][Oo][Bb])\b)[A-Z][a-zA-Z'’-]+(?:\s*[,(]\s*|\s+)(?:[Dd][Oo][Bb]|D\.O\.B\.?)(?![A-Za-z])"
)


def dob_reference(text: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in DOB_REFERENCE_RE.finditer(text)]


def reference(text: str) -> list[tuple[int, int, str]]:
    return [(m.start(), m.end(), m.group(1)) for m in REFERENCE_RE.finditer(text)]


HAND_CASES = [
    'postgres://admin:hunter2@db.internal:5432/app', 'https://user:pa:ss@host', 'redis://:s3cret@cache', 'x+y.z-1://u:p@h',
    'see http://a:b@c and ftp://d:e@f', 'http://user@host', 'http://user:@host', 'http//user:pw@host', 'http:/user:pw@host',
    '_http://user:pw@host', '9http://u:p@h', 'a_b://u:p@h', 'a.b-c+d://u:p@h', 'é://u:p@h', 'ſ://u:p@h', '\u212a://u:p@h',
    'http://us er:pw@host', 'http://user:p w@host', 'http://user:pw @host', 'http://u/x:pw@host', 'http://u:p/w@host',
    'http://u:p@@host', 'http://u::p@host', 'http://u:p:q@host', 'a://b://c:d@e', 'a://b:c://d:e@f', 'HTTP://U:P@H',
    '`http://u:p@h`', '<http://u:p@h>', '"http://u:p@h"', "'http://u:p@h'", 'http://u\u00a0:p@h', 'http://u:p\u2028@h',
    'http://u\x0b:p@h', 'http://u:p\x1c@h',
    'Jane Citizen DOB 01/02/1990', 'Citizen, DOB: 1/2/90', 'Citizen (DOB 1990)', 'Citizen D.O.B. 1990', 'Citizen D.O.B 1990',
    'Citizen dob', 'Citizen DOBs', 'Citizen DOB1', 'MRN DOB 1', 'Umrn dob', 'URN, DOB', 'DOB DOB', "O'Brien DOB", 'Smith-Jones  ,  ( DOB',
    'Smith’s DOB', 'x-Smith DOB', '_Smith DOB', '9Smith DOB', 'éSmith DOB', 'SmithDOB', 'Smith\nDOB', 'Smith\u00a0DOB', 'Smith\x1cDOB',
    'A DOB', 'Ab DOB', 'Ab-Cd-Ef DOB', 'MRN-Smith DOB', 'Mrn1 Smith DOB', 'Ab D.O.B.x', 'Ab D.O.Bx', 'Ab (( DOB', 'Ab ,( DOB',
]


def fixture_strings() -> list[str]:
    out: set[str] = set()

    def walk(v) -> None:
        if isinstance(v, str):
            out.add(v)
        elif isinstance(v, list):
            for x in v:
                walk(x)
            if all(isinstance(x, str) for x in v):
                out.add(''.join(v))
        elif isinstance(v, dict):
            for k, x in v.items():
                out.add(k)
                walk(x)
            out.add(json.dumps(v))

    for f in sorted((ROOT / 'fixtures').glob('*.json')):
        walk(json.loads(f.read_text(encoding='utf-8')))
    walk(json.loads((ROOT / 'sensitive-patterns.json').read_text(encoding='utf-8')))
    for name in ('test-patient-filter.mjs', 'test-patient-filter.py', 'test-hardstops.mjs', 'test-hardstops.py'):
        src = (ROOT / name).read_text(encoding='utf-8')
        out.add(src)
        out.update(src.split('\n'))
    out.update(HAND_CASES)
    return sorted(out)


SCHEMES = ['http', 'https', 'HTTPS', 'postgres', 'redis', 's3+x', 'a.b', 'git-ssh', 'x1', 'a', 'Z', '9a', '_a', 'secret-', 'eyJ', 'sk-']
PIECES = ['a', 'B', 'x1', 'user', 'pw', 'S3cr3t!', '9', '_', '-', '+', '.', '://', ':', '//', '/', ':/', '@', '@@', ':@', '::',
          ' ', '\t', '\n', '"', "'", '`', '<', '>', '?', '#', '%41', '=', ',', ';', 'é', 'ſ', '\u212a', '\u00a0', '\u2028', '\u3000',
          '\U0001f600', '\u0130', '\x0b', '\x1c', '\r', '\f', 'host', 'db.internal:5432']


def fuzz_pieces(rnd: random.Random, n: int) -> str:
    parts = []
    for _ in range(n):
        r = rnd.random()
        if r < 0.2:
            parts.append(rnd.choice(SCHEMES))
        elif r < 0.3:
            parts.append('://')
        else:
            parts.append(rnd.choice(PIECES))
    return ''.join(parts)


def fuzz_string(rnd: random.Random) -> str:
    """Half free-form, half URL-shaped (scheme://user:password@host with random pieces in each part)."""
    if rnd.random() < 0.5:
        return fuzz_pieces(rnd, int(rnd.random() * 24))

    def part() -> str:
        return fuzz_pieces(rnd, int(rnd.random() * 3))

    return part() + rnd.choice(SCHEMES) + '://' + part() + ':' + part() + '@' + part()


NAMES = ['Smith', 'Jane', "O'Brien", 'Smith-Jones', 'Ab', 'A', 'MRN', 'Mrn', 'UMRN', 'URN', 'DOB', 'Dob', 'Aa-', "Aa'", 'Aa’', 'x', 'ab', 'Q']
DOB_PIECES = ['DOB', 'dob', 'Dob', 'D.O.B.', 'D.O.B', 'D.O.', ' ', '  ', '\t', '\n', ',', '(', ', ', ' (', '-', "'", '’', '.', ':', '1',
              '_', '9', 'é', 'ſ', '\u212a', '\u00a0', '\u2028', '\x1c', '\x0b', 'x', 's', 'B', '\U0001f600', '/', '\u0663', 'ª']
DOB_SEPS = [' ', ', ', ' (', '(', ',', '\t', '  ,  ', ' ( ', '\n', '-', '', '\x1c', '\u00a0']
DOB_LABELS = ['DOB', 'dob', 'D.O.B.', 'D.O.B', 'DOBx', 'D.O.Bx', 'D.O.B.x', 'Dob1']


def dob_pieces(rnd: random.Random, n: int) -> str:
    return ''.join(rnd.choice(NAMES) if rnd.random() < 0.4 else rnd.choice(DOB_PIECES) for _ in range(n))


def dob_fuzz_string(rnd: random.Random) -> str:
    """Half free-form, half name-shaped (word, separator, DOB label, with random pieces around)."""
    if rnd.random() < 0.5:
        return dob_pieces(rnd, int(rnd.random() * 16))

    def part() -> str:
        return dob_pieces(rnd, int(rnd.random() * 3))

    return part() + rnd.choice(NAMES) + part() + rnd.choice(DOB_SEPS) + rnd.choice(DOB_LABELS) + part()


class DobNameLinearTests(unittest.TestCase):
    def test_fixture_strings_match_reference(self) -> None:
        with_match = 0
        for s in fixture_strings():
            want = dob_reference(s)
            with_match += bool(want)
            self.assertEqual(pf._paperclip_dob_name_spans(s), want, repr(s[:200]))
        self.assertGreater(with_match, 10)

    def test_seeded_fuzz_matches_reference(self) -> None:
        rnd = random.Random(0xB3A57)
        with_match = diffs = 0
        first = None
        for _ in range(120_000):
            s = dob_fuzz_string(rnd)
            want = dob_reference(s)
            with_match += bool(want)
            got = pf._paperclip_dob_name_spans(s)
            if got != want:
                diffs += 1
                first = first or (s, want, got)
        self.assertEqual(diffs, 0, f'fuzz differences: {diffs}; first: {first!r}')
        self.assertGreater(with_match, 10_000)

    def test_long_name_runs_before_dob_are_linear(self) -> None:
        inputs = {
            'Aa- x66667': 'Aa-' * 66667,
            "Aa' x66667": "Aa'" * 66667,
            'Aa’ x66667': 'Aa’' * 66667,
            'Aa- x66667 then DOB': 'Aa-' * 66667 + 'Ab DOB',
            'Aa- x66667 DOB': 'Aa-' * 66667 + ' DOB',
            'URN- x50000': 'URN-' * 50000,
            'A x200000': 'A' * 200000,
            'Ab + spaces': 'Ab' + ' ' * 200000,
            'Ab DOB x25000': 'Ab DOB ' * 25000,
        }
        for name, text in inputs.items():
            t0 = time.perf_counter()
            pf._paperclip_dob_name_spans(text)
            ms = (time.perf_counter() - t0) * 1000
            self.assertLess(ms, 100, f'{name}: {ms:.1f} ms')
        long = inputs['Aa- x66667 DOB']
        self.assertEqual(pf._paperclip_dob_name_spans(long), [(0, len(long))])


class UrlPasswordLinearTests(unittest.TestCase):
    def test_fixture_strings_match_reference(self) -> None:
        strings = fixture_strings()
        self.assertGreater(len(strings), 500)
        with_match = 0
        for s in strings:
            want = reference(s)
            with_match += bool(want)
            self.assertEqual(pf._core_url_password_matches(s), want, repr(s[:200]))
        self.assertGreater(with_match, 10)

    def test_seeded_fuzz_matches_reference(self) -> None:
        rnd = random.Random(0xB3A56)
        with_match = diffs = 0
        first = None
        for _ in range(120_000):
            s = fuzz_string(rnd)
            want = reference(s)
            with_match += bool(want)
            got = pf._core_url_password_matches(s)
            if got != want:
                diffs += 1
                first = first or (s, want, got)
        self.assertEqual(diffs, 0, f'fuzz differences: {diffs}; first: {first!r}')
        self.assertGreater(with_match, 10_000)

    def test_long_scheme_runs_are_linear(self) -> None:
        inputs = {
            'secret- x30000 =': 'secret-' * 30000 + '=',
            'x- x100000': 'x-' * 100000,
            'a. x100000': 'a.' * 100000,
            'a1- x70000': 'a1-' * 70000,
            'a-b. x50000': 'a-b.' * 50000,
            'sk- x70000': 'sk-' * 70000,
            'eyJ... x15000': 'eyJaaaaaaaaa.' * 15000,
            'a. x100000 then URL': 'a.' * 100000 + '://user:S3cr3tV4lue@host',
            'a:// x50000': 'a://' * 50000,
            'a://b then colons': 'a://b' + ':' * 200000,
            'a://b: then no @': 'a://b:' + 'c' * 200000,
            'URL x10000': 'http://u:S3cr3tpw@h ' * 10000,
        }
        for name, text in inputs.items():
            t0 = time.perf_counter()
            pf._core_url_password_matches(text)
            ms = (time.perf_counter() - t0) * 1000
            self.assertLess(ms, 100, f'{name}: {ms:.1f} ms')
        # The whole core check runs about 15 other (linear) rules too, which take about 40-70 ms on 200 KB in Python,
        # so it is timed on half-size inputs (the old URL regex took seconds on these as well).
        whole = {
            'secret- x15000 =': 'secret-' * 15000 + '=',
            'x- x50000': 'x-' * 50000,
            'a. x50000 then URL': 'a.' * 50000 + '://user:S3cr3tV4lue@host',
        }
        for name, text in whole.items():
            t0 = time.perf_counter()
            pf.find_core_spans(text)
            ms = (time.perf_counter() - t0) * 1000
            self.assertLess(ms, 100, f'find_core_spans {name}: {ms:.1f} ms')
        long = inputs['a. x100000 then URL']
        self.assertEqual(pf._core_url_password_matches(long), [(0, len(long) - len('host'), 'S3cr3tV4lue')])


if __name__ == '__main__':
    unittest.main()
