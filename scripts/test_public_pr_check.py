"""Offline integration tests using only synthetic Git objects."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / 'scripts' / 'public_pr_check.py'
PASS = 'Public PR check passed.\n'
BLOCK = 'Public PR check blocked: '
INCOMPLETE = 'Public PR check could not complete.\n'


class PublicPRCheckTests(unittest.TestCase):
    def setUp(self):
        # Keep even temporary Git objects in the isolated test workspace.
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path.cwd())))
        self.git('init', '--quiet', '--initial-branch=main')
        self.git('config', 'user.name', 'Synthetic Test')
        self.git('config', 'user.email', 'test@example.com')
        self.git('config', 'commit.gpgsign', 'false')
        self.git('config', 'core.autocrlf', 'false')
        self.put('start.txt', b'This is a public note.\n')
        self.base = self.commit()

    def git(self, *args, input=None):
        return subprocess.run(
            ['git', '-c', 'core.hooksPath=.no-hooks', *args], cwd=self.repo,
            capture_output=True, check=True, input=input, timeout=30,
        ).stdout.decode('ascii').strip()

    def put(self, path, content):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    def commit(self):
        self.git('add', '-A')
        return self.commit_index()

    def commit_index(self):
        self.git('commit', '--quiet', '-m', 'Synthetic change')
        return self.git('rev-parse', 'HEAD')

    def run_check(self, base, head, expected, *, env=None, extra=()):
        run = subprocess.run(
            [sys.executable, '-IB', str(CHECK), base, head, *extra], cwd=self.repo,
            capture_output=True, text=True, timeout=30, env=env,
        )
        # Exact equivalence also verifies that no raw paths, snippets or Git errors escape.
        self.assertEqual((run.returncode, run.stdout, run.stderr), expected)

    def test_clean_update(self):
        self.put('start.txt', b'Use https://example.com for public documentation.\n')
        self.run_check(self.base, self.commit(), (0, PASS, ''))

    def test_all_four_classes(self):
        self.put('key.txt', ('-----BEGIN ' + 'PRIVATE KEY-----\n').encode())
        self.put('token.txt', ('gh' + 'p_' + 'A' * 36).encode())
        self.put('setting.env', ('API_' + 'KEY=' + 'Z' * 24).encode())
        self.put('hosts.txt', ('service' + '.internal\n' + '192.' + '168.7.31').encode())
        self.put('clinical.txt', ('Patient name: Synthetic Canary\nMR' + 'N: Q' + '9876543\n').encode())
        self.run_check(self.base, self.commit(), (
            1, BLOCK + 'private-key, token, non-public-host, patient-data.\n', '',
        ))

    def test_non_public_host_forms(self):
        for form, content in enumerate((
            'https://' + 'printer/status', 'ssh://' + '[fd00:' + ':12]/',
            '100.' + '64.1.2', '::' + '1', 'dispatch' + '.corp.',
            'https://' + 'local' + 'host:1234',
        )):
            with self.subTest(form=form):
                self.git('reset', '--hard', self.base)
                self.put('host.txt', content.encode())
                self.run_check(self.base, self.commit(), (1, BLOCK + 'non-public-host.\n', ''))

    def test_path_only_hit_on_rename(self):
        self.git('mv', 'start.txt', 'deploy-gh' + 'p_' + 'B' * 36 + '.txt')
        self.run_check(self.base, self.commit(), (1, BLOCK + 'token.\n', ''))

    def test_patient_and_host_in_paths(self):
        self.put('Synthetic_Canary_Q' + '9876543.txt', b'Clean text')
        self.put('example%2Einternal/notes.txt', b'Clean text')
        self.run_check(self.base, self.commit(), (1, BLOCK + 'non-public-host, patient-data.\n', ''))

    def test_opaque_files(self):
        for path, body in (
            ('empty.zip', b''), ('no-extension', b'%PDF-1.7\n'),
            ('bytes', b'data\x00'), ('bad-encoding', b'\xff'),
            ('lfs', b'version https://git-lfs.github.com/spec/v1\n'),
            ('embedded.txt', b'data:application/octet-stream;' + b'base64,AAAA'),
            ('big.txt', b'X' * (1024 * 1024 + 1)),
        ):
            with self.subTest(case=path):
                self.git('reset', '--hard', self.base)
                self.put(path, body)
                self.run_check(self.base, self.commit(), (1, BLOCK + 'unscannable.\n', ''))

    def test_symlink_and_gitlink_objects(self):
        for mode in ('120000', '160000'):
            with self.subTest(mode=mode):
                self.git('reset', '--hard', self.base)
                oid = self.git('hash-object', '-w', '--stdin', input=b'start.txt') if mode == '120000' else self.base
                self.git('update-index', '--add', '--cacheinfo', f'{mode},{oid},pointer')
                self.run_check(self.base, self.commit_index(), (1, BLOCK + 'unscannable.\n', ''))

    def test_reads_objects_not_worktree_or_gitattributes(self):
        self.put('.gitattributes', b'* -diff\n')
        self.put('check.py', b'raise SystemExit(99)\n# ' + ('gh' + 'p_' + 'C' * 36).encode())
        head = self.commit()
        self.put('check.py', b'# Clean worktree copy')
        self.run_check(self.base, head, (1, BLOCK + 'token.\n', ''))

    def test_deletions_and_unrelated_base_drift(self):
        self.put('older.txt', ('gh' + 'p_' + 'D' * 36).encode())
        fork = self.commit()
        self.put('other-base.txt', ('gh' + 'p_' + 'E' * 36).encode())
        base = self.commit()
        self.git('checkout', '--quiet', '--detach', fork)
        (self.repo / 'older.txt').unlink()
        self.put('change.txt', b'Public contribution')
        self.run_check(base, self.commit(), (0, PASS, ''))

    def test_added_lines_only(self):
        legacy = ('host' + '.internal 192.' + '168.7.31 gh' + 'p_' + 'F' * 36 + '\n').encode()
        self.put('rules.md', legacy + b'Old public line.\n')
        base = self.commit()
        self.put('rules.md', legacy + b'Old public line.\nNew public line.\n')
        self.run_check(base, self.commit(), (0, PASS, ''))
        self.put('rules.md', legacy + b'Old public line.\nNew public line.\nsee ' + (b'192.' + b'168.7.32\n'))
        self.run_check(base, self.commit(), (1, BLOCK + 'non-public-host.\n', ''))

    def test_fixture_paths_skip_content_scan(self):
        payload = ('Patient name: Synthetic Canary\nMR' + 'N: Q' + '9876543\ngh' + 'p_' + 'G' * 36
                   + '\nhost.internal\n').encode()
        for path in ('fixtures/safety-gate-cases.json', 'tests/data.txt', 'scripts/test_thing.py',
                     'scripts/thing.test.js'):
            with self.subTest(path=path):
                self.git('reset', '--hard', self.base)
                self.put(path, payload)
                self.run_check(self.base, self.commit(), (0, PASS, ''))

    def test_non_fixture_patient_data_still_blocked(self):
        payload = ('Patient name: Synthetic Canary\nMR' + 'N: Q' + '9876543').encode()
        for path in ('notes/clinical.json', 'latest-notes.txt', 'contest.txt'):
            with self.subTest(path=path):
                self.git('reset', '--hard', self.base)
                self.put(path, payload)
                self.run_check(self.base, self.commit(), (1, BLOCK + 'patient-data.\n', ''))

    def test_fixture_private_key_and_paths_still_blocked(self):
        self.put('fixtures/key.txt', ('-----BEGIN ' + 'PRIVATE KEY-----\n').encode())
        self.run_check(self.base, self.commit(), (1, BLOCK + 'private-key.\n', ''))
        self.git('reset', '--hard', self.base)
        self.put('fixtures/Synthetic_Canary_Q' + '9876543.txt', b'Clean text')
        self.run_check(self.base, self.commit(), (1, BLOCK + 'patient-data.\n', ''))
        self.git('reset', '--hard', self.base)
        self.put('fixtures/blob.zip', b'')
        self.run_check(self.base, self.commit(), (1, BLOCK + 'unscannable.\n', ''))

    def test_bad_or_missing_revision(self):
        for head in ('--help', '1' * 40):
            self.run_check(self.base, head, (2, INCOMPLETE, ''))

    def test_fetched_pr_matches_event_sha(self):
        self.put('remote.txt', b'Proposed file')
        head = self.commit()
        self.git('update-ref', 'refs/pull/42/head', head)
        # Local-only fetch of GitHub-shaped refs; no network or credentials.
        self.git('remote', 'add', 'origin', '.')
        self.run_check(self.base, head, (0, PASS, ''), extra=('42',))
        self.run_check(self.base, self.base, (2, INCOMPLETE, ''), extra=('42',))
        self.run_check(self.base, head, (2, INCOMPLETE, ''), extra=('--help',))


if __name__ == '__main__':
    unittest.main()
