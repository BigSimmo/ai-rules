#!/usr/bin/env python3
"""Cross-agent deployer and parity verifier for the canonical prompt-library skill.

Usage:
  python sync_prompt_skill.py           # Sync prompt-library/ and store-prompt.md to all targets
  python sync_prompt_skill.py --check   # Verify byte-for-byte parity and link safety; exit non-zero on drift
"""

from __future__ import annotations

import argparse
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path

SKILL_TARGETS = (
    Path(".gemini/config/skills/prompt-library"),
    Path(".claude/skills/prompt-library"),
    Path(".codex/skills/prompt-library"),
    Path(".agents/skills/prompt-library"),
    Path(".config/opencode/skills/prompt-library"),
    Path(".copilot/skills/prompt-library"),
    Path("AppData/Local/hermes/skills/josh-ops/prompt-library"),
    Path(".grok/skills/prompt-library"),
    Path("hermes-cloud-mirror/skills/josh-ops/prompt-library"),
    Path(".trae/skills/prompt-library"),
    Path(".commandcode/skills/prompt-library"),
)

WORKFLOW_SOURCE = Path("workflows/store-prompt.md")
WORKFLOW_TARGETS = (
    Path(".gemini/antigravity/global_workflows/store-prompt.md"),
    Path(".claude/commands/store-prompt.md"),
    Path(".codex/prompts/store-prompt.md"),
    Path(".grok/commands/store-prompt.md"),
    Path(".config/opencode/command/store-prompt.md"),
    Path(".config/opencode/commands/store-prompt.md"),
)

IGNORED_NAMES = {"__pycache__", ".DS_Store", "Thumbs.db"}
IGNORED_SUFFIXES = {".pyc", ".pyo"}
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def _is_reparse_or_symlink(path: Path) -> bool:
    """Return True if path itself is a symlink, Windows junction, or broken link."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    if getattr(info, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
        return True
    # Detect broken links where lstat succeeded but stat/exists fails
    if not path.exists():
        return True
    return False


def assert_safe_path(path: Path) -> None:
    """Reject symlinks, Windows junctions/reparse points, and broken links along path."""
    for component in (path, *path.parents):
        if _is_reparse_or_symlink(component):
            raise ValueError(f"symlink/reparse or broken link refused: {component}")


def _raise_walk_error(error: OSError) -> None:
    raise error


def iter_canonical_files(root: Path) -> dict[Path, bytes]:
    """Collect canonical relative file paths -> bytes under the skill root."""
    assert_safe_path(root)
    files: dict[Path, bytes] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=_raise_walk_error):
        dp = Path(dirpath)
        assert_safe_path(dp)
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_NAMES)
        for d in dirnames:
            assert_safe_path(dp / d)
        for fname in sorted(filenames):
            if fname in IGNORED_NAMES or Path(fname).suffix in IGNORED_SUFFIXES:
                continue
            full = dp / fname
            assert_safe_path(full)
            rel = full.relative_to(root)
            files[rel] = full.read_bytes()
    skill_md = files.get(Path("SKILL.md"))
    if skill_md is None:
        raise ValueError(f"missing canonical SKILL.md under {root}")
    if not skill_md.startswith(b"---\n"):
        raise ValueError("SKILL.md frontmatter must start with LF ('---\\n') for cross-agent validators")
    return files


def iter_target_files(target_dir: Path) -> dict[Path, Path]:
    """Collect existing relative file paths under a target skill directory."""
    assert_safe_path(target_dir)
    found: dict[Path, Path] = {}
    if not target_dir.exists():
        return found
    for dirpath, dirnames, filenames in os.walk(target_dir, followlinks=False, onerror=_raise_walk_error):
        dp = Path(dirpath)
        assert_safe_path(dp)
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_NAMES)
        for d in dirnames:
            assert_safe_path(dp / d)
        for fname in filenames:
            if fname in IGNORED_NAMES or Path(fname).suffix in IGNORED_SUFFIXES:
                continue
            full = dp / fname
            assert_safe_path(full)
            found[full.relative_to(target_dir)] = full
    return found


def atomic_write(dest: Path, data: bytes) -> None:
    """Write bytes atomically into dest after verifying parent safety."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    assert_safe_path(dest.parent)
    if dest.exists() or _is_reparse_or_symlink(dest):
        assert_safe_path(dest)
    fd, tmp_name = tempfile.mkstemp(prefix=".skill-sync-", dir=dest.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, dest)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def check_parity(source_root: Path, home: Path) -> list[str]:
    """Return a list of drift/link-error messages; empty list means full parity."""
    errors: list[str] = []
    canonical = iter_canonical_files(source_root)
    workflow_bytes = canonical.get(WORKFLOW_SOURCE)
    if workflow_bytes is None:
        errors.append(f"MISSING canonical workflow: {source_root / WORKFLOW_SOURCE}")

    for rel_target in SKILL_TARGETS:
        target_dir = home / rel_target
        try:
            assert_safe_path(target_dir)
            if not target_dir.is_dir():
                errors.append(f"MISSING dir:     {target_dir}")
                continue
            existing = iter_target_files(target_dir)
        except ValueError as exc:
            errors.append(f"LINK ERROR:      {exc}")
            continue

        for rel_file, expected_bytes in canonical.items():
            dest_file = target_dir / rel_file
            if rel_file not in existing:
                errors.append(f"MISSING file:    {dest_file}")
            elif dest_file.read_bytes() != expected_bytes:
                errors.append(f"DIFFERS file:    {dest_file}")

        for rel_extra in sorted(set(existing) - set(canonical)):
            errors.append(f"EXTRA file:      {target_dir / rel_extra}")

    if workflow_bytes is not None:
        for rel_wf in WORKFLOW_TARGETS:
            wf_dest = home / rel_wf
            try:
                assert_safe_path(wf_dest)
                if not wf_dest.is_file():
                    errors.append(f"MISSING wf:      {wf_dest}")
                elif wf_dest.read_bytes() != workflow_bytes:
                    errors.append(f"DIFFERS wf:      {wf_dest}")
            except ValueError as exc:
                errors.append(f"LINK ERROR:      {exc}")

    return errors


