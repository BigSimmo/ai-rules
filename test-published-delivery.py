"""Use the real delivery CLI with a synthetic Git release and disposable home."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from sync_delivery import marker


ROOT = Path(__file__).resolve().parent
SOURCE = 'codex-subagent-rule.md'


class PublishedDelivery(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name, 'rules')
        self.home = Path(directory.name, 'home')
        self.root.mkdir()
        for name in ('sync_delivery.py', 'sync-contract.json'):
            shutil.copyfile(ROOT / name, self.root / name)
        (self.root / SOURCE).write_bytes(b'Published rule.\n')
        rules = {"core": ("core.md", "Published core."),
                 "detail": ("working-rules.md", "Published detail."),
                 "curated": ("curated-supermemory-saving.md", "Published curated.")}
        blocks = []
        for section, (name, body) in rules.items():
            (self.root / name).write_bytes((body + "\n").encode('utf-8'))
            blocks.append(f"<!-- BEGIN:global-rules-{section} -->\n{body}\n<!-- END:global-rules-{section} -->\n")
        (self.root / 'global-rules.md').write_bytes(''.join(blocks).encode('utf-8'))
        self.git('init', '-q', '-b', 'main')
        self.git('add', '--all')
        self.git('commit', '-qm', 'Publish rules')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        self.target = self.home / '.codex/AGENTS.md'
        self.target.parent.mkdir(parents=True)
        self.original = (b'Existing client note.\n' + marker('codex-subagent-allocation', SOURCE) +
                         b'\nPrior rule.\n<!-- END:codex-subagent-allocation -->\n')
        self.target.write_bytes(self.original)

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.root), '-c', 'user.name=Fixture',
                        '-c', 'user.email=fixture@example.invalid', '-c', 'commit.gpgSign=false',
                        '-c', 'core.autocrlf=false', *args],
                       check=True, capture_output=True)

    def sync(self, *args, root=None, scope='codex-subagents'):
        env = dict(os.environ, HOME=str(self.home), RULES_DELIVERED_HASHES='')
        source = self.root if root is None else root
        return subprocess.run([sys.executable, '-B', str(source / 'sync_delivery.py'),
                               '--scope', scope, *args],
                              env=env, capture_output=True, text=True)

    def test_committed_draft_cannot_update_client(self):
        self.git('switch', '-qc', 'draft')
        (self.root / SOURCE).write_bytes(b'Unpublished draft.\n')
        self.git('commit', '-qam', 'Prepare draft')
        preview = self.sync('--check')
        self.assertEqual(preview.returncode, 1, preview.stdout + preview.stderr)
        self.assertIn('DIFFERS', preview.stdout)
        self.assertEqual(self.target.read_bytes(), self.original)
        result = self.sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('published', result.stdout)
        self.assertEqual(self.target.read_bytes(), self.original)

    def test_dirty_source_at_published_head_cannot_update_client(self):
        (self.root / SOURCE).write_bytes(b'Uncommitted draft.\n')
        result = self.sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('published', result.stdout)
        self.assertEqual(self.target.read_bytes(), self.original)

    def test_primary_checkout_local_generation_checks_approved_source_with_separate_home(self):
        approved = self.sync(scope='local')
        self.assertEqual(approved.returncode, 0, approved.stdout + approved.stderr)
        source = self.root / 'global-rules.md'
        source.write_bytes(source.read_bytes().replace(b'Published core.', b'Unreviewed core.'))
        result = self.sync(scope='local')
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('published source: global-rules.md', result.stdout)
        self.assertEqual((self.root / 'core.md').read_bytes(), b'Published core.\n')
        self.assertEqual(self.target.read_bytes(), self.original)

    def test_linked_worktree_can_generate_draft_files_without_updating_clients(self):
        draft = self.root.parent / 'draft'
        self.git('worktree', 'add', '-b', 'draft', str(draft), 'HEAD')
        source = draft / 'global-rules.md'
        source.write_bytes(source.read_bytes().replace(b'Published core.', b'Draft core.'))
        result = self.sync(root=draft, scope='local')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((draft / 'core.md').read_bytes(), b'Draft core.\n')
        self.assertEqual((self.root / 'core.md').read_bytes(), b'Published core.\n')
        self.assertEqual(self.target.read_bytes(), self.original)

    def test_published_detached_worktree_updates_client(self):
        published = self.root.parent / 'release'
        self.git('worktree', 'add', '--detach', str(published), 'refs/remotes/origin/main')
        result = self.sync(root=published)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(b'Published rule.', self.target.read_bytes())
        self.assertIn(b'Existing client note.', self.target.read_bytes())


if __name__ == '__main__':
    unittest.main()
