"""Exercise inventory export against a synthetic home."""
import csv
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class InventoryTest(unittest.TestCase):
    def test_toml_inventory_exports_only_names_and_flags(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            codex = home / ".codex" / "config.toml"
            codex.parent.mkdir()
            codex.write_text(
                '[plugins."demo@vendor"] # installed\n'
                'enabled = false # locally disabled\n'
                '[plugins."demo@vendor".mcp_servers.hidden]\n'
                'command = "synthetic-command"\n'
                '[mcp_servers."visible.name"] # dotted name, one key\n'
                'enabled = "synthetic-non-flag"\n'
                "description = '''\n"
                '[mcp_servers.fake]\n'
                "'''\n"
                '[mcp_servers."visible.name".env]\n'
                'VARIABLE = "synthetic-value"\n'
                '[marketplaces.demo]\n'
                'url = "https://example.invalid/synthetic-url"\n',
                encoding="utf-8",
            )
            grok = home / ".grok" / "config.toml"
            grok.parent.mkdir()
            grok.write_text(
                "[mcp_servers.example] # configured\nenabled = true # comment\n",
                encoding="utf-8",
            )
            output = home / "inventory.csv"
            command = [sys.executable, "-B", str(Path(__file__).with_name("build-plugin-inventory.py")), str(output)]
            env = {**os.environ, "USERPROFILE": folder}
            subprocess.run(command, env=env, check=True, capture_output=True)
            with output.open(newline="", encoding="utf-8") as result:
                rows = [row for row in csv.DictReader(result) if row["agent"] in {"Codex", "Grok CLI"}]
            self.assertEqual(
                [(r["agent"], r["name"], r["enabled"]) for r in rows],
                [
                    ("Codex", "demo@vendor", "false"),
                    ("Codex", "visible.name", "(not a flag)"),
                    ("Codex", "demo", "(default)"),
                    ("Grok CLI", "example", "true"),
                ],
            )
            self.assertNotIn("synthetic-", output.read_text(encoding="utf-8"))

            grok.write_text('invalid = ["synthetic-malformed"', encoding="utf-8")
            completed = subprocess.run(command, env=env, check=True, capture_output=True, text=True)
            self.assertIn("config.toml not parsed", output.read_text(encoding="utf-8"))
            self.assertNotIn("synthetic-malformed", output.read_text(encoding="utf-8") + completed.stderr)


if __name__ == "__main__":
    unittest.main()
