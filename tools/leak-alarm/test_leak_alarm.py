"""Tests for the leak alarm's --scrub mode. Only made-up key values are used; run: python -I -B test_leak_alarm.py"""
import contextlib, importlib.util, io, json, os, tempfile, time, unittest
from pathlib import Path
from unittest import mock

spec = importlib.util.spec_from_file_location('leak_alarm', Path(__file__).with_name('leak_alarm.py'))
la = importlib.util.module_from_spec(spec)
spec.loader.exec_module(la)

FAKE = 'madeup-scrub-test-value-0123456789abcdef'
FAKE2 = 'another-madeup-value-fedcba9876543210'


def run_main(argv, keys, roots):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(la, 'windows_env_keys', lambda: dict(keys)), mock.patch.object(la, 'ROOTS', roots), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = la.main(argv)
        except SystemExit as e:
            code = e.code
    return code, out.getvalue(), err.getvalue()


class ScrubTests(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.dir = Path(self._d.name)
        self.addCleanup(self._d.cleanup)
        self.t = self.dir / 'transcript.jsonl'
        self.body = b'{"out":"A_API_KEY=' + FAKE.encode() + b' and again ' + FAKE.encode() + b'"}\n\xff\xfebinary\n'
        self.t.write_bytes(self.body)
        self.age(self.t)
        self.keys = {'A_API_KEY': FAKE}

    @staticmethod
    def age(p, secs=3600):
        old = time.time() - secs
        os.utime(p, (old, old))

    def test_dry_run_reports_and_changes_nothing(self):
        code, out, err = run_main(['--scrub'], self.keys, [self.dir])
        self.assertEqual(code, 0)
        self.assertIn(f'would scrub 2 occurrences of A_API_KEY in {self.t}', out)
        self.assertEqual(self.t.read_bytes(), self.body)

    def test_apply_replaces_and_second_run_finds_nothing(self):
        code, out, err = run_main(['--scrub', '--apply'], self.keys, [self.dir])
        self.assertEqual(code, 0)
        self.assertIn(f'scrubbed 2 occurrences of A_API_KEY in {self.t}', out)
        data = self.t.read_bytes()
        self.assertNotIn(FAKE.encode(), data)
        self.assertEqual(data, self.body.replace(FAKE.encode(), b'[REDACTED:A_API_KEY]'))  # other bytes preserved
        code, out, err = run_main(['--scrub', '--apply'], self.keys, [self.dir])
        self.assertNotIn('occurrences', out)
        self.assertIn('0 file(s)', out)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ['transcript.jsonl'])  # no backup, no temp

    def test_value_never_printed(self):
        for argv in (['--scrub'], ['--scrub', '--apply']):
            _, out, err = run_main(argv, self.keys, [self.dir])
            self.assertNotIn(FAKE, out + err)
            self.t.write_bytes(self.body)
            self.age(self.t)

    def test_path_targets_one_file_outside_roots(self):
        other = self.dir / 'sub'
        other.mkdir()
        f = other / 'notes.dat'  # suffix the roots scan would skip
        f.write_bytes(b'x ' + FAKE.encode())
        self.age(f)
        code, out, _ = run_main(['--scrub', '--apply', '--path', str(f)], self.keys, [])
        self.assertEqual(f.read_bytes(), b'x [REDACTED:A_API_KEY]')
        self.assertEqual(self.t.read_bytes(), self.body)

    def test_short_values_ignored(self):
        self.t.write_bytes(b'password=short12345\n')
        self.age(self.t)
        code, out, _ = run_main(['--scrub', '--apply'], {'X_KEY': 'short12345'}, [self.dir])
        self.assertEqual(self.t.read_bytes(), b'password=short12345\n')

    def test_two_keys(self):
        self.t.write_bytes(FAKE.encode() + b' ' + FAKE2.encode())
        self.age(self.t)
        run_main(['--scrub', '--apply'], {'A_API_KEY': FAKE, 'B_TOKEN': FAKE2}, [self.dir])
        self.assertEqual(self.t.read_bytes(), b'[REDACTED:A_API_KEY] [REDACTED:B_TOKEN]')

    def test_locked_file_skipped_and_reported(self):
        with mock.patch.object(la.os, 'replace', side_effect=PermissionError('locked')):
            code, out, err = run_main(['--scrub', '--apply'], self.keys, [self.dir])
        self.assertIn('skipped', out)
        self.assertIn(str(self.t), out)
        self.assertNotIn(FAKE, out + err)
        self.assertEqual(self.t.read_bytes(), self.body)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ['transcript.jsonl'])  # temp cleaned up
        self.assertEqual(code, 3)

    @unittest.skipIf(not hasattr(os, 'geteuid') or os.geteuid() == 0, 'needs a non-root POSIX user')
    def test_unwritable_directory_skipped(self):
        os.chmod(self.dir, 0o500)
        try:
            code, out, _ = run_main(['--scrub', '--apply'], self.keys, [self.dir])
        finally:
            os.chmod(self.dir, 0o700)
        self.assertIn('skipped', out)
        self.assertEqual(self.t.read_bytes(), self.body)

    def test_apply_without_scrub_is_refused(self):
        code, _, _ = run_main(['--apply'], self.keys, [self.dir])
        self.assertNotEqual(code, 0)
        self.assertEqual(self.t.read_bytes(), self.body)

    def test_overlapping_values(self):
        longer = FAKE + '-extended-suffix'
        self.t.write_bytes(longer.encode() + b' ' + FAKE.encode())
        self.age(self.t)
        keys = {'SHORT_KEY': FAKE, 'LONG_KEY': longer}
        code, out, _ = run_main(['--scrub', '--apply'], keys, [self.dir])
        self.assertEqual(self.t.read_bytes(), b'[REDACTED:LONG_KEY] [REDACTED:SHORT_KEY]')

    def test_json_escaped_value_scrubbed(self):
        val = 'madeup"quote\\slash-value-0123456789'
        esc = json.dumps(val)[1:-1]
        self.assertNotEqual(esc, val)
        self.t.write_bytes(('{"a":"' + esc + '"} raw ' + val).encode())
        self.age(self.t)
        code, out, err = run_main(['--scrub', '--apply'], {'J_KEY': val}, [self.dir])
        self.assertEqual(self.t.read_bytes(), b'{"a":"[REDACTED:J_KEY]"} raw [REDACTED:J_KEY]')
        self.assertNotIn(val, out + err)
        self.assertNotIn(esc, out + err)

    def test_recently_modified_skipped(self):
        os.utime(self.t, None)
        code, out, _ = run_main(['--scrub', '--apply'], self.keys, [self.dir])
        self.assertIn(f'skipped (recently written): {self.t}', out)
        self.assertEqual(self.t.read_bytes(), self.body)

    def test_file_changed_before_replace_aborts(self):
        real = la.shutil.copymode

        def touch(src, dst):
            real(src, dst)
            with open(src, 'ab') as f:
                f.write(b'more')
        with mock.patch.object(la.shutil, 'copymode', touch):
            code, out, _ = run_main(['--scrub', '--apply'], self.keys, [self.dir])
        self.assertIn('skipped', out)
        self.assertEqual(self.t.read_bytes(), self.body + b'more')
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ['transcript.jsonl'])

    @unittest.skipUnless(hasattr(os, 'symlink'), 'needs symlinks')
    def test_symlink_skipped(self):
        target = self.dir / 'real.dat'
        target.write_bytes(b'x ' + FAKE.encode())
        self.age(target)
        link = self.dir / 'link.log'
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError) as e:
            self.skipTest(f'cannot create symlinks here (Windows needs privilege/Developer Mode): {e}')
        for argv in (['--scrub', '--apply'], ['--scrub', '--apply', '--path', str(link)]):
            code, out, _ = run_main(argv, self.keys, [self.dir])
            self.assertIn(f'skipped (symlink): {link}', out)
            self.assertTrue(link.is_symlink())
            self.assertEqual(target.read_bytes(), b'x ' + FAKE.encode())

    def test_no_keys_exits_2(self):
        code, out, _ = run_main(['--scrub', '--apply'], {}, [self.dir])
        self.assertEqual(code, 2)
        self.assertIn('no key values loaded', out)
        self.assertNotIn('0 file', out)
        self.assertEqual(self.t.read_bytes(), self.body)

    def test_dry_run_with_apply_rejected(self):
        code, _, err = run_main(['--scrub', '--dry-run', '--apply'], self.keys, [self.dir])
        self.assertEqual(code, 2)
        self.assertEqual(self.t.read_bytes(), self.body)


class JunctionTests(unittest.TestCase):
    def test_junction_dir_not_walked(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'junc').mkdir()
            (root / 'junc' / 'inner.jsonl').write_text('x')
            (root / 'real').mkdir()
            (root / 'real' / 'keep.jsonl').write_text('x')
            fake_isj = lambda p: os.path.basename(p) == 'junc'
            with mock.patch.object(la.os.path, 'isjunction', fake_isj, create=True):
                names = sorted(p.name for p in la.changed_files([root], 0))
            self.assertEqual(names, ['keep.jsonl'])


if __name__ == '__main__':
    unittest.main()
