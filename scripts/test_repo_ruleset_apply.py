#!/usr/bin/env python3
"""Offline tests for repo_ruleset_apply.py: made-up repos, mocked gh layer, temp backup dir. No network."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import repo_ruleset_apply as R  # noqa: E402


class FakeGh:
    """In-memory stand-in for `gh api`: rulesets keyed by repo; records every call."""

    def __init__(self, rulesets: dict[str, list[dict]]):
        self.rulesets = rulesets
        self.calls: list[tuple] = []
        self.next_id = 100

    def __call__(self, *args, body=None):
        self.calls.append((args, body))
        path = args[0].split("/")
        repo = path[2]
        method = args[args.index("-X") + 1] if "-X" in args else "GET"
        store = self.rulesets.setdefault(repo, [])
        if len(path) == 4:  # repos/O/R/rulesets
            if method == "POST":
                self.next_id += 1
                rs = {**body, "id": self.next_id}
                store.append(rs)
                return 0, json.dumps(rs)
            return 0, json.dumps([{"id": r["id"], "name": r["name"]} for r in store])
        rid = int(path[4])
        cur = next((r for r in store if r["id"] == rid), None)
        if cur is None:
            return 1, "404"
        if method == "PUT":
            cur.clear()
            cur.update({**body, "id": rid})
        elif method == "DELETE":
            store.remove(cur)
            return 0, ""
        return 0, json.dumps(cur)

    def writes(self):
        return [c for c in self.calls if "-X" in c[0]]


OLD = {"id": 7, "name": R.NAME, "target": "branch", "enforcement": "evaluate", "bypass_actors": [],
       "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}}, "rules": [{"type": "deletion"}]}


class RulesetApplyTests(unittest.TestCase):
    def run_with(self, fake, fn, *a):
        with mock.patch.object(R, "gh", fake):
            return fn(*a)

    def test_dry_run_makes_no_writes_and_no_backup(self):
        fake = FakeGh({"demo-new": [], "demo-old": [dict(OLD)]})
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.run_with(fake, R.apply, "demo-new", True, d), "demo-new: would create")
            self.assertEqual(self.run_with(fake, R.apply, "demo-old", True, d), "demo-old: would update 7")
            self.assertEqual(list(Path(d).iterdir()), [])
        self.assertEqual(fake.writes(), [])
        self.assertEqual(fake.rulesets["demo-old"][0], OLD)

    def test_reapply_is_idempotent(self):
        fake = FakeGh({"demo-new": []})
        with tempfile.TemporaryDirectory() as d:
            first = self.run_with(fake, R.apply, "demo-new", False, d)
            second = self.run_with(fake, R.apply, "demo-new", False, d)
        self.assertTrue(first.startswith("demo-new: ok id="))
        self.assertTrue(second.startswith("demo-new: ok id="))
        self.assertEqual(len(fake.rulesets["demo-new"]), 1)
        posts = [c for c in fake.writes() if c[0][c[0].index("-X") + 1] == "POST"]
        self.assertEqual(len(posts), 1)
        self.assertEqual(fake.rulesets["demo-new"][0]["rules"], R.PROFILE["rules"])

    def test_backup_written_and_undo_restores_prior_ruleset(self):
        fake = FakeGh({"demo-old": [dict(OLD)]})
        with tempfile.TemporaryDirectory() as d:
            self.run_with(fake, R.apply, "demo-old", False, d)
            saved = json.loads((Path(d) / "demo-old.json").read_text())
            self.assertEqual(saved, OLD)
            self.assertEqual(fake.rulesets["demo-old"][0]["enforcement"], "active")
            msg = self.run_with(fake, R.undo, "demo-old", d)
        self.assertIn("restored 7", msg)
        self.assertEqual(fake.rulesets["demo-old"][0], OLD)

    def test_undo_of_created_ruleset_deletes_it(self):
        fake = FakeGh({"demo-new": []})
        with tempfile.TemporaryDirectory() as d:
            self.run_with(fake, R.apply, "demo-new", False, d)
            created = json.loads((Path(d) / "demo-new.json").read_text())
            self.assertEqual(created, {"created_id": fake.rulesets["demo-new"][0]["id"]})
            self.assertIn("deleted", self.run_with(fake, R.undo, "demo-new", d))
        self.assertEqual(fake.rulesets["demo-new"], [])

    def test_undo_without_backup_does_nothing(self):
        fake = FakeGh({"demo-old": [dict(OLD)]})
        with tempfile.TemporaryDirectory() as d:
            self.assertIn("no backup", self.run_with(fake, R.undo, "demo-old", d))
        self.assertEqual(fake.calls, [])

    def test_apply_twice_then_undo_restores_original_existing(self):
        fake = FakeGh({"demo-old": [dict(OLD)]})
        with tempfile.TemporaryDirectory() as d:
            self.run_with(fake, R.apply, "demo-old", False, d)
            self.run_with(fake, R.apply, "demo-old", False, d)
            self.assertEqual(json.loads((Path(d) / "demo-old.json").read_text()), OLD)
            self.assertIn("restored 7", self.run_with(fake, R.undo, "demo-old", d))
        self.assertEqual(fake.rulesets["demo-old"][0], OLD)

    def test_apply_twice_then_undo_deletes_created(self):
        fake = FakeGh({"demo-new": []})
        with tempfile.TemporaryDirectory() as d:
            self.run_with(fake, R.apply, "demo-new", False, d)
            self.run_with(fake, R.apply, "demo-new", False, d)
            self.assertIn("deleted", self.run_with(fake, R.undo, "demo-new", d))
        self.assertEqual(fake.rulesets["demo-new"], [])

    def test_apply_undo_apply_undo_created_path(self):
        fake = FakeGh({"demo-new": []})
        with tempfile.TemporaryDirectory() as d:
            self.run_with(fake, R.apply, "demo-new", False, d)
            self.assertIn("deleted", self.run_with(fake, R.undo, "demo-new", d))
            self.assertFalse((Path(d) / "demo-new.json").exists())
            self.assertEqual(len(list(Path(d).glob("demo-new.undone-*.json"))), 1)
            self.run_with(fake, R.apply, "demo-new", False, d)
            second_id = fake.rulesets["demo-new"][0]["id"]
            msg = self.run_with(fake, R.undo, "demo-new", d)
            self.assertIn("deleted " + str(second_id), msg)
            self.assertNotIn("FAILED", msg)
            self.assertEqual(len(list(Path(d).glob("demo-new.undone-*.json"))), 2)
        self.assertEqual(fake.rulesets["demo-new"], [])

    def test_apply_undo_apply_undo_update_path(self):
        fake = FakeGh({"demo-old": [dict(OLD)]})
        with tempfile.TemporaryDirectory() as d:
            self.run_with(fake, R.apply, "demo-old", False, d)
            self.assertIn("restored 7", self.run_with(fake, R.undo, "demo-old", d))
            self.assertEqual(fake.rulesets["demo-old"][0], OLD)
            self.assertFalse((Path(d) / "demo-old.json").exists())
            fake.rulesets["demo-old"][0]["enforcement"] = "evaluate"  # drift between runs
            drifted = dict(fake.rulesets["demo-old"][0])
            self.run_with(fake, R.apply, "demo-old", False, d)
            self.assertIn("restored 7", self.run_with(fake, R.undo, "demo-old", d))
            self.assertEqual(fake.rulesets["demo-old"][0], drifted)

    def test_retire_never_overwrites_earlier_undone(self):
        with tempfile.TemporaryDirectory() as d:
            for i in range(3):
                f = Path(d) / "demo-x.json"
                f.write_text(str(i), encoding="utf-8")
                with mock.patch.object(R, "datetime") as dt:
                    dt.now.return_value.strftime.return_value = "SAME"
                    R._consume(f)
            got = sorted(p.read_text() for p in Path(d).glob("demo-x.undone-*.json"))
            self.assertEqual(got, ["0", "1", "2"])

    def test_undo_after_manual_delete_retires_backup_then_fresh_cycle_works(self):
        fake = FakeGh({"demo-new": []})
        with tempfile.TemporaryDirectory() as d:
            self.run_with(fake, R.apply, "demo-new", False, d)
            fake.rulesets["demo-new"].clear()  # deleted by hand
            self.assertIn("already gone", self.run_with(fake, R.undo, "demo-new", d))
            self.assertFalse((Path(d) / "demo-new.json").exists())
            self.run_with(fake, R.apply, "demo-new", False, d)
            new_id = fake.rulesets["demo-new"][0]["id"]
            self.assertIn(f"deleted {new_id}", self.run_with(fake, R.undo, "demo-new", d))
            self.assertEqual(fake.rulesets["demo-new"], [])

    def test_undo_update_path_original_deleted_retires_backup(self):
        fake = FakeGh({"demo-old": [dict(OLD)]})
        with tempfile.TemporaryDirectory() as d:
            self.run_with(fake, R.apply, "demo-old", False, d)
            fake.rulesets["demo-old"].clear()
            self.assertIn("no longer exists", self.run_with(fake, R.undo, "demo-old", d))
            self.assertFalse((Path(d) / "demo-old.json").exists())

    def test_repo_name_allowlist(self):
        for bad in ["C:x", "a b", "x;y", "", "..", "a/..", "a\\b"]:
            self.assertFalse(R._valid_repo(bad), bad)
        for good in ["ai-rules", "agent_estate", "repo.v2"]:
            self.assertTrue(R._valid_repo(good), good)

    def test_dot_and_dash_leading_repo_names_refused(self):
        for bad in [".", "..", "-x", "--dry-run", "-"]:
            self.assertFalse(R._valid_repo(bad), bad)
        for good in ["agent-estate", "ai-rules", "a.b_c-d", ".github", ".github-private"]:
            self.assertTrue(R._valid_repo(good), good)

    def test_dash_leading_repo_never_reaches_gh(self):
        fake = FakeGh({})
        with tempfile.TemporaryDirectory() as d:
            for bad in (".", "..", "-x", "--dry-run"):
                self.assertIn("invalid repo name", self.run_with(fake, R.apply, bad, False, d))
        self.assertEqual(fake.calls, [])

    def test_default_backup_dir_outside_checkout(self):
        repo_root = Path(R.__file__).resolve().parent.parent
        self.assertFalse(Path(R.DEFAULT_BACKUP_DIR).resolve().is_relative_to(repo_root))

    def test_failed_undo_keeps_backup(self):
        fake = FakeGh({"demo-new": []})
        with tempfile.TemporaryDirectory() as d:
            self.run_with(fake, R.apply, "demo-new", False, d)
            with mock.patch.object(R, "gh", mock.Mock(return_value=(1, "boom"))):
                self.assertIn("FAILED", R.undo("demo-new", d))
            self.assertTrue((Path(d) / "demo-new.json").exists())
            self.assertEqual(list(Path(d).glob("*.undone-*")), [])

    def test_bad_repo_names_rejected(self):
        fake = FakeGh({})
        with tempfile.TemporaryDirectory() as d:
            for bad in ("../x", "a/b", "a\\b", "..", ""):
                self.assertIn("invalid repo name", self.run_with(fake, R.apply, bad, False, d))
                self.assertIn("invalid repo name", self.run_with(fake, R.undo, bad, d))
        self.assertEqual(fake.calls, [])

    def test_backup_dir_missing_value_is_usage_error(self):
        p = subprocess.run([sys.executable, str(Path(R.__file__)), "x", "--backup-dir"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)
        self.assertIn("usage", p.stderr.lower())
        self.assertNotIn("Traceback", p.stderr)

    def test_undo_with_dry_run_is_refused_without_writes(self):
        p = subprocess.run([sys.executable, str(Path(R.__file__)), "demo-repo", "--undo", "--dry-run",
                            "--backup-dir", tempfile.mkdtemp()], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)
        self.assertIn("--undo and --dry-run", p.stderr)

    def test_list_failure_reported_without_writes(self):
        fake = mock.Mock(return_value=(1, "boom"))
        with tempfile.TemporaryDirectory() as d, mock.patch.object(R, "gh", fake):
            self.assertIn("cannot list rulesets", R.apply("demo-x", False, d))
        self.assertEqual(fake.call_count, 1)


if __name__ == "__main__":
    unittest.main()
