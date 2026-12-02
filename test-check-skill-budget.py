"""Offline parity fixtures; never read the operator's installed tools."""
import json
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
import unittest

budget = run_path(str(Path(__file__).with_name("check-skill-budget.py")))


class SkillBudgetParityTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.gemini = self.home / ".gemini/config"
        self.gemini.mkdir(parents=True)
        self.codex = self.home / ".codex"
        self.codex.mkdir()

    def test_antigravity_distinguishes_disabled_plugins_from_absent(self):
        (self.gemini / "config.json").write_text(
            json.dumps({"plugins": {"superpowers": False, "cloudflare": {"enabled": False}}}),
            encoding="utf-8",
        )
        _, ag = budget["measure_antigravity"](self.home, None)
        self.assertEqual(("disabled", "disabled (plugin)"), (ag["superpowers"], ag["cloudflare"]))
        _, codex = budget["measure_codex"](self.home)
        self.assertEqual("absent", codex["superpowers"])
        enabled_elsewhere = {"superpowers": "enabled", "cloudflare": "absent", "supermemory": "absent"}
        warnings = budget["compute_parity_mismatches"]({"antigravity": ag, "other": enabled_elsewhere})
        self.assertTrue(any(w["plugin"] == "superpowers" for w in warnings))

    def test_antigravity_mcp_object_does_not_prove_activation(self):
        config = self.gemini / "mcp_config.json"
        for entry, expected in [
            ({"disabled": True}, "disabled"),
            ({"enabled": False}, "disabled"),
            (False, "disabled"),
            ({"enabled": True}, "unverified"),
            ({}, "unverified"),
        ]:
            with self.subTest(entry=entry):
                config.write_text(json.dumps({"mcpServers": {"supermemory": entry}}), encoding="utf-8")
                _, parity = budget["measure_antigravity"](self.home, None)
                self.assertEqual(expected, parity["supermemory"].split()[0])

    def test_codex_legacy_files_do_not_prove_activation(self):
        _, parity = budget["measure_codex"](self.home)
        self.assertEqual("absent", parity["supermemory"])
        (self.codex / "supermemory").mkdir()
        _, parity = budget["measure_codex"](self.home)
        self.assertEqual("unverified (local files only)", parity["supermemory"])

    def test_codex_registration_is_not_runtime_proof(self):
        path = self.codex / "config.toml"
        for document, expected in [
            ('[plugins."supermemory@test"]\nenabled = false\n', "disabled"),
            ('[plugins."supermemory@test"]\nenabled = true\n', "unverified"),
            ('[mcp_servers.supermemory]\nenabled = true\n', "unverified"),
            ('[mcp_servers.unrelated]\nenabled = true\n', "absent"),
            ('[invalid\n', "unverified"),
        ]:
            with self.subTest(document=document):
                path.write_text(document, encoding="utf-8")
                _, parity = budget["measure_codex"](self.home)
                self.assertEqual(expected, parity["supermemory"].split()[0])

    def test_antigravity_mcp_and_hooks_prove_activation(self):
        (self.gemini / "mcp_config.json").write_text(
            json.dumps({"mcpServers": {"supermemory": {"command": "npx"}}}),
            encoding="utf-8",
        )
        hooks_dir = self.gemini / "hooks"
        hooks_dir.mkdir(parents=True)
        hook_script = hooks_dir / "supermemory_hook.py"
        hook_script.write_text("# stub\n", encoding="utf-8")
        (self.gemini / "hooks.json").write_text(
            json.dumps(
                {
                    "supermemory": {
                        "SessionStart": [{"type": "command", "command": f"python {hook_script} SessionStart"}],
                        "PreInvocation": [{"type": "command", "command": f"python {hook_script} PreInvocation"}],
                        "Stop": [{"type": "command", "command": f"python {hook_script} Stop"}],
                    }
                }
            ),
            encoding="utf-8",
        )
        _, parity = budget["measure_antigravity"](self.home, None)
        self.assertEqual("enabled (MCP + hooks)", parity["supermemory"])

    def test_codex_mcp_and_hooks_prove_activation_unless_disabled(self):
        sm_dir = self.codex / "supermemory"
        sm_dir.mkdir()
        for name in ("session-start.js", "recall.js", "flush.js"):
            (sm_dir / name).write_text("// stub\n", encoding="utf-8")
        hooks_path = self.codex / "hooks.json"
        hooks_path.write_text(
            json.dumps(
                {
                    "hooks": {
                        "SessionStart": [{"hooks": [{"type": "command", "command": "node session-start.js"}]}],
                        "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "node recall.js"}]}],
                        "Stop": [{"hooks": [{"type": "command", "command": "node flush.js"}]}],
                    }
                }
            ),
            encoding="utf-8",
        )
        toml_path = self.codex / "config.toml"
        toml_path.write_text('[mcp_servers.supermemory]\ncommand = "node"\n', encoding="utf-8")
        _, parity = budget["measure_codex"](self.home)
        self.assertEqual("enabled (MCP + hooks)", parity["supermemory"])

        toml_path.write_text(
            f'[mcp_servers.supermemory]\ncommand = "node"\n'
            f'[hooks.state."{str(hooks_path).replace(chr(92), "/")}:stop:0:0"]\n'
            f'enabled = false\n',
            encoding="utf-8",
        )
        _, parity_disabled = budget["measure_codex"](self.home)
        self.assertEqual("unverified", parity_disabled["supermemory"].split()[0])

    def test_codex_excludes_disabled_shared_skills(self):
        codex_skill = self.codex / "skills/remember"
        agents_skill = self.home / ".agents/skills/remember"
        codex_skill.mkdir(parents=True)
        agents_skill.mkdir(parents=True)
        (codex_skill / "SKILL.md").write_text("---\nname: remember\ndescription: Codex override.\n---\n", encoding="utf-8")
        shared_md = agents_skill / "SKILL.md"
        shared_md.write_text("---\nname: remember\ndescription: Shared remember.\n---\n", encoding="utf-8")
        (self.codex / "config.toml").write_text(
            f"[[skills.config]]\npath = '{shared_md}'\nenabled = false\n",
            encoding="utf-8",
        )
        report, _ = budget["measure_codex"](self.home)
        self.assertEqual([], report["shared_agents_overlaps"])
        self.assertEqual(0, report["breakdown"]["shared_agents_skills"]["count"])


if __name__ == "__main__":
    unittest.main()
