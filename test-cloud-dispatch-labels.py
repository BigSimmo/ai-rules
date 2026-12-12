#!/usr/bin/env python3
"""Tests for cloud_dispatch_labels.py and its use in sync_cloud_fast.py (synthetic text only)."""

from __future__ import annotations

import importlib.util
import json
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

    def test_every_fallback_pattern_still_blocks_plain_hits(self) -> None:
        samples = {
            "paperclip_token": "use pcp_abc", "bearer_literal": "Bearer abcdef123456",
            "notion_token": "ntn_1234567890abcdef", "sk_token": "sk-proj-abcdefghijklmnopqrstuvwxyz12",
            "github_pat": "ghp_abcdefghijklmnopqrstuvwxyz", "pem_private_key": "-----BEGIN PRIVATE KEY-----",
            "wa_health_domain": "see health.wa.gov.au", "wa_health_label": "WA Health roster",
            "patient_umrn": "the UMRN list", "patient_medicare": "Medicare card",
            "patient_ihi": "IHI number 8003",
        }
        for name, _rx in scf._FALLBACK_SENSITIVE_PATTERNS:
            self.assertIn(name, samples, msg=f"add a sample for {name}")
            self.assertEqual(scf.check_sensitive(samples[name], ROOT / "missing.py"), name)

    def test_sync_check_allows_exclusion_rule(self) -> None:
        self.assertIsNone(scf.check_sensitive("No patient content, WA Health mail or secrets in any report.", ROOT / "missing.py"))
        self.assertEqual(scf.check_sensitive("WA Health mail is draft-only.", ROOT / "missing.py"), "wa_health_label")

    def test_upstream_duplicate_pattern_gets_same_treatment(self) -> None:
        upstream = scf._FALLBACK_SENSITIVE_PATTERNS + [("wa_health_label", re.compile(r"wa\s+health", re.I))]
        with mock.patch.object(scf, "load_sensitive_patterns", return_value=upstream):
            self.assertIsNone(scf.check_sensitive("Exclude WA Health mail."))
            self.assertEqual(scf.check_sensitive("WA Health roster"), "wa_health_label")

    def test_missing_module_stays_strict(self) -> None:
        with mock.patch.object(scf, "_label_context_module", return_value=None):
            self.assertEqual(scf.check_sensitive("Exclude WA Health mail.", ROOT / "missing.py"), "wa_health_label")

    def test_internal_error_stays_strict(self) -> None:
        with mock.patch.object(cdl, "default_context", side_effect=RuntimeError("boom")):
            pats = [("wa_health_label", re.compile(r"\bwa\s+health\b", re.I))]
            self.assertEqual(cdl.first_blocking("Exclude WA Health mail.", pats), "wa_health_label")

    def test_unreadable_spec_uses_builtin_copy(self) -> None:
        self.assertEqual(cdl.load_spec(ROOT / "no-such-file.json"), cdl.DEFAULT_SPEC)

    def test_long_clause_stays_strict(self) -> None:
        text = "Do not " + "really " * 40 + "keep WA Health mail."
        pats = [("wa_health_label", re.compile(r"\bwa\s+health\b", re.I))]
        self.assertEqual(cdl.first_blocking(text, pats), "wa_health_label")


if __name__ == "__main__":
    unittest.main()
