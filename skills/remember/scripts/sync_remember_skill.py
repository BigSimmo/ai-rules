#!/usr/bin/env python3
"""Cross-agent deployer and parity verifier for the canonical remember skill.

Usage:
  python sync_remember_skill.py           # Sync remember/ deployables to all active targets
  python sync_remember_skill.py --check   # Verify byte-for-byte parity and link safety; exit non-zero on drift
"""

from __future__ import annotations

import argparse
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path

REQUIRED_TARGETS = (
    Path(".gemini/config/skills/remember"),
    Path(".claude/skills/remember"),
    Path(".codex/skills/remember"),
    Path(".agents/skills/remember"),
    Path("AppData/Local/hermes/skills/remember"),
)
CLOUD_MIRROR_TARGET = Path("hermes-cloud-mirror/skills/remember")
CLOUD_MIRROR_SKILLS_PARENT = Path("hermes-cloud-mirror/skills")

NON_DEPLOYABLE_ROOT_DIRS = {"scripts", "tests"}
IGNORED_NAMES = {"__pycache__", ".DS_Store", "Thumbs.db"}
IGNORED_SUFFIXES = {".pyc", ".pyo"}
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def _is_reparse_or_symlink(path: Path) -> bool:
    """Return True if path itself is a symlink, Windows reparse point, or broken link."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    if getattr(info, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
        return True
    if not path.exists():
        return True
    return False


def assert_safe_path(path: Path) -> None:
    """Reject symlinks, Windows reparse points, and broken links along path."""
    for component in (path, *path.parents):
        if _is_reparse_or_symlink(component):
            raise ValueError(f"symlink/reparse or broken link refused: {component}")


def iter_canonical_files(root: Path) -> dict[Path, bytes]:
    """Collect deployable relative file paths -> bytes under skills/remember/."""
    assert_safe_path(root)
    files: dict[Path, bytes] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dp = Path(dirpath)
        assert_safe_path(dp)
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d not in IGNORED_NAMES and not (dp == root and d in NON_DEPLOYABLE_ROOT_DIRS)
        )
        for d in dirnames:
            assert_safe_path(dp / d)
        for fname in sorted(filenames):
            if fname in IGNORED_NAMES or Path(fname).suffix in IGNORED_SUFFIXES:
                continue
            full = dp / fname
            assert_safe_path(full)
            rel = full.relative_to(root)
            if rel == Path("SKILL.md") or (len(rel.parts) >= 2 and rel.parts[0] == "references"):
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
    for dirpath, dirnames, filenames in os.walk(target_dir, followlinks=False):
        dp = Path(dirpath)
        assert_safe_path(dp)
        for d in list(dirnames):
            assert_safe_path(dp / d)
        for fname in filenames:
            full = dp / fname
            assert_safe_path(full)
            found[full.relative_to(target_dir)] = full
    return found


def atomic_write(dest: Path, data: bytes) -> None:
    """Write bytes atomically into dest after verifying parent and target link safety."""
    assert_safe_path(dest.parent)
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


def resolve_targets(home: Path) -> tuple[list[Path], list[Path]]:
    """Return (active_targets, skipped_targets) relative to home."""
    active = list(REQUIRED_TARGETS)
    skipped: list[Path] = []
    cloud_skills_parent = home / CLOUD_MIRROR_SKILLS_PARENT
    assert_safe_path(cloud_skills_parent)
    if cloud_skills_parent.is_dir():
        active.append(CLOUD_MIRROR_TARGET)
    else:
        skipped.append(CLOUD_MIRROR_TARGET)
    return active, skipped


def check_parity(source_root: Path, home: Path) -> list[str]:
    """Return a list of drift/link-error messages; empty list means full parity."""
    errors: list[str] = []
    canonical = iter_canonical_files(source_root)
    active_targets = list(REQUIRED_TARGETS)

    cloud_skills_parent = home / CLOUD_MIRROR_SKILLS_PARENT
    try:
        assert_safe_path(cloud_skills_parent)
        if cloud_skills_parent.is_dir():
            active_targets.append(CLOUD_MIRROR_TARGET)
    except ValueError as exc:
        errors.append(f"LINK ERROR:      {exc}")

    for rel_target in active_targets:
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
                if dest_file.is_dir():
                    errors.append(f"NOT A FILE:      {dest_file}")
                else:
                    errors.append(f"MISSING file:    {dest_file}")
            elif dest_file.read_bytes() != expected_bytes:
                errors.append(f"DIFFERS file:    {dest_file}")

        for rel_extra in sorted(set(existing) - set(canonical)):
            errors.append(f"EXTRA file:      {target_dir / rel_extra}")

    return errors


def sync_all(source_root: Path, home: Path) -> tuple[list[Path], list[Path]]:
    """Sync canonical deployable files into all active target directories."""
    canonical = iter_canonical_files(source_root)
    active_targets, skipped_targets = resolve_targets(home)

    for rel_target in active_targets:
        target_dir = home / rel_target
        assert_safe_path(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        existing = iter_target_files(target_dir)

        for rel_extra in sorted(set(existing) - set(canonical)):
            extra_path = target_dir / rel_extra
            assert_safe_path(extra_path)
            extra_path.unlink()
            print(f"removed extra    {extra_path}")

        for dirpath, _dirnames, _filenames in os.walk(target_dir, topdown=False, followlinks=False):
            dp = Path(dirpath)
            if dp != target_dir:
                assert_safe_path(dp)
                if not any(dp.iterdir()):
                    dp.rmdir()

        updated = 0
        for rel_file, expected_bytes in canonical.items():
            dest_file = target_dir / rel_file
            if dest_file.exists() or _is_reparse_or_symlink(dest_file):
                assert_safe_path(dest_file)
            if not dest_file.exists() or dest_file.read_bytes() != expected_bytes:
                atomic_write(dest_file, expected_bytes)
                updated += 1
        print(f"synced skill     {target_dir} ({updated} updated, {len(canonical)} total files)")

    for rel_skipped in skipped_targets:
        print(f"skipped optional {home / rel_skipped} (parent skills dir absent)")

    return active_targets, skipped_targets


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync and verify remember skill across coding agents.")
    parser.add_argument("--check", action="store_true", help="Verify parity and link safety without modifying files.")
    parser.add_argument("--home", type=Path, default=Path.home(), help="Override user home directory.")
    args = parser.parse_args(argv)

    source_root = Path(__file__).resolve().parent.parent
    home = Path(os.path.abspath(args.home))

    try:
        if args.check:
            errors = check_parity(source_root, home)
            active_count = len(REQUIRED_TARGETS)
            cloud_skills_parent = home / CLOUD_MIRROR_SKILLS_PARENT
            try:
                assert_safe_path(cloud_skills_parent)
                if cloud_skills_parent.is_dir():
                    active_count += 1
                else:
                    print(f"skipped optional {home / CLOUD_MIRROR_TARGET} (parent skills dir absent)")
            except ValueError:
                pass
            if errors:
                for line in errors:
                    print(line)
                print(f"CHECK FAILED: {len(errors)} issue(s) across {active_count} active target(s).")
                return 1
            print(f"CHECK OK: all {active_count} active target(s) match {source_root} (0 broken links).")
            return 0

        active_targets, _ = sync_all(source_root, home)
        errors = check_parity(source_root, home)
        if errors:
            for line in errors:
                print(line)
            print(f"POST-SYNC VERIFY FAILED: {len(errors)} issue(s).")
            return 1
        print(f"SYNC OK: verified {len(active_targets)} active target(s).")
        return 0
    except (ValueError, OSError, shutil.Error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
