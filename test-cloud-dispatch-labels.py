#!/usr/bin/env python3
"""Tests for cloud_dispatch_labels.py and its use in sync_cloud_fast.py (synthetic text only)."""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import re
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent


def _load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


cdl = _load("cloud_dispatch_labels_under_test", "cloud_dispatch_labels.py")
scf = _load("sync_cloud_fast_for_labels", "sync_cloud_fast.py")
CASES = json.loads((ROOT / "fixtures" / "cloud-dispatch-labels-cases.json").read_text(encoding="utf-8"))


def _case_patterns():
    spec = cdl.load_spec()
    pats = [(n, re.compile(s, re.I)) for n, s in spec["patterns"].items()]
    pats += [(n, re.compile(s, re.I)) for n, s in CASES["extra_strict_patterns"].items()]
    # Order the domain rule first so a text with both reports the strict rule.
    return sorted(pats, key=lambda p: p[0] != "wa_health_domain")


class CloudDispatchLabelTests(unittest.TestCase):
    def test_spec_file_matches_builtin_copy(self) -> None:
        data = json.loads((ROOT / "sensitive-patterns.json").read_text(encoding="utf-8"))
        on_disk = dict(data["cloud_dispatch_labels"])
        on_disk.pop("description", None)
        self.assertEqual(on_disk, cdl.DEFAULT_SPEC)

    def test_label_patterns_match_sync_fallback(self) -> None:
        fallback = {n: (rx.pattern, rx.flags & re.I) for n, rx in scf._FALLBACK_SENSITIVE_PATTERNS}
        for name, src in cdl.DEFAULT_SPEC["patterns"].items():
            self.assertEqual(fallback.get(name), (src, re.I), msg=name)

    def test_shared_cases(self) -> None:
        pats = _case_patterns()
        for case in CASES["cases"]:
            self.assertEqual(cdl.first_blocking(case["text"], pats), case["expect"], msg=case["text"])

    @mock.patch.dict(os.environ, {"HARDSTOPS_STRICT": "1"})  # older rule; the default is the core filter (19 Dec 2026)
    def test_every_fallback_pattern_still_blocks_plain_hits(self) -> None:
        samples = {
            "paperclip_token": "use pcp_abc", "bearer_literal": "Bearer abcdef123456",
            "notion_token": "ntn_1234567890abcdef", "sk_token": "sk-proj-abcdefghijklmnopqrstuvwxyz12",
            "github_pat": "ghp_abcdefghijklmnopqrstuvwxyz", "pem_private_key": "-----BEGIN PRIVATE KEY-----",
            "wa_health_domain": "see health.wa.gov.au",
            "patient_umrn": "the UMRN list",
            "patient_ihi": "IHI number 8003",
        }
        for name, _rx in scf._FALLBACK_SENSITIVE_PATTERNS:
            self.assertIn(name, samples, msg=f"add a sample for {name}")
            self.assertEqual(scf.check_sensitive(samples[name], ROOT / "missing.py"), name)

    @mock.patch.dict(os.environ, {"HARDSTOPS_STRICT": "1"})  # older rule; the default is the core filter (19 Dec 2026)
    def test_sync_check_allows_exclusion_rule(self) -> None:
        self.assertIsNone(scf.check_sensitive("No patient content, UMRN lists or secrets in any report.", ROOT / "missing.py"))
        self.assertEqual(scf.check_sensitive("The UMRN list is draft-only.", ROOT / "missing.py"), "patient_umrn")

    # Josh, 13 Dec 2026 (batch A): kept as the HARDSTOPS_STRICT=1 undo.
    @mock.patch.dict(os.environ, {"HARDSTOPS_STRICT": "1"})  # older rule; the default is the core filter (19 Dec 2026)
    # Josh, 13 Dec 2026 (batch A): bare WA Health / Medicare mentions go to cloud agents; the domain, UMRN and IHI rules stay.
    def test_bare_wa_health_and_medicare_labels_no_longer_block(self) -> None:
        for text in ("WA Health mail is draft-only.", "Summarise WA Health roster changes.", "Medicare rebate item numbers for review."):
            self.assertIsNone(scf.check_sensitive(text, ROOT / "missing.py"), msg=text)
        self.assertNotIn("wa_health_label", cdl.DEFAULT_SPEC["patterns"])
        self.assertNotIn("patient_medicare", cdl.DEFAULT_SPEC["patterns"])
        self.assertEqual(scf.check_sensitive("see jo@health.wa.gov.au", ROOT / "missing.py"), "wa_health_domain")
        self.assertEqual(scf.check_sensitive("UMRN 1234567", ROOT / "missing.py"), "patient_umrn")

    # Josh, 19 Dec 2026 13:51 AWST ("Keep mask and mail rule"): by default the WA Health domain, UMRN and IHI
    # label rules no longer block cloud dispatch; the secret rules still do.
    def test_core_filter_default_drops_domain_umrn_ihi_rules(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HARDSTOPS_STRICT", None)
            for text in ("see jo@health.wa.gov.au", "UMRN 1234567", "IHI number 8003", "The UMRN list is draft-only."):
                self.assertIsNone(scf.check_sensitive(text, ROOT / "missing.py"), msg=text)
            self.assertEqual(scf.check_sensitive("use pcp_abc", ROOT / "missing.py"), "paperclip_token")

    def test_upstream_duplicate_pattern_gets_same_treatment(self) -> None:
        upstream = scf._FALLBACK_SENSITIVE_PATTERNS + [("patient_umrn", re.compile(r"umrn", re.I))]
        with mock.patch.object(scf, "load_sensitive_patterns", return_value=upstream):
            self.assertIsNone(scf.check_sensitive("Exclude UMRN lists."))
            self.assertEqual(scf.check_sensitive("UMRN roster"), "patient_umrn")

    @mock.patch.dict(os.environ, {"HARDSTOPS_STRICT": "1"})  # older rule; the default is the core filter (19 Dec 2026)
    def test_missing_module_stays_strict(self) -> None:
        with mock.patch.object(scf, "_label_context_module", return_value=None):
            self.assertEqual(scf.check_sensitive("Exclude UMRN lists.", ROOT / "missing.py"), "patient_umrn")

    def test_internal_error_stays_strict(self) -> None:
        with mock.patch.object(cdl, "default_context", side_effect=RuntimeError("boom")):
            pats = [("patient_umrn", re.compile(r"\bumrns?\b", re.I))]
            self.assertEqual(cdl.first_blocking("Exclude UMRN lists.", pats), "patient_umrn")

    def test_unreadable_spec_uses_builtin_copy(self) -> None:
        self.assertEqual(cdl.load_spec(ROOT / "no-such-file.json"), cdl.DEFAULT_SPEC)

    def test_long_clause_stays_strict(self) -> None:
        text = "Do not " + "really " * 40 + "keep the UMRN list."
        pats = [("patient_umrn", re.compile(r"\bumrns?\b", re.I))]
        self.assertEqual(cdl.first_blocking(text, pats), "patient_umrn")

    def test_name_veto_is_fast_on_100kb_adversarial_input(self) -> None:
        # B3 K8 (JOSA-1166): the name veto regex re-read a long run of name characters from every capital (quadratic).
        import time

        n = 100_000

        def rep(unit: str) -> str:
            return (unit * (n // len(unit) + 1))[:n]

        veto = cdl.LabelContext().name_veto
        inputs = {
            "capital word plus apostrophes": rep("Ab'"),
            "upper-case with apostrophes": rep("AB'"),
            "curly apostrophes": rep("Ab\u2019"),
            "capitals and hyphens": rep("A-"),
            "run then a lower-case word": rep("Ab'") + " lower",
            "run then a digit-ended word": rep("Ab'") + " Ab_",
            "title then whitespace": "Dr" + " " * n,
            "many titles": rep("Mr "),
            "run then whitespace only": rep("Ab'") + " " * 10,
        }
        for label, text in inputs.items():
            started = time.perf_counter()
            veto.search(text)
            self.assertLess(time.perf_counter() - started, 0.5, label)

    def test_name_veto_matches_the_regex_it_replaces(self) -> None:
        import random

        old = re.compile(cdl.DEFAULT_SPEC["name_veto_regex"])
        veto = cdl.LabelContext().name_veto
        rng = random.Random(1166)
        alphabets = ["aAbB' -_1", "AB'\u2019- \t\n", "Dr.Mr \u00e9\u00a0Ab", "xX9_ '", "Ab Cd,;:."]
        for _ in range(6000):
            text = "".join(rng.choice(rng.choice(alphabets)) for _ in range(rng.randint(0, 30)))
            self.assertEqual(bool(old.search(text)), bool(veto.search(text)), text)
        for text in ("Jane Citizen", "jane citizen", "Dr Smith", "Mr. x", "Ab Cd_", "WA Health", "the UMRN list", "Ab\u2019 Cd"):
            self.assertEqual(bool(old.search(text)), bool(veto.search(text)), text)

    def test_name_veto_with_a_custom_spec_regex_is_searched_as_given(self) -> None:
        spec = dict(cdl.DEFAULT_SPEC, name_veto_regex=r"\bZed\b", name_veto_flags="i")
        veto = cdl.LabelContext(spec).name_veto
        self.assertTrue(veto.search("see zed here"))
        self.assertFalse(veto.search("Jane Citizen"))


if __name__ == "__main__":
    unittest.main()
