#!/usr/bin/env python3
"""Offline tests for shared-feature-deploy.py using isolated temp directories (v2)."""
from __future__ import annotations

import datetime
import importlib.util
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock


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
        # Copy real prompt-perfector v2 feature assets into isolated repo
        for rel in [
            "features/prompt-perfector/feature.json",
            "skills/prompt-perfector/SKILL.md",
            "hooks-src/prompt-perfector.mjs",
            "plugins/hermes/prompt-perfector/plugin.yaml",
            "plugins/hermes/prompt-perfector/__init__.py",
            "plugins/hermes/prompt-perfector/gate.json",
            "rules/prompt-perfector-gate.json",
            "rules/markdown/prompt-perfector-fallback.md",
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

        self.initial_profile_yaml = (
            "# Hermes profile config\n"
            "api_key: keep-profile-secret\n"
            "plugins:\n"
            "  enabled:\n"
            "    - accent-picker\n"
            "    - prompt-perfector\n"
            "    - zotero\n"
            "  auto_apply: true\n"
        )
        for prof in ("joshmail", "questions"):
            (self.home / f"AppData/Local/hermes/profiles/{prof}").mkdir(parents=True, exist_ok=True)
            (self.home / f"AppData/Local/hermes/profiles/{prof}/config.yaml").write_text(
                self.initial_profile_yaml, encoding="utf-8"
            )

        (self.home / ".copilot").mkdir(parents=True, exist_ok=True)
        self.initial_md = "<!-- BEGIN:josh-rules-core -->\ncore\n<!-- END:josh-rules-core -->\n"
        (self.home / ".copilot/copilot-instructions.md").write_text(self.initial_md, encoding="utf-8")
        self.gemini_with_forbidden = (
            self.initial_md
            + "\n<!-- BEGIN:prompt-perfector -->\nstale-v1-block\n<!-- END:prompt-perfector -->\n"
        )
        (self.home / ".gemini/GEMINI.md").write_text(self.gemini_with_forbidden, encoding="utf-8")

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

    def test_dry_run_apply_check_v2_fields_conflict_and_uninstall(self) -> None:
        # 1. Dry-run makes zero writes anywhere under temp root
        before_files = {
            p.relative_to(self.tmp): p.read_bytes()
            for p in self.tmp.rglob("*")
            if p.is_file()
        }
        before_dirs = {
            p.relative_to(self.tmp)
            for p in self.tmp.rglob("*")
            if p.is_dir()
        }
        self.assertEqual(self.mod.main(self._base_args("--dry-run")), 0)
        self.assertEqual(
            {p.relative_to(self.tmp): p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()},
            before_files,
        )
        self.assertEqual(
            {p.relative_to(self.tmp) for p in self.tmp.rglob("*") if p.is_dir()},
            before_dirs,
        )

        # 2. Apply deploys everything cleanly, enforces v2 rules, backs up, and writes valid claim
        self.assertEqual(self.mod.main(self._base_args("--apply")), 0)
        self.assertEqual(self.mod.main(self._base_args("--check")), 0)

        # Verify claim covers the 3 guarded files
        claims = list(self.claims_dir.glob("shared-feature-prompt-perfector-*.json"))
        self.assertEqual(len(claims), 1)
        claim_data = json.loads(claims[0].read_text(encoding="utf-8"))
        self.assertEqual(len(claim_data["paths"]), 3)

        # Verify main Hermes YAML preserved untouched lines and inserted alphabetically
        yaml_text = (self.home / "AppData/Local/hermes/config.yaml").read_text(encoding="utf-8")
        self.assertIn("api_key: keep-secret-comment", yaml_text)
        self.assertIn("    - accent-picker\n    - prompt-perfector\n    - zotero\n", yaml_text)

        # Verify disabled_hermes_profiles removed prompt-perfector from joshmail and questions
        for prof in ("joshmail", "questions"):
            prof_yaml = (self.home / f"AppData/Local/hermes/profiles/{prof}/config.yaml").read_text(encoding="utf-8")
            self.assertIn("api_key: keep-profile-secret", prof_yaml)
            self.assertNotIn("prompt-perfector", prof_yaml)

        # Verify markdown_blocks added fallback to Copilot and forbidden_markdown_blocks removed it from GEMINI.md
        self.assertIn("<!-- BEGIN:prompt-perfector -->", (self.home / ".copilot/copilot-instructions.md").read_text(encoding="utf-8"))
        gemini_after = (self.home / ".gemini/GEMINI.md").read_text(encoding="utf-8")
        self.assertIn("<!-- BEGIN:josh-rules-core -->", gemini_after)
        self.assertNotIn("<!-- BEGIN:prompt-perfector -->", gemini_after)

        # Verify gate.json parity copied to local + cloud mirror plugin targets
        canonical_gate = (self.repo / "rules/prompt-perfector-gate.json").read_bytes()
        self.assertEqual((self.repo / "plugins/hermes/prompt-perfector/gate.json").read_bytes(), canonical_gate)
        self.assertEqual((self.home / "AppData/Local/hermes/plugins/prompt-perfector/gate.json").read_bytes(), canonical_gate)
        self.assertEqual((self.home / "hermes-cloud-mirror/plugins/prompt-perfector/gate.json").read_bytes(), canonical_gate)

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

        # 4. v2 --check catches parity drift, forbidden markdown block, and re-enabled disabled profile
        plugin_gate = self.repo / "plugins/hermes/prompt-perfector/gate.json"
        plugin_gate.write_text('{"drifted": true}\n', encoding="utf-8")
        self.assertEqual(self.mod.main(self._base_args("--check")), 1)
        self.assertEqual(self.mod.main(self._base_args("--apply")), 0)
        self.assertEqual(plugin_gate.read_bytes(), canonical_gate)
        self.assertEqual((self.home / "AppData/Local/hermes/plugins/prompt-perfector/gate.json").read_bytes(), canonical_gate)
        self.assertEqual((self.home / "hermes-cloud-mirror/plugins/prompt-perfector/gate.json").read_bytes(), canonical_gate)
        self.assertEqual(self.mod.main(self._base_args("--check")), 0)

        (self.home / ".gemini/GEMINI.md").write_text(self.gemini_with_forbidden, encoding="utf-8")
        self.assertEqual(self.mod.main(self._base_args("--check")), 1)
        self.assertEqual(self.mod.main(self._base_args("--apply")), 0)
        self.assertEqual(self.mod.main(self._base_args("--check")), 0)

        (self.home / "AppData/Local/hermes/profiles/joshmail/config.yaml").write_text(
            self.initial_profile_yaml, encoding="utf-8"
        )
        self.assertEqual(self.mod.main(self._base_args("--check")), 1)
        self.assertEqual(self.mod.main(self._base_args("--apply")), 0)
        self.assertEqual(self.mod.main(self._base_args("--check")), 0)

        # 5. Conflict detection refuses unknown skill edits
        target_skill = self.home / ".claude/skills/prompt-perfector/SKILL.md"
        target_skill.write_text("externally modified\n", encoding="utf-8")
        self.assertEqual(self.mod.main(self._base_args("--apply")), 1)
        self.assertEqual(target_skill.read_text(encoding="utf-8"), "externally modified\n")

        # Restore known state with --force-overwrite
        self.assertEqual(self.mod.main(self._base_args("--apply", "--force-overwrite")), 0)
        self.assertEqual(self.mod.main(self._base_args("--check")), 0)

        # 6. Uninstall removes cleanly while preserving pre-existing state
        self.assertEqual(self.mod.main(self._base_args("--uninstall")), 0)
        self.assertEqual(self.mod.main(self._base_args("--check")), 1)
        self.assertFalse((self.home / ".grok/rules/prompt-perfector.md").exists())
        self.assertFalse((self.home / "AppData/Local/hermes/plugins/prompt-perfector").exists())
        self.assertEqual(
            (self.home / "AppData/Local/hermes/config.yaml").read_text(encoding="utf-8"),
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

    def test_supermemory_hook_copies_are_checked_and_deployed(self) -> None:
        """Gemini/Antigravity and Grok keep plain copies of hooks-src/supermemory_hook.py; --check must see drift."""
        src_root = Path(__file__).resolve().parent
        for rel in ("features/supermemory-hook/feature.json", "hooks-src/supermemory_hook.py"):
            dest = self.repo / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_root / rel, dest)
        canonical = (self.repo / "hooks-src/supermemory_hook.py").read_bytes()
        copies = [self.home / ".gemini/config/hooks/supermemory_hook.py", self.home / ".grok/hooks/supermemory_hook.py"]
        for c in copies:
            c.parent.mkdir(parents=True, exist_ok=True)
        copies[1].write_bytes(b"# old copy\n")
        args = lambda *extra: ["--feature", "supermemory-hook", "--repo-root", str(self.repo), "--home", str(self.home),
                               "--backup-root", str(self.backup_root), "--guards-file", str(self.guards_file),
                               "--claims-dir", str(self.claims_dir), *extra]
        self.assertEqual(self.mod.main(args("--check")), 1)
        self.assertFalse(copies[0].exists(), "--check must not create the missing copy")
        self.assertEqual(copies[1].read_bytes(), b"# old copy\n")
        with mock.patch.object(self.mod.os, "link", side_effect=OSError("link unavailable")):
            self.assertEqual(self.mod.main(args("--apply")), 1)
        self.assertFalse(copies[0].exists(), "a failed no-clobber install must never fall back to replace")
        self.assertEqual(copies[1].read_bytes(), b"# old copy\n")
        link = os.link

        def late_local_edit(src, dst):
            self.assertEqual(dst, copies[0])
            dst.write_bytes(b"# late local edit\r\n")
            link(src, dst)

        with mock.patch.object(self.mod.os, "link", side_effect=late_local_edit):
            self.assertEqual(self.mod.main(args("--apply")), 1)
        self.assertEqual(copies[0].read_bytes(), b"# late local edit\r\n")
        self.assertEqual(copies[1].read_bytes(), b"# old copy\n")
        self.assertEqual(list(copies[0].parent.glob(".sfd-*")), [])
        self.assertEqual(self.mod.main(args("--apply", "--force-overwrite")), 1)
        self.assertEqual(copies[0].read_bytes(), b"# late local edit\r\n")
        self.assertNotEqual(self.mod.main(args("--uninstall")), 0)
        self.assertEqual(copies[0].read_bytes(), b"# late local edit\r\n")
        self.assertEqual(copies[1].read_bytes(), b"# old copy\n")
        copies[0].unlink()
        self.assertEqual(self.mod.main(args("--apply")), 0)
        self.assertEqual([c.read_bytes() for c in copies], [canonical] * 2)
        with mock.patch.object(self.mod, "_atomic_write_bytes", side_effect=AssertionError("unexpected write")):
            self.assertEqual(self.mod.main(args("--apply")), 0)
        self.assertEqual(self.mod.main(args("--check")), 0)
        copies[1].write_bytes(b"# drifted\n")
        self.assertEqual(self.mod.main(args("--check")), 1)

    def test_feature_paths_must_name_a_child(self) -> None:
        with self.assertRaises(ValueError):
            self.mod._validate_rel(".")
        self.mod._validate_rel("profiles/prompt-perfector")

    def test_yaml_flow_and_indentless_lists(self) -> None:
        flow_empty = b"plugins:\n  enabled: [] # keep comment\n  disabled:\n    - spotify\n"
        added = self.mod._edit_hermes_config_yaml(flow_empty, "prompt-perfector", enable=True)
        self.assertEqual(
            added,
            b"plugins:\n  enabled: # keep comment\n    - prompt-perfector\n  disabled:\n    - spotify\n",
        )
        flow_nonempty = b"plugins:\n  enabled: [accent-picker, zotero]\n"
        added_ne = self.mod._edit_hermes_config_yaml(flow_nonempty, "prompt-perfector", enable=True)
        self.assertEqual(
            added_ne,
            b"plugins:\n  enabled:\n    - accent-picker\n    - prompt-perfector\n    - zotero\n",
        )
        removed_ne = self.mod._edit_hermes_config_yaml(flow_nonempty, "zotero", enable=False)
        self.assertEqual(removed_ne, b"plugins:\n  enabled: [accent-picker]\n")

        indentless = b"plugins:\n  enabled:\n  - zotero\n  disabled:\n  - spotify\n"
        added_ind = self.mod._edit_hermes_config_yaml(indentless, "prompt-perfector", enable=True)
        self.assertEqual(
            added_ind,
            b"plugins:\n  enabled:\n  - prompt-perfector\n  - zotero\n  disabled:\n  - spotify\n",
        )
        removed_ind = self.mod._edit_hermes_config_yaml(added_ind, "prompt-perfector", enable=False)
        self.assertEqual(removed_ind, indentless)

    def test_live_claim_merges_unexpired_paths_and_drops_expired(self) -> None:
        self.claims_dir.mkdir(parents=True, exist_ok=True)
        future = (datetime.datetime.now() + datetime.timedelta(hours=5)).isoformat(timespec="seconds")
        past = (datetime.datetime.now() - datetime.timedelta(hours=5)).isoformat(timespec="seconds")
        kept_path = self.home / ".codex/hooks.json"
        new_path = self.home / ".claude/settings.json"
        expired_path = self.home / ".gemini/GEMINI.md"

        (self.claims_dir / "shared-feature-prompt-perfector-20260101-000001.json").write_text(
            json.dumps({"expires": future, "paths": [str(kept_path)]}),
            encoding="utf-8",
        )
        (self.claims_dir / "shared-feature-prompt-perfector-20260101-000000.json").write_text(
            json.dumps({"expires": past, "paths": [str(expired_path)]}),
            encoding="utf-8",
        )
        claim_path = self.mod._write_live_claim(self.claims_dir, "prompt-perfector", "2.0.0", [new_path])
        claims = list(self.claims_dir.glob("shared-feature-prompt-perfector-*.json"))
        self.assertEqual(claims, [claim_path])
        data = json.loads(claim_path.read_text(encoding="utf-8"))
        low_paths = {p.lower() for p in data["paths"]}
        self.assertIn(self.mod._norm_win(kept_path).lower(), low_paths)
        self.assertIn(self.mod._norm_win(new_path).lower(), low_paths)
        self.assertNotIn(self.mod._norm_win(expired_path).lower(), low_paths)

    def test_uninstall_claims_guarded_dir_files_and_checks_safe_path(self) -> None:
        self.assertEqual(self.mod.main(self._base_args("--apply")), 0)
        guarded_plugin_file = self.home / "AppData/Local/hermes/plugins/prompt-perfector/__init__.py"
        guards = json.loads(self.guards_file.read_text(encoding="utf-8"))
        guards.append({"Path": str(guarded_plugin_file), "Mode": "file", "OnChange": "restore"})
        self.guards_file.write_text(json.dumps(guards, indent=2) + "\n", encoding="utf-8")

        real_safe_path = self.mod._safe_path

        def fake_safe_path(p: Path) -> None:
            if p.name == "prompt-perfector" and "plugins" in p.parts:
                raise ValueError(f"Reparse point or symlink refused: {p}")
            real_safe_path(p)

        with mock.patch.object(self.mod, "_safe_path", side_effect=fake_safe_path):
            with self.assertRaises(ValueError):
                self.mod.main(self._base_args("--uninstall"))
        self.assertTrue(guarded_plugin_file.exists())

        self.assertEqual(self.mod.main(self._base_args("--uninstall")), 0)
        self.assertFalse(guarded_plugin_file.exists())
        claims = list(self.claims_dir.glob("shared-feature-prompt-perfector-*.json"))
        self.assertEqual(len(claims), 1)
        claim_data = json.loads(claims[0].read_text(encoding="utf-8"))
        self.assertIn(
            self.mod._norm_win(guarded_plugin_file).lower(),
            {p.lower() for p in claim_data["paths"]},
        )


if __name__ == "__main__":
    unittest.main()
