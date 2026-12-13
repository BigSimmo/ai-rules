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
FAKES = {"@@FAKE_HEX@@": "7aab86a7f81f4d7c" + "9e2b11d0a4f5c6e7b8", "@@FAKE_CLI@@": "--api" + "-key hunter2", "@@FAKE_SK1@@": "sk" + "-proj-abcdefghijklmnopqrstuvwx", "@@FAKE_GH1@@": "ghp" + "_abcdefghijklmnopqrstuvwxyz0123"}


def load_cases():
    text = (HERE / "test-cases.json").read_text(encoding="utf-8")
    for marker, value in FAKES.items():
        text = text.replace(marker, value)
    return json.loads(text)["cases"]


class SharedCases(unittest.TestCase):
    def test_cases(self):
        cases = load_cases()
        self.assertGreaterEqual(len(cases), 75)  # raise this when you add cases, so a truncated file fails
        for case in cases:
            with self.subTest(case["name"]):
                errors = pc_checklist.validate(case["checklist"])
                self.assertEqual(not errors, case["valid"], errors)

    def test_patient_details_refused(self):
        # Built from parts so repo scanners don't see a patient-shaped string in this file.
        text = "Call about " + "Patient " + "Jane Citizen" + ", UMRN " + "A" + "1234567"
        bad = {"version": 1, "title": "Ward call", "from": "Codex", "steps": [{"title": text, "action": "none"}]}
        self.assertTrue(any("patient" in e for e in pc_checklist.validate(bad)))
        self.assertEqual(pc_checklist.validate(dict(bad, steps=[{"title": "Call the ward", "action": "none"}])), [])

    def test_non_text_action_is_refused_not_crashed(self):
        for action in (["open"], {"a": 1}):
            bad = {"version": 1, "title": "Odd", "from": "Codex", "steps": [{"title": "Odd", "action": action}]}
            self.assertTrue(pc_checklist.validate(bad))

    def test_local_checklist_files_stay_out_of_git(self):
        repo = HERE.parent.parent
        for rel in ("tools/pc-checklist/examples/first-run.state.json",
                    "tools/pc-checklist/examples/done/first-run-20261213-1055.json"):
            r = subprocess.run(["git", "-C", str(repo), "check-ignore", "-q", rel])
            self.assertEqual(r.returncode, 0, rel + " should be git-ignored")

    def test_built_in_checklists_are_not_moved(self):
        text = (HERE / "Show-PcChecklist.ps1").read_text(encoding="ascii")
        self.assertIn("$builtIn = Test-UnderFolder $File (Join-Path (Join-Path $AiRulesRoot 'tools') 'pc-checklist')", text)
        guard = text.index("    if ($builtIn) {\n      # Built-in checklists live inside ai-rules")
        move = text.index("Move-Item -LiteralPath $File")
        self.assertLess(guard, move)
        block = text[guard:text.index("\n    }\n", guard)]
        self.assertIn("$form.Close()\n      return", block)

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
