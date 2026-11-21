#!/usr/bin/env python3
"""Unit tests for sync_remember_skill.py using isolated temporary --home directories."""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = SKILL_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import sync_remember_skill as srs  # noqa: E402


def _run_main(argv: list[str]) -> tuple[int, str, str]:
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
        rc = srs.main(argv)
    return rc, stdout_buf.getvalue(), stderr_buf.getvalue()


class SyncRememberSkillTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="remember-sync-test-")
        self.addCleanup(self._td.cleanup)
        self.root = Path(self._td.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.canonical_skill = (SKILL_ROOT / "SKILL.md").read_bytes()
        self.canonical_ref = (SKILL_ROOT / "references" / "batch-export-runner.md").read_bytes()

    def _create_reparse_or_symlink(self, link_path: Path, target_dir: Path) -> None:
        link_path.parent.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            comspec = os.environ.get("COMSPEC", "cmd.exe")
            proc = subprocess.run(
                [comspec, "/d", "/c", "mklink", "/J", str(link_path), str(target_dir)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.addCleanup(lambda: link_path.rmdir() if link_path.exists() else None)
        else:
            os.symlink(target_dir, link_path, target_is_directory=True)
            self.addCleanup(lambda: link_path.unlink() if link_path.is_symlink() else None)

    def test_check_fails_on_missing_and_drifted_targets(self) -> None:
        rc, out, err = _run_main(["--check", "--home", str(self.home)])
        self.assertEqual(rc, 1, out + err)
        self.assertIn("MISSING dir:", out)
        self.assertIn("CHECK FAILED:", out)

        rc, out, err = _run_main(["--home", str(self.home)])
        self.assertEqual(rc, 0, out + err)

        drifted_skill = self.home / ".claude/skills/remember/SKILL.md"
        drifted_skill.write_bytes(b"---\nname: drifted\n---\n")
        drifted_ref = self.home / ".codex/skills/remember/references/batch-export-runner.md"
        drifted_ref.write_bytes(b"stale ref\n")

        rc, out, err = _run_main(["--check", "--home", str(self.home)])
        self.assertEqual(rc, 1, out + err)
        self.assertIn(f"DIFFERS file:    {drifted_skill}", out)
        self.assertIn(f"DIFFERS file:    {drifted_ref}", out)

    def test_sync_creates_exact_parity_and_skips_scripts_and_tests(self) -> None:
        # Without hermes-cloud-mirror/skills: optional target is skipped cleanly.
        rc, out, err = _run_main(["--home", str(self.home)])
        self.assertEqual(rc, 0, out + err)
        self.assertIn("skipped optional", out)
        self.assertFalse((self.home / "hermes-cloud-mirror").exists())

        for rel_target in srs.REQUIRED_TARGETS:
            tdir = self.home / rel_target
            rel_files = sorted(
                p.relative_to(tdir).as_posix() for p in tdir.rglob("*") if p.is_file()
            )
            self.assertEqual(rel_files, ["SKILL.md", "references/batch-export-runner.md"])
            self.assertEqual((tdir / "SKILL.md").read_bytes(), self.canonical_skill)
            self.assertEqual(
                (tdir / "references/batch-export-runner.md").read_bytes(),
                self.canonical_ref,
            )
            self.assertFalse((tdir / "scripts").exists())
            self.assertFalse((tdir / "tests").exists())

        # With hermes-cloud-mirror/skills present: 6th target is synced too.
        (self.home / "hermes-cloud-mirror/skills").mkdir(parents=True)
        rc, out, err = _run_main(["--check", "--home", str(self.home)])
        self.assertEqual(rc, 1, out + err)
        self.assertIn("hermes-cloud-mirror", out)

        rc, out, err = _run_main(["--home", str(self.home)])
        self.assertEqual(rc, 0, out + err)
        self.assertNotIn("skipped optional", out)
        cloud_dir = self.home / srs.CLOUD_MIRROR_TARGET
        self.assertEqual((cloud_dir / "SKILL.md").read_bytes(), self.canonical_skill)
        self.assertEqual(
            (cloud_dir / "references/batch-export-runner.md").read_bytes(),
            self.canonical_ref,
        )

    def test_check_passes_after_sync_including_cli_subprocess(self) -> None:
        rc, out, err = _run_main(["--home", str(self.home)])
        self.assertEqual(rc, 0, out + err)

        rc, out, err = _run_main(["--check", "--home", str(self.home)])
        self.assertEqual(rc, 0, out + err)
        self.assertIn("CHECK OK:", out)

        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "sync_remember_skill.py"), "--check", "--home", str(self.home)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("CHECK OK:", proc.stdout)

    def test_stale_extra_file_detected_and_removed(self) -> None:
        rc, out, err = _run_main(["--home", str(self.home)])
        self.assertEqual(rc, 0, out + err)

        target_dir = self.home / "AppData/Local/hermes/skills/remember"
        stale_top = target_dir / "stale.md"
        stale_nested = target_dir / "old-subdir" / "obsolete.txt"
        stale_nested.parent.mkdir(parents=True, exist_ok=True)
        stale_top.write_bytes(b"stale\n")
        stale_nested.write_bytes(b"obsolete\n")

        rc, out, err = _run_main(["--check", "--home", str(self.home)])
        self.assertEqual(rc, 1, out + err)
        self.assertIn(f"EXTRA file:      {stale_top}", out)
        self.assertIn(f"EXTRA file:      {stale_nested}", out)

        rc, out, err = _run_main(["--home", str(self.home)])
        self.assertEqual(rc, 0, out + err)
        self.assertFalse(stale_top.exists())
        self.assertFalse(stale_nested.exists())
        self.assertFalse(stale_nested.parent.exists())

        rc, out, err = _run_main(["--check", "--home", str(self.home)])
        self.assertEqual(rc, 0, out + err)

    def test_symlink_or_reparse_target_rejected(self) -> None:
        outside_dir = self.root / "outside"
        outside_dir.mkdir()
        sentinel = outside_dir / "sentinel.txt"
        sentinel.write_bytes(b"untouched\n")

        link_target = self.home / ".claude/skills/remember"
        self._create_reparse_or_symlink(link_target, outside_dir)

        rc, out, err = _run_main(["--check", "--home", str(self.home)])
        self.assertEqual(rc, 1, out + err)
        self.assertIn("LINK ERROR:", out)

        rc, out, err = _run_main(["--home", str(self.home)])
        self.assertEqual(rc, 1, out + err)
        self.assertIn("symlink/reparse or broken link refused", err)
        self.assertEqual(sentinel.read_bytes(), b"untouched\n")
        self.assertFalse((outside_dir / "SKILL.md").exists())

    def test_iter_canonical_files_validates_lf_frontmatter_and_ignores_junk(self) -> None:
        synth = self.root / "synth_skill"
        (synth / "references" / "__pycache__").mkdir(parents=True)
        (synth / "scripts").mkdir()
        (synth / "tests").mkdir()
        (synth / "SKILL.md").write_bytes(b"---\nname: synth\n---\n")
        (synth / "references" / "doc.md").write_bytes(b"doc\n")
        (synth / "references" / ".DS_Store").write_bytes(b"junk")
        (synth / "references" / "Thumbs.db").write_bytes(b"junk")
        (synth / "references" / "mod.pyc").write_bytes(b"junk")
        (synth / "references" / "mod.pyo").write_bytes(b"junk")
        (synth / "references" / "__pycache__" / "x.pyc").write_bytes(b"junk")
        (synth / "scripts" / "helper.py").write_bytes(b"print(1)\n")
        (synth / "tests" / "test_helper.py").write_bytes(b"assert True\n")

        collected = srs.iter_canonical_files(synth)
        self.assertEqual(
            sorted(p.as_posix() for p in collected),
            ["SKILL.md", "references/doc.md"],
        )

        (synth / "SKILL.md").write_bytes(b"---\r\nname: crlf\r\n---\r\n")
        with self.assertRaises(ValueError):
            srs.iter_canonical_files(synth)


if __name__ == "__main__":
    unittest.main()
