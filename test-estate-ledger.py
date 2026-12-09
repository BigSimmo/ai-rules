#!/usr/bin/env python3
"""Isolated unit and concurrency tests for ledger/estate_ledger.py."""

from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main

REPO_ROOT = Path(__file__).resolve().parent
SCRIPT = REPO_ROOT / "ledger" / "estate_ledger.py"
REAL_JSONL = REPO_ROOT / "ledger" / "estate-edits.jsonl"
REAL_MD = REPO_ROOT / "ledger" / "ESTATE-EDITS-LEDGER.md"


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        stdin=subprocess.DEVNULL,
    )


def sample_entry(
    entry_id: str | None = None,
    *,
    summary: str = "Update guard normalization",
    files_touched: list[str] | None = None,
    approval_ref: str = "chat:2026-12-09|josh",
) -> dict:
    doc = {
        "date_awst": "2026-12-09T15:30:00+08:00",
        "actor": "antigravity",
        "component_type": "hook",
        "task_ids": ["#13"],
        "machine": "pc",
        "summary": summary,
        "files_touched": files_touched or ["shared-guard-adapter.mjs"],
        "services_affected": ["antigravity-hooks"],
        "approval_ref": approval_ref,
        "e2e_verified": "node test-shared-guard-adapter.mjs -> PASS",
        "rollback_cmd": "git revert HEAD",
        "supersedes_id": None,
        "status": "applied",
    }
    if entry_id is not None:
        doc["id"] = entry_id
    return doc


