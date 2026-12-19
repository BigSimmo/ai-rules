#!/usr/bin/env python3
"""B3 (JOSA-1166): slow-regex (ReDoS) timing tests for patient_filter.py and the cloud-dispatch name veto.

Every 100 KB adversarial input must finish in under 500 ms on every route. Made-up data only. Also checks that the
verdicts for real hits stay blocked. Mirrors the JS cases in test-patient-filter.mjs (ai-rules PR 666).
"""
from __future__ import annotations

import contextlib
import os
import pathlib
import multiprocessing
import sys
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import cloud_dispatch_labels as cdl  # noqa: E402
import patient_filter as pf  # noqa: E402

K = 100_000
BOUND_MS = 500.0
HARD_STOP_S = 20  # a case this slow is a failure; stop it instead of hanging the suite


def rep(piece: str, n: int = K) -> str:
    return (piece * (n // len(piece) + 1))[:n]


ID = ' UMRN A1234567 '


def adversarial_inputs() -> dict[str, str]:
    out = {
        'name-value run "a-b-..."': rep('a-b-'),
        'scheme-like run "a.a.a..."': rep('a.'),
        'scheme-like run "a+a+..."': rep('a+'),
        'token-like run "sk-sk-..."': rep('sk-'),
        'hex-like run': rep('aaaaaaaa-'),
        'UMRN-like run': rep('A1234567-'),
        'JWT-like run': rep('eyJaaaaaaaa.'),
        'capital word plus apostrophes before DOB': ID + rep("Ab'") + ' DOB',
        'capital word plus apostrophes': ID + rep("Ab'"),
        'capital word plus curly apostrophes': ID + rep('Ab\u2019'),
        'capital word run "A-A-..."': rep('A-') + ID,
        'caps word run "AB\'AB\'..."': ID + rep("AB'"),
        'repeated name-like words': ID + rep('Avery Example '),
        'repeated short words "Aa "': ID + rep('Aa '),
        'repeated initials "A. "': ID + rep('A. '),
        'repeated "UMRN "': rep('UMRN '),
        'repeated "Patient: "': ID + rep('Patient: '),
        'repeated "MRN:"': rep('MRN:'),
        'long digit run': rep('1'),
        'alternating case': rep('aA'),
        'near-miss name and short id': rep('Avery Example A123456 '),
        'names next to numbers': rep('Avery Example A1234567 '),
        'names next to labelled numbers': rep('Avery Example UMRN 1234567 '),
        'many PEM BEGIN lines, no END': rep('-----BEGIN PRIVATE KEY-----\n'),
        'many PEM BEGIN lines, one END at the end':
            rep('-----BEGIN RSA PRIVATE KEY-----\n', K) + '-----END RSA PRIVATE KEY-----',
        'zero-width joins': ID + rep('A\u200bb '),
        'capitalised words, no spaces after apostrophe': rep("A'"),
    }
    for label in ('UMRN', 'MRN', 'URN', 'BSB', 'TFN', 'tax file no', 'medicare', 'passport', 'account no', 'IBAN',
                  'IHI', 'NDIS', 'DVA', 'MHA order', 'DOB'):
        for ws in (' ', '\t', '\n'):
            out[f'"{label}" then {ws!r} x 100k'] = f'x {label}{ws * K}!'
    return out


@contextlib.contextmanager
def env(**kw):
    old = {k: os.environ.get(k) for k in kw}
    for k, v in kw.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _routes():
    def strict(fn):
        def run(t):
            with env(HARDSTOPS_STRICT='1'):
                return fn(t)
        return run
    return {
        'check_core_content': pf.check_core_content,
        'read': lambda t: pf.check_patient_data(t, tier='read'),
        'store_send': lambda t: pf.check_patient_data(t, tier='store_send'),
        'store_send (HARDSTOPS_STRICT=1)': strict(lambda t: pf.check_patient_data(t, tier='store_send')),
        'paperclip_write': lambda t: pf.check_patient_data(t, tier=pf.PAPERCLIP_WRITE_TIER),
        'redact (maskCore)': lambda t: pf.redact_object_patient_data({'text': t}, mask_core=True)
        if 'mask_core' in pf.redact_object_patient_data.__code__.co_varnames
        else pf.redact_object_patient_data({'text': t}),
    }


def _child(fn, text, conn):
    t0 = time.perf_counter()
    try:
        fn(text)
    finally:
        conn.send((time.perf_counter() - t0) * 1000.0)


def timed(fn, text: str) -> float:
    """Milliseconds fn(text) takes. Runs in a forked child so a catastrophic regex can be stopped after HARD_STOP_S
    (the re module does not check signals inside a match, so an alarm cannot interrupt it)."""
    ctx = multiprocessing.get_context('fork')
    recv, send = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_child, args=(fn, text, send))
    proc.start()
    send.close()
    proc.join(HARD_STOP_S)
    if proc.is_alive():
        proc.terminate()
        proc.join()
        return HARD_STOP_S * 1000.0
    return recv.recv() if recv.poll() else HARD_STOP_S * 1000.0


class RedosTimingTests(unittest.TestCase):
    def test_each_100kb_input_under_500ms_on_every_route(self) -> None:
        for name, text in adversarial_inputs().items():
            self.assertGreaterEqual(len(text), K, name)
            for route, fn in _routes().items():
                ms = timed(fn, text)
                if ms >= BOUND_MS:
                    ms = min(ms, timed(fn, text))  # one retry for a busy runner
                self.assertLess(ms, BOUND_MS, f'{route} took {ms:.0f} ms on {name}')

    def test_cloud_dispatch_name_veto_under_500ms(self) -> None:
        ctx = cdl.LabelContext()
        inputs = adversarial_inputs()
        inputs.update({
            'capital word plus apostrophes (veto)': rep("Ab'"),
            'capital word plus curly apostrophes (veto)': rep('Ab\u2019'),
            'capital word plus hyphens (veto)': rep('Ab-'),
            'capital words, no gap (veto)': rep('Abc'),
            'Dr then spaces (veto)': 'Dr.' + ' ' * K + '!',
            'capital word then spaces (veto)': 'Abc' + ' ' * K + '!',
            'capital word, many spaces, lower (veto)': rep('Abc' + ' ' * 50 + 'x'),
        })
        for name, text in inputs.items():
            ms = timed(lambda t: ctx.name_veto.search(t), text)
            if ms >= BOUND_MS:
                ms = min(ms, timed(lambda t: ctx.name_veto.search(t), text))
            self.assertLess(ms, BOUND_MS, f'name_veto took {ms:.0f} ms on {name}')
            ms = timed(lambda t: ctx.is_exclusion_mention(t, 0, 5), 'UMRN ' + text[:K])
            self.assertLess(ms, BOUND_MS, f'is_exclusion_mention took {ms:.0f} ms on {name}')

    def test_many_exclusion_mentions_under_500ms(self) -> None:
        ctx = cdl.LabelContext()
        text = rep('Do not send the UMRN list. ')
        ms = timed(lambda t: ctx.blocking_hit('patient_umrn', ctx.patterns['patient_umrn'], t), text)
        self.assertLess(ms, BOUND_MS, f'blocking_hit took {ms:.0f} ms on many exclusion mentions')
        self.assertFalse(ctx.blocking_hit('patient_umrn', ctx.patterns['patient_umrn'], text))
        self.assertTrue(ctx.blocking_hit('patient_umrn', ctx.patterns['patient_umrn'], text + ' The UMRN is A1234567.'))

    def test_verdicts_keep_blocking(self) -> None:
        c = pf.check_core_content
        self.assertTrue(c(rep('a-b-') + ' db-password=hunter2hunter2')['blocked'])
        self.assertTrue(c(rep('a.') + ' x.y+z://user:pass1234@host')['blocked'])
        self.assertTrue(c(rep('-----BEGIN PRIVATE KEY-----\n'))['blocked'])
        self.assertTrue(c(rep('Avery Example A1234567 '))['blocked'])
        self.assertTrue(c(f"{rep(chr(65) + 'b' + chr(39))} Example DOB UMRN A1234567")['blocked'])
        self.assertTrue(c('Patient: Avery Example UMRN' + ' ' * K + 'A1234567')['blocked'])
        self.assertTrue(c('BSB' + ' ' * K + '062-000')['blocked'])
        self.assertTrue(c('medicare' + '\t' * K + '2123 45678 1')['blocked'])
        self.assertTrue(c('passport no' + ' ' * K + 'PA1234567')['blocked'])
        with env(HARDSTOPS_STRICT='1'):
            self.assertTrue(pf.check_patient_data('DOB' + ' ' * K + '01/02/1990 admitted to ward', tier='store_send')['blocked'])
        self.assertFalse(c(rep('a-b-'))['blocked'])
        self.assertFalse(c('UMRN' + ' ' * K + '!')['blocked'])

    def test_name_veto_verdicts(self) -> None:
        v = cdl.LabelContext().name_veto
        self.assertTrue(v.search(rep("Ab'") + ' Cd'))
        self.assertTrue(v.search('see Dr Smith about it'))
        self.assertTrue(v.search('Avery Example'))
        self.assertFalse(v.search('no UMRN in reports'))


if __name__ == '__main__':
    unittest.main()
