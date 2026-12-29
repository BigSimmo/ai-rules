"""Offline tests for scripts/soul-managed-block.py: managed-block write into SOUL.md with dry-run, backup and undo."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = ROOT / 'scripts' / 'soul-managed-block.py'
BEGIN = '<!-- BEGIN:josh-hermes-shared-core -->'
END = '<!-- END:josh-hermes-shared-core -->'
LEGACY_BEGIN = '<!-- BEGIN ai-rules managed block -->'
LEGACY_END = '<!-- END ai-rules managed block -->'


class SoulTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.soul = self.tmp / 'SOUL.md'
        self.src = self.tmp / 'core.md'
        self.src.write_text('synthetic rule line 1\nsynthetic rule line 2\n')
        self.head = '# Soul\nHand-written persona text.\n\n'
        self.tail = '\n## After\nMore hand-written text, no trailing newline'
        self.soul.write_text(f'{self.head}{BEGIN}\nold block text\n{END}{self.tail}')

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_py(self, *args):
        return subprocess.run([sys.executable, '-I', str(PY), *args], capture_output=True, text=True, timeout=30)

    def apply(self, *extra):
        return self.run_py('--soul', str(self.soul), '--source', str(self.src), *extra)

    def backups(self):
        return sorted(self.tmp.glob('SOUL.md.ai-rules-bak.josh-hermes-shared-core-*'))

    def test_only_the_block_changes_and_the_rest_is_byte_identical(self):
        r = self.apply(); self.assertEqual(r.returncode, 0, r.stderr)
        want = f'{self.head}{BEGIN}\nsynthetic rule line 1\nsynthetic rule line 2\n{END}{self.tail}'
        self.assertEqual(self.soul.read_text(), want)
        self.assertEqual(len(self.backups()), 1)

    def test_dry_run_writes_nothing(self):
        before = self.soul.read_bytes()
        r = self.apply('--dry-run'); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('would change', r.stdout)
        self.assertEqual(self.soul.read_bytes(), before); self.assertEqual(self.backups(), [])

    def test_second_apply_is_unchanged_and_makes_no_backup(self):
        self.apply(); n = len(self.backups()); mtime = self.soul.stat().st_mtime_ns
        r = self.apply(); self.assertEqual(r.returncode, 0, r.stderr); self.assertIn('unchanged', r.stdout)
        self.assertEqual(len(self.backups()), n); self.assertEqual(self.soul.stat().st_mtime_ns, mtime)

    def test_undo_restores_the_previous_file_and_steps_back(self):
        original = self.soul.read_bytes()
        self.apply(); self.src.write_text('synthetic rule v2\n'); self.apply()
        self.assertEqual(len(self.backups()), 2)
        r = self.run_py('--soul', str(self.soul), '--undo'); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('synthetic rule line 1', self.soul.read_text())
        r = self.run_py('--soul', str(self.soul), '--undo'); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.soul.read_bytes(), original)
        r = self.run_py('--soul', str(self.soul), '--undo'); self.assertEqual(r.returncode, 66, r.stderr)

    def test_undo_dry_run_changes_nothing_and_keeps_the_backup(self):
        self.apply()
        soul_before = self.soul.read_bytes(); baks = self.backups(); baks_bytes = [b.read_bytes() for b in baks]
        self.assertEqual(len(baks), 1)
        r = self.run_py('--soul', str(self.soul), '--undo', '--dry-run'); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('would restore', r.stdout)
        self.assertEqual(self.soul.read_bytes(), soul_before)
        self.assertEqual(self.backups(), baks); self.assertEqual([b.read_bytes() for b in self.backups()], baks_bytes)

    def test_missing_markers_are_refused_unless_append_is_asked_for(self):
        self.soul.write_text('# Soul\nno markers here\n')
        before = self.soul.read_bytes()
        r = self.apply(); self.assertEqual(r.returncode, 3, r.stderr); self.assertEqual(self.soul.read_bytes(), before)
        r = self.apply('--append-if-missing'); self.assertEqual(r.returncode, 0, r.stderr)
        text = self.soul.read_text()
        self.assertTrue(text.startswith('# Soul\nno markers here\n')); self.assertEqual(text.count(BEGIN), 1)
        self.assertIn('synthetic rule line 2', text)

    def test_broken_marker_layouts_are_refused_untouched(self):
        for label, text in (('two begins', f'{BEGIN}\na\n{BEGIN}\nb\n{END}\n'), ('end first', f'{END}\n{BEGIN}\n'),
                            ('begin only', f'x\n{BEGIN}\ny\n'), ('end only', f'x\n{END}\n'), ('two blocks', f'{BEGIN}\n{END}\n{BEGIN}\n{END}\n')):
            self.soul.write_text(text); before = self.soul.read_bytes()
            r = self.apply('--append-if-missing'); self.assertEqual(r.returncode, 1, (label, r.stderr))
            self.assertEqual(self.soul.read_bytes(), before, label); self.assertEqual(self.backups(), [], label)

    def test_source_that_would_break_the_markers_or_is_empty_is_refused(self):
        before = self.soul.read_bytes()
        for label, text in (('has end marker', f'x\n{END}\n'), ('has begin marker', f'{BEGIN}\n'), ('empty', ''), ('blank', '\n\n')):
            self.src.write_text(text)
            r = self.apply(); self.assertEqual(r.returncode, 1, (label, r.stderr)); self.assertEqual(self.soul.read_bytes(), before, label)
        r = self.run_py('--soul', str(self.soul), '--source', str(self.tmp / 'missing.md')); self.assertEqual(r.returncode, 1)

    def test_file_mode_is_kept_and_a_symlinked_soul_is_refused(self):
        if os.name != 'nt':
            self.soul.chmod(0o640); self.apply(); self.assertEqual(self.soul.stat().st_mode & 0o777, 0o640)
            self.assertEqual(self.backups()[0].stat().st_mode & 0o777, 0o640)
        else:
            self.apply(); self.assertEqual(len(self.backups()), 1)
        real = self.tmp / 'real.md'; real.write_text(f'{BEGIN}\nold\n{END}\n'); before = real.read_bytes()
        link = self.tmp / 'link.md'; link.symlink_to(real)
        r = self.run_py('--soul', str(link), '--source', str(self.src)); self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('symlink', r.stderr)
        self.assertTrue(link.is_symlink()); self.assertEqual(real.read_bytes(), before)
        self.assertEqual(list(self.tmp.glob('real.md.ai-rules-*')), [])
        r = self.run_py('--soul', str(link), '--undo'); self.assertEqual(r.returncode, 1, r.stderr)

    # ---------------------------------------------------------------- PR 706 review follow-ups
    def test_undo_keeps_edits_made_outside_the_block_and_keeps_a_copy(self):
        self.apply()
        edited = self.soul.read_text().replace('Hand-written persona text.', 'Hand-written persona text, edited later.') + '\nline added after update\n'
        self.soul.write_text(edited)
        r = self.run_py('--soul', str(self.soul), '--undo'); self.assertEqual(r.returncode, 0, r.stderr)
        text = self.soul.read_text()
        self.assertIn('edited later', text); self.assertIn('line added after update', text)
        self.assertIn(f'{BEGIN}\nold block text\n{END}', text); self.assertNotIn('synthetic rule', text)
        keeps = sorted(self.tmp.glob('SOUL.md.ai-rules-pre-undo.josh-hermes-shared-core-*'))
        self.assertEqual(len(keeps), 1); self.assertEqual(keeps[0].read_text(), edited)
        self.assertEqual(self.backups(), [])

    def test_undo_after_append_removes_the_appended_block_only(self):
        self.soul.write_text('# Soul\nno markers here\n'); original = self.soul.read_bytes()
        r = self.apply('--append-if-missing'); self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_py('--soul', str(self.soul), '--undo'); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.soul.read_bytes(), original)
        self.soul.write_text('# Soul\nno markers here\n'); self.apply('--append-if-missing')
        self.soul.write_text('# Soul edited\n' + self.soul.read_text().split('\n', 1)[1])
        r = self.run_py('--soul', str(self.soul), '--undo'); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.soul.read_text(), '# Soul edited\nno markers here\n')

    def test_undo_refuses_when_the_current_block_is_broken(self):
        self.apply(); self.soul.write_text('# Soul\nmarkers removed by hand\n'); before = self.soul.read_bytes()
        r = self.run_py('--soul', str(self.soul), '--undo'); self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(self.soul.read_bytes(), before); self.assertEqual(len(self.backups()), 1)

    @unittest.skipUnless(hasattr(os, 'geteuid') and os.geteuid() == 0, 'needs root to hand a file to another owner')
    def test_owner_and_group_are_kept_when_run_as_root(self):
        self.soul.chmod(0o644); os.chown(self.soul, 65534, 65534)
        r = self.apply(); self.assertEqual(r.returncode, 0, r.stderr)
        for p in (self.soul, self.backups()[0]):
            st = p.stat(); self.assertEqual((st.st_uid, st.st_gid, st.st_mode & 0o777), (65534, 65534, 0o644), p.name)
        r = self.run_py('--soul', str(self.soul), '--undo'); self.assertEqual(r.returncode, 0, r.stderr)
        for p in [self.soul, *self.tmp.glob('SOUL.md.ai-rules-pre-undo.*')]:
            st = p.stat(); self.assertEqual((st.st_uid, st.st_gid), (65534, 65534), p.name)

    @unittest.skipUnless(hasattr(os, 'geteuid') and hasattr(os, 'getegid') and hasattr(os, 'fchown'), 'POSIX uid/gid only')
    def test_owner_change_is_attempted_and_a_refusal_is_silent(self):
        # in-process, so it runs without root: fchown raising PermissionError must not stop the write
        import importlib.util
        from unittest import mock
        spec = importlib.util.spec_from_file_location('smb', PY); smb = importlib.util.module_from_spec(spec); spec.loader.exec_module(smb)
        st = os.stat(self.soul)
        fake = os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, os.geteuid() + 1, os.getegid() + 1,
                               st.st_size, st.st_atime, st.st_mtime, st.st_ctime))
        calls = []
        def deny(fd, uid, gid):
            calls.append((uid, gid)); raise PermissionError(1, 'Operation not permitted')
        with mock.patch.object(smb.os, 'fchown', deny):
            smb.write_atomic(str(self.soul), b'new bytes\n', fake)
        self.assertEqual(calls, [(os.geteuid() + 1, os.getegid() + 1)])
        self.assertEqual(self.soul.read_bytes(), b'new bytes\n')
        self.assertEqual(list(self.tmp.glob('.SOUL.md.ai-rules-tmp-*')), [])

    def test_temp_file_is_new_and_never_written_through_a_planted_symlink(self):
        victim = self.tmp / 'victim'; victim.write_text('do not touch\n')
        for pid_guess in range(os.getpid(), os.getpid() + 50):  # the old predictable names
            (self.tmp / f'SOUL.md.ai-rules-tmp-{pid_guess}').symlink_to(victim)
        r = self.apply(); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(victim.read_text(), 'do not touch\n')
        self.assertIn('synthetic rule line 1', self.soul.read_text()); self.assertFalse(self.soul.is_symlink())
        self.assertEqual(list(self.tmp.glob('.SOUL.md.ai-rules-tmp-*')), [])

    def test_markers_count_only_on_their_own_lines(self):
        prose = f'# Soul\nThe block sits between `{BEGIN}` and `{END}` lines.\n'
        self.soul.write_text(prose + f'  {BEGIN}  \nold\n\t{END}\ntail\n')
        r = self.apply(); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.soul.read_text(), prose + f'  {BEGIN}  \nsynthetic rule line 1\nsynthetic rule line 2\n\t{END}\ntail\n')
        # quoted markers alone are not a block: refused as missing (3), and --append-if-missing adds a real one
        self.soul.write_text(prose); before = self.soul.read_bytes()
        r = self.apply(); self.assertEqual(r.returncode, 3, r.stderr); self.assertEqual(self.soul.read_bytes(), before)
        r = self.apply('--append-if-missing'); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.soul.read_text().startswith(prose))
        # a marker with other text on its line does not count either
        self.soul.write_text(f'note {BEGIN}\n{BEGIN}\nold\n{END} trailing words\n{END}\n')
        r = self.apply(); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.soul.read_text(), f'note {BEGIN}\n{BEGIN}\nsynthetic rule line 1\nsynthetic rule line 2\n{END}\n')

    def test_crlf_files_keep_their_line_endings_outside_the_block(self):
        self.soul.write_bytes(f'# Soul\r\n{BEGIN}\r\nold\r\n{END}\r\nafter\r\n'.encode())
        r = self.apply(); self.assertEqual(r.returncode, 0, r.stderr)
        data = self.soul.read_bytes()
        self.assertTrue(data.startswith(b'# Soul\r\n')); self.assertTrue(data.endswith(f'{END}\r\nafter\r\n'.encode()))

    def test_only_the_newest_ten_backups_are_kept(self):
        for i in range(13):
            self.src.write_text(f'synthetic rule {i}\n'); self.apply()
        self.assertEqual(len(self.backups()), 10)

    def test_missing_soul_file_is_refused_not_created(self):
        r = self.run_py('--soul', str(self.tmp / 'nope.md'), '--source', str(self.src)); self.assertEqual(r.returncode, 1)
        self.assertFalse((self.tmp / 'nope.md').exists())

    def test_annotated_begin_marker_matches_and_updates_in_place(self):
        annotated = '<!-- BEGIN:josh-hermes-shared-core source=core.md sha256=deadbeef -->'
        self.soul.write_text(f'# Soul\n{annotated}\nold\n{END}\ntail\n')
        r = self.apply()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            self.soul.read_text(),
            f'# Soul\n{annotated}\nsynthetic rule line 1\nsynthetic rule line 2\n{END}\ntail\n',
        )

    def test_block_name_and_legacy_markers_and_invalid_name(self):
        custom_b, custom_e = '<!-- BEGIN:core-facts -->', '<!-- END:core-facts -->'
        self.soul.write_text(f'# Soul\n{custom_b}\nold\n{custom_e}\n')
        r = self.apply('--block-name', 'core-facts')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.soul.read_text(), f'# Soul\n{custom_b}\nsynthetic rule line 1\nsynthetic rule line 2\n{custom_e}\n')

        self.soul.write_text(f'# Soul\n{LEGACY_BEGIN}\nold\n{LEGACY_END}\n')
        self.assertEqual(self.apply().returncode, 3)  # default marker is josh-hermes-shared-core
        r_leg = self.apply('--legacy-markers')
        self.assertEqual(r_leg.returncode, 0, r_leg.stderr)
        self.assertIn('synthetic rule line 1', self.soul.read_text())

        r_bad = self.apply('--block-name', 'bad name/../../x')
        self.assertEqual(r_bad.returncode, 64)

        self.src.write_text('x\n<!-- BEGIN:josh-hermes-shared-core source=evil -->\n')
        self.soul.write_text(f'{BEGIN}\nold\n{END}\n')
        self.assertEqual(self.apply().returncode, 1)

    def test_multiple_blocks_keep_independent_undo_histories(self):
        custom_b, custom_e = '<!-- BEGIN:core-facts -->', '<!-- END:core-facts -->'
        self.soul.write_text(
            f'# Soul\n{BEGIN}\ncore v0\n{END}\n\n{custom_b}\nfacts v0\n{custom_e}\n'
        )
        self.src.write_text('core v1\n')
        self.assertEqual(self.apply().returncode, 0)
        self.src.write_text('facts v1\n')
        self.assertEqual(self.apply('--block-name', 'core-facts').returncode, 0)
        text = self.soul.read_text()
        self.assertIn(f'{BEGIN}\ncore v1\n{END}', text)
        self.assertIn(f'{custom_b}\nfacts v1\n{custom_e}', text)

        # Undoing default core block must restore core v0 without consuming core-facts's backup or reverting core-facts.
        r1 = self.run_py('--soul', str(self.soul), '--undo')
        self.assertEqual(r1.returncode, 0, r1.stderr)
        text = self.soul.read_text()
        self.assertIn(f'{BEGIN}\ncore v0\n{END}', text)
        self.assertIn(f'{custom_b}\nfacts v1\n{custom_e}', text)
        self.assertEqual(len(list(self.tmp.glob('SOUL.md.ai-rules-bak.core-facts-*'))), 1)

        # Undoing core-facts next must still restore facts v0 cleanly.
        r2 = self.run_py('--soul', str(self.soul), '--undo', '--block-name', 'core-facts')
        self.assertEqual(r2.returncode, 0, r2.stderr)
        text = self.soul.read_text()
        self.assertIn(f'{BEGIN}\ncore v0\n{END}', text)
        self.assertIn(f'{custom_b}\nfacts v0\n{custom_e}', text)
        self.assertEqual(self.run_py('--soul', str(self.soul), '--undo', '--block-name', 'core-facts').returncode, 66)

    def test_legacy_undo_falls_back_to_pre_upgrade_backups(self):
        # Simulate pre-upgrade backups named SOUL.md.ai-rules-bak-* (pre-append and legacy update).
        pre_append = '# Soul\nHand-written persona text.\n'
        bak1 = self.tmp / 'SOUL.md.ai-rules-bak-0000000001'
        bak1.write_text(pre_append)
        bak2 = self.tmp / 'SOUL.md.ai-rules-bak-0000000002'
        bak2.write_text(f'{pre_append}\n{LEGACY_BEGIN}\nlegacy v0\n{LEGACY_END}\n')
        self.soul.write_text(f'# Soul\nHand-written persona text, edited later.\n\n{LEGACY_BEGIN}\nlegacy v1\n{LEGACY_END}\n')

        # Dry-run selects newest pre-upgrade legacy backup without modifying anything.
        before = self.soul.read_bytes()
        r_dry = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo', '--dry-run')
        self.assertEqual(r_dry.returncode, 0, r_dry.stderr)
        self.assertIn('SOUL.md.ai-rules-bak-0000000002', r_dry.stdout)
        self.assertEqual(self.soul.read_bytes(), before)
        self.assertTrue(bak2.exists())

        # First undo restores legacy v0, keeps post-update outside edits, and writes legacy-pre-undo snapshot.
        r1 = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r1.returncode, 0, r1.stderr)
        text = self.soul.read_text()
        self.assertIn('edited later', text)
        self.assertIn(f'{LEGACY_BEGIN}\nlegacy v0\n{LEGACY_END}', text)
        self.assertFalse(bak2.exists())
        self.assertTrue(bak1.exists())
        self.assertEqual(len(list(self.tmp.glob('SOUL.md.ai-rules-legacy-pre-undo-*'))), 1)
        self.assertEqual(list(self.tmp.glob('SOUL.md.ai-rules-pre-undo-*')), [])
        self.assertEqual(list(self.tmp.glob('SOUL.md.ai-rules-pre-undo.legacy-*')), [])

        # Second undo restores pre-append backup (removes appended legacy block, keeps outside edits).
        r2 = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(self.soul.read_text(), '# Soul\nHand-written persona text, edited later.\n')
        self.assertFalse(bak1.exists())

        # Third undo has no remaining backups.
        r3 = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r3.returncode, 66, r3.stderr)

    def test_legacy_undo_skips_default_corrupt_and_symlink_backups_in_mixed_history(self):
        # 1. Default-block-only ai-rules-bak-* must never be restored or deleted by --legacy-markers --undo.
        self.soul.write_text(f'# Soul\n{LEGACY_BEGIN}\nlegacy v1\n{LEGACY_END}\n')
        default_only = self.tmp / 'SOUL.md.ai-rules-bak-0000000001'
        default_only.write_text(f'# Soul\n{BEGIN}\ncore v0\n{END}\n')
        before = self.soul.read_bytes()
        r_none = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r_none.returncode, 66, r_none.stderr)
        self.assertEqual(self.soul.read_bytes(), before)
        self.assertTrue(default_only.exists())

        # 2. Mixed history: skips newer default-only, corrupt-legacy, and symlink backups, falling through to older valid legacy backup.
        default_only.unlink()
        valid_legacy = self.tmp / 'SOUL.md.ai-rules-bak-0000000001'
        valid_legacy.write_text(f'# Soul\n{LEGACY_BEGIN}\nlegacy v0\n{LEGACY_END}\n')
        corrupt_legacy = self.tmp / 'SOUL.md.ai-rules-bak-0000000002'
        corrupt_legacy.write_text(f'# Soul\n{LEGACY_BEGIN}\nmissing end marker\n')
        outside_target = self.tmp / 'outside.md'
        outside_target.write_text(f'# Soul\n{LEGACY_BEGIN}\nshould not read\n{LEGACY_END}\n')
        symlink_bak = self.tmp / 'SOUL.md.ai-rules-bak-0000000003'
        symlink_bak.symlink_to(outside_target)
        newer_default = self.tmp / 'SOUL.md.ai-rules-bak-0000000004'
        newer_default.write_text(f'# Soul\n{BEGIN}\ncore v0\n{END}\n')

        r_fallthrough = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r_fallthrough.returncode, 0, r_fallthrough.stderr)
        self.assertEqual(self.soul.read_text(), f'# Soul\n{LEGACY_BEGIN}\nlegacy v0\n{LEGACY_END}\n')
        self.assertFalse(valid_legacy.exists())
        self.assertTrue(newer_default.exists())
        self.assertTrue(corrupt_legacy.exists())
        self.assertTrue(symlink_bak.is_symlink())
        self.assertTrue(outside_target.exists())

        # 3. Dual-block file: default-block update backup (contains both markers, only default changed) is not stolen by legacy undo.
        for p in (corrupt_legacy, symlink_bak, newer_default):
            p.unlink()
        self.soul.write_text(f'# Soul\n{BEGIN}\ncore v0\n{END}\n\n{LEGACY_BEGIN}\nlegacy v0\n{LEGACY_END}\n')
        self.src.write_text('core v1\n')
        self.assertEqual(self.apply().returncode, 0)
        r_dual = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r_dual.returncode, 66, r_dual.stderr)
        self.assertEqual(len(self.backups()), 1)
        # Default undo still cleanly restores core v0.
        r_def = self.run_py('--soul', str(self.soul), '--undo')
        self.assertEqual(r_def.returncode, 0, r_def.stderr)
        self.assertIn(f'{BEGIN}\ncore v0\n{END}', self.soul.read_text())

        # 4. Annotated default BEGIN marker in ai-rules-bak-* is also skipped by --legacy-markers --undo.
        annotated_default = self.tmp / 'SOUL.md.ai-rules-bak-0000000005'
        annotated_default.write_text(f'# Soul\n<!-- BEGIN:josh-hermes-shared-core source=core.md -->\ncore v0\n{END}\n')
        r_ann = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r_ann.returncode, 66, r_ann.stderr)
        self.assertTrue(annotated_default.exists())
        annotated_default.unlink()

        # 5. Dual-block file where default --append-if-missing created a backup without default markers (legacy unchanged) is not stolen.
        self.soul.write_text(f'# Soul\n{LEGACY_BEGIN}\nlegacy v1\n{LEGACY_END}\n')
        self.src.write_text('core v1\n')
        self.assertEqual(self.apply('--append-if-missing').returncode, 0)
        r_def_append = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r_def_append.returncode, 66, r_def_append.stderr)
        self.assertEqual(len(self.backups()), 1)
        self.assertEqual(self.run_py('--soul', str(self.soul), '--undo').returncode, 0)

        # 6. Dual-block file with a genuine pre-upgrade legacy backup (default unchanged, legacy changed) still restores cleanly.
        dual_pre = self.tmp / 'SOUL.md.ai-rules-bak-0000000006'
        dual_pre.write_text(f'# Soul\n{BEGIN}\ncore v0\n{END}\n\n{LEGACY_BEGIN}\nlegacy v0\n{LEGACY_END}\n')
        self.soul.write_text(f'# Soul\n{BEGIN}\ncore v0\n{END}\n\n{LEGACY_BEGIN}\nlegacy v1\n{LEGACY_END}\n')
        r_dual_leg = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r_dual_leg.returncode, 0, r_dual_leg.stderr)
        self.assertIn(f'{BEGIN}\ncore v0\n{END}', self.soul.read_text())
        self.assertIn(f'{LEGACY_BEGIN}\nlegacy v0\n{LEGACY_END}', self.soul.read_text())
        self.assertFalse(dual_pre.exists())

    def test_legacy_undo_prefers_namespaced_legacy_backups_before_fallback(self):
        # Pre-upgrade backup holds legacy v0; current holds legacy v1.
        bak_old = self.tmp / 'SOUL.md.ai-rules-bak-0000000001'
        bak_old.write_text(f'# Soul\n{LEGACY_BEGIN}\nlegacy v0\n{LEGACY_END}\n')
        self.soul.write_text(f'# Soul\n{LEGACY_BEGIN}\nlegacy v1\n{LEGACY_END}\n')

        # Post-upgrade --legacy-markers update creates ai-rules-legacy-bak-0000000001 (legacy v1) and writes legacy v2.
        self.src.write_text('legacy v2\n')
        r_upd = self.apply('--legacy-markers')
        self.assertEqual(r_upd.returncode, 0, r_upd.stderr)
        self.assertIn(f'{LEGACY_BEGIN}\nlegacy v2\n{LEGACY_END}', self.soul.read_text())
        self.assertEqual(len(list(self.tmp.glob('SOUL.md.ai-rules-legacy-bak-*'))), 1)
        self.assertEqual(list(self.tmp.glob('SOUL.md.ai-rules-bak.legacy-*')), [])

        # First undo uses ai-rules-legacy-bak backup (v2 -> v1) and leaves pre-upgrade backup intact.
        r1 = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertIn(f'{LEGACY_BEGIN}\nlegacy v1\n{LEGACY_END}', self.soul.read_text())
        self.assertEqual(list(self.tmp.glob('SOUL.md.ai-rules-legacy-bak-*')), [])
        self.assertTrue(bak_old.exists())

        # Second undo falls back to pre-upgrade backup (v1 -> v0).
        r2 = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn(f'{LEGACY_BEGIN}\nlegacy v0\n{LEGACY_END}', self.soul.read_text())
        self.assertFalse(bak_old.exists())

        # Third undo exits 66.
        r3 = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r3.returncode, 66, r3.stderr)

    def test_legacy_markers_and_block_name_legacy_keep_disjoint_backup_namespaces(self):
        named_b, named_e = '<!-- BEGIN:legacy -->', '<!-- END:legacy -->'
        self.soul.write_text(
            f'# Soul\n{LEGACY_BEGIN}\norig v0\n{LEGACY_END}\n\n{named_b}\nnamed v0\n{named_e}\n'
        )

        # 1. Exact Codex repro: update --legacy-markers, update --block-name legacy, then undo each.
        self.src.write_text('orig v1\n')
        self.assertEqual(self.apply('--legacy-markers').returncode, 0)
        self.assertEqual(len(list(self.tmp.glob('SOUL.md.ai-rules-legacy-bak-*'))), 1)
        self.assertEqual(list(self.tmp.glob('SOUL.md.ai-rules-bak.legacy-*')), [])

        self.src.write_text('named v1\n')
        self.assertEqual(self.apply('--block-name', 'legacy').returncode, 0)
        self.assertEqual(len(list(self.tmp.glob('SOUL.md.ai-rules-legacy-bak-*'))), 1)
        self.assertEqual(len(list(self.tmp.glob('SOUL.md.ai-rules-bak.legacy-*'))), 1)
        self.assertEqual(self.backups(), [])

        # Undoing --legacy-markers restores orig v0 without touching named v1 or ai-rules-bak.legacy-*.
        r1 = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r1.returncode, 0, r1.stderr)
        text = self.soul.read_text()
        self.assertIn(f'{LEGACY_BEGIN}\norig v0\n{LEGACY_END}', text)
        self.assertIn(f'{named_b}\nnamed v1\n{named_e}', text)
        self.assertEqual(list(self.tmp.glob('SOUL.md.ai-rules-legacy-bak-*')), [])
        self.assertEqual(len(list(self.tmp.glob('SOUL.md.ai-rules-legacy-pre-undo-*'))), 1)
        self.assertEqual(len(list(self.tmp.glob('SOUL.md.ai-rules-bak.legacy-*'))), 1)
        self.assertEqual(list(self.tmp.glob('SOUL.md.ai-rules-pre-undo.legacy-*')), [])

        # Second --legacy-markers --undo exits 66 and still leaves ai-rules-bak.legacy-* intact.
        r1_exhaust = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r1_exhaust.returncode, 66, r1_exhaust.stderr)
        self.assertEqual(len(list(self.tmp.glob('SOUL.md.ai-rules-bak.legacy-*'))), 1)

        # Undoing --block-name legacy restores named v0 cleanly and writes pre-undo.legacy snapshot.
        r2 = self.run_py('--soul', str(self.soul), '--block-name', 'legacy', '--undo')
        self.assertEqual(r2.returncode, 0, r2.stderr)
        text = self.soul.read_text()
        self.assertIn(f'{LEGACY_BEGIN}\norig v0\n{LEGACY_END}', text)
        self.assertIn(f'{named_b}\nnamed v0\n{named_e}', text)
        self.assertEqual(list(self.tmp.glob('SOUL.md.ai-rules-bak.legacy-*')), [])
        self.assertEqual(len(list(self.tmp.glob('SOUL.md.ai-rules-pre-undo.legacy-*'))), 1)
        self.assertEqual(self.run_py('--soul', str(self.soul), '--block-name', 'legacy', '--undo').returncode, 66)

        # 2. Reverse order: update --block-name legacy, update --legacy-markers, undo --block-name legacy first.
        self.src.write_text('named v2\n')
        self.assertEqual(self.apply('--block-name', 'legacy').returncode, 0)
        self.src.write_text('orig v2\n')
        self.assertEqual(self.apply('--legacy-markers').returncode, 0)

        r_named = self.run_py('--soul', str(self.soul), '--block-name', 'legacy', '--undo')
        self.assertEqual(r_named.returncode, 0, r_named.stderr)
        text = self.soul.read_text()
        self.assertIn(f'{named_b}\nnamed v0\n{named_e}', text)
        self.assertIn(f'{LEGACY_BEGIN}\norig v2\n{LEGACY_END}', text)
        self.assertEqual(len(list(self.tmp.glob('SOUL.md.ai-rules-legacy-bak-*'))), 1)
        self.assertEqual(self.run_py('--soul', str(self.soul), '--block-name', 'legacy', '--undo').returncode, 66)
        self.assertEqual(len(list(self.tmp.glob('SOUL.md.ai-rules-legacy-bak-*'))), 1)

        r_orig = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r_orig.returncode, 0, r_orig.stderr)
        text = self.soul.read_text()
        self.assertIn(f'{LEGACY_BEGIN}\norig v0\n{LEGACY_END}', text)
        self.assertIn(f'{named_b}\nnamed v0\n{named_e}', text)
        self.assertEqual(self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo').returncode, 66)

    def test_legacy_fallback_and_block_name_legacy_remain_isolated(self):
        named_b, named_e = '<!-- BEGIN:legacy -->', '<!-- END:legacy -->'
        # Pre-upgrade un-namespaced backup holds orig v0 alongside a named legacy block.
        pre_upgrade = self.tmp / 'SOUL.md.ai-rules-bak-0000000001'
        pre_upgrade.write_text(
            f'# Soul\n{LEGACY_BEGIN}\norig v0\n{LEGACY_END}\n\n{named_b}\nnamed v0\n{named_e}\n'
        )
        self.soul.write_text(
            f'# Soul\n{LEGACY_BEGIN}\norig v1\n{LEGACY_END}\n\n{named_b}\nnamed v0\n{named_e}\n'
        )

        # Post-upgrade updates to both --block-name legacy and --legacy-markers create disjoint backup files.
        self.src.write_text('named v1\n')
        self.assertEqual(self.apply('--block-name', 'legacy').returncode, 0)
        self.src.write_text('orig v2\n')
        self.assertEqual(self.apply('--legacy-markers').returncode, 0)
        self.assertTrue(pre_upgrade.exists())
        self.assertEqual(len(list(self.tmp.glob('SOUL.md.ai-rules-bak.legacy-*'))), 1)
        self.assertEqual(len(list(self.tmp.glob('SOUL.md.ai-rules-legacy-bak-*'))), 1)

        # --legacy-markers --undo steps: ai-rules-legacy-bak-* (v2 -> v1), then pre-upgrade ai-rules-bak-* (v1 -> v0), then 66.
        r1 = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertIn(f'{LEGACY_BEGIN}\norig v1\n{LEGACY_END}', self.soul.read_text())
        self.assertIn(f'{named_b}\nnamed v1\n{named_e}', self.soul.read_text())
        self.assertTrue(pre_upgrade.exists())
        self.assertEqual(len(list(self.tmp.glob('SOUL.md.ai-rules-bak.legacy-*'))), 1)

        r2 = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn(f'{LEGACY_BEGIN}\norig v0\n{LEGACY_END}', self.soul.read_text())
        self.assertIn(f'{named_b}\nnamed v1\n{named_e}', self.soul.read_text())
        self.assertFalse(pre_upgrade.exists())
        self.assertEqual(len(list(self.tmp.glob('SOUL.md.ai-rules-bak.legacy-*'))), 1)

        r3 = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r3.returncode, 66, r3.stderr)
        self.assertEqual(len(list(self.tmp.glob('SOUL.md.ai-rules-bak.legacy-*'))), 1)

        # --block-name legacy --undo still restores named v0 cleanly.
        r_named = self.run_py('--soul', str(self.soul), '--block-name', 'legacy', '--undo')
        self.assertEqual(r_named.returncode, 0, r_named.stderr)
        self.assertIn(f'{LEGACY_BEGIN}\norig v0\n{LEGACY_END}', self.soul.read_text())
        self.assertIn(f'{named_b}\nnamed v0\n{named_e}', self.soul.read_text())

        # Even if both pre-upgrade ai-rules-bak-* and ai-rules-legacy-bak-* exist, --block-name legacy --undo never steals them.
        pre_upgrade.write_text(
            f'# Soul\n{LEGACY_BEGIN}\norig v0\n{LEGACY_END}\n\n{named_b}\nnamed older\n{named_e}\n'
        )
        legacy_bak = self.tmp / 'SOUL.md.ai-rules-legacy-bak-0000000001'
        legacy_bak.write_text(
            f'# Soul\n{LEGACY_BEGIN}\norig older\n{LEGACY_END}\n\n{named_b}\nnamed older\n{named_e}\n'
        )
        before = self.soul.read_bytes()
        r_no_steal = self.run_py('--soul', str(self.soul), '--block-name', 'legacy', '--undo')
        self.assertEqual(r_no_steal.returncode, 66, r_no_steal.stderr)
        self.assertEqual(self.soul.read_bytes(), before)
        self.assertTrue(pre_upgrade.exists())
        self.assertTrue(legacy_bak.exists())

    def test_legacy_undo_does_not_steal_default_pre_append_backup_or_crash_after_removal(self):
        # 1B2: bare SOUL.md -> default --append-if-missing -> legacy added & updated -> --legacy-markers --undo x2.
        # Second legacy undo must exit 66 and leave default's bare pre-append ai-rules-bak-* intact.
        self.soul.write_text('# Soul\nHand-written persona.\n')
        self.src.write_text('core v1\n')
        self.assertEqual(self.apply('--append-if-missing').returncode, 0)
        self.assertEqual(len(self.backups()), 1)
        self.soul.write_text(self.soul.read_text() + f'\n{LEGACY_BEGIN}\norig v0\n{LEGACY_END}\n')
        self.src.write_text('orig v1\n')
        self.assertEqual(self.apply('--legacy-markers').returncode, 0)

        r1 = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertIn(f'{LEGACY_BEGIN}\norig v0\n{LEGACY_END}', self.soul.read_text())

        r2 = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r2.returncode, 66, r2.stderr)
        self.assertEqual(len(self.backups()), 1)
        self.assertIn(f'{LEGACY_BEGIN}\norig v0\n{LEGACY_END}', self.soul.read_text())

        # Default undo still restores the bare pre-append backup cleanly.
        r_def = self.run_py('--soul', str(self.soul), '--undo')
        self.assertEqual(r_def.returncode, 0, r_def.stderr)
        self.assertNotIn(BEGIN, self.soul.read_text())
        self.assertIn(f'{LEGACY_BEGIN}\norig v0\n{LEGACY_END}', self.soul.read_text())

        # 1B1: bare SOUL.md -> default --append-if-missing -> --legacy-markers --append-if-missing -> legacy undo x2.
        # First legacy undo removes legacy block; second must exit 66 (not exit 1).
        for p in self.tmp.glob('SOUL.md.ai-rules-*'):
            p.unlink()
        self.soul.write_text('# Soul\nHand-written persona.\n')
        self.src.write_text('core v1\n')
        self.assertEqual(self.apply('--append-if-missing').returncode, 0)
        self.src.write_text('orig v1\n')
        self.assertEqual(self.apply('--legacy-markers', '--append-if-missing').returncode, 0)

        u1 = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(u1.returncode, 0, u1.stderr)
        self.assertNotIn(LEGACY_BEGIN, self.soul.read_text())
        self.assertIn(f'{BEGIN}\ncore v1\n{END}', self.soul.read_text())

        u2 = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(u2.returncode, 66, u2.stderr)
        self.assertEqual(len(self.backups()), 1)

    def test_default_undo_does_not_steal_pre_upgrade_legacy_only_backup(self):
        # 1B3: pre-upgrade legacy-only ai-rules-bak-* (legacy v0) alongside current dual-block (core v1 + legacy v1).
        pre_leg = self.tmp / 'SOUL.md.ai-rules-bak-0000000001'
        pre_leg.write_text(f'# Soul\n{LEGACY_BEGIN}\nlegacy v0\n{LEGACY_END}\n')
        self.soul.write_text(f'# Soul\n{BEGIN}\ncore v1\n{END}\n\n{LEGACY_BEGIN}\nlegacy v1\n{LEGACY_END}\n')
        before = self.soul.read_bytes()

        r_def = self.run_py('--soul', str(self.soul), '--undo')
        self.assertEqual(r_def.returncode, 66, r_def.stderr)
        self.assertEqual(self.soul.read_bytes(), before)
        self.assertTrue(pre_leg.exists())

        # --legacy-markers --undo can still restore legacy v0 from the preserved pre-upgrade backup.
        r_leg = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r_leg.returncode, 0, r_leg.stderr)
        text = self.soul.read_text()
        self.assertIn(f'{BEGIN}\ncore v1\n{END}', text)
        self.assertIn(f'{LEGACY_BEGIN}\nlegacy v0\n{LEGACY_END}', text)
        self.assertFalse(pre_leg.exists())

    def test_default_append_can_be_undone_after_the_legacy_block_changes(self):
        self.soul.write_text(f'# Soul\n{LEGACY_BEGIN}\nlegacy v0\n{LEGACY_END}\n')
        self.src.write_text('core v1\n')
        self.assertEqual(self.apply('--append-if-missing').returncode, 0)
        self.src.write_text('legacy v1\n')
        self.assertEqual(self.apply('--legacy-markers').returncode, 0)

        r = self.run_py('--soul', str(self.soul), '--undo')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.soul.read_text(), f'# Soul\n{LEGACY_BEGIN}\nlegacy v1\n{LEGACY_END}\n')
        r = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.soul.read_text(), f'# Soul\n{LEGACY_BEGIN}\nlegacy v0\n{LEGACY_END}\n')

    def test_direct_undo_skips_symlink_and_non_regular_backups_across_all_namespaces(self):
        # 1C2 / 1C3: planted symlinks in default, --legacy-markers, and --block-name backups must never be followed.
        secret = self.tmp / 'secret_target.md'
        custom_b, custom_e = '<!-- BEGIN:custom -->', '<!-- END:custom -->'
        secret.write_text(
            f'# Secret\n{BEGIN}\nINJECTED_DEF\n{END}\n{LEGACY_BEGIN}\nINJECTED_LEG\n{LEGACY_END}\n'
            f'{custom_b}\nINJECTED_CUSTOM\n{custom_e}\n'
        )
        self.soul.write_text(
            f'# Soul\n{BEGIN}\ncore v1\n{END}\n\n{LEGACY_BEGIN}\nlegacy v1\n{LEGACY_END}\n\n'
            f'{custom_b}\ncustom v1\n{custom_e}\n'
        )
        before = self.soul.read_bytes()

        sym_def = self.tmp / 'SOUL.md.ai-rules-bak.josh-hermes-shared-core-0000000001'
        sym_leg = self.tmp / 'SOUL.md.ai-rules-legacy-bak-0000000001'
        sym_named = self.tmp / 'SOUL.md.ai-rules-bak.custom-0000000001'
        sym_def.symlink_to(secret)
        sym_leg.symlink_to(secret)
        sym_named.symlink_to(secret)
        dir_bak = self.tmp / 'SOUL.md.ai-rules-bak.josh-hermes-shared-core-0000000002'
        dir_bak.mkdir()

        for args in (['--undo'], ['--legacy-markers', '--undo'], ['--block-name', 'custom', '--undo']):
            r = self.run_py('--soul', str(self.soul), *args)
            self.assertEqual(r.returncode, 66, (args, r.stderr))
            self.assertEqual(self.soul.read_bytes(), before, args)
            self.assertNotIn('INJECTED_', self.soul.read_text(), args)

        for sym in (sym_def, sym_leg, sym_named):
            self.assertTrue(sym.is_symlink())
        self.assertTrue(dir_bak.is_dir())

    def test_legacy_undo_exits_66_when_legacy_removed_with_only_pre_upgrade_backup(self):
        # Pre-upgrade legacy-only ai-rules-bak-* alongside a current file where legacy markers were removed and only default exists.
        pre_leg = self.tmp / 'SOUL.md.ai-rules-bak-0000000001'
        pre_leg.write_text(f'# Soul\n{LEGACY_BEGIN}\nlegacy v0\n{LEGACY_END}\n')
        self.soul.write_text(f'# Soul\n{BEGIN}\ncore v1\n{END}\n')
        before = self.soul.read_bytes()

        r_leg = self.run_py('--soul', str(self.soul), '--legacy-markers', '--undo')
        self.assertEqual(r_leg.returncode, 66, r_leg.stderr)
        self.assertEqual(self.soul.read_bytes(), before)
        self.assertTrue(pre_leg.exists())

        # Default --undo still does not steal the legacy-only backup.
        r_def = self.run_py('--soul', str(self.soul), '--undo')
        self.assertEqual(r_def.returncode, 66, r_def.stderr)
        self.assertEqual(self.soul.read_bytes(), before)
        self.assertTrue(pre_leg.exists())

    def _acquire_external_lock(self, lock_path):
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        fh = os.fdopen(fd, 'r+b', buffering=0)
        if os.name == 'nt':
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fh

    def _release_external_lock(self, fh):
        try:
            if os.name == 'nt':
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        finally:
            fh.close()

    def test_lock_serializes_concurrent_update_and_preserves_intervening_block_edit(self):
        import time
        b2_begin, b2_end = '<!-- BEGIN:core-facts -->', '<!-- END:core-facts -->'
        self.soul.write_text(
            f'# Soul\n{BEGIN}\ncore v0\n{END}\n\n{b2_begin}\nfacts v0\n{b2_end}\n'
        )
        self.src.write_text('core v1\n')
        lock_file = self.tmp / '.SOUL.md.ai-rules-lock'
        holder = self._acquire_external_lock(lock_file)
        proc = None
        try:
            proc = subprocess.Popen(
                [sys.executable, '-I', str(PY), '--soul', str(self.soul), '--source', str(self.src)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            # Subprocess must wait while the lock is held and must not modify SOUL.md yet.
            time.sleep(0.25)
            self.assertIsNone(proc.poll(), 'writer finished before lock was released')
            self.assertIn('core v0', self.soul.read_text())

            # Simulate another writer finishing its edit to a different block while holding the lock.
            self.soul.write_text(
                f'# Soul\n{BEGIN}\ncore v0\n{END}\n\n{b2_begin}\nfacts v1\n{b2_end}\n'
            )
        finally:
            self._release_external_lock(holder)

        out, err = proc.communicate(timeout=15)
        self.assertEqual(proc.returncode, 0, err or out)
        text = self.soul.read_text()
        self.assertIn(f'{BEGIN}\ncore v1\n{END}', text)
        self.assertIn(f'{b2_begin}\nfacts v1\n{b2_end}', text)

    def test_lock_serializes_concurrent_undo_and_preserves_intervening_block_edit(self):
        import time
        b2_begin, b2_end = '<!-- BEGIN:core-facts -->', '<!-- END:core-facts -->'
        self.soul.write_text(
            f'# Soul\n{BEGIN}\ncore v0\n{END}\n\n{b2_begin}\nfacts v0\n{b2_end}\n'
        )
        self.src.write_text('core v1\n')
        self.assertEqual(self.apply().returncode, 0)

        lock_file = self.tmp / '.SOUL.md.ai-rules-lock'
        holder = self._acquire_external_lock(lock_file)
        proc = None
        try:
            proc = subprocess.Popen(
                [sys.executable, '-I', str(PY), '--soul', str(self.soul), '--undo'],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            time.sleep(0.25)
            self.assertIsNone(proc.poll(), 'undo finished before lock was released')
            # Intervening update to core-facts completes before undo reads SOUL.md.
            self.soul.write_text(
                f'# Soul\n{BEGIN}\ncore v1\n{END}\n\n{b2_begin}\nfacts v1\n{b2_end}\n'
            )
        finally:
            self._release_external_lock(holder)

        out, err = proc.communicate(timeout=15)
        self.assertEqual(proc.returncode, 0, err or out)
        text = self.soul.read_text()
        self.assertIn(f'{BEGIN}\ncore v0\n{END}', text)
        self.assertIn(f'{b2_begin}\nfacts v1\n{b2_end}', text)

    def test_concurrent_subprocesses_updating_distinct_blocks_lose_no_updates(self):
        blocks = [f'block-{i}' for i in range(6)]
        parts = ['# Soul\n']
        for name in blocks:
            parts.append(f'<!-- BEGIN:{name} -->\n{name} old\n<!-- END:{name} -->\n\n')
        self.soul.write_text(''.join(parts))

        procs = []
        for name in blocks:
            src = self.tmp / f'{name}.md'
            src.write_text(f'{name} updated\n')
            procs.append((
                name,
                subprocess.Popen(
                    [sys.executable, '-I', str(PY), '--soul', str(self.soul), '--source', str(src), '--block-name', name],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                ),
            ))

        for name, proc in procs:
            out, err = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 0, (name, out, err))

        text = self.soul.read_text()
        for name in blocks:
            self.assertIn(f'<!-- BEGIN:{name} -->\n{name} updated\n<!-- END:{name} -->', text)

    def test_lock_rejects_symlink_times_out_when_held_and_dry_run_creates_no_lock(self):
        import importlib.util
        import io
        from unittest import mock

        lock_file = self.tmp / '.SOUL.md.ai-rules-lock'
        # Dry-run writes nothing, including no lock sentinel.
        r_dry = self.apply('--dry-run')
        self.assertEqual(r_dry.returncode, 0, r_dry.stderr)
        self.assertFalse(lock_file.exists())

        # Planted symlink at lock path must be refused without touching victim.
        victim = self.tmp / 'lock_victim.txt'
        victim.write_text('keep untouched\n')
        lock_file.symlink_to(victim)
        before = self.soul.read_bytes()
        r_sym = self.apply()
        self.assertEqual(r_sym.returncode, 1, r_sym.stderr)
        self.assertIn('symlink', r_sym.stderr)
        self.assertEqual(victim.read_text(), 'keep untouched\n')
        self.assertEqual(self.soul.read_bytes(), before)
        lock_file.unlink()

        # Timeout while another holder holds the lock fails closed cleanly.
        spec = importlib.util.spec_from_file_location('smb_lock', PY)
        smb = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(smb)
        holder = self._acquire_external_lock(lock_file)
        try:
            err_buf = io.StringIO()
            with mock.patch.object(smb.sys, 'stderr', err_buf):
                with self.assertRaises(SystemExit) as ctx:
                    with smb.soul_lock(str(self.soul), timeout=0.05):
                        pass
            self.assertEqual(ctx.exception.code, 1)
            self.assertIn('timed out waiting for lock', err_buf.getvalue())
        finally:
            self._release_external_lock(holder)

        # Exercise the Windows msvcrt.locking retry + unlock branch cleanly on any platform.
        calls = []

        class FakeMsvcrt:
            LK_NBLCK = 2
            LK_UNLCK = 0

            def locking(self, fd, mode, nbytes):
                calls.append((mode, nbytes))
                if mode == self.LK_NBLCK and len(calls) == 1:
                    raise PermissionError(13, 'Permission denied')

        with mock.patch.object(smb.os, 'name', 'nt'), mock.patch.dict(sys.modules, {'msvcrt': FakeMsvcrt()}):
            with smb.soul_lock(str(self.soul), timeout=1.0):
                pass
        self.assertEqual(calls, [(2, 1), (2, 1), (0, 1)])

    def test_case_variant_block_names_keep_independent_backup_and_undo_histories(self):
        # Mixed-case vs lowercase block names (e.g. Core vs core) must not overwrite each other on Windows NTFS.
        self.soul.write_text(
            '<!-- BEGIN:Core -->\nupper v0\n<!-- END:Core -->\n'
            '<!-- BEGIN:core -->\nlower v0\n<!-- END:core -->\n'
        )
        src_upper = self.tmp / 'upper.md'
        src_lower = self.tmp / 'lower.md'
        src_upper.write_text('upper v1\n')
        src_lower.write_text('lower v1\n')

        r1 = self.run_py('--soul', str(self.soul), '--source', str(src_upper), '--block-name', 'Core')
        self.assertEqual(r1.returncode, 0, r1.stderr)
        r2 = self.run_py('--soul', str(self.soul), '--source', str(src_lower), '--block-name', 'core')
        self.assertEqual(r2.returncode, 0, r2.stderr)

        # Updating Core keeps core v1 intact and creates separate backups; undoing both restores both v0 blocks.
        r3 = self.run_py('--soul', str(self.soul), '--undo', '--block-name', 'Core')
        self.assertEqual(r3.returncode, 0, r3.stderr)
        text_after_upper_undo = self.soul.read_text()
        self.assertIn('upper v0', text_after_upper_undo)
        self.assertIn('lower v1', text_after_upper_undo)

        r4 = self.run_py('--soul', str(self.soul), '--undo', '--block-name', 'core')
        self.assertEqual(r4.returncode, 0, r4.stderr)
        text_after_both_undo = self.soul.read_text()
        self.assertIn('upper v0', text_after_both_undo)
        self.assertIn('lower v0', text_after_both_undo)
        self.assertEqual(self.run_py('--soul', str(self.soul), '--undo', '--block-name', 'Core').returncode, 66)
        self.assertEqual(self.run_py('--soul', str(self.soul), '--undo', '--block-name', 'core').returncode, 66)

        # Updating Core with source containing another block's marker pair (e.g. core or legacy) is refused cleanly.
        before = self.soul.read_bytes()
        for bad_label, bad_src in (
            ('other_block', 'upper v2\n<!-- BEGIN:core -->\nhijack\n<!-- END:core -->\n'),
            ('legacy_block', f'upper v2\n{LEGACY_BEGIN}\nhijack\n{LEGACY_END}\n'),
        ):
            with self.subTest(conflicting_marker=bad_label):
                src_upper.write_text(bad_src)
                res = self.run_py('--soul', str(self.soul), '--source', str(src_upper), '--block-name', 'Core')
                self.assertEqual(res.returncode, 1, res.stderr)
                self.assertIn('managed block marker', res.stderr)
                self.assertEqual(self.soul.read_bytes(), before)

        # Updating or undoing a block that already contains nested markers fails closed leaving SOUL.md untouched.
        nested_soul = (
            '<!-- BEGIN:Core -->\n'
            '<!-- BEGIN:core -->\n'
            'nested\n'
            '<!-- END:core -->\n'
            '<!-- END:Core -->\n'
        )
        self.soul.write_text(nested_soul)
        src_upper.write_text('clean upper\n')
        r_upd = self.run_py('--soul', str(self.soul), '--source', str(src_upper), '--block-name', 'Core')
        self.assertEqual(r_upd.returncode, 1, r_upd.stderr)
        self.assertIn('nested markers', r_upd.stderr)
        self.assertEqual(self.soul.read_text(), nested_soul)

        # Restoring from a backup whose block holds nested markers also refuses cleanly.
        clean_soul = '<!-- BEGIN:Core -->\nclean\n<!-- END:Core -->\n'
        self.soul.write_text(clean_soul)
        bak_tags = [p for p in self.tmp.glob('SOUL.md.ai-rules-bak.Core~*')]
        self.assertEqual(bak_tags, [])
        bak_file = self.tmp / f'SOUL.md.ai-rules-bak.Core~{__import__("hashlib").sha256(b"Core").hexdigest()[:12]}-0000000001'
        bak_file.write_text(nested_soul)
        r_undo_prev = self.run_py('--soul', str(self.soul), '--undo', '--block-name', 'Core')
        self.assertEqual(r_undo_prev.returncode, 1, r_undo_prev.stderr)
        self.assertIn('nested markers', r_undo_prev.stderr)
        self.assertEqual(self.soul.read_text(), clean_soul)

        # Undoing when the current block holds nested markers refuses cleanly too.
        bak_file.write_text(clean_soul)
        self.soul.write_text(nested_soul)
        r_undo_cur = self.run_py('--soul', str(self.soul), '--undo', '--block-name', 'Core')
        self.assertEqual(r_undo_cur.returncode, 1, r_undo_cur.stderr)
        self.assertIn('nested markers', r_undo_cur.stderr)
        self.assertEqual(self.soul.read_text(), nested_soul)


if __name__ == '__main__':
    unittest.main()
