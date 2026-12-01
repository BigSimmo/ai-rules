#!/usr/bin/env python3
"""Isolated unit tests for rule_ledger.py."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main

REPO_ROOT = Path(__file__).resolve().parent
LEDGER_SCRIPT = REPO_ROOT / "rule_ledger.py"
REAL_JSONL = REPO_ROOT / "ledger" / "rule-ledger.jsonl"


def make_entry(
    entry_id: str = "2026-11-27-test-rule",
    *,
    date_awst: str = "2026-11-27T12:00:00+08:00",
    category: str = "governance",
    plain_summary: str = "Test rule plain summary",
    status: str = "active",
    supersedes_id: str | None = None,
    git_commit: str = "a" * 40,
) -> dict:
    return {
        "id": entry_id,
        "date_awst": date_awst,
        "category": category,
        "plain_summary": plain_summary,
        "status": status,
        "supersedes_id": supersedes_id,
        "approved_words": "Approved in test fixture.",
        "approval_surface": "Unit test",
        "git_commit": git_commit,
        "core_sha256": "b" * 64,
        "files_changed": ["global-rules.md"],
    }


class RuleLedgerTests(TestCase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-B", str(LEDGER_SCRIPT), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def test_append_deduplicates_by_id_and_commit_summary(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            jsonl = root / "rule-ledger.jsonl"
            md = root / "RULES-LEDGER.md"
            entry1 = make_entry("rule-1", git_commit="1" * 40, plain_summary="First rule")

            p1 = self.run_cli("append", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(entry1))
            self.assertEqual(p1.returncode, 0, p1.stderr)
            self.assertEqual(json.loads(p1.stdout)["action"], "appended")

            # Exact same id + payload -> idempotent unchanged
            p2 = self.run_cli("append", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(entry1))
            self.assertEqual(p2.returncode, 0, p2.stderr)
            self.assertEqual(json.loads(p2.stdout)["action"], "unchanged")

            # Different id but identical (git_commit, plain_summary) -> deduplicated
            entry_dup = make_entry("rule-1-clone", git_commit="1" * 40, plain_summary="First rule")
            p3 = self.run_cli("append", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(entry_dup))
            self.assertEqual(p3.returncode, 0, p3.stderr)
            self.assertEqual(json.loads(p3.stdout)["action"], "unchanged")
            self.assertEqual(len(jsonl.read_text(encoding="utf-8").splitlines()), 1)

            # Same id with different payload -> rejected
            entry_conflict = make_entry("rule-1", git_commit="2" * 40, plain_summary="Conflicting text")
            p4 = self.run_cli("append", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(entry_conflict))
            self.assertEqual(p4.returncode, 1)

    def test_append_and_render_preserve_rollout_and_reject_bad_override(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "rule-ledger.jsonl"
            md = root / "RULES-LEDGER.md"
            rollout = root / "rollout.json"
            args = ("--ledger", str(ledger), "--md", str(md))
            first = make_entry("rollout-1", git_commit="1" * 40)
            outcome = self.run_cli("append", *args, "--json", json.dumps(first))
            self.assertEqual(outcome.returncode, 0, outcome.stderr)
            rollout.write_text(json.dumps({
                "checked_utc": "2026-11-30",
                "targets": [["Fixture", "Delivered", "Unknown", "Synthetic"]],
            }), encoding="utf-8")
            outcome = self.run_cli("render", *args, "--rollout-json", str(rollout))
            self.assertEqual(outcome.returncode, 0, outcome.stderr)
            summary = md.read_text(encoding="utf-8").split("## Client Rollout Summary", 1)[1]

            second = make_entry("rollout-2", git_commit="2" * 40)
            outcome = self.run_cli("append", *args, "--json", json.dumps(second))
            self.assertEqual(outcome.returncode, 0, outcome.stderr)
            self.assertTrue(md.read_text(encoding="utf-8").endswith(summary))
            self.assertEqual(self.run_cli("check", *args).returncode, 0)
            original = md.read_bytes()
            self.assertEqual(self.run_cli("render", *args).returncode, 0)
            self.assertEqual(md.read_bytes(), original)
            invalid = root / "missing.json"
            self.assertNotEqual(self.run_cli("render", *args, "--rollout-json", str(invalid)).returncode, 0)
            self.assertEqual(md.read_bytes(), original)
            rollout.write_text("[]", encoding="utf-8")
            self.assertNotEqual(self.run_cli("render", *args, "--rollout-json", str(rollout)).returncode, 0)
            self.assertEqual(md.read_bytes(), original)

    def test_supersedes_id_validation(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            jsonl = root / "rule-ledger.jsonl"
            md = root / "RULES-LEDGER.md"

            missing_sup = make_entry("rule-new", supersedes_id="does-not-exist")
            p_bad = self.run_cli("append", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(missing_sup))
            self.assertEqual(p_bad.returncode, 1)
            self.assertIn("unknown supersedes_id", p_bad.stderr)

            self_sup = make_entry("rule-self", supersedes_id="rule-self")
            p_self = self.run_cli("append", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(self_sup))
            self.assertEqual(p_self.returncode, 1)

            base = make_entry("rule-old", status="superseded", git_commit="3" * 40, plain_summary="Old")
            self.assertEqual(self.run_cli("append", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(base)).returncode, 0)
            valid_sup = make_entry("rule-new", supersedes_id="rule-old", git_commit="4" * 40, plain_summary="New")
            p_ok = self.run_cli("append", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(valid_sup))
            self.assertEqual(p_ok.returncode, 0, p_ok.stderr)

    def test_query_filters_and_search(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            jsonl = root / "rule-ledger.jsonl"
            md = root / "RULES-LEDGER.md"
            for entry in (
                make_entry("r1", category="mail-security", status="superseded", git_commit="1" * 40, plain_summary="Old mail rule"),
                make_entry("r2", category="mail-security", status="active", supersedes_id="r1", git_commit="2" * 40, plain_summary="WA Health Draft-Only"),
                make_entry("r3", category="delegation", status="active", git_commit="3" * 40, plain_summary="Subagent flash default"),
            ):
                res = self.run_cli("append", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(entry))
                self.assertEqual(res.returncode, 0, res.stderr)

            q1 = self.run_cli("query", "--ledger", str(jsonl), "--category", "mail-security", "--status", "active", "--json")
            self.assertEqual(q1.returncode, 0)
            rows = json.loads(q1.stdout)
            self.assertEqual([r["id"] for r in rows], ["r2"])

            q2 = self.run_cli("query", "--ledger", str(jsonl), "--search", "subagent", "--json")
            self.assertEqual(q2.returncode, 0)
            self.assertEqual([r["id"] for r in json.loads(q2.stdout)], ["r3"])

    def test_render_and_check_detect_drift(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            jsonl = root / "rule-ledger.jsonl"
            md = root / "RULES-LEDGER.md"
            jsonl.write_text(REAL_JSONL.read_text(encoding="utf-8"), encoding="utf-8")

            p_render = self.run_cli("render", "--ledger", str(jsonl), "--md", str(md))
            self.assertEqual(p_render.returncode, 0, p_render.stderr)
            content = md.read_text(encoding="utf-8")
            self.assertIn("## Active Rules, Permissions & Behaviours", content)
            self.assertIn("## Superseded & Historical Entries", content)
            self.assertIn("2026-11-21-standing-decisions", content)
            self.assertIn("2026-11-26-mail-option-a-6mailbox", content)

            p_check = self.run_cli("check", "--ledger", str(jsonl), "--md", str(md))
            self.assertEqual(p_check.returncode, 0, p_check.stdout)

            # Tamper markdown -> check must fail
            md.write_text(content + "\nManual edit\n", encoding="utf-8")
            p_drift = self.run_cli("check", "--ledger", str(jsonl), "--md", str(md))
            self.assertEqual(p_drift.returncode, 1)
            self.assertIn("out of sync", p_drift.stdout)

    def test_notion_render_validates_marker_and_readback(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            jsonl = root / "rule-ledger.jsonl"
            md = root / "RULES-LEDGER.md"
            bridge = root / "mock_bridge.py"
            jsonl.write_text(REAL_JSONL.read_text(encoding="utf-8"), encoding="utf-8")

            bridge.write_text(
                """
