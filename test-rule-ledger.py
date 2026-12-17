#!/usr/bin/env python3
"""Isolated unit tests for rule_ledger.py."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
from contextlib import redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main, skipUnless
from unittest.mock import patch

import rule_ledger

REPO_ROOT = Path(__file__).resolve().parent
LEDGER_SCRIPT = REPO_ROOT / "rule_ledger.py"
REAL_JSONL = REPO_ROOT / "ledger" / "rule-ledger.jsonl"
PAUSE_AFTER_READ = """
import sys
import time
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import rule_ledger

ready, resume = map(Path, sys.argv[2:4])
original_load_entries = rule_ledger.load_entries

def pause_first_read(path):
    entries = original_load_entries(path)
    if not ready.exists():
        ready.touch()
        deadline = time.monotonic() + 20
        while not resume.exists():
            if time.monotonic() >= deadline:
                raise TimeoutError("Timed out waiting to resume fixture writer")
            time.sleep(0.01)
    return entries

rule_ledger.load_entries = pause_first_read
raise SystemExit(rule_ledger.main(sys.argv[4:]))
"""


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

    def test_append_replays_exact_id_and_rejects_same_id_changes(self) -> None:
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

            # Same id with different payload -> rejected
            entry_conflict = make_entry("rule-1", git_commit="2" * 40, plain_summary="Conflicting text")
            p3 = self.run_cli("append", "--ledger", str(jsonl), "--md", str(md), "--json", json.dumps(entry_conflict))
            self.assertEqual(p3.returncode, 1)
            self.assertIn("git_commit, plain_summary", p3.stderr)
            self.assertEqual(len(jsonl.read_text(encoding="utf-8").splitlines()), 1)

    def test_same_commit_and_summary_expose_distinct_scope_and_lineage(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "ledger.jsonl"
            md = root / "ledger.md"
            args = ("--ledger", str(ledger), "--md", str(md))
            predecessor = make_entry("previous", git_commit="1" * 40)
            original = make_entry("original", git_commit="2" * 40, plain_summary="Ambiguous summary")
            incoming = {
                **original,
                "id": "new",
                "files_changed": ["working-rules.md"],
                "supersedes_id": "previous",
            }
            for entry in (predecessor, original):
                appended = self.run_cli("append", *args, "--json", json.dumps(entry))
                self.assertEqual(appended.returncode, 0, appended.stderr)

            before = ledger.read_bytes(), md.read_bytes()
            conflict = self.run_cli("append", *args, "--json", json.dumps(incoming))
            self.assertEqual(conflict.returncode, 1)
            error = json.loads(conflict.stderr)["error"]
            self.assertIn("Ledger summary conflict", error)
            self.assertIn("'original'", error)
            self.assertIn("files_changed, id, supersedes_id", error)
            self.assertEqual((ledger.read_bytes(), md.read_bytes()), before)

            # Changing the display summary disambiguates the new event without losing its lineage.
            incoming["plain_summary"] = "Change a different scope"
            resolved = self.run_cli("append", *args, "--json", json.dumps(incoming))
            self.assertEqual(resolved.returncode, 0, resolved.stderr)
            self.assertEqual(json.loads(resolved.stdout)["id"], "new")
            persisted = self.run_cli("query", *args, "--json")
            self.assertEqual(persisted.returncode, 0, persisted.stderr)
            self.assertEqual(json.loads(persisted.stdout), [predecessor, original, incoming])

    def test_overlapping_append_processes_keep_both_events_and_current_markdown(self) -> None:
        self.assert_overlapping_writers()

    @skipUnless(os.name == "nt" and os.environ.get("RULE_LEDGER_WSL_DISTRO"),
                "Set RULE_LEDGER_WSL_DISTRO on Windows to test shared NTFS writes with WSL")
    def test_windows_and_wsl_writers_share_one_ledger_lock(self) -> None:
        self.assert_overlapping_writers(wsl_distro=os.environ["RULE_LEDGER_WSL_DISTRO"])

    def assert_overlapping_writers(self, *, wsl_distro: str | None = None) -> None:
        wsl = ["wsl.exe", "--distribution", wsl_distro, "--exec"] if wsl_distro else []

        def to_wsl(path: Path) -> str:
            return subprocess.check_output([*wsl, "wslpath", "-a", str(path)], encoding="utf-8", timeout=10).strip()

        linux_repo = to_wsl(REPO_ROOT) if wsl else ""
        for iteration in range(20):
            with self.subTest(iteration=iteration), TemporaryDirectory() as tmp:
                root = Path(tmp)
                ledger = root / "ledger.jsonl"
                md = root / "ledger.md"
                args = ("--ledger", str(ledger), "--md", str(md))
                base = make_entry("base", git_commit="1" * 40)
                first = make_entry("first", git_commit="2" * 40)
                second = make_entry("second", git_commit="3" * 40)
                seed = self.run_cli("append", *args, "--json", json.dumps(base))
                self.assertEqual(seed.returncode, 0, seed.stderr)
                original_history = ledger.read_bytes()
                ready, resume = root / "ready", root / "resume"
                (root / "pause.py").write_text(PAUSE_AFTER_READ, encoding="utf-8")
                for entry in (first, second):
                    (root / f"{entry['id']}.json").write_text(json.dumps(entry), encoding="utf-8")

                native = ([sys.executable, "-B"], str(REPO_ROOT), str(root))
                linux = ([*wsl, "python3", "-B"], linux_repo, to_wsl(root)) if wsl else native
                first_runtime, second_runtime = native, linux
                if wsl and iteration % 2:
                    first_runtime, second_runtime = second_runtime, first_runtime

                def launch(entry: dict, runtime: tuple, *, paused: bool = False) -> subprocess.Popen[str]:
                    python, repo, fixture = runtime
                    invocation = [f"{repo}/rule_ledger.py"]
                    if paused:
                        invocation = [f"{fixture}/pause.py", repo, f"{fixture}/ready", f"{fixture}/resume"]
                    return subprocess.Popen(
                        [*python, *invocation, "append", "--ledger", f"{fixture}/ledger.jsonl",
                         "--md", f"{fixture}/ledger.md", "--input", f"{fixture}/{entry['id']}.json"],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                    )

                # Pause after the first canonical read to reproduce stale reads
                # in both runtime orders before sending normal pairs side by side.
                paused = iteration == 0 or bool(wsl and iteration == 1)
                with launch(first, first_runtime, paused=paused) as writer_one:
                    if paused:
                        self.wait_for_fixture_marker(ready, writer_one)
                    with launch(second, second_runtime) as writer_two:
                        if paused:
                            try:
                                writer_two.wait(timeout=1)
                            except subprocess.TimeoutExpired:
                                pass
                            finally:
                                resume.touch()
                        for writer, entry in ((writer_one, first), (writer_two, second)):
                            stdout, stderr = writer.communicate(timeout=12)
                            self.assertEqual(writer.returncode, 0, stderr)
                            self.assertEqual(json.loads(stdout)["action"], "appended")
                            self.assertEqual(json.loads(stdout)["id"], entry["id"])

                self.assertTrue(ledger.read_bytes().startswith(original_history))
                records = self.run_cli("query", *args, "--json")
                self.assertEqual(records.returncode, 0, records.stderr)
                self.assertCountEqual([row["id"] for row in json.loads(records.stdout)], ["base", "first", "second"])
                check = self.run_cli("check", *args)
                self.assertEqual(check.returncode, 0, check.stdout)

    def wait_for_fixture_marker(self, ready: Path, writer: subprocess.Popen[str]) -> None:
        deadline = time.monotonic() + 15
        while not ready.exists() and writer.poll() is None and time.monotonic() < deadline:
            time.sleep(0.01)
        if ready.exists():
            return
        if writer.poll() is not None:
            stdout, stderr = writer.communicate(timeout=2)
            self.fail(f"Fixture writer exited before its first read (exit {writer.returncode}): {stderr or stdout}")
        self.fail("Fixture writer did not reach its first read within 15 seconds")

    def test_abandoned_writer_recovery_is_scoped_to_linux_pid_namespace(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "ledger" / "rule-ledger.jsonl"
            md = root / "ledger" / "RULES-LEDGER.md"
            args = ("--ledger", str(ledger), "--md", str(md))
            base = make_entry("base", git_commit="1" * 40)
            seed = self.run_cli("append", *args, "--json", json.dumps(base))
            self.assertEqual(seed.returncode, 0, seed.stderr)
            before = ledger.read_bytes(), md.read_bytes()

            ready, resume = root / "ready", root / "resume"
            new = make_entry("new", git_commit="2" * 40)
            append_options = ("append", *args, "--json", json.dumps(new))
            lock_path = ledger.with_name(".rule-ledger.jsonl.lock")
            with subprocess.Popen(
                [sys.executable, "-B", "-c", PAUSE_AFTER_READ, str(REPO_ROOT), str(ready), str(resume), *append_options],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
            ) as abandoned_writer:
                self.wait_for_fixture_marker(ready, abandoned_writer)
                abandoned_writer.terminate()
                self.assertIsNotNone(abandoned_writer.wait(timeout=5))

            self.assertEqual((ledger.read_bytes(), md.read_bytes()), before)
            marker = json.loads(lock_path.read_bytes())
            self.assertEqual(marker["pid"], abandoned_writer.pid)

            if not marker.get("pid_scope"):
                blocked = self.run_cli(*append_options)
                self.assertEqual(blocked.returncode, 1)
                self.assertIn("verify the recorded writer has exited", blocked.stderr)
                self.assertEqual(json.loads(lock_path.read_bytes()), marker)
                lock_path.unlink()

            resumed = self.run_cli(*append_options)
            self.assertEqual(resumed.returncode, 0, resumed.stderr)
            self.assertEqual(json.loads(resumed.stdout)["id"], "new")
            self.assertFalse(lock_path.exists())

    @skipUnless(sys.platform == "linux", "Linux PID namespace recovery")
    def test_marker_in_other_pid_scope_is_preserved(self) -> None:
        with TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "ledger.jsonl"
            marker = ledger.with_name(".ledger.jsonl.lock")
            unknown_owner = b'{"pid": 12345, "runtime": "linux", "pid_scope": "foreign"}'
            marker.write_bytes(unknown_owner)
            with patch.object(rule_ledger, "LOCK_WAIT_SECONDS", 0):
                with self.assertRaises(TimeoutError):
                    with rule_ledger.ledger_write_lock(ledger):
                        self.fail("acquired foreign marker")
            self.assertEqual(marker.read_bytes(), unknown_owner)

    def test_cleanup_failure_preserves_writer_exception(self) -> None:
        with TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "ledger.jsonl"
            marker = ledger.with_name(".ledger.jsonl.lock")
            stderr = io.StringIO()
            with redirect_stderr(stderr), self.assertRaisesRegex(ValueError, "writer failure"):
                with rule_ledger.ledger_write_lock(ledger):
                    marker.write_text("replacement", encoding="utf-8")
                    raise ValueError("writer failure")
            self.assertIn("cleanup also failed", stderr.getvalue())
            self.assertEqual(marker.read_text(encoding="utf-8"), "replacement")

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

    def test_exact_replay_repairs_interrupted_render_and_preserves_manual_content(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "ledger.jsonl"
            md = root / "ledger.md"
            rollout = root / "rollout.json"
            args = ("--ledger", str(ledger), "--md", str(md))
            first = make_entry("first", git_commit="1" * 40)
            second = make_entry("second", git_commit="2" * 40, supersedes_id="first")
            appended = self.run_cli("append", *args, "--json", json.dumps(first))
            self.assertEqual(appended.returncode, 0, appended.stderr)

            rollout.write_text(json.dumps({
                "checked_utc": "2026-12-05",
                "targets": [["Fixture", "Delivered", "Unknown", "Synthetic"]],
            }), encoding="utf-8")
            rendered = self.run_cli("render", *args, "--rollout-json", str(rollout))
            self.assertEqual(rendered.returncode, 0, rendered.stderr)
            title = b"## Client Rollout Summary"
            # A human-maintained, valid suffix may have its own spacing and line endings.
            original_md = md.read_bytes() + b"\r\nManual rollout observation\r\n\r\n"
            md.write_bytes(original_md)
            rollout_suffix = original_md.partition(title)[2]
            self.assertEqual(self.run_cli("check", *args).returncode, 0)

            fail_projection = """
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import rule_ledger

