"""Tests for check-guard-parity.py: a clean checkout passes, an edited guard fails."""
import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("parity", HERE / "check-guard-parity.py")
parity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parity)


class ParityTest(unittest.TestCase):
    def test_clean_checkout_matches_head(self):
        self.assertEqual(parity.main(["--ref", "HEAD", "--json"]), 0)

    def test_edited_guard_is_reported(self):
        target = parity.REPO / "mail-guard.mjs"
        original = target.read_bytes()
        try:
            target.write_bytes(original + b"\n// drift\n")
            self.assertEqual(parity.main(["--ref", "HEAD", "--json"]), 1)
        finally:
            target.write_bytes(original)

    def test_guard_missing_on_ref_fails(self):
        original = parity.ref_hash
        try:
            parity.ref_hash = lambda ref, rel: None if rel == "mail-guard.mjs" else original(ref, rel)
            self.assertEqual(parity.main(["--ref", "HEAD", "--json"]), 1)
        finally:
            parity.ref_hash = original

    def test_crlf_counts_as_same(self):
        self.assertEqual(parity.sha(b"a\r\nb\r\n"), parity.sha(b"a\nb\n"))

    def test_unknown_ref_is_usage_error(self):
        self.assertEqual(parity.main(["--ref", "no-such-ref-xyz"]), 2)


if __name__ == "__main__":
    unittest.main()
