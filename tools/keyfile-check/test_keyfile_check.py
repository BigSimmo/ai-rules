"""Tests for keyfile_check. Run: python -I -B test_keyfile_check.py  (nothing is posted; no real files are touched)"""
import builtins, contextlib, importlib.util, io, json, os, struct, tempfile, unittest
from pathlib import Path
from unittest import mock

spec = importlib.util.spec_from_file_location('keyfile_check', Path(__file__).with_name('keyfile_check.py'))
kc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kc)

CANARY = 'CANARY-do-not-read-0123456789'


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    opened = []
    real_open = builtins.open

    def spy(file, *a, **k):
        opened.append(str(file))
        return real_open(file, *a, **k)
    with mock.patch.object(builtins, 'open', spy), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = kc.main(argv)
    return code, out.getvalue(), err.getvalue(), opened


class KeyfileTests(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        self.root = Path(self._d.name) / 'Documents'
        self.root.mkdir()

    def touch(self, rel, text=''):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    def names(self, out):
        return sorted(Path(line.split('\t')[0]).name for line in out.splitlines() if '\t' in line)

    def test_matching_and_non_matching_names(self):
        match = ['a.pem', 'B.KEY', 'c.ppk', 'd.p12', 'e.pfx', 'f.jks', 'g.kdbx', 'id_rsa', 'id_rsa.pub', 'id_ed25519',
                 'id_ecdsa', 'prod.env', '.env', '.env.local', 'my-credentials.json', 'gcp-service-account-1.json',
                 'secrets.docx', 'github_token.txt', 'apikey.md', 'my_api_key.txt', 'passwords.txt']
        skip = ['notes.txt', 'photo.jpg', 'readme.md', 'config.json', 'data.sqlite', 'x.db', 'token.json', 'keyboard.docx']
        for n in match + skip:
            self.touch(n)
        code, out, err, _ = run_main(['--root', str(self.root)])
        self.assertEqual(code, 3)
        self.assertEqual(self.names(out), sorted(match))

    def test_library_code_is_skipped_but_real_names_are_not(self):
        skip = ['r/.github/workflows/secret-scan.yml', 'p/dist/secrets.js', 'p/dist/secrets.js.map', 'p/dist/secrets.d.ts',
                'env/Lib/site-packages/x/secrets.py', 'a/scripts/hermes_secret.py']
        keep = ['app/my-secrets.js', 'app/secret.py', 'app/client-secret.txt', 'p/dist/secrets.json',
                'p/dist/secret_api_key.js', 'p/dist/secret_api_key.js.map',
                'env/Lib/site-packages/x/server.key', 'env/Lib/site-packages/x/.env']
        for n in skip + keep:
            self.touch(n)
        code, out, _, _ = run_main(['--root', str(self.root)])
        self.assertEqual(code, 3)
        self.assertEqual(self.names(out), sorted(Path(n).name for n in keep))

    def test_none_found_exits_zero(self):
        self.touch('notes.txt')
        code, out, err, _ = run_main(['--root', str(self.root)])
        self.assertEqual(code, 0)
        self.assertNotIn('\t', out)

    def test_db_only_under_restore_or_drill_folders(self):
        self.touch('misc/a.db')
        self.touch('Restore-Drill-2026/copy.sqlite')
        self.touch('drill/b.DB')
        code, out, _, _ = run_main(['--root', str(self.root)])
        self.assertEqual(self.names(out), ['b.DB', 'copy.sqlite'])

    def test_contents_never_read_or_printed(self):
        k = self.touch('id_rsa', CANARY)
        j = self.touch('creds/prod-credentials.json', CANARY)
        for argv in (['--root', str(self.root)], ['--root', str(self.root), '--json']):
            code, out, err, opened = run_main(argv)
            self.assertEqual(code, 3)
            self.assertNotIn(CANARY, out + err)
            self.assertNotIn(str(k), opened)
            self.assertNotIn(str(j), opened)

    def test_excluded_folders_not_entered(self):
        for d in ('.git', 'node_modules', 'Clinical-notes', 'My Patient files', 'Health WA', 'health wa archive'):
            self.touch(f'{d}/deep/id_rsa')
        self.touch('ok/server.pem')
        code, out, _, _ = run_main(['--root', str(self.root)])
        self.assertEqual(self.names(out), ['server.pem'])

    def test_json_fields(self):
        self.touch('a.pem', 'x')
        code, out, _, _ = run_main(['--root', str(self.root), '--json'])
        data = json.loads(out)
        self.assertEqual(len(data), 1)
        self.assertEqual(set(['path', 'size', 'modified', 'pattern']) - set(data[0]), set())
        self.assertEqual(data[0]['size'], 1)
        self.assertEqual(data[0]['pattern'], '*.pem')

    def test_recycle_bin_uses_original_name_from_I_file(self):
        rb = Path(self._d.name) / 'recycle'
        rb.mkdir()
        def meta(name):
            raw = name.encode('utf-16-le') + b'\0\0'
            return struct.pack('<qqqI', 2, 5, 0, len(raw) // 2) + raw
        (rb / '$RAAAAAA.pem').write_text(CANARY)
        (rb / '$IAAAAAA.pem').write_bytes(meta(r'C:\Users\x\Desktop\prod.pem'))
        (rb / '$RBBBBBB.txt').write_text(CANARY)
        (rb / '$IBBBBBB.txt').write_bytes(meta(r'C:\Users\x\Desktop\shopping.txt'))
        (rb / '$RCCCCCC.txt').write_text(CANARY)
        (rb / '$ICCCCCC.txt').write_bytes(meta(r'C:\Users\x\Desktop\id_rsa'))
        code, out, err, opened = run_main(['--root', str(self.root), '--recycle', str(rb)])
        self.assertEqual(code, 3)
        self.assertIn('$RAAAAAA.pem', out)
        self.assertIn('$RCCCCCC.txt', out)
        self.assertNotIn('$RBBBBBB', out)
        self.assertIn('prod.pem', out)
        self.assertNotIn(CANARY, out + err)
        self.assertFalse([o for o in opened if Path(o).name.startswith('$R')])

    def test_paperclip_only_when_asked_and_posts_paths_only(self):
        self.touch('a.pem', CANARY)
        with mock.patch.object(kc, 'post_paperclip_task', return_value=True) as post:
            run_main(['--root', str(self.root)])
            post.assert_not_called()
            code, out, _, _ = run_main(['--root', str(self.root), '--paperclip'])
            self.assertEqual(code, 3)
            post.assert_called_once()
            title, desc = post.call_args[0][:2]
            self.assertEqual(title, 'Loose key files found: 1')
            self.assertIn('a.pem', desc)
            self.assertNotIn(CANARY, desc)

    def test_paperclip_not_posted_when_none_found(self):
        self.touch('notes.txt')
        with mock.patch.object(kc, 'post_paperclip_task', return_value=True) as post:
            code, _, _, _ = run_main(['--root', str(self.root), '--paperclip'])
        self.assertEqual(code, 0)
        post.assert_not_called()

    def test_privacy_filter_applies_to_file_names(self):
        self.touch('id_rsa-Patient')
        self.touch('clinical.pem')
        self.touch('HEALTH WA token.txt')
        self.touch('ok.pem')
        for argv in (['--root', str(self.root)], ['--root', str(self.root), '--json']):
            code, out, err, _ = run_main(argv)
            self.assertEqual(code, 3)
            self.assertIn('3 skipped by privacy filter', out + err)
            for w in ('Patient', 'clinical', 'HEALTH'):
                self.assertNotIn(w, out + err)
            self.assertIn('ok.pem', out)

    def test_privacy_filter_applies_to_recycle_original_names(self):
        rb = Path(self._d.name) / 'recycle'
        rb.mkdir()
        raw = r'C:\Users\x\Desktop\id_rsa-patient'.encode('utf-16-le') + b'\0\0'
        (rb / '$RAAAAAA').write_text('x')
        (rb / '$IAAAAAA').write_bytes(struct.pack('<qqqI', 2, 5, 0, len(raw) // 2) + raw)
        code, out, err, _ = run_main(['--root', str(self.root), '--recycle', str(rb)])
        self.assertEqual(code, 0)
        self.assertIn('1 skipped by privacy filter', out)
        self.assertNotIn('patient', out.lower())
        self.assertNotIn('$RAAAAAA', out)

    def test_paperclip_failure_writes_alert_and_exits_4(self):
        self.touch('a.pem', CANARY)
        ad = Path(self._d.name) / 'alerts'
        with mock.patch.object(kc, 'post_paperclip_task', return_value=False):
            code, out, err, _ = run_main(['--root', str(self.root), '--paperclip', '--alert-dir', str(ad)])
        self.assertEqual(code, 4)
        files = list(ad.glob('ALERT-*.txt'))
        self.assertEqual(len(files), 1)
        text = files[0].read_text()
        self.assertIn('a.pem', text)
        self.assertNotIn(CANARY, text)

    @unittest.skipUnless(hasattr(os, 'symlink'), 'needs symlinks')
    def test_symlinked_directories_not_followed(self):
        outside = Path(self._d.name) / 'outside'
        outside.mkdir()
        (outside / 'secret.pem').write_text('x')
        try:
            os.symlink(outside, self.root / 'link', target_is_directory=True)
        except (OSError, NotImplementedError) as e:
            self.skipTest(f'cannot create symlinks here (Windows needs privilege/Developer Mode): {e}')
        self.touch('real.pem')
        code, out, _, _ = run_main(['--root', str(self.root)])
        self.assertEqual(self.names(out), ['real.pem'])

    def test_known_false_positives_skipped_without_blinding_real_secrets(self):
        # All 15 verified false-positive path patterns from JOSA-1889 (guard scripts, templates, fixtures, certifi CA).
        false_positives = [
            'work/close18/docs/snapshot/browser-secret-guard.mjs',
            'work/close18/d25/fixtures-16rbn7a3/source/browser-secret-guard.mjs',
            'Ward-Flow-source/scripts/check-client-bundle-secrets.mjs',
            'Ward-Flow-source/tests/client-bundle-secret-redaction.test.ts',
            'edge-platform/test/vendored-filter-prose-secrets.test.ts',
            'Medication-App-Clean/.env.example',
            'sdk-probe/certifi/cacert.pem',
            'psychsift215/vitest/.vitest-secret-token',
            'pr347/registry/data-map/secrets-and-keys.json',
            'pr347/registry/automations/pc-hermes-secrets-refresh.json',
            'delivery/vm/worker/cloud-secrets.map.example',
            'delivery/vm/worker/fetch-cloud-secrets.sh',
            'delivery/vm/verification/fixtures/mcp-config-audit/secrets.json',
            'delivery/vm/verification/fixtures/mcp-config-audit/secrets.toml',
            'delivery/vm/verification/fixtures/mcp-config-audit/secrets.yaml',
        ]
        for rel in false_positives:
            self.touch(rel)
        code, out, _, _ = run_main(['--root', str(self.root)])
        self.assertEqual(code, 0, out)
        self.assertNotIn('\t', out)

        # Real-looking secrets (including synthetic client_secret JSON, .pem, .key, id_rsa, and same filenames outside benign paths) stay flagged.
        must_flag = [
            'Downloads/client_secret_test.apps.googleusercontent.com.json',
            'Downloads/cacert.pem',
            'Downloads/real.pem',
            'Downloads/private.key',
            'Downloads/id_rsa',
            'Downloads/.env',
            'Downloads/.env.local',
            'Downloads/secrets.json',
            'Downloads/.vitest-secret-token',
            'fixtures-other/secrets.json',
            'fixtures-other/client_secret_test.apps.googleusercontent.com.json',
            'registry/data-map/other-secrets.json',
        ]
        for rel in must_flag:
            self.touch(rel, CANARY)
        code, out, err, opened = run_main(['--root', str(self.root)])
        self.assertEqual(code, 3)
        self.assertEqual(len([ln for ln in out.splitlines() if '\t' in ln]), len(must_flag), out)
        self.assertNotIn(CANARY, out + err)
        self.assertFalse([o for o in opened if 'client_secret_test' in o])

    def test_recycle_bin_skips_benign_basename_but_flags_client_secret(self):
        rb = Path(self._d.name) / 'recycle'
        rb.mkdir()
        def meta(name):
            raw = name.encode('utf-16-le') + b'\0\0'
            return struct.pack('<qqqI', 2, 5, 0, len(raw) // 2) + raw
        (rb / '$RAAAAAA.mjs').write_text('x')
        (rb / '$IAAAAAA.mjs').write_bytes(meta(r'C:\Users\x\Documents\browser-secret-guard.mjs'))
        (rb / '$RBBBBBB.example').write_text('x')
        (rb / '$IBBBBBB.example').write_bytes(meta(r'C:\Users\x\Documents\.env.example'))
        (rb / '$RCCCCCC.json').write_text(CANARY)
        (rb / '$ICCCCCC.json').write_bytes(meta(r'C:\Users\x\Downloads\client_secret_test.apps.googleusercontent.com.json'))
        code, out, err, _ = run_main(['--root', str(self.root), '--recycle', str(rb)])
        self.assertEqual(code, 3)
        self.assertNotIn('$RAAAAAA', out)
        self.assertNotIn('$RBBBBBB', out)
        self.assertIn('$RCCCCCC.json', out)
        self.assertIn('client_secret_test.apps.googleusercontent.com.json', out)
        self.assertNotIn(CANARY, out + err)


if __name__ == '__main__':
    unittest.main()