class EstateLedgerTests(TestCase):
    def test_real_ledger_passes_check(self) -> None:
        res = run_cli("check", "--ledger", str(REAL_JSONL), "--md", str(REAL_MD))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["status"], "ok")
        self.assertGreaterEqual(data["entries"], 14)

    def test_parallel_adds_assign_unique_sequential_ids(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            jsonl = root / "estate-edits.jsonl"
            md = root / "ESTATE-EDITS-LEDGER.md"

            def worker(idx: int) -> subprocess.CompletedProcess[str]:
                payload = sample_entry(summary=f"Parallel edit {idx}", files_touched=[f"file_{idx}.mjs"])
                return run_cli("add", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(payload))

            with ThreadPoolExecutor(max_workers=4) as pool:
                procs = list(pool.map(worker, range(4)))
            for p in procs:
                self.assertEqual(p.returncode, 0, p.stderr)

            chk = run_cli("check", "--ledger", str(jsonl), "--md", str(md))
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
            lines = jsonl.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 4)
            ids = [json.loads(ln)["id"] for ln in lines]
            self.assertEqual(ids, ["EE-20261209-01", "EE-20261209-02", "EE-20261209-03", "EE-20261209-04"])

    def test_rejects_secrets_and_store_send_phi(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            jsonl = root / "estate-edits.jsonl"
            md = root / "ESTATE-EDITS-LEDGER.md"
            bad_cases = [
                "Added token ghp_1234567890abcdefghij1234567890",
                "Patient UMRN: A1234567 follow-up note",
                "Sent to clinician@health.wa.gov.au",
            ]
            for summary in bad_cases:
                p = run_cli("add", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(sample_entry(summary=summary)))
                self.assertEqual(p.returncode, 1, f"Should reject: {summary}")
            self.assertFalse(jsonl.exists())

    def test_changed_files_gate_requires_covering_entry(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            jsonl = root / "estate-edits.jsonl"
            md = root / "ESTATE-EDITS-LEDGER.md"
            add1 = run_cli("add", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(sample_entry(files_touched=["other.mjs"])))
            self.assertEqual(add1.returncode, 0, add1.stderr)

            fail_chk = run_cli("check", "--ledger", str(jsonl), "--md", str(md), "--changed-files", "shared-guard-adapter.mjs")
            self.assertEqual(fail_chk.returncode, 1)
            self.assertIn("shared-guard-adapter.mjs", json.loads(fail_chk.stdout)["uncovered_files"])

            add2 = run_cli(
                "add", "--ledger", str(jsonl), "--md", str(md), "--json",
                json.dumps(sample_entry(summary="Cover adapter", files_touched=["shared-guard-adapter.mjs"])),
            )
            self.assertEqual(add2.returncode, 0, add2.stderr)

            ok_chk = run_cli("check", "--ledger", str(jsonl), "--md", str(md), "--changed-files", "shared-guard-adapter.mjs")
            self.assertEqual(ok_chk.returncode, 0, ok_chk.stdout)

    def test_query_and_sync_dry_runs(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cloud_md = root / "cloud" / "ESTATE-EDITS-LEDGER.md"
            q = run_cli("query", "--ledger", str(REAL_JSONL), "--include-rule-ledger", "--component-type", "rule", "--json")
            self.assertEqual(q.returncode, 0, q.stderr)
            self.assertGreaterEqual(len(json.loads(q.stdout)), 8)

            sn = run_cli(
                "sync-notion", "--ledger", str(REAL_JSONL),
                "--notion-page", "11111111-2222-3333-4444-555555555555", "--dry-run",
            )
            self.assertEqual(sn.returncode, 0, sn.stderr)
            self.assertEqual(json.loads(sn.stdout)["status"], "dry_run")

            sc = run_cli("sync-cloud", "--ledger", str(REAL_JSONL), "--target", str(cloud_md))
            self.assertEqual(sc.returncode, 0, sc.stderr)
            self.assertTrue(cloud_md.is_file())
            self.assertIn("Generated by estate_ledger.py", cloud_md.read_text(encoding="utf-8"))

    def test_protected_dot_dirs_and_diff_failures_and_cli_flags(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            jsonl = root / "estate-edits.jsonl"
            md = root / "ESTATE-EDITS-LEDGER.md"
            # Top-level --ledger/--md before subcommand must not be overwritten by subparser defaults
            add1 = run_cli("--ledger", str(jsonl), "--md", str(md), "add", "--json", json.dumps(sample_entry(files_touched=[".githooks/pre-push"])))
            self.assertEqual(add1.returncode, 0, add1.stderr)
            self.assertTrue(jsonl.is_file())
            self.assertTrue(md.is_file())

            # Protected dotfile check must pass when covered, and fail when uncovered
            chk_cov = run_cli("--ledger", str(jsonl), "--md", str(md), "check", "--changed-files", ".githooks/pre-push")
            self.assertEqual(chk_cov.returncode, 0, chk_cov.stdout)
            chk_uncov = run_cli("--ledger", str(jsonl), "--md", str(md), "check", "--changed-files", ".github/workflows/root-budget.yml")
            self.assertEqual(chk_uncov.returncode, 1)
            self.assertIn(".github/workflows/root-budget.yml", json.loads(chk_uncov.stdout)["uncovered_files"])

            # Bad diff ref must fail closed rather than returning 0 with checked_files=0
            bad_diff = run_cli("--ledger", str(jsonl), "--md", str(md), "check", "--diff-against", "definitely-not-a-real-ref")
            self.assertEqual(bad_diff.returncode, 1)
            self.assertEqual(json.loads(bad_diff.stdout)["status"], "failed")

    def test_rejects_secret_in_dict_key_and_bracketed_list_items(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            jsonl = root / "estate-edits.jsonl"
            md = root / "ESTATE-EDITS-LEDGER.md"
            bad_key_entry = sample_entry()
            bad_key_entry["ghp_1234567890abcdefghij1234567890"] = "innocent"
            p1 = run_cli("add", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(bad_key_entry))
            self.assertEqual(p1.returncode, 1)

            bad_bracket = sample_entry(files_touched=["[shared-guard-adapter.mjs]"])
            p2 = run_cli("add", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(bad_bracket))
            self.assertEqual(p2.returncode, 1)

    def test_staged_ledger_addition_covers_staged_protected_edit(self) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
            ledger_dir = repo / "ledger"
            ledger_dir.mkdir()
            jsonl = ledger_dir / "estate-edits.jsonl"
            md = ledger_dir / "ESTATE-EDITS-LEDGER.md"
            hook_dir = repo / ".githooks"
            hook_dir.mkdir()
            hook_file = hook_dir / "pre-push"
            hook_file.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            init_entry = sample_entry("EE-20261209-01", summary="Init", files_touched=["other.mjs"])
            jsonl.write_text(json.dumps(init_entry) + "\n", encoding="utf-8")
            import sys as _sys
            _sys.path.insert(0, str(REPO_ROOT / "ledger"))
            import estate_ledger as el
            md.write_text(el.render_markdown([init_entry], None), encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

            # Stage protected edit and covering ledger entry without committing
            hook_file.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
            cover_entry = sample_entry("EE-20261209-02", summary="Cover hook", files_touched=[".githooks/pre-push"])
            jsonl.write_text(jsonl.read_text(encoding="utf-8") + json.dumps(cover_entry) + "\n", encoding="utf-8")
            md.write_text(el.render_markdown([init_entry, cover_entry], None), encoding="utf-8")
            subprocess.run(["git", "add", ".githooks/pre-push", "ledger/estate-edits.jsonl", "ledger/ESTATE-EDITS-LEDGER.md"], cwd=repo, check=True, capture_output=True)

            ok, report = el.check_ledger(jsonl, md, diff_against="HEAD", repo_root=repo, rule_ledger_path=repo / "ledger" / "rule-ledger.jsonl")
            self.assertTrue(ok, report)


if __name__ == "__main__":
    main()
