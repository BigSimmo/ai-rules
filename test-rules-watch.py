"""rules-watch.py on a temporary HOME holding copies of the real managed rules files; the real files are never written."""
import json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from sync_delivery import contract  # noqa: E402


class RulesWatch(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / 'home'
        real = Path(os.environ.get('HOME', Path.home()))
        self.targets = []
        for row in contract(ROOT)['blocks']:
            src = real / row['target']
            if src.exists():
                dst = self.home / row['target']
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
                self.targets.append(row['target'])
        self.env = dict(os.environ, HOME=str(self.home), RULES_WATCH_STATE=str(self.tmp / 'state.json'),
                        RULES_WATCH_PROPOSALS=str(self.tmp / 'proposals'), PYTHONIOENCODING='utf-8')
        # Start from a clean, current copy (the sync only writes inside the temporary HOME and identical ROOT outputs).
        subprocess.run([sys.executable, str(ROOT / 'sync_delivery.py'), '--scope', 'all'], env=self.env, capture_output=True)

    def run_watch(self, *args):
        r = subprocess.run([sys.executable, str(ROOT / 'rules-watch.py'), *args], env=self.env, capture_output=True, text=True)
        return r.returncode, r.stdout

    def test_clean_copies_are_green(self):
        code, out = self.run_watch()
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads((self.tmp / 'state.json').read_text())['result'], 'green')

    def test_agent_edit_is_captured_moved_and_restored(self):
        target = '.codex/AGENTS.md' if '.codex/AGENTS.md' in self.targets else self.targets[0]
        p = self.home / target
        text = p.read_text(encoding='utf-8')
        end = text.index('<!-- END:josh-rules-core -->')
        p.write_text(text[:end] + 'Agent-added rule: always say hello.\n' + text[end:], encoding='utf-8')
        self.assertEqual(self.run_watch('--check')[0], 1)
        code, out = self.run_watch()
        self.assertEqual(code, 1, out)
        after = p.read_text(encoding='utf-8')
        block = after[after.index('<!-- BEGIN:josh-rules-core'):after.index('<!-- END:josh-rules-core -->')]
        self.assertNotIn('always say hello', block)                      # shared part restored
        self.assertIn('Agent-added rule: always say hello.', after[after.index('<!-- END:josh-rules-core -->'):])  # kept in own notes
        props = list((self.tmp / 'proposals').glob('*.md'))
        self.assertEqual(len(props), 1)
        self.assertIn('+Agent-added rule: always say hello.', props[0].read_text(encoding='utf-8'))
        self.assertEqual(json.loads((self.tmp / 'state.json').read_text())['result'], 'amber')
        self.assertEqual(self.run_watch('--check')[0], 0)                 # nothing left edited
        self.assertEqual(self.run_watch()[0], 0)                          # a second run is green and adds nothing
        self.assertEqual(len(list((self.tmp / 'proposals').glob('*.md'))), 1)

    def test_a_full_sync_captures_an_edit_before_overwriting_it(self):
        target = '.codex/AGENTS.md' if '.codex/AGENTS.md' in self.targets else self.targets[0]
        p = self.home / target
        text = p.read_text(encoding='utf-8')
        end = text.index('<!-- END:josh-rules-core -->')
        p.write_text(text[:end] + 'Edit made before a sync.' + chr(10) + text[end:], encoding='utf-8')
        r = subprocess.run([sys.executable, str(ROOT / 'sync_delivery.py'), '--scope', 'all'], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('captured', r.stdout)
        after = p.read_text(encoding='utf-8')
        self.assertNotIn('Edit made before a sync.', after[:after.index('<!-- END:josh-rules-core -->')])
        self.assertIn('Edit made before a sync.', after[after.index('<!-- END:josh-rules-core -->'):])
        self.assertEqual(len(list((self.tmp / 'proposals').glob('*.md'))), 1)

    def test_stamps_report_every_copy(self):
        code, out = self.run_watch('--stamps')
        self.assertEqual(code, 0)
        self.assertIn(f'{len(self.targets)}/{len(self.targets)} copies current', out)


if __name__ == '__main__':
    unittest.main()
