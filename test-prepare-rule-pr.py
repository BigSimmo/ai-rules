"""Unit tests for prepare-rule-pr.py (isolated temp repo + sandboxed home; never touches live HOME)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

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
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )


class PrepareRulePrVerificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mod = load_helper()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        _git(self.repo, "init", "-q")
        _git(self.repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
             "commit", "-q", "--allow-empty", "-m", "baseline")

    def check(self, *args):
        return self.mod.run_workflow(self.mod.build_parser().parse_args([
            "--repo-root", str(self.repo), "--check-only", *args,
        ]))

    def test_missing_comparison_base_fails_before_approval(self) -> None:
        with patch.object(self.mod, "load_approval_module") as approval:
            result, rc = self.check("--allow-guard-check")
        self.assertNotEqual(rc, 0)
        self.assertIn("origin/main", result["error"])
        approval.assert_not_called()

    def test_failed_comparison_diff_fails_before_approval(self) -> None:
        # A blob resolves as a ref, but cannot be used as the comparison commit.
        blob = _git(self.repo, "hash-object", "-w", "--stdin").stdout.strip()
        with patch.object(self.mod, "load_approval_module") as approval:
            result, rc = self.check("--base-ref", blob)
        self.assertNotEqual(rc, 0)
        self.assertIn("diff", result["error"])
        approval.assert_not_called()

    def test_check_only_rejects_stale_manifest_without_writing(self) -> None:
        for name in ("refresh-manifest.py", "repository_rule_targets.py", "generate-public-rules.py",
                     "global-rules.md", "core.md", "working-rules.md"):
            shutil.copyfile(REPO_ROOT / name, self.repo / name)
        manifest_path = self.repo / "adapter-manifest.json"
        manifest = json.loads((REPO_ROOT / manifest_path.name).read_text(encoding="utf-8"))
        manifest["tracked_files"] = [{
            "path": r"C:\Users\joshs\ai-rules\core.md",
            "sha256": hashlib.sha256((self.repo / "core.md").read_bytes()).hexdigest(),
        }, {"path": r"C:\Users\joshs\.codex\AGENTS.md", "sha256": "not-a-checkout-hash"}]
        run_step = self.mod.run_step

        def refresh_only(name, argv, **kwargs):
            if name == "refresh-manifest":
                return run_step(name, argv, **kwargs)
            return {"name": name, "returncode": 0}

        with patch.object(self.mod, "load_approval_module") as approval, \
                patch.object(self.mod, "run_step", side_effect=refresh_only), \
                patch.object(self.mod, "discover_changed_files", return_value=[]):
            approval.return_value.changes_needing_approval.return_value = ([], [])
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            clean = manifest_path.read_bytes()
            self.assertEqual(self.check()[1], 0)
            self.assertEqual(manifest_path.read_bytes(), clean)
            for container, key, label in (
                (manifest["source_master"], "core_sha256", "source_master.core_sha256"),
                (manifest["tracked_files"][0], "sha256", "core.md"),
            ):
                with self.subTest(label=label):
                    old = container[key]
                    container[key] = "0" * 64
                    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                    before = manifest_path.read_bytes()
                    result, rc = self.check()
                    self.assertNotEqual(rc, 0)
                    self.assertIn("manifest", result["error"])
                    self.assertIn(label, result["steps"][-1]["stdout"])
                    self.assertEqual(manifest_path.read_bytes(), before)
                    container[key] = old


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
            "hard-lines.md",
            "core.md",
            "working-rules.md",
            "rules-index.md",
            "curated-supermemory-saving.md",
            "claude-core-import.md",
            "clinical-rag-agent-keys.md",
            "core-facts.md",
            "codex-subagent-rule.md",
            "codex-subagent-allocation.md",
            "chat-preferences.md",
            "hermes-profile.md",
            "AGENT-CONTRACT.md",
            "cursor-user-rules.txt",
            "public/shared-working-rules.md",
            "public/shared-context-and-memory.md",
            "ledger/rule-ledger.jsonl",
            "ledger/RULES-LEDGER.md",
            "test-agent-setup-e2e.mjs",
            "tools/instruction-review/managed_sections.py",
        ]
        for rel in files_to_copy:
            src = REPO_ROOT / rel
            dst = self.repo / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        # The fixture is not a complete checkout or an installed home. Register only its
        # three fixture rule files; preserve the pinned source/projection expectations.
        manifest_path = self.repo / "adapter-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["tracked_files"] = [
            {"path": rel, "sha256": manifest["source_master"][key]}
            for rel, key in (("global-rules.md", "sha256"), ("core.md", "core_sha256"),
                             ("working-rules.md", "detail_sha256"))
        ]
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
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
        for sk in json.loads((self.repo / "skills-contract.json").read_text(encoding="utf-8")).get("skills", []):
            if sk.get("install_if_missing"):
                src_bytes = (self.repo / sk["source"]).read_bytes()
                for rel in sk.get("targets", []):
                    t = self.sandbox / rel
                    t.parent.mkdir(parents=True, exist_ok=True)
                    t.write_bytes(sd.normal(src_bytes) + b"\n")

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
        self.assertIn("Synthetic rule-text PR test line.", (self.sandbox / ".codex/AGENTS.md").read_text(encoding="utf-8"))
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
