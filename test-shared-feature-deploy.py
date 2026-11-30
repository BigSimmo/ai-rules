#!/usr/bin/env python3
"""Offline tests for shared-feature-deploy.py using isolated temp directories."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest


def load_deployer():
    path = Path(__file__).resolve().parent / "shared-feature-deploy.py"
    spec = importlib.util.spec_from_file_location("shared_feature_deploy", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


class SharedFeatureDeployTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mod = load_deployer()
        self.tmp = Path(tempfile.mkdtemp(prefix="sfd-test-"))
        self.repo = self.tmp / "ai-rules"
        self.home = self.tmp / "home"
        self.backup_root = self.tmp / "backups"
        self.claims_dir = self.tmp / "claims"
        self.guards_file = self.tmp / "guards.json"

        src_root = Path(__file__).resolve().parent
        # Copy real prompt-perfector feature assets into isolated repo
        for rel in [
            "features/prompt-perfector/feature.json",
            "skills/prompt-perfector/SKILL.md",
            "hooks-src/prompt-perfector.mjs",
            "plugins/hermes/prompt-perfector/plugin.yaml",
            "plugins/hermes/prompt-perfector/__init__.py",
            "rules/grok/prompt-perfector.md",
            "rules/markdown/prompt-perfector-block.md",
        ]:
            dest = self.repo / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_root / rel, dest)

        (self.repo / "skills-contract.json").write_text(
            json.dumps({"version": 1, "skills": []}, indent=2) + "\n", encoding="utf-8"
        )
        (self.repo / "skills-delivery-state.json").write_text("{}\n", encoding="utf-8")

        # Seed existing host configs
        (self.home / ".gemini/config").mkdir(parents=True, exist_ok=True)
        (self.home / ".gemini/config/hooks.json").write_text(
            json.dumps({"supermemory": {"PreInvocation": [{"type": "command", "command": "existing-sm", "timeout": 10}]}}, indent=2) + "\n",
            encoding="utf-8",
        )
        (self.home / ".codex").mkdir(parents=True, exist_ok=True)
        (self.home / ".codex/hooks.json").write_text(
            json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "existing-codex", "timeout": 15}]}]}}, indent=2) + "\n",
            encoding="utf-8",
        )
        (self.home / ".claude").mkdir(parents=True, exist_ok=True)
        (self.home / ".claude/settings.json").write_text(
            json.dumps({"permissions": {"defaultMode": "auto"}, "hooks": {"PreToolUse": [{"matcher": "*", "hooks": []}]}}, indent=2) + "\n",
            encoding="utf-8",
        )
        (self.home / "AppData/Local/hermes").mkdir(parents=True, exist_ok=True)
        self.initial_yaml = (
            "# Hermes config\n"
            "api_key: keep-secret-comment\n"
            "plugins:\n"
            "  enabled:\n"
            "    - accent-picker\n"
            "    - zotero\n"
            "  disabled:\n"
            "    - spotify\n"
            "  auto_apply: true\n"
        )
        (self.home / "AppData/Local/hermes/config.yaml").write_text(self.initial_yaml, encoding="utf-8")

        for prof in ("joshmail", "questions"):
            (self.home / f"AppData/Local/hermes/profiles/{prof}").mkdir(parents=True, exist_ok=True)
            (self.home / f"AppData/Local/hermes/profiles/{prof}/config.yaml").write_text(self.initial_yaml, encoding="utf-8")

        (self.home / ".copilot").mkdir(parents=True, exist_ok=True)
        self.initial_md = "<!-- BEGIN:josh-rules-core -->\ncore\n<!-- END:josh-rules-core -->\n"
        (self.home / ".copilot/copilot-instructions.md").write_text(self.initial_md, encoding="utf-8")
        (self.home / ".gemini/GEMINI.md").write_text(self.initial_md, encoding="utf-8")

        guards = [
            {"Path": str(self.home / ".gemini/config/hooks.json"), "Mode": "file", "OnChange": "alert"},
            {"Path": str(self.home / ".codex/hooks.json"), "Mode": "file", "OnChange": "restore"},
            {"Path": str(self.home / ".claude/settings.json"), "Mode": "json", "OnChange": "restore", "Select": ["permissions", "hooks"]},
        ]
        self.guards_file.write_text(json.dumps(guards, indent=2) + "\n", encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _base_args(self, *extra: str) -> list[str]:
        return [
            "--feature",
            "prompt-perfector",
            "--repo-root",
            str(self.repo),
            "--home",
            str(self.home),
            "--backup-root",
            str(self.backup_root),
            "--guards-file",
            str(self.guards_file),
            "--claims-dir",
            str(self.claims_dir),
            *extra,
        ]

    def test_dry_run_apply_check_idempotent_conflict_and_uninstall(self) -> None:
        # 1. Dry-run makes zero writes
        self.assertEqual(self.mod.main(self._base_args("--dry-run")), 0)
        self.assertFalse((self.home / ".grok/rules/prompt-perfector.md").exists())
        self.assertEqual(list(self.claims_dir.glob("*.json")) if self.claims_dir.exists() else [], [])

        # 2. Apply deploys everything cleanly, backs up, and writes valid claim
        self.assertEqual(self.mod.main(self._base_args("--apply")), 0)
        self.assertEqual(self.mod.main(self._base_args("--check")), 0)

        # Verify claim covers the 3 guarded files
        claims = list(self.claims_dir.glob("shared-feature-prompt-perfector-*.json"))
        self.assertEqual(len(claims), 1)
        claim_data = json.loads(claims[0].read_text(encoding="utf-8"))
        self.assertEqual(len(claim_data["paths"]), 3)

        # Verify YAML preserved untouched lines and inserted alphabetically
        yaml_text = (self.home / "AppData/Local/hermes/config.yaml").read_text(encoding="utf-8")
        self.assertIn("api_key: keep-secret-comment", yaml_text)
        self.assertIn("    - accent-picker\n    - prompt-perfector\n    - zotero\n", yaml_text)
        jm_yaml = (self.home / "AppData/Local/hermes/profiles/joshmail/config.yaml").read_text(encoding="utf-8")
        self.assertIn("    - prompt-perfector\n", jm_yaml)
        self.assertIn("<!-- BEGIN:prompt-perfector -->", (self.home / ".copilot/copilot-instructions.md").read_text(encoding="utf-8"))
        self.assertIn("<!-- BEGIN:prompt-perfector -->", (self.home / ".gemini/GEMINI.md").read_text(encoding="utf-8"))

        # Verify existing hooks preserved alongside new hook
        agy_hooks = json.loads((self.home / ".gemini/config/hooks.json").read_text(encoding="utf-8"))
        self.assertIn("supermemory", agy_hooks)
        self.assertIn("prompt-perfector", agy_hooks)

        codex_hooks = json.loads((self.home / ".codex/hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(len(codex_hooks["hooks"]["UserPromptSubmit"]), 2)

        claude_cfg = json.loads((self.home / ".claude/settings.json").read_text(encoding="utf-8"))
        self.assertEqual(claude_cfg["permissions"]["defaultMode"], "auto")
        self.assertEqual(len(claude_cfg["hooks"]["UserPromptSubmit"]), 1)

        # 3. Re-running --apply is strictly idempotent
        self.assertEqual(self.mod.main(self._base_args("--apply")), 0)
        codex_hooks_2 = json.loads((self.home / ".codex/hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(len(codex_hooks_2["hooks"]["UserPromptSubmit"]), 2)

        # 4. Conflict detection refuses unknown skill edits
        target_skill = self.home / ".claude/skills/prompt-perfector/SKILL.md"
        target_skill.write_text("externally modified\n", encoding="utf-8")
        self.assertEqual(self.mod.main(self._base_args("--apply")), 1)
        self.assertEqual(target_skill.read_text(encoding="utf-8"), "externally modified\n")

        # Restore known state with --force-overwrite
        self.assertEqual(self.mod.main(self._base_args("--apply", "--force-overwrite")), 0)
        self.assertEqual(self.mod.main(self._base_args("--check")), 0)

        # 5. Uninstall removes cleanly while preserving pre-existing state
        self.assertEqual(self.mod.main(self._base_args("--uninstall")), 0)
        self.assertEqual(self.mod.main(self._base_args("--check")), 1)
        self.assertFalse((self.home / ".grok/rules/prompt-perfector.md").exists())
        self.assertFalse((self.home / "AppData/Local/hermes/plugins/prompt-perfector").exists())
        self.assertEqual(
            (self.home / "AppData/Local/hermes/config.yaml").read_text(encoding="utf-8"),
            self.initial_yaml,
        )
        self.assertEqual(
            (self.home / "AppData/Local/hermes/profiles/joshmail/config.yaml").read_text(encoding="utf-8"),
            self.initial_yaml,
        )
        self.assertEqual(
            (self.home / ".copilot/copilot-instructions.md").read_text(encoding="utf-8"),
            self.initial_md,
        )
        self.assertEqual(
            (self.home / ".gemini/GEMINI.md").read_text(encoding="utf-8"),
            self.initial_md,
        )
        codex_after = json.loads((self.home / ".codex/hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(len(codex_after["hooks"]["UserPromptSubmit"]), 1)


if __name__ == "__main__":
    unittest.main()