import json
PAGE = {"text": "<content>Generated by rule_ledger.py from ledger/rule-ledger.jsonl.\\n\\nThe first live check is pending.</content>"}

def open_notion_session():
    return ("tok", "sid")

def notion_call_tool(token, session, seq, name, args):
    if name == "notion-fetch":
        return dict(PAGE)
    if name == "notion-update-page":
        new_str = args["content_updates"][0]["new_str"]
        PAGE["text"] = f"<content>\\n{new_str}\\n</content>"
        return {"ok": True}
    raise RuntimeError(name)
""",
                encoding="utf-8",
            )
            page_uuid = "11111111-2222-3333-4444-555555555555"
            proc = self.run_cli(
                "render", "--ledger", str(jsonl), "--md", str(md),
                "--notion-page", page_uuid, "--bridge", str(bridge),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertTrue(out["notion_readback"])
            self.assertTrue(out["notion_receipt"].startswith("Receipt "))

            # Non-generated Notion page (missing marker) must be refused
            bridge.write_text(
                """
def open_notion_session():
    return ("tok", "sid")

def notion_call_tool(token, session, seq, name, args):
    return {"text": "<content>Manual page without marker\\n\\nDo not overwrite</content>"}
""",
                encoding="utf-8",
            )
            proc_fail = self.run_cli(
                "render", "--ledger", str(jsonl), "--md", str(md),
                "--notion-page", page_uuid, "--bridge", str(bridge),
            )
            self.assertEqual(proc_fail.returncode, 1)


if __name__ == "__main__":
    main()
