#!/usr/bin/env python3
"""Fixtures for pc_checklist.py: every shared case in test-cases.json, the example files and the CLI."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pc_checklist  # noqa: E402

# Fake key-shaped values are built here, not stored in test-cases.json, so secret scanners don't flag the fixtures.
FAKES = {"@@FAKE_HEX@@": "7aab86a7f81f4d7c" + "9e2b11d0a4f5c6e7b8", "@@FAKE_CLI@@": "--api" + "-key hunter2"}


def load_cases():
    text = (HERE / "test-cases.json").read_text(encoding="utf-8")
    for marker, value in FAKES.items():
        text = text.replace(marker, value)
    return json.loads(text)["cases"]


class SharedCases(unittest.TestCase):
    def test_cases(self):
        cases = load_cases()
        self.assertGreater(len(cases), 30)
        for case in cases:
            with self.subTest(case["name"]):
                errors = pc_checklist.validate(case["checklist"])
                self.assertEqual(not errors, case["valid"], errors)

    def test_examples_are_valid(self):
        examples = sorted((HERE / "examples").glob("*.json"))
        self.assertTrue(examples)
        for path in examples:
            with self.subTest(path.name):
                self.assertEqual(pc_checklist.validate(json.loads(path.read_text(encoding="utf-8"))), [])

    def test_new_is_valid(self):
        self.assertEqual(pc_checklist.validate(pc_checklist.new_checklist("Finish setup", "Codex")), [])

    def test_patterns_loaded_from_repo(self):
        # The shared key list must be in use, not the short fallback.
        self.assertGreater(len(pc_checklist.PATTERNS), len(pc_checklist.FALLBACK_TOKENS) + 5)

    def test_cli_exit_codes(self):
        script = HERE / "pc_checklist.py"
        good = subprocess.run([sys.executable, "-B", str(script), "validate", *map(str, (HERE / "examples").glob("*.json"))],
                              capture_output=True, text=True)
        self.assertEqual(good.returncode, 0, good.stdout + good.stderr)
        bad_file = HERE / "test-cases.json"  # not a checklist: must fail cleanly, not crash
        bad = subprocess.run([sys.executable, "-B", str(script), "validate", str(bad_file)], capture_output=True, text=True)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("INVALID", bad.stdout)


if __name__ == "__main__":
    unittest.main()
