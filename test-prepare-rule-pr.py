"""Unit tests for prepare-rule-pr.py (isolated temp repo + sandboxed home; never touches live HOME)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent


def load_helper():
    spec = importlib.util.spec_from_file_location("prepare_rule_pr", REPO_ROOT / "prepare-rule-pr.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )


class PrepareRulePrTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mod = load_helper()
        self.td = tempfile.TemporaryDirectory()
        self.base = Path(self.td.name)
        self.repo = self.base / "ai-rules"
        self.repo.mkdir()

        # Copy minimal tracked tooling and current rule files into an isolated git repo
        files_to_copy = [
            "check-rules-approval.py",
            "test-rules-approval.py",
            "sync.sh",
            "sync_delivery.py",
            "test-sync-delivery.py",
            "sync-contract.json",
            "skills-contract.json",
            "check-root-budget.py",
            "refresh-manifest.py",
            "generate-public-rules.py",
            "repository_rule_targets.py",
            "inspect-rule-context.py",
            "rule_ledger.py",
            "adapter-manifest.json",
            "global-rules.md",
            "core.md",
            "working-rules.md",
            "curated-supermemory-saving.md",
            "claude-core-import.md",
            "codex-subagent-rule.md",
            "codex-subagent-allocation.md",
            "hermes-profile.md",
            "cursor-user-rules.txt",
            "public/shared-working-rules.md",
            "public/shared-context-and-memory.md",
            "ledger/rule-ledger.jsonl",
            "ledger/RULES-LEDGER.md",
            "test-agent-setup-e2e.mjs",
        ]
        for rel in files_to_copy:
            src = REPO_ROOT / rel
            dst = self.repo / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        shutil.copytree(REPO_ROOT / "skills", self.repo / "skills")

        _git(self.repo, "init", "-q")
        _git(self.repo, "config", "user.email", "test@example.invalid")
        _git(self.repo, "config", "user.name", "Test")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-q", "-m", "baseline")
        _git(self.repo, "branch", "-M", "main")
        _git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")

        # Create a marked sandbox home with all sync-contract.json targets
        self.sandbox = self.base / "sandbox-home"
        self.sandbox.mkdir()
        (self.sandbox / ".rules-sandbox-home").write_text("sandbox\n", encoding="utf-8")
        sync_mod = importlib.util.spec_from_file_location("sync_delivery_t", self.repo / "sync_delivery.py")
        assert sync_mod and sync_mod.loader
        sd = importlib.util.module_from_spec(sync_mod)
        sync_mod.loader.exec_module(sd)
        for row in sd.contract(self.repo)["blocks"]:
            target = self.sandbox / row["target"]
            target.parent.mkdir(parents=True, exist_ok=True)
            src_bytes = (self.repo / row["source"]).read_bytes()
            prev = target.read_bytes() if target.exists() else b""
            target.write_bytes(
                prev
                + sd.marker(row["name"], row["source"])
                + b"\n"
                + sd.normal(src_bytes)
                + b"\n"
                + f"<!-- END:{row['name']} -->\n".encode("utf-8")
            )

    def tearDown(self) -> None:
        self.td.cleanup()

    def test_check_only_succeeds_without_mutations(self) -> None:
        before_manifest = (self.repo / "adapter-manifest.json").read_bytes()
        before_ledger = (self.repo / "ledger/rule-ledger.jsonl").read_bytes()
        rc = self.mod.main([
            "--repo-root", str(self.repo),
            "--sandbox-home", str(self.sandbox),
            "--check-only",
        ])
        self.assertEqual(rc, 0)
        self.assertEqual((self.repo / "adapter-manifest.json").read_bytes(), before_manifest)
        self.assertEqual((self.repo / "ledger/rule-ledger.jsonl").read_bytes(), before_ledger)

    def test_refuses_lane2_guard_modification_unless_allow_guard_check(self) -> None:
        (self.repo / "hardstops.mjs").write_text("// modified guard\n", encoding="utf-8")
        rc_blocked = self.mod.main(["--repo-root", str(self.repo), "--check-only"])
        self.assertEqual(rc_blocked, 2)

        rc_allowed = self.mod.main([
            "--repo-root", str(self.repo),
            "--check-only",
            "--allow-guard-check",
        ])
        self.assertEqual(rc_allowed, 0)

    def test_rule_edit_updates_derived_manifest_sandbox_and_ledger(self) -> None:
        gr_path = self.repo / "global-rules.md"
        text = gr_path.read_text(encoding="utf-8")
        marker = "<!-- END:global-rules-core -->"
        self.assertIn(marker, text)
        gr_path.write_text(
            text.replace(marker, "- Synthetic rule-text PR test line.\n" + marker, 1),
            encoding="utf-8",
        )

        rc = self.mod.main([
            "--repo-root", str(self.repo),
            "--sandbox-home", str(self.sandbox),
            "--reviewed", "Add synthetic rule-text PR test line",
            "--ledger-id", "2026-12-09-synthetic-rule-pr-test",
            "--ledger-category", "rules-rollout",
            "--ledger-summary", "Synthetic rule-text PR test entry.",
            "--ledger-surface", "Test harness",
        ])
        self.assertEqual(rc, 0)

        # core.md, sandbox target, manifest, and ledger were all updated cleanly
        self.assertIn("Synthetic rule-text PR test line.", (self.repo / "core.md").read_text(encoding="utf-8"))
        self.assertIn("Synthetic rule-text PR test line.", (self.sandbox / ".codex/agents.md").read_text(encoding="utf-8"))
        manifest = json.loads((self.repo / "adapter-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["last_manifest_refresh"]["reviewed"], "Add synthetic rule-text PR test line")
        ledger_lines = (self.repo / "ledger/rule-ledger.jsonl").read_text(encoding="utf-8").splitlines()
        last_entry = json.loads(ledger_lines[-1])
        self.assertEqual(last_entry["id"], "2026-12-09-synthetic-rule-pr-test")
        self.assertIn("global-rules.md", last_entry["files_changed"])

        # Follow-up --check-only passes cleanly
        rc_check = self.mod.main([
            "--repo-root", str(self.repo),
            "--sandbox-home", str(self.sandbox),
            "--check-only",
        ])
        self.assertEqual(rc_check, 0)

    def test_requires_reviewed_for_write_mode_and_rejects_ledger_id_in_check_only(self) -> None:
        self.assertEqual(self.mod.main(["--repo-root", str(self.repo)]), 2)
        self.assertEqual(
            self.mod.main(["--repo-root", str(self.repo), "--check-only", "--ledger-id", "x"]),
            2,
        )


if __name__ == "__main__":
    unittest.main()
