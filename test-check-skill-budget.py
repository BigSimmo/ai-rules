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

    def test_antigravity_hook_name_alone_does_not_prove_activation(self):
        (self.gemini / "mcp_config.json").write_text(
            json.dumps({"mcpServers": {"supermemory": {"command": "npx"}}}), encoding="utf-8"
        )
        hooks_dir = self.gemini / "hooks"
        hooks_dir.mkdir(parents=True)
        hook_script = hooks_dir / "supermemory_hook.py"
        hook_script.write_text("# stub\n", encoding="utf-8")
        real = {"type": "command", "command": f"python {hook_script} Go"}
        for label, fake in (
            ("echo argument", {"type": "command", "command": f"echo {hook_script}"}),
            ("description only", {"type": "command", "command": "python other_hook.py", "description": "supermemory_hook.py"}),
            ("matcher only", {"matcher": "supermemory_hook.py", "type": "command", "command": "true"}),
            ("disabled", {"type": "command", "command": f"python {hook_script} Go", "disabled": True}),
            ("other script", {"type": "command", "command": f"python other.py {hook_script}"}),
            ("not a command hook", {"type": "http", "command": f"python {hook_script}"}),
            ("path in a string", f"python {hook_script}"),
        ):
            for events in (
                {"SessionStart": [fake], "PreInvocation": [real], "Stop": [real]},
                {"SessionStart": [real], "PreInvocation": [fake], "Stop": [real]},
                {"SessionStart": [real], "PreInvocation": [real], "Stop": [fake]},
            ):
                (self.gemini / "hooks.json").write_text(json.dumps({"supermemory": events}), encoding="utf-8")
                _, parity = budget["measure_antigravity"](self.home, None)
                self.assertTrue(parity["supermemory"].startswith("unverified"), f"{label}: {parity['supermemory']}")
        nested = {"hooks": [{"type": "command", "command": f"py -3 {hook_script} Go"}]}
        (self.gemini / "hooks.json").write_text(
            json.dumps({"supermemory": {"SessionStart": [nested], "PreInvocation": [real], "Stop": [real]}}), encoding="utf-8"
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

    def test_antigravity_ignores_vendor_builtin_only_duplicates_but_catches_user_collisions(self):
        builtin_a = self.home / ".gemini/antigravity/builtin/skills/native_swarm"
        builtin_b = self.home / ".gemini/antigravity/builtin/skills/native_swarm_coordination"
        builtin_a.mkdir(parents=True)
        builtin_b.mkdir(parents=True)
        (builtin_a / "SKILL.md").write_text("---\nname: swarm\ndescription: Builtin A.\n---\n", encoding="utf-8")
        (builtin_b / "SKILL.md").write_text("---\nname: swarm\ndescription: Builtin B.\n---\n", encoding="utf-8")

        report, _ = budget["measure_antigravity"](self.home, None)
        self.assertEqual({}, report["internal_duplicates"])
        self.assertIn("swarm", report["builtin_duplicates"])

        user_swarm = self.home / ".gemini/config/skills/my-swarm"
        user_swarm.mkdir(parents=True)
        (user_swarm / "SKILL.md").write_text("---\nname: swarm\ndescription: User collision.\n---\n", encoding="utf-8")
        report_collide, _ = budget["measure_antigravity"](self.home, None)
        self.assertIn("swarm", report_collide["internal_duplicates"])

        user_a = self.home / ".gemini/config/skills/dup-a"
        user_b = self.home / ".gemini/config/skills/dup-b"
        user_a.mkdir(parents=True)
        user_b.mkdir(parents=True)
        (user_a / "SKILL.md").write_text("---\nname: dup\ndescription: A.\n---\n", encoding="utf-8")
        (user_b / "SKILL.md").write_text("---\nname: dup\ndescription: B.\n---\n", encoding="utf-8")
        report_user_dup, _ = budget["measure_antigravity"](self.home, None)
        self.assertIn("dup", report_user_dup["internal_duplicates"])


if __name__ == "__main__":
    unittest.main()