real_write_atomic = rule_ledger.write_atomic
markdown = Path(sys.argv[2]).resolve()

def interrupt_projection(path, payload, **kwargs):
    if path == markdown:
        raise OSError("Injected fixture interruption before replacing Markdown")
    real_write_atomic(path, payload, **kwargs)

rule_ledger.write_atomic = interrupt_projection
raise SystemExit(rule_ledger.main(sys.argv[3:]))
"""
            interrupted = subprocess.run(
                [sys.executable, "-B", "-c", fail_projection, str(REPO_ROOT), str(md),
                 "append", *args, "--json", json.dumps(second)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(interrupted.returncode, 1)
            self.assertIn("Injected fixture interruption", interrupted.stderr)
            self.assertEqual(md.read_bytes(), original_md)
            self.assertEqual(self.run_cli("check", *args).returncode, 1)
            persisted = ledger.read_bytes()
            self.assertEqual([json.loads(row) for row in persisted.splitlines()], [first, second])

            replay = self.run_cli("append", *args, "--json", json.dumps(second, sort_keys=True))
            self.assertEqual(replay.returncode, 0, replay.stderr)
            self.assertEqual(json.loads(replay.stdout)["action"], "unchanged")
            self.assertEqual(ledger.read_bytes(), persisted)
            self.assertEqual(md.read_bytes().partition(title)[2], rollout_suffix)
            self.assertEqual(self.run_cli("check", *args).returncode, 0)

            # A manual edit inside the generated core must be exposed and preserved.
            edited = md.read_bytes().replace(b"Test rule plain summary", b"Manual rule edit", 1)
            md.write_bytes(edited)
            conflict = self.run_cli("append", *args, "--json", json.dumps(second))
            self.assertEqual(conflict.returncode, 1)
            self.assertIn("conflicting manual edits", conflict.stderr)
            self.assertEqual(md.read_bytes(), edited)
            self.assertEqual(ledger.read_bytes(), persisted)

            third = make_entry("third", git_commit="3" * 40)
            conflict = self.run_cli("append", *args, "--json", json.dumps(third))
            self.assertEqual(conflict.returncode, 1)
            self.assertIn("conflicting manual edits", conflict.stderr)
            self.assertEqual(md.read_bytes(), edited)
            self.assertEqual(ledger.read_bytes(), persisted)

    def test_replay_preserves_rollout_edit_made_before_markdown_replacement(self) -> None:
        inject_editor = """
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import rule_ledger

