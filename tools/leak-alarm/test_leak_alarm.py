"""Tests for the leak alarm (scrub mode and Linux/Windows modes). Only made-up key values are used; run: python -I -B test_leak_alarm.py"""
import contextlib, importlib.util, io, json, os, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).with_name('leak_alarm.py')
spec = importlib.util.spec_from_file_location('leak_alarm', SCRIPT)
la = importlib.util.module_from_spec(spec)
spec.loader.exec_module(la)

FAKE = 'madeup-scrub-test-value-0123456789abcdef'
FAKE2 = 'another-madeup-value-fedcba9876543210'


def run_main(argv, keys, roots):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(la, 'is_windows', lambda: True), \
            mock.patch.object(la, 'windows_env_keys', lambda: dict(keys)), mock.patch.object(la, 'ROOTS', roots), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = la.main(argv)
        except SystemExit as e:
            code = e.code
    return code, out.getvalue(), err.getvalue()


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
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


class EnvFileParsingTests(unittest.TestCase):
    def test_dotenv_parsing_edge_cases(self):
        val_plain = 'madeup-plain-val-0123456789'
        val_single = 'madeup-single-val-0123456789'
        val_double = 'madeup-double-val-0123456789'
        val_export = 'madeup-export-val-0123456789'
        val_tab_export = 'madeup-tabexp-val-0123456789'
        val_export_name = 'madeup-expname-val-0123456789'
        val_b64 = 'madeupBase64Token01234567=='
        val_bearer = 'madeup-bearer-val-0123456789'
        val_hash = 'madeup#hash-secret-01234567'
        val_inline = 'madeup-inline-val-0123456789'
        val_quoted_inline = 'madeup-qinline-val-0123456789'
        val_escaped_quote = 'madeup"quote-val-0123456789'
        val_trailing_bs = 'madeup-trailing-bs-0123456789\\'
        val_bs_and_quote = 'madeup\\"bsquote-0123456789'
        val_leading_hash = '#madeup-leadhash-0123456789'
        val_exact16 = '0123456789abcdef'
        text = (
            '\ufeff'
            '# top comment\r\n'
            '   # indented comment\r\n'
            '\r\n'
            '   \r\n'
            'NOT_A_PAIR_LINE\r\n'
            '=missing-name-value-0123456789\r\n'
            f'PLAIN_API_KEY={val_plain}\r\n'
            f"SINGLE_TOKEN='{val_single}'\r\n"
            f'DOUBLE_SECRET="{val_double}"\r\n'
            f'export EXPORT_AUTH={val_export}\r\n'
            f'export\tTAB_PASSWD={val_tab_export}\r\n'
            f'EXPORT_API_KEY={val_export_name}\r\n'
            f'B64_CREDENTIAL={val_b64}\r\n'
            f'BEARER_TOKEN="Bearer {val_bearer}"\r\n'
            f'HASH_PASSWORD={val_hash}\r\n'
            f'LEADING_HASH_KEY={val_leading_hash}\r\n'
            'COMMENT_ONLY_KEY= # this-is-a-long-comment-not-a-secret\r\n'
            f'INLINE_KEY={val_inline} # trailing comment\r\n'
            f'QUOTED_INLINE_TOKEN="{val_quoted_inline}" # comment after quote\r\n'
            'ESCAPED_SECRET="madeup\\"quote-val-0123456789"\r\n'
            'TRAILING_BS_KEY="madeup-trailing-bs-0123456789\\\\"\r\n'
            'BS_QUOTE_TOKEN="madeup\\\\\\"bsquote-0123456789"\r\n'
            f'EXACT16_PAT={val_exact16}\r\n'
            'SHORT_API_KEY=0123456789abcde\r\n'
            'NORMAL_VAR=this-is-not-a-key-name-0123456789\r\n'
            'SPACE_API_KEY="has spaces in value 0123456789"\r\n'
            f'ABS_PATH_KEY={os.path.abspath("/opt/some/very/long/config/path/file.pem")}\r\n'
            'MISMATCH_TOKEN="madeup-mismatch-val-0123456\'\r\n'
            '  SPACED_ASSIGN_KEY =   madeup-spaced-assign-0123456789  \r\n'
        )
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'sample.env'
            p.write_bytes(text.encode('utf-8'))
            keys = la.env_file_keys([p])
        self.assertEqual(keys.get('PLAIN_API_KEY'), val_plain)
        self.assertEqual(keys.get('SINGLE_TOKEN'), val_single)
        self.assertEqual(keys.get('DOUBLE_SECRET'), val_double)
        self.assertEqual(keys.get('EXPORT_AUTH'), val_export)
        self.assertEqual(keys.get('TAB_PASSWD'), val_tab_export)
        self.assertEqual(keys.get('EXPORT_API_KEY'), val_export_name)
        self.assertEqual(keys.get('B64_CREDENTIAL'), val_b64)
        self.assertEqual(keys.get('BEARER_TOKEN'), val_bearer)
        self.assertEqual(keys.get('HASH_PASSWORD'), val_hash)
        self.assertEqual(keys.get('LEADING_HASH_KEY'), val_leading_hash)
        self.assertEqual(keys.get('INLINE_KEY'), val_inline)
        self.assertEqual(keys.get('QUOTED_INLINE_TOKEN'), val_quoted_inline)
        self.assertEqual(keys.get('ESCAPED_SECRET'), val_escaped_quote)
        self.assertEqual(keys.get('TRAILING_BS_KEY'), val_trailing_bs)
        self.assertEqual(keys.get('BS_QUOTE_TOKEN'), val_bs_and_quote)
        self.assertEqual(keys.get('EXACT16_PAT'), val_exact16)
        self.assertEqual(keys.get('SPACED_ASSIGN_KEY'), 'madeup-spaced-assign-0123456789')
        self.assertEqual(keys.get('MISMATCH_TOKEN'), '"madeup-mismatch-val-0123456\'')
        self.assertNotIn('COMMENT_ONLY_KEY', keys)
        self.assertNotIn('SHORT_API_KEY', keys)
        self.assertNotIn('NORMAL_VAR', keys)
        self.assertNotIn('SPACE_API_KEY', keys)
        self.assertNotIn('ABS_PATH_KEY', keys)

    def test_repeatable_env_files_merge_and_warn_on_missing(self):
        v1 = 'madeup-first-env-val-0123456789'
        v2 = 'madeup-second-env-val-0123456789'
        with tempfile.TemporaryDirectory() as d:
            p1 = Path(d) / 'one.env'
            p2 = Path(d) / 'two.env'
            missing = Path(d) / 'missing.env'
            p1.write_text(f'FIRST_API_KEY={v1}\n', encoding='utf-8')
            p2.write_text(f'SECOND_TOKEN={v2}\n', encoding='utf-8')
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                keys = la.env_file_keys([p1, missing, p2])
        self.assertEqual(keys, {'FIRST_API_KEY': v1, 'SECOND_TOKEN': v2})
        self.assertIn('missing.env', err.getvalue())
        self.assertNotIn(v1, err.getvalue())
        self.assertNotIn(v2, err.getvalue())

    def test_environ_keys_uses_same_filter(self):
        v_good = 'madeup-environ-val-0123456789'
        v_bearer = 'madeup-envbearer-val-0123456789'
        fake_mapping = {
            'CLOUD_API_KEY': v_good,
            'CLOUD_AUTH': f'Bearer {v_bearer}',
            'SHORT_SECRET': 'too-short-12345',
            'PLAIN_APP_MODE': 'long-enough-value-but-wrong-name-1234',
            'PATH_TOKEN': os.path.abspath('/etc/ssl/private/very-long-key-file.pem'),
            'SPACED_KEY': 'value with spaces 0123456789',
        }
        keys = la.environ_keys(fake_mapping)
        self.assertEqual(keys, {'CLOUD_API_KEY': v_good, 'CLOUD_AUTH': v_bearer})


