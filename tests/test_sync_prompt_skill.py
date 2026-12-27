"""Synthetic filesystem failures in the prompt-library sync."""

from contextlib import redirect_stderr, redirect_stdout
import errno
import importlib.util
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "skills/prompt-library/scripts/sync_prompt_skill.py"
SPEC = importlib.util.spec_from_file_location("sync_prompt_skill", SCRIPT)
sync = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sync)


class PromptSkillWalkTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        root = Path(workspace.name).resolve()
        self.source = root / "canonical"
        self.home = root / "home"
        self.target = self.home / "skill"
        self.workflow = self.home / "command.md"
        for folder in (self.source, self.target):
            (folder / "workflows").mkdir(parents=True)
            (folder / "SKILL.md").write_bytes(b"---\nname: synthetic\n---\n")
            (folder / sync.WORKFLOW_SOURCE).write_bytes(b"synthetic workflow\n")
        self.workflow.write_bytes(b"synthetic workflow\n")
        with patch.multiple(sync, SKILL_TARGETS=(Path("skill"),), WORKFLOW_TARGETS=(Path("command.md"),)):
            self.assertEqual(sync.check_parity(self.source, self.home), [])

    def run_cli(self, blocked, error, *, check=False, occurrence=1):
        scan = os.scandir
        attempts = 0

        def scandir(path):
            nonlocal attempts
            if Path(path) == blocked:
                attempts += 1
                if attempts == occurrence:
                    raise error
            return scan(path)

        stdout, stderr = io.StringIO(), io.StringIO()
        args = ["--home", str(self.home)] + (["--check"] if check else [])
        with (
            patch.multiple(
                sync,
                __file__=str(self.source / "scripts/sync_prompt_skill.py"),
                SKILL_TARGETS=(Path("skill"),),
                WORKFLOW_TARGETS=(Path("command.md"),),
            ),
            patch.object(sync.os, "scandir", side_effect=scandir),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            result = sync.main(args)
        self.assertEqual(result, 1)
        self.assertIn("ERROR:", stderr.getvalue())
        self.assertIn(error.strerror, stderr.getvalue())
        self.assertNotIn("CHECK OK", stdout.getvalue())
        self.assertNotIn("SYNC OK", stdout.getvalue())
        self.assertGreaterEqual(attempts, occurrence)

    def test_ignored_target_artifacts_survive_sync(self):
        ignored = [self.target / "__pycache__" / "local.txt", self.target / ".DS_Store",
                   self.target / "workflows" / "local.pyc", self.target / "Thumbs.db"]
        for path in ignored:
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"local")
        with patch.multiple(sync, SKILL_TARGETS=(Path("skill"),), WORKFLOW_TARGETS=(Path("command.md"),)):
            self.assertEqual(sync.check_parity(self.source, self.home), [])
            with redirect_stdout(io.StringIO()):
                sync.sync_all(self.source, self.home)
        for path in ignored:
            self.assertEqual(path.read_bytes(), b"local")

    def test_canonical_scan_failure_prevents_false_parity(self):
        unreadable = self.source / "subtree"
        unreadable.mkdir()
        (unreadable / "omitted.md").write_bytes(b"synthetic canonical content")
        self.run_cli(
            unreadable, PermissionError(errno.EACCES, "synthetic canonical scan denied"), check=True
        )
        self.assertFalse((self.target / "subtree").exists())

    def test_target_scan_failure_stops_before_removing_extras(self):
        unreadable = self.target / "subtree"
        unreadable.mkdir()
        (unreadable / "hidden.md").write_bytes(b"synthetic existing content")
        extra = self.target / "extra.md"
        extra.write_bytes(b"synthetic extra")
        self.run_cli(unreadable, OSError(errno.EIO, "synthetic target scan failure"))
        self.assertEqual(extra.read_bytes(), b"synthetic extra")

    def test_cleanup_scan_failure_prevents_sync_success(self):
        empty = self.target / "old-directory"
        empty.mkdir()
        self.run_cli(empty, OSError(errno.EIO, "synthetic cleanup scan failure"), occurrence=2)
        self.assertTrue(empty.is_dir())


if __name__ == "__main__":
    unittest.main()