real_write_atomic = rule_ledger.write_atomic
markdown = Path(sys.argv[2]).resolve()

def edit_after_projection_prepared(path, payload, **kwargs):
    if path == markdown:
        with markdown.open("ab") as editor:
            editor.write(b"\\nConcurrent manual rollout note\\r\\n")
    return real_write_atomic(path, payload, **kwargs)

rule_ledger.write_atomic = edit_after_projection_prepared
raise SystemExit(rule_ledger.main(sys.argv[3:]))
"""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger, md = root / "ledger.jsonl", root / "ledger.md"
            rollout = root / "rollout.json"
            args = ("--ledger", str(ledger), "--md", str(md))
            first = make_entry("first", git_commit="1" * 40)
            second = make_entry("second", git_commit="2" * 40, supersedes_id="first")
            seed = self.run_cli("append", *args, "--json", json.dumps(first))
            self.assertEqual(seed.returncode, 0, seed.stderr)
            rollout.write_text(json.dumps({"checked_utc": "2026-12-05"}), encoding="utf-8")
            rendered = self.run_cli("render", *args, "--rollout-json", str(rollout))
            self.assertEqual(rendered.returncode, 0, rendered.stderr)
            original = md.read_bytes()

            replay_args = ("append", *args, "--json", json.dumps(second))
            stored = self.run_cli(*replay_args, "--no-render")
            self.assertEqual(stored.returncode, 0, stored.stderr)
            canonical = ledger.read_bytes()

            edited = subprocess.run(
                [sys.executable, "-B", "-c", inject_editor, str(REPO_ROOT), str(md), *replay_args],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(edited.returncode, 1, edited.stdout)
            self.assertIn("Markdown changed while preparing the projection", edited.stderr)
            preserved = original + b"\nConcurrent manual rollout note\r\n"
            self.assertEqual(md.read_bytes(), preserved)
            self.assertEqual(ledger.read_bytes(), canonical)

            repaired = self.run_cli(*replay_args)
            self.assertEqual(repaired.returncode, 0, repaired.stderr)
            self.assertEqual(json.loads(repaired.stdout)["action"], "unchanged")
            title = b"## Client Rollout Summary"
            self.assertEqual(md.read_bytes().partition(title)[2], preserved.partition(title)[2])
            self.assertEqual(ledger.read_bytes(), canonical)
            self.assertEqual(self.run_cli("check", *args).returncode, 0)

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

    def test_supersession_chain_and_retirement_preserve_raw_history(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "ledger.jsonl"
            md = root / "ledger.md"
            args = ("--ledger", str(ledger), "--md", str(md))
            chain = [
                make_entry("v1", git_commit="1" * 40, category="original"),
                make_entry("v2", git_commit="2" * 40, supersedes_id="v1"),
                make_entry("v3", git_commit="3" * 40, supersedes_id="v2"),
                make_entry("closed", git_commit="4" * 40, status="retired", supersedes_id="v3"),
            ]

            def query(*filters: str) -> list[dict]:
                result = self.run_cli("query", *args, *filters, "--json")
                self.assertEqual(result.returncode, 0, result.stderr)
                return json.loads(result.stdout)

            for index, entry in enumerate(chain):
                result = self.run_cli("append", *args, "--json", json.dumps(entry))
                self.assertEqual(result.returncode, 0, result.stderr)
                expected_active = [] if index == 3 else [entry["id"]]
                self.assertEqual([row["id"] for row in query("--status", "active")], expected_active)
                self.assertEqual(query(), chain[:index + 1])
                self.assertEqual(
                    [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()],
                    chain[:index + 1],
                )
                active_md, history_md = md.read_text(encoding="utf-8").split("## Superseded & Historical Entries")
                for expected in expected_active:
                    self.assertIn(f"| {expected} |", active_md)
                for older in chain[:index]:
                    self.assertNotIn(f"| {older['id']} |", active_md)
                    self.assertIn(f"| {older['id']} |", history_md)
                self.assertEqual(self.run_cli("check", *args).returncode, 0)

            self.assertEqual(query("--status", "active", "--category", "original"), [])
            self.assertEqual(
                [(row["id"], row["status"]) for row in query("--status", "superseded")],
                [("v1", "superseded"), ("v2", "superseded"), ("v3", "superseded")],
            )
            self.assertEqual(query("--status", "retired"), [chain[-1]])

    def test_legacy_statuses_and_ambiguous_fork_remain_visible(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "ledger.jsonl"
            md = root / "ledger.md"
            args = ("--ledger", str(ledger), "--md", str(md))
            entries = [
                make_entry("legacy-active", git_commit="1" * 40),
                make_entry("legacy-superseded", git_commit="2" * 40, status="superseded"),
                make_entry("legacy-retired", git_commit="3" * 40, status="retired"),
                make_entry("root", git_commit="4" * 40),
                make_entry("branch-a", git_commit="5" * 40, supersedes_id="root"),
                make_entry("branch-b", git_commit="6" * 40, supersedes_id="root"),
            ]
            for entry in entries:
                result = self.run_cli("append", *args, "--json", json.dumps(entry))
                self.assertEqual(result.returncode, 0, result.stderr)

            result = self.run_cli("query", *args, "--status", "active", "--json")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), [entries[0], entries[4], entries[5]])
            result = self.run_cli("query", *args, "--status", "superseded", "--json")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), [entries[1], {**entries[3], "status": "superseded"}])
            result = self.run_cli("query", *args, "--status", "retired", "--json")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), [entries[2]])
            active_md, history_md = md.read_text(encoding="utf-8").split("## Superseded & Historical Entries")
            self.assertIn("| branch-a |", active_md)
            self.assertIn("| branch-b |", active_md)
            self.assertNotIn("| root |", active_md)
            self.assertIn("| root |", history_md)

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