class LinuxModeTests(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.dir = Path(self._d.name)
        self.addCleanup(self._d.cleanup)
        self.secret1 = 'madeup-linux-leak-secret-0123456789ab'
        self.secret2 = 'madeup-second-cloud-token-fedcba987654'
        self.env_file = self.dir / 'cloud.env'
        self.env_file.write_text(
            f'export CLOUD_API_KEY="{self.secret1}"\n'
            f'SECOND_TOKEN={self.secret2}\n',
            encoding='utf-8',
        )
        self.root1 = self.dir / 'hermes'
        self.root2 = self.dir / 'openclaw'
        self.outside = self.dir / 'outside'
        self.alert_dir = self.dir / 'alerts'
        for p in (self.root1, self.root2, self.outside):
            p.mkdir()
        self.log1 = self.root1 / 'chat.jsonl'
        self.log2 = self.root2 / 'run.log'
        self.outside_log = self.outside / 'ignored.log'
        self.log1.write_text(f'{{"msg":"leaked {self.secret1}"}}\n', encoding='utf-8')
        self.log2.write_text(f'token={self.secret2}\n', encoding='utf-8')
        self.outside_log.write_text(f'outside={self.secret1}\n', encoding='utf-8')

    def test_env_file_and_root_dry_run_reports_by_name_only(self):
        with mock.patch.object(la, 'is_windows', lambda: False):
            code, out, err = run_cli([
                '--dry-run',
                '--env-file', str(self.env_file),
                '--root', str(self.root1),
                '--root', str(self.root2),
                '--alert-dir', str(self.alert_dir),
            ])
        self.assertEqual(code, 0)
        self.assertIn(f'CLOUD_API_KEY\t{self.log1}', out)
        self.assertIn(f'SECOND_TOKEN\t{self.log2}', out)
        self.assertNotIn(str(self.outside_log), out)
        self.assertNotIn(self.secret1, out + err)
        self.assertNotIn(self.secret2, out + err)
        self.assertFalse(self.alert_dir.exists())  # dry-run writes nothing

    def test_subprocess_cli_dry_run_never_leaks_value_to_stdout_or_stderr(self):
        proc = subprocess.run(
            [
                sys.executable, '-I', '-B', str(SCRIPT),
                '--dry-run',
                '--env-file', str(self.env_file),
                '--root', str(self.root1),
                '--root', str(self.root2),
                '--alert-dir', str(self.alert_dir),
            ],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(f'CLOUD_API_KEY\t{self.log1}', proc.stdout)
        self.assertIn(f'SECOND_TOKEN\t{self.log2}', proc.stdout)
        self.assertNotIn(self.secret1, proc.stdout + proc.stderr)
        self.assertNotIn(self.secret2, proc.stdout + proc.stderr)
        self.assertFalse(self.alert_dir.exists())

    def test_duplicate_var_name_across_repeatable_env_files_scans_both_values(self):
        v_hermes = 'madeup-hermes-shared-key-0123456789'
        v_openclaw = 'madeup-openclaw-shared-key-fedcba9876'
        env1 = self.dir / 'hermes.env'
        env2 = self.dir / 'openclaw.env'
        env1.write_text(f'SHARED_API_KEY={v_hermes}\n', encoding='utf-8')
        env2.write_text(f'SHARED_API_KEY={v_openclaw}\n', encoding='utf-8')
        self.log1.write_text(f'hermes={v_hermes}\n', encoding='utf-8')
        self.log2.write_text(f'openclaw={v_openclaw}\n', encoding='utf-8')
        with mock.patch.object(la, 'is_windows', lambda: False):
            code, out, err = run_cli([
                '--dry-run',
                '--env-file', str(env1),
                '--env-file', str(env2),
                '--root', str(self.root1),
                '--root', str(self.root2),
                '--alert-dir', str(self.alert_dir),
            ])
        self.assertEqual(code, 0)
        self.assertIn(f'SHARED_API_KEY\t{self.log1}', out)
        self.assertIn(f'SHARED_API_KEY\t{self.log2}', out)
        self.assertNotIn(v_hermes, out + err)
        self.assertNotIn(v_openclaw, out + err)

    def test_all_env_files_missing_exits_2_without_updating_state(self):
        missing = self.dir / 'does-not-exist.env'
        with mock.patch.object(la, 'is_windows', lambda: False):
            code, out, err = run_cli([
                '--env-file', str(missing),
                '--root', str(self.root1),
                '--alert-dir', str(self.alert_dir),
            ])
        self.assertEqual(code, 2)
        self.assertIn('does-not-exist.env', err)
        self.assertFalse((self.alert_dir / 'state.json').exists())

    def test_linux_unreachable_paperclip_writes_alert_file_no_toast(self):
        with mock.patch.object(la, 'is_windows', lambda: False), \
                mock.patch.object(la.time, 'strftime', return_value='20261220-0500'), \
                mock.patch.object(la, 'create_paperclip_issue', return_value=False), \
                mock.patch.object(la.subprocess, 'run') as mock_sub:
            code, out, err = run_cli([
                '--env-file', str(self.env_file),
                '--root', str(self.root1),
                '--root', str(self.root2),
                '--alert-dir', str(self.alert_dir),
            ])
        self.assertEqual(code, 0)
        mock_sub.assert_not_called()
        alerts = sorted(self.alert_dir.glob('ALERT-*.txt'))
        self.assertEqual([a.name for a in alerts], ['ALERT-20261220-0500-2.txt', 'ALERT-20261220-0500.txt'])
        combined = '\n'.join(a.read_text(encoding='utf-8') for a in alerts)
        self.assertIn('CLOUD_API_KEY', combined)
        self.assertIn('SECOND_TOKEN', combined)
        self.assertIn(str(self.log1), combined)
        self.assertIn(str(self.log2), combined)
        self.assertNotIn(self.secret1, out + err + combined)
        self.assertNotIn(self.secret2, out + err + combined)
        self.assertTrue((self.alert_dir / 'state.json').exists())

        # Second run should be quiet and not emit duplicate alert files
        with mock.patch.object(la, 'is_windows', lambda: False), \
                mock.patch.object(la, 'create_paperclip_issue', return_value=False), \
                mock.patch.object(la.subprocess, 'run') as mock_sub2:
            code2, out2, err2 = run_cli([
                '--env-file', str(self.env_file),
                '--root', str(self.root1),
                '--root', str(self.root2),
                '--alert-dir', str(self.alert_dir),
            ])
        self.assertEqual(code2, 0)
        self.assertEqual(out2, '')
        self.assertEqual(err2, '')
        mock_sub2.assert_not_called()
        self.assertEqual(len(list(self.alert_dir.glob('ALERT-*.txt'))), 2)

    def test_linux_paperclip_success_uses_env_file_creds_and_hides_secrets(self):
        pc_env = self.dir / 'pc.env'
        pc_key = 'madeup-paperclip-agent-key-0123456789'
        pc_env.write_text(
            f'CLOUD_API_KEY={self.secret1}\n'
            'PAPERCLIP_API_URL=https://paperclip.example.invalid\n'
            'PAPERCLIP_COMPANY_ID=company-123\n'
            f'{la.PAPERCLIP_KEY_VAR}={pc_key}\n',
            encoding='utf-8',
        )
        captured = {}

        class FakeResp:
            status = 201
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        def fake_urlopen(req, timeout=30):
            captured['url'] = req.full_url
            captured['body'] = req.data.decode('utf-8')
            return FakeResp()

        with mock.patch.object(la, 'is_windows', lambda: False), \
                mock.patch.object(la.urllib.request, 'urlopen', side_effect=fake_urlopen):
            code, out, err = run_cli([
                '--env-file', str(pc_env),
                '--root', str(self.root1),
                '--alert-dir', str(self.alert_dir),
            ])
        self.assertEqual(code, 0)
        self.assertIn('Paperclip task created', out)
        self.assertEqual(list(self.alert_dir.glob('ALERT-*.txt')), [])
        self.assertTrue((self.alert_dir / 'state.json').exists())
        self.assertIn('CLOUD_API_KEY', captured['body'])
        self.assertNotIn(self.secret1, out + err + captured['body'])
        self.assertNotIn(pc_key, out + err + captured['body'])

    def test_linux_default_alert_dir_is_home_dot_leak_alarm(self):
        fake_home = self.dir / 'fakehome'
        fake_home.mkdir()
        with mock.patch.object(la, 'is_windows', lambda: False), \
                mock.patch.object(la.Path, 'home', return_value=fake_home), \
                mock.patch.object(la, 'create_paperclip_issue', return_value=False), \
                mock.patch.object(la.subprocess, 'run') as mock_sub:
            code, out, err = run_cli([
                '--env-file', str(self.env_file),
                '--root', str(self.root1),
            ])
        self.assertEqual(code, 0)
        mock_sub.assert_not_called()
        default_dir = fake_home / '.leak-alarm'
        alerts = list(default_dir.glob('ALERT-*.txt'))
        self.assertEqual(len(alerts), 1)
        alert_text = alerts[0].read_text(encoding='utf-8')
        self.assertIn('CLOUD_API_KEY', alert_text)
        self.assertNotIn(self.secret1, out + err + alert_text)

    def test_non_windows_falls_back_to_os_environ_when_no_env_file(self):
        env_secret = 'madeup-fallback-environ-0123456789'
        self.log1.write_text(f'leak={env_secret}\n', encoding='utf-8')
        # Also place an unpassed .env inside --root to verify it is never self-flagged
        unpassed_env = self.root1 / '.env'
        unpassed_env.write_text(f'FALLBACK_API_KEY={env_secret}\n', encoding='utf-8')
        with mock.patch.object(la, 'is_windows', lambda: False), \
                mock.patch.dict(la.os.environ, {'FALLBACK_API_KEY': env_secret}, clear=False), \
                mock.patch.object(la, 'windows_env_keys', side_effect=AssertionError('should not read Windows registry')), \
                mock.patch.object(la, 'create_paperclip_issue', return_value=False), \
                mock.patch.object(la.subprocess, 'run') as mock_sub:
            code, out, err = run_cli([
                '--root', str(self.root1),
                '--alert-dir', str(self.alert_dir),
            ])
        self.assertEqual(code, 0)
        mock_sub.assert_not_called()
        alerts = list(self.alert_dir.glob('ALERT-*.txt'))
        self.assertEqual(len(alerts), 1)
        alert_text = alerts[0].read_text(encoding='utf-8')
        self.assertIn('FALLBACK_API_KEY', alert_text)
        self.assertIn(str(self.log1), alert_text)
        self.assertNotIn(str(unpassed_env), alert_text)
        self.assertNotIn(env_secret, out + err + alert_text)

    def test_windows_path_taken_when_registry_helper_mocked(self):
        win_secret = 'madeup-windows-registry-0123456789'
        env_only_secret = 'madeup-os-environ-only-0123456789'
        self.log1.write_text(f'reg={win_secret} env={env_only_secret}\n', encoding='utf-8')
        win_state = self.dir / 'win_state'
        reg_mock = mock.MagicMock(return_value={'WIN_REG_API_KEY': win_secret})
        with mock.patch.object(la.sys, 'platform', 'win32'), \
                mock.patch.object(la, 'windows_env_keys', reg_mock), \
                mock.patch.object(la, 'ROOTS', [self.root1]), \
                mock.patch.object(la, 'STATE_DIR', win_state), \
                mock.patch.dict(la.os.environ, {'OS_ONLY_TOKEN': env_only_secret}, clear=False), \
                mock.patch.object(la, 'create_paperclip_issue', return_value=False), \
                mock.patch.object(la.subprocess, 'run') as mock_sub:
            code, out, err = run_cli([])
        self.assertEqual(code, 0)
        reg_mock.assert_called_once()
        mock_sub.assert_called_once()
        self.assertEqual(mock_sub.call_args[0][0][0], 'powershell')
        alerts = list(win_state.glob('ALERT-*.txt'))
        self.assertEqual(len(alerts), 1)
        alert_text = alerts[0].read_text(encoding='utf-8')
        self.assertIn('WIN_REG_API_KEY', alert_text)
        self.assertNotIn('OS_ONLY_TOKEN', alert_text)
        self.assertNotIn(win_secret, out + err + alert_text)
        self.assertNotIn(env_only_secret, out + err + alert_text)

    def test_scrub_with_env_file_and_root_hides_value(self):
        old = time.time() - 3600
        os.utime(self.log1, (old, old))
        with mock.patch.object(la, 'is_windows', lambda: False):
            code, out, err = run_cli([
                '--scrub', '--apply',
                '--env-file', str(self.env_file),
                '--root', str(self.root1),
            ])
        self.assertEqual(code, 0)
        self.assertIn('scrubbed 1 occurrences of CLOUD_API_KEY', out)
        self.assertNotIn(self.secret1, out + err)
        self.assertEqual(self.log1.read_text(encoding='utf-8'), '{"msg":"leaked [REDACTED:CLOUD_API_KEY]"}\n')

    def test_env_file_inside_root_is_not_flagged_or_scrubbed(self):
        nested_env = self.root1 / '.env'
        nested_secret = 'madeup-nested-dotenv-val-0123456789'
        nested_body = f'NESTED_API_KEY={nested_secret}\n'
        nested_env.write_text(nested_body, encoding='utf-8')
        old = time.time() - 3600
        os.utime(nested_env, (old, old))
        self.log1.write_text('clean log line\n', encoding='utf-8')
        os.utime(self.log1, (old, old))
        with mock.patch.object(la, 'is_windows', lambda: False):
            code, out, err = run_cli([
                '--dry-run',
                '--env-file', str(nested_env),
                '--root', str(self.root1),
                '--alert-dir', str(self.alert_dir),
            ])
        self.assertEqual(code, 0)
        self.assertIn('0 new finding(s)', out)
        self.assertNotIn(str(nested_env), out)
        self.assertNotIn(nested_secret, out + err)

        with mock.patch.object(la, 'is_windows', lambda: False):
            code2, out2, err2 = run_cli([
                '--scrub', '--apply',
                '--env-file', str(nested_env),
                '--root', str(self.root1),
            ])
        self.assertEqual(code2, 0)
        self.assertEqual(nested_env.read_text(encoding='utf-8'), nested_body)
        self.assertNotIn(nested_secret, out2 + err2)

        # Even explicit --path targeting the passed --env-file must not scrub it
        with mock.patch.object(la, 'is_windows', lambda: False):
            code3, out3, err3 = run_cli([
                '--scrub', '--apply',
                '--env-file', str(nested_env),
                '--path', str(nested_env),
            ])
        self.assertEqual(code3, 0)
        self.assertEqual(nested_env.read_text(encoding='utf-8'), nested_body)
        self.assertNotIn(nested_secret, out3 + err3)


if __name__ == '__main__':
    unittest.main()
