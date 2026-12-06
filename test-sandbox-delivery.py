"""Use the real delivery CLI with disposable homes: drafts deliver normally, and --sandbox-home is an opt-in test target."""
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


class SandboxDelivery(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name, 'rules')
        self.home = Path(directory.name, 'home')
        self.root.mkdir()
        for name in ('sync_delivery.py', 'sync-contract.json'):
            shutil.copyfile(ROOT / name, self.root / name)
        (self.root / SOURCE).write_bytes(b'Draft rule.\n')
        self.original = (b'Existing client note.\n' + marker('codex-subagent-allocation', SOURCE) +
                         b'\nPrior rule.\n<!-- END:codex-subagent-allocation -->\n')
        self.target = self.client(self.home)

    def client(self, home):
        target = home / '.codex/AGENTS.md'
        target.parent.mkdir(parents=True)
        target.write_bytes(self.original)
        return target

    def sync(self, *args):
        env = dict(os.environ, HOME=str(self.home), RULES_DELIVERED_HASHES='')
        return subprocess.run([sys.executable, '-B', str(self.root / 'sync_delivery.py'),
                               '--scope', 'codex-subagents', *args],
                              env=env, capture_output=True, text=True)

    def test_uncommitted_draft_delivers_without_a_published_checkout(self):
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(b'Draft rule.', self.target.read_bytes())
        self.assertIn(b'Existing client note.', self.target.read_bytes())

    def test_marked_sandbox_home_receives_delivery_and_home_is_untouched(self):
        sandbox = self.root.parent / 'sandbox'
        target = self.client(sandbox)
        (sandbox / '.rules-sandbox-home').write_bytes(b'')
        result = self.sync('--sandbox-home', str(sandbox))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(b'Draft rule.', target.read_bytes())
        self.assertEqual(self.target.read_bytes(), self.original)

    def test_unmarked_sandbox_home_is_refused(self):
        sandbox = self.root.parent / 'sandbox'
        target = self.client(sandbox)
        result = self.sync('--sandbox-home', str(sandbox))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('.rules-sandbox-home', result.stdout)
        self.assertEqual(target.read_bytes(), self.original)


if __name__ == '__main__':
    unittest.main()