def sync_all(source_root: Path, home: Path) -> None:
    """Sync canonical skill package and workflow files into all target directories."""
    canonical = iter_canonical_files(source_root)
    workflow_bytes = canonical.get(WORKFLOW_SOURCE)
    if workflow_bytes is None:
        raise ValueError(f"missing canonical workflow: {source_root / WORKFLOW_SOURCE}")

    for rel_target in SKILL_TARGETS:
        target_dir = home / rel_target
        assert_safe_path(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        existing = iter_target_files(target_dir)

        for rel_extra in sorted(set(existing) - set(canonical)):
            extra_path = target_dir / rel_extra
            extra_path.unlink()
            print(f"removed extra    {extra_path}")

        # Clean empty leftover subdirectories inside target_dir
        for dirpath, dirnames, filenames in os.walk(target_dir, topdown=False, followlinks=False, onerror=_raise_walk_error):
            dp = Path(dirpath)
            if any(part in IGNORED_NAMES for part in dp.relative_to(target_dir).parts):
                continue
            if dp != target_dir and not any(dp.iterdir()):
                dp.rmdir()

        updated = 0
        for rel_file, expected_bytes in canonical.items():
            dest_file = target_dir / rel_file
            if not dest_file.exists() or dest_file.read_bytes() != expected_bytes:
                atomic_write(dest_file, expected_bytes)
                updated += 1
        print(f"synced skill     {target_dir} ({updated} updated, {len(canonical)} total files)")

    for rel_wf in WORKFLOW_TARGETS:
        wf_dest = home / rel_wf
        assert_safe_path(wf_dest)
        if not wf_dest.exists() or wf_dest.read_bytes() != workflow_bytes:
            atomic_write(wf_dest, workflow_bytes)
            print(f"synced workflow  {wf_dest}")
        else:
            print(f"same workflow    {wf_dest}")


def default_home() -> Path:
    return Path(os.environ.get("HOME") or os.environ.get("USERPROFILE") or Path.home())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync and verify prompt-library skill across coding agents.")
    parser.add_argument("--check", action="store_true", help="Verify parity and link safety without modifying files.")
    parser.add_argument("--home", type=Path, default=default_home(), help="Override user home directory.")
    args = parser.parse_args(argv)

    source_root = Path(__file__).resolve().parent.parent
    home = args.home.resolve() if args.home.exists() else args.home

    try:
        if args.check:
            errors = check_parity(source_root, home)
            if errors:
                for line in errors:
                    print(line)
                print(f"CHECK FAILED: {len(errors)} issue(s) across {len(SKILL_TARGETS)} skill dirs and {len(WORKFLOW_TARGETS)} workflows.")
                return 1
            print(f"CHECK OK: all {len(SKILL_TARGETS)} skill dirs and {len(WORKFLOW_TARGETS)} workflows match {source_root} (0 broken links).")
            return 0

        sync_all(source_root, home)
        errors = check_parity(source_root, home)
        if errors:
            for line in errors:
                print(line)
            print(f"POST-SYNC VERIFY FAILED: {len(errors)} issue(s).")
            return 1
        print(f"SYNC OK: verified {len(SKILL_TARGETS)} skill dirs and {len(WORKFLOW_TARGETS)} workflows.")
        return 0
    except (ValueError, OSError, shutil.Error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
