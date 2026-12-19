#!/usr/bin/env python3
"""Proof that _core_assign_matches (patient_filter.py) is an exact, linear-time rewrite of the old _CORE_ASSIGN_RE.

The old regex is kept here only, as the reference. Differential: every string in the repo's patient/secret fixtures
plus a seeded fuzz of 120,000 strings must give the same matches (start, end, name, value). Timing: inputs that took
seconds with the old regex ('Aaa_Bbb-' * 20000) must take < 100 ms. Twin of test-patient-filter-assign-linear.mjs.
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

REFERENCE_RE = re.compile(
    r'\b((?:[A-Za-z][A-Za-z0-9]*[_-])*(?:api[_-]?key|access[_-]?key[_-]?id|secret[_-]?access[_-]?key|access[_-]?token|auth[_-]?token|refresh[_-]?token'
    r'|token|password|passwd|pwd|secret|client[_-]?secret|private[_-]?key))["\']?\s*[:=]\s*("(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'|[^\s,;"\'`<>]+)',
    re.I | re.ASCII,
)


def reference(text: str) -> list[tuple[int, int, str, str]]:
    return [(m.start(), m.end(), m.group(1), m.group(2)) for m in REFERENCE_RE.finditer(text)]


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
    return sorted(out)


KEYWORDS = ['api_key', 'api-key', 'apikey', 'API_KEY', 'access_key_id', 'access-key_id', 'secret_access_key', 'access_token',
            'auth_token', 'auth-token', 'refresh_token', 'token', 'TOKEN', 'Token', 'password', 'PassWord', 'passwd', 'pwd', 'secret',
            'Secret', 'client_secret', 'client-secret', 'private_key', 'privatekey', 'page_token', 'next-token', 'csrftoken', 'tok',
            'secre', 'acc', 'ess', 'key', 'id']
PIECES = ['a', 'B', 'x1', 'Aaa', 'Bbb', '9', '42', 'db', 'my', 'z', 'Q7', '_', '-', '__', '-_', ':', '=', ' ', '  ', '\t', '\n',
          '"', "'", '\\', '\\"', ',', ';', '<', '>', '`', '.', '/', '$', '(', 'é', 'ſ', '\u212a', '\u00a0', '\u2028', '\u3000',
          '\U0001f600', '\u0130', '\x0b', '\x1c', 'abcdefgh12', 'S3cr3tV4lue!', 'sk-', '=', ': ', '="', "='", '%']


def fuzz_string(rnd: random.Random) -> str:
    parts = []
    for _ in range(int(rnd.random() * 24)):
        pool = KEYWORDS if rnd.random() < 0.3 else PIECES
        parts.append(pool[int(rnd.random() * len(pool))])
    return ''.join(parts)


class AssignLinearTests(unittest.TestCase):
    def test_fixture_strings_match_reference(self) -> None:
        strings = fixture_strings()
        self.assertGreater(len(strings), 500)
        with_match = 0
        for s in strings:
            want = reference(s)
            with_match += bool(want)
            self.assertEqual(pf._core_assign_matches(s), want, repr(s[:200]))
        self.assertGreater(with_match, 10)

    def test_seeded_fuzz_matches_reference(self) -> None:
        rnd = random.Random(0xB3A55)
        with_match = diffs = 0
        first = None
        for _ in range(120_000):
            s = fuzz_string(rnd)
            want = reference(s)
            with_match += bool(want)
            got = pf._core_assign_matches(s)
            if got != want:
                diffs += 1
                first = first or (s, want, got)
        self.assertEqual(diffs, 0, f'fuzz differences: {diffs}; first: {first!r}')
        self.assertGreater(with_match, 10_000)

    def test_long_name_runs_are_linear(self) -> None:
        inputs = {
            'Aaa_Bbb- x20000': 'Aaa_Bbb-' * 20000,
            'Aaa_Bbb- x20000 then token=': 'Aaa_Bbb-' * 20000 + 'token=S3cr3tV4lue99',
            'Aaa_Bbb- x20000 then token (no value)': 'Aaa_Bbb-' * 20000 + 'token',
            'a_ x100000': 'a_' * 100000,
            'a1- x80000 password:': 'a1-' * 80000 + 'password: hunter2hunter2',
            'token_ x30000': 'token_' * 30000,
            'secret- x30000 =': 'secret-' * 30000 + '=',
            '_token x30000': '_token' * 30000,
            'name token= x20000': 'x_token=abcdefgh12 ' * 20000,
            'token=" unterminated': 'token="' + 'a' * 200000,
        }
        for name, text in inputs.items():
            t0 = time.perf_counter()
            pf._core_assign_matches(text)
            ms = (time.perf_counter() - t0) * 1000
            self.assertLess(ms, 100, f'{name}: {ms:.1f} ms')
        for name in ('Aaa_Bbb- x20000', 'Aaa_Bbb- x20000 then token='):
            t0 = time.perf_counter()
            pf.find_core_spans(inputs[name])
            ms = (time.perf_counter() - t0) * 1000
            self.assertLess(ms, 100, f'find_core_spans {name}: {ms:.1f} ms')
        long = 'Aaa_Bbb-' * 20000 + 'token=S3cr3tV4lue99'
        self.assertEqual(pf._core_assign_matches(long), [(0, len(long), long[:-len('=S3cr3tV4lue99')], 'S3cr3tV4lue99')])


if __name__ == '__main__':
    unittest.main()
