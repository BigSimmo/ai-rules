#!/usr/bin/env python3
"""The daily canary's mail helper check passes only on a helper that loads and has sending off. Pretend helpers only."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("canary", Path(__file__).with_name("daily-phaseA-canary.py"))
canary = importlib.util.module_from_spec(spec)
spec.loader.exec_module(canary)
GOOD = "SEND_AFTER_DRAFT_ONLY = True\nWA_HEALTH_SEND_ENABLED = False\ndef _wa_health_s3_signed_opt_in(): return False\n"


class Probe(unittest.TestCase):
    def probe(self, source: str) -> str:
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "outlook_mcp.py").write_text(source, encoding="utf-8")
            return canary._probe_outlook_mcp(Path(d))

    def test_good(self):
        self.assertEqual(self.probe(GOOD), "ok")

    def test_any_sending_setting_turned_on_fails(self):
        for old, new in (("ONLY = True", "ONLY = False"), ("ENABLED = False", "ENABLED = True"), ("return False", "return True")):
            self.assertEqual(self.probe(GOOD.replace(old, new)), "outlook_mcp_r52_constants")

    def test_a_missing_setting_fails(self):
        self.assertEqual(self.probe(GOOD.replace("WA_HEALTH_SEND_ENABLED", "X")), "outlook_mcp_import:AttributeError")

    def test_a_helper_that_does_not_load_fails_and_says_why(self):
        self.assertEqual(self.probe("import no_such_module_here\n" + GOOD), "outlook_mcp_import:ModuleNotFoundError:no_such_module_here")
        self.assertEqual(self.probe("raise ValueError('private words')\n" + GOOD), "outlook_mcp_import:ValueError")
        self.assertEqual(self.probe("import os; os._exit(3)\n"), "outlook_mcp_import:exit_3")

    def test_what_the_helper_prints_never_counts_as_a_pass(self):
        sending_on = GOOD.replace("ENABLED = False", "ENABLED = True")
        for source, want in (
            ("import atexit\natexit.register(lambda: print('CANARY=ok'))\n" + sending_on, "outlook_mcp_r52_constants"),
            ("import os\nprint('CANARY=ok', flush=True)\nos._exit(3)\n", "outlook_mcp_import:exit_3"),
            ("import os\nprint('CANARY=private words', flush=True)\nos._exit(0)\n", "outlook_mcp_import:no_answer"),
            ("import os, atexit\natexit.register(lambda: os._exit(5))\n" + GOOD, "outlook_mcp_import:exit_5"),
            ("print('no line end', end='')\n" + GOOD, "ok"),
        ):
            self.assertEqual(self.probe(source), want)


if __name__ == "__main__":
    unittest.main()
