#!/usr/bin/env python3
"""Isolated unit and concurrency tests for ledger/estate_ledger.py."""

from __future__ import annotations

import json
import os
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


def run_cli(*args: str, strict: bool = False) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "HARDSTOPS_STRICT"}
    if strict:
        env["HARDSTOPS_STRICT"] = "1"
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        cwd=REPO_ROOT,
        env=env,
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
        res = run_cli("check", "--ledger", str(REAL_JSONL))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["status"], "ok")
        self.assertGreaterEqual(data["entries"], 14)

    def test_parallel_adds_assign_unique_collision_free_ids(self) -> None:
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
            self.assertEqual(len(set(ids)), 4)
            for eid in ids:
                self.assertRegex(eid, r"^EE-20261209-153000[a-z0-9]{2}$")

    def test_event_ref_retries_share_one_id_without_merging_independent_work(self) -> None:
        with TemporaryDirectory() as tmp:
            jsonl = Path(tmp) / "estate-edits.jsonl"
            payload = sample_entry(summary="Update example module", files_touched=["example.mjs"])
            del payload["date_awst"]
            payload["event_ref"] = "fixture:work-1"

            def add(entry: dict) -> subprocess.CompletedProcess[str]:
                return run_cli("add", "--ledger", str(jsonl), "--no-render", "--json", json.dumps(entry))

            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(add, [payload] * 4))
            for result in results:
                self.assertEqual(result.returncode, 0, result.stderr)
            statuses = [json.loads(result.stdout) for result in results]
            self.assertCountEqual([item["action"] for item in statuses], ["appended"] + ["unchanged"] * 3)
            self.assertEqual(len({item["id"] for item in statuses}), 1)

            retry_json = {key: value for key, value in payload.items() if key != "event_ref"}
            retry = run_cli("add", "--ledger", str(jsonl), "--no-render",
                            "--json", json.dumps(retry_json), "--event-ref", payload["event_ref"])
            self.assertEqual(retry.returncode, 0, retry.stderr)
            self.assertEqual(json.loads(retry.stdout)["action"], "unchanged")

            first_row = json.loads(jsonl.read_text(encoding="utf-8"))
            conflicting = add({**payload, "summary": "Changed event payload"})
            self.assertEqual(conflicting.returncode, 1)
            self.assertIn("differing: summary", conflicting.stderr)
            first_id = first_row["id"]
            other_id = first_id[:-1] + ("b" if first_id.endswith("a") else "a")
            explicit_id = add({**payload, "id": other_id})
            self.assertEqual(explicit_id.returncode, 1)
            self.assertIn("event_ref already belongs", explicit_id.stderr)
            self.assertEqual(add({**payload, "event_ref": "fixture:work-2",
                                  "date_awst": first_row["date_awst"]}).returncode, 0)

            rows = [json.loads(line) for line in jsonl.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0], first_row)
            self.assertNotEqual(rows[0]["id"], rows[1]["id"])
            rows[1]["event_ref"] = rows[0]["event_ref"]
            jsonl.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            checked = run_cli("check", "--ledger", str(jsonl))
            self.assertEqual(checked.returncode, 1)
            self.assertIn("Duplicate event_ref", checked.stdout)

    def test_add_only_rejects_new_legacy_ids(self) -> None:
        with TemporaryDirectory() as tmp:
            jsonl = Path(tmp) / "estate-edits.jsonl"
            old = sample_entry("EE-20261209-01")
            baseline = json.dumps(old) + "\n"
            jsonl.write_text(baseline, encoding="utf-8")
            unchanged = run_cli("add", "--ledger", str(jsonl), "--no-render", "--json", json.dumps(old))
            self.assertEqual(unchanged.returncode, 0, unchanged.stderr)
            self.assertEqual(json.loads(unchanged.stdout)["action"], "unchanged")
            rejected = run_cli("add", "--ledger", str(jsonl), "--no-render",
                               "--json", json.dumps({**old, "id": "EE-20261209-02"}))
            self.assertEqual(rejected.returncode, 1)
            self.assertIn("New entries require", rejected.stderr)
            self.assertEqual(jsonl.read_text(encoding="utf-8"), baseline)

    def test_both_id_forms_valid_sorted_by_time_and_duplicates_fail(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "ledger"))
        import estate_ledger as el

        for eid in ("EE-20261209-01", "EE-20261214-130", "EE-20261214-153000ab"):
            self.assertTrue(el.ID_RE.fullmatch(eid), eid)
        for eid in ("EE-20261214-1", "EE-20261214-153000-ab", "EE-20261214-153000AB"):
            self.assertIsNone(el.ID_RE.fullmatch(eid), eid)
        ordered = sorted(
            ["EE-20261214-090000zz", "EE-20261214-130", "EE-20261214-080000aa", "EE-20261213-99"],
            key=el.id_sort_key,
        )
        self.assertEqual(ordered, ["EE-20261213-99", "EE-20261214-130", "EE-20261214-080000aa", "EE-20261214-090000zz"])
        nid = el.next_id([], "20261214", "101500")
        self.assertRegex(nid, r"^EE-20261214-101500[a-z0-9]{2}$")
        taken = [{"id": f"EE-20261214-101500{a}{b}"} for a in el.ID_ALPHABET for b in el.ID_ALPHABET]
        with self.assertRaises(RuntimeError):
            el.next_id(taken, "20261214", "101500")

        with TemporaryDirectory() as tmp:
            jsonl = Path(tmp) / "estate-edits.jsonl"
            # Out-of-order lines (as a union merge produces) are fine; a duplicate id is not.
            rows = [sample_entry("EE-20261214-153000ab"), sample_entry("EE-20261214-130"), sample_entry("EE-20261214-153000ab")]
            jsonl.write_text("\n".join(json.dumps(r) for r in rows[:2]) + "\n", encoding="utf-8")
            self.assertEqual(run_cli("check", "--ledger", str(jsonl)).returncode, 0)
            jsonl.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            res = run_cli("check", "--ledger", str(jsonl))
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Duplicate ledger id: EE-20261214-153000ab appears 2 times", res.stdout + res.stderr)

    def test_rejects_secrets_and_store_send_phi(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            jsonl = root / "estate-edits.jsonl"
            md = root / "ESTATE-EDITS-LEDGER.md"
            # Josh, 30 Dec 2026: the shared core filter rejects secrets and a real patient (a UMRN/MRN or Medicare
            # number next to a name). A lone card, bank, TFN, Medicare or passport number is held again (31 Dec 2026).
            # A bare UMRN or a WA Health address is refused only under strict.
            bad_cases = [
                "Added token ghp_1234567890abcdefghij1234567890",
                "Jane Citizen UMRN A1234567 follow-up note",
                "Jane Citizen Medicare 2123 45670 1 on file",
                "Medicare 2123 45670 1 on file",
            ]
            for summary in bad_cases:
                p = run_cli("add", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(sample_entry(summary=summary)))
                self.assertEqual(p.returncode, 1, f"Should reject: {summary}")
            strict_only = [
                "Patient UMRN: A1234567 follow-up note",
                "Sent to clinician@health.wa.gov.au",
            ]
            for summary in strict_only:
                p = run_cli("add", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(sample_entry(summary=summary)), strict=True)
                self.assertEqual(p.returncode, 1, f"Should reject under strict: {summary}")
            self.assertFalse(jsonl.exists())
            for i, summary in enumerate(strict_only):
                entry = sample_entry(entry_id=f"EE-20261219-13510{i}aa", summary=summary)
                p = run_cli("add", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(entry))
                self.assertEqual(p.returncode, 0, f"Should allow by default: {summary}\n{p.stdout}{p.stderr}")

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
            cover_entry = sample_entry("EE-20261209-153000ab", summary="Cover hook", files_touched=[".githooks/pre-push"])
            jsonl.write_text(jsonl.read_text(encoding="utf-8") + json.dumps(cover_entry) + "\n", encoding="utf-8")
            md.write_text(el.render_markdown([init_entry, cover_entry], None), encoding="utf-8")
            subprocess.run(["git", "add", ".githooks/pre-push", "ledger/estate-edits.jsonl", "ledger/ESTATE-EDITS-LEDGER.md"], cwd=repo, check=True, capture_output=True)

            ok, report = el.check_ledger(jsonl, md, diff_against="HEAD", repo_root=repo, rule_ledger_path=repo / "ledger" / "rule-ledger.jsonl")
            self.assertTrue(ok, report)

            # Edits to an existing legacy row do not turn its ID into a new ID.
            edited_history = {**init_entry, "summary": "Edited historical description"}
            rows = (edited_history, cover_entry)
            jsonl.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            ok, report = el.check_ledger(jsonl, None, diff_against="HEAD", changed_files=[], repo_root=repo)
            self.assertTrue(ok, report)

            # A second legacy ID is rejected even when coverage checks are disabled.
            legacy = sample_entry("EE-20261209-02", files_touched=["example.mjs"])
            with jsonl.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(legacy) + "\n")
            ok, report = el.check_ledger(jsonl, None, diff_against="HEAD", changed_files=[], repo_root=repo)
            self.assertFalse(ok, report)
            self.assertEqual(len(report["errors"]), 1, report)
            self.assertIn("New ledger id EE-20261209-02 uses legacy format", report["errors"][0])


if __name__ == "__main__":
    main()
