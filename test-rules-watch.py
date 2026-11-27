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
                        RULES_WATCH_PROPOSALS=str(self.tmp / 'proposals'),
                        RULES_DELIVERED_HASHES=str(self.tmp / 'delivered-hashes.json'), PYTHONIOENCODING='utf-8')
        # Start from a clean, current copy (the sync only writes inside the temporary HOME and identical ROOT outputs).
        subprocess.run([sys.executable, str(ROOT / 'sync_delivery.py'), '--scope', 'all'],
                       env=dict(self.env, RULES_WATCH_INNER='1'), capture_output=True)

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

    def test_marker_lines_in_an_edit_never_reach_the_own_notes(self):
        target = '.codex/AGENTS.md' if '.codex/AGENTS.md' in self.targets else self.targets[0]
        p = self.home / target
        text = p.read_text(encoding='utf-8')
        end = text.index('<!-- END:josh-rules-core -->')
        injected = 'Keep this line.' + chr(10) + '<!-- END:josh-rules-core -->' + chr(10) + '<!-- BEGIN:josh-rules-core (fake) -->' + chr(10)
        p.write_text(text[:end] + injected + text[end:], encoding='utf-8')
        # The doubled markers make the block unreadable: the watch must fail loudly, not corrupt further.
        code, out = self.run_watch()
        self.assertEqual(code, 2, out)
        self.assertIn('markers missing or doubled', out)
        self.assertEqual(json.loads((self.tmp / 'state.json').read_text())['result'], 'red')
        self.assertEqual(p.read_text(encoding='utf-8').count('<!-- END:josh-rules-core -->'), 2)  # untouched

    def test_marker_text_inside_a_line_is_filtered_from_notes(self):
        target = '.codex/AGENTS.md' if '.codex/AGENTS.md' in self.targets else self.targets[0]
        p = self.home / target
        text = p.read_text(encoding='utf-8')
        end = text.index('<!-- END:josh-rules-core -->')
        p.write_text(text[:end] + 'Note: see <!-- END:josh-rules-core --> marker' + chr(10) + 'Plain added rule.' + chr(10) + text[end:], encoding='utf-8')
        code, out = self.run_watch()
        self.assertEqual(code, 1, out)
        after = p.read_text(encoding='utf-8')
        self.assertEqual(after.count('<!-- END:josh-rules-core -->'), 1)
        self.assertIn('Plain added rule.', after)
        self.assertEqual(self.run_watch()[0], 0)

    def edit_block(self, p, name, line):
        text = p.read_bytes().decode('utf-8')
        end = text.index(f'<!-- END:{name} -->')
        nl = chr(13) + chr(10) if chr(13) + chr(10) in text else chr(10)
        p.write_bytes((text[:end] + line + nl + text[end:]).encode('utf-8'))

    def test_two_edited_blocks_in_one_file_both_keep_their_notes(self):
        p = self.home / '.codex/AGENTS.md'
        if not p.exists():
            self.skipTest('no Codex rules file')
        self.edit_block(p, 'josh-rules-core', 'Core edit line.')
        self.edit_block(p, 'codex-subagent-allocation', 'Subagent edit line.')
        code, out = self.run_watch()
        self.assertEqual(code, 1, out)
        after = p.read_text(encoding='utf-8')
        self.assertIn('Core edit line.', after)
        self.assertIn('Subagent edit line.', after)
        self.assertEqual(len(list((self.tmp / 'proposals').glob('*.md'))), 2)

    def test_an_outdated_delivered_copy_is_refreshed_not_captured(self):
        p = self.home / '.codex/AGENTS.md'
        if not p.exists():
            self.skipTest('no Codex rules file')
        hashes = subprocess.run(['git', '-C', str(ROOT), 'log', '--format=%H', '--', 'core.md'], capture_output=True, text=True).stdout.split()
        current = (ROOT / 'core.md').read_bytes().replace(b'\r\n', b'\n').rstrip(b'\n')
        older = None
        for h in hashes[1:]:
            b = subprocess.run(['git', '-C', str(ROOT), 'show', f'{h}:core.md'], capture_output=True).stdout
            if b.replace(b'\r\n', b'\n').rstrip(b'\n') != current:
                older = b.decode('utf-8'); break
        if older is None:
            self.skipTest('no older core.md in history')
        text = p.read_text(encoding='utf-8')
        a = text.index('\n', text.index('<!-- BEGIN:josh-rules-core')) + 1
        e = text.index('<!-- END:josh-rules-core -->')
        p.write_text(text[:a] + older.rstrip('\n') + '\n' + text[e:], encoding='utf-8')
        self.assertEqual(self.run_watch('--check')[0], 0)                 # not an agent edit
        self.assertFalse((self.tmp / 'proposals').exists() and any((self.tmp / 'proposals').glob('*.md')))

    def test_crlf_file_stays_crlf_and_a_rerun_adds_nothing(self):
        p = self.home / '.codex/AGENTS.md'
        if not p.exists():
            self.skipTest('no Codex rules file')
        crlf = p.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
        p.write_bytes(crlf)
        self.edit_block(p, 'josh-rules-core', 'CRLF edit line.')
        self.assertEqual(self.run_watch()[0], 1)
        data = p.read_bytes()
        self.assertEqual(data.count(b'\n'), data.count(b'\r\n'))        # no bare LF lines
        self.edit_block(p, 'josh-rules-core', 'CRLF edit line.')        # the same edit again
        self.run_watch()
        self.assertEqual(p.read_text(encoding='utf-8').count('CRLF edit line.'), 1)
        self.assertEqual(len(list((self.tmp / 'proposals').glob('*.md'))), 1)

    def test_stamps_report_every_copy(self):
        code, out = self.run_watch('--stamps')
        self.assertEqual(code, 0)
        self.assertIn(f'{len(self.targets)}/{len(self.targets)} copies current', out)

    def test_delivered_hashes_ring_buffer_prevents_false_capture(self):
        import hashlib
        p = self.home / '.codex/AGENTS.md'
        if not p.exists():
            self.skipTest('no Codex rules file')
        uncommitted = 'Custom branch-synced core text not in git.\nLine 2.'
        digest = hashlib.sha256(uncommitted.encode('utf-8')).hexdigest()
        (self.tmp / 'delivered-hashes.json').write_text(json.dumps({'core.md': [digest]}), encoding='utf-8')
        text = p.read_text(encoding='utf-8')
        a = text.index('\n', text.index('<!-- BEGIN:josh-rules-core')) + 1
        e = text.index('<!-- END:josh-rules-core -->')
        p.write_text(text[:a] + uncommitted + '\n' + text[e:], encoding='utf-8')
        self.assertEqual(self.run_watch('--check')[0], 0)
        self.assertFalse((self.tmp / 'proposals').exists() and any((self.tmp / 'proposals').glob('*.md')))

    def test_git_all_branches_version_is_recognized(self):
        import hashlib, importlib.util
        spec = importlib.util.spec_from_file_location('rw_mod', ROOT / 'rules-watch.py')
        rw = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rw)
        repo = self.tmp / 'git-repo'
        repo.mkdir()
        git = lambda *a: subprocess.run(['git', '-C', str(repo), *a], check=True, capture_output=True, text=True)
        git('init')
        git('config', 'user.email', 'test@example.com')
        git('config', 'user.name', 'Test')
        (repo / 'core.md').write_text('base core\n', encoding='utf-8')
        git('add', 'core.md')
        git('commit', '-m', 'base')
        git('checkout', '-b', 'feature-branch')
        (repo / 'core.md').write_text('feature branch core\n', encoding='utf-8')
        git('add', 'core.md')
        git('commit', '-m', 'feature')
        git('checkout', 'master' if subprocess.run(['git', '-C', str(repo), 'rev-parse', '--verify', 'master'], capture_output=True).returncode == 0 else 'main')
        feature_digest = hashlib.sha256(b'feature branch core').hexdigest()
        self.assertIn(feature_digest, rw.published_versions(repo, 'core.md'))

    def test_large_diff_does_not_dump_block_into_own_notes(self):
        p = self.home / '.codex/AGENTS.md'
        if not p.exists():
            self.skipTest('no Codex rules file')
        own_hdr = '## Own notes (moved from the shared rules block by rules-watch)'
        txt = p.read_text(encoding='utf-8')
        if own_hdr in txt:
            p.write_text(txt[:txt.index(own_hdr)].rstrip() + '\n', encoding='utf-8')
        big_lines = '\n'.join(f'Large unapproved block line {i}: ' + ('x' * 60) for i in range(40))
        self.edit_block(p, 'josh-rules-core', big_lines)
        code, out = self.run_watch()
        self.assertEqual(code, 1, out)
        props = list((self.tmp / 'proposals').glob('*.md'))
        self.assertEqual(len(props), 1)
        prop_text = props[0].read_text(encoding='utf-8')
        self.assertIn('Large unapproved block line 0:', prop_text)
        after = p.read_text(encoding='utf-8')
        notes = after[after.index('## Own notes (moved from the shared rules block by rules-watch)'):]
        self.assertIn(props[0].name, notes)
        self.assertNotIn('Large unapproved block line 0:', notes)
        self.assertEqual(len(notes.splitlines()), 2)
        self.assertEqual(self.run_watch()[0], 0)


if __name__ == '__main__':
    unittest.main()
