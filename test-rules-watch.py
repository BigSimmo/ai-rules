"""Exercise the watcher and delivery CLIs with synthetic rules, clients and Git history."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sync_delivery import lock, marker, sha, span


ROOT = Path(__file__).resolve().parent
CORE = 'josh-rules-core'
ALLOCATION = 'codex-subagent-allocation'
OLDER = 'Previously published rules.'
CURRENT = 'Currently published rules.'
WINDOWS_BASH = Path('C:/Program Files/Git/bin/bash.exe')
BASH = str(WINDOWS_BASH) if WINDOWS_BASH.is_file() else 'bash'
LOCAL = 'An independently written client-local note.'


class RulesWatch(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.home = self.tmp / 'home'
        self.repo = self.tmp / 'repo'
        self.repo.mkdir()
        scripts = ('rules-watch.py', 'sync_delivery.py', 'sync_source.py', 'alignment-check.py', 'sync.sh',
                   'tools/instruction-review/managed_sections.py')
        for script in scripts:
            destination = self.repo / script
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / script, destination)
        # The published source here is a local folder, so this copy of the script expects that instead of GitHub.
        script = (self.repo / 'sync_source.py').read_text(encoding='utf-8')
        self.assertEqual(script.count("\nORIGIN = r'"), 1)
        (self.repo / 'sync_source.py').write_text(
            script.replace("\nORIGIN = r'", "\nORIGIN = r'.*(upstream|missing)\\.git|"), encoding='utf-8')
        (self.repo / 'shared-feature-deploy.py').write_text("print('Applied supermemory-hook: 0 file(s) written.')\n", encoding='utf-8')

        target = '.codex/AGENTS.md'
        rows = [
            {'target': target, 'name': CORE, 'source': 'core.md'},
            {'target': target, 'name': ALLOCATION, 'source': 'allocation.md'},
        ]
        rows.extend({'target': f'client-{i}.md', 'name': CORE, 'source': 'core.md'} for i in range(22))
        (self.repo / 'sync-contract.json').write_text(
            json.dumps({'version': 1, 'expected_block_count': len(rows), 'blocks': rows}), encoding='utf-8'
        )
        (self.repo / 'allocation.md').write_bytes(b'Existing allocation.\n')
        self.git('init', '-q', '-b', 'main')
        # The real repository's .gitattributes says '* -text'; without it, Windows Git changes line endings here.
        (self.repo / '.git/info').mkdir(exist_ok=True)
        (self.repo / '.git/info/attributes').write_text('* -text\n', encoding='utf-8')
        self.git('add', 'allocation.md', 'sync-contract.json', 'shared-feature-deploy.py', *scripts)
        self.commit_source('Initial fixture rules.')
        self.merge_source('published-first', OLDER)
        self.merge_source('published-second', CURRENT)
        self.upstream = self.tmp / 'upstream.git'
        self.git('clone', '-q', '--bare', str(self.repo), str(self.upstream))
        self.git('remote', 'add', 'origin', str(self.upstream))
        self.git('fetch', '-q', 'origin')
        for row in rows:
            path = self.home / row['target']
            path.parent.mkdir(parents=True, exist_ok=True)
            start = marker(row['name'], row['source'])
            block = (self.repo / row['source']).read_bytes()
            end = f"<!-- END:{row['name']} -->\n".encode('utf-8')
            with path.open('ab') as output:
                output.write(start + b'\n' + block + end)

        self.client = self.home / target
        with self.client.open('ab') as output:
            output.write((LOCAL + '\n').encode('utf-8'))
        self.proposals = self.tmp / 'proposals'
        self.state = self.tmp / 'state.json'
        self.delivered = self.tmp / 'delivered-hashes.json'
        self.env = dict(os.environ, HOME=str(self.home), RULES_WATCH_STATE=str(self.state),
                        RULES_WATCH_PROPOSALS=str(self.proposals), RULES_DELIVERED_HASHES=str(self.delivered),
                        PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1',
                        GIT_ALLOW_PROTOCOL='file', GIT_CONFIG_COUNT='0')
        self.env.pop('RULES_WATCH_INNER', None)

    def git(self, *args):
        return subprocess.run(
            ['git', '-c', 'user.email=fixture@example.invalid', '-c', 'user.name=Fixture',
             '-c', 'commit.gpgSign=false', '-C', str(self.repo), *args],
            check=True, capture_output=True, text=True, env={**os.environ, 'GIT_ALLOW_PROTOCOL': 'file', 'GIT_CONFIG_COUNT': '0'},
        ).stdout.strip()

    def commit_source(self, core):
        from sync_delivery import DERIVED_COPIES, DERIVED_RULES
        source = {sec: (fname, f'Fixture {sec}.') for sec, fname in DERIVED_RULES.items()}
        source['core'] = ('core.md', core)
        source['detail'] = ('working-rules.md', 'Detailed rules.')
        source['curated'] = ('curated-supermemory-saving.md', 'Curated rules.')
        parts = []
        added = ['global-rules.md']
        for name, (filename, content) in source.items():
            (self.repo / filename).write_bytes((content + '\n').encode('utf-8'))
            parts.append(f'<!-- BEGIN:global-rules-{name} -->\n{content}\n<!-- END:global-rules-{name} -->\n')
            added.append(filename)
        parts.append('<!-- BEGIN:global-rules-cursor -->\nNever use Cursor cloud agents.\n<!-- END:global-rules-cursor -->\n')
        (self.repo / 'global-rules.md').write_bytes(''.join(parts).encode('utf-8'))
        from sync_delivery import compose_cursor_user_rules
        for dest, src in DERIVED_COPIES.items():
            data = (self.repo / src).read_bytes()
            if dest == 'cursor-user-rules.txt':
                data = compose_cursor_user_rules(data, (self.repo / 'global-rules.md').read_bytes())
            (self.repo / dest).write_bytes(data)
            added.append(dest)
        self.git('add', *added)
        self.git('commit', '-qm', 'Publish fixture rules')

    def merge_source(self, branch, core):
        self.git('switch', '-qc', branch)
        self.commit_source(core)
        self.git('switch', '-q', 'main')
        self.git('merge', '--no-ff', '--no-edit', branch)

    def run_cli(self, script, *args, root=None):
        return subprocess.run(
            [sys.executable, '-B', str((root or self.repo) / script), *args],
            env=self.env, capture_output=True, text=True,
        )

    def publish_fixture_tip(self):
        self.git('-C', str(self.upstream), 'fetch', '-q', str(self.repo), 'main:main')
        self.git('fetch', '-q', 'origin')

    def watch(self, *args):
        return self.run_cli('rules-watch.py', *args)

    def sync(self):
        return self.run_cli('sync_delivery.py', '--scope', 'all')

    def proposal_files(self):
        return sorted(self.proposals.glob('*.md'))

    def replace_block(self, name, replacement):
        data = self.client.read_bytes()
        lines, start, end = span(
            data, f'<!-- BEGIN:{name} '.encode(), f'<!-- END:{name} -->'.encode(), prefix=True
        )
        newline = b'\r\n' if lines[start].endswith(b'\r\n') else b'\n'
        replacement = replacement.encode('utf-8').replace(b'\n', newline)
        self.client.write_bytes(b''.join(lines[:start + 1]) + replacement + newline + b''.join(lines[end:]))

    def assert_proposed(self, text):
        self.assertIn(text, self.client.read_text(encoding='utf-8'))
        self.assertTrue(any(text in path.read_text(encoding='utf-8') for path in self.proposal_files()))
        self.assertIn(LOCAL, self.client.read_text(encoding='utf-8'))

    def test_clean_copies_are_green(self):
        result = self.watch()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(self.state.read_text())['result'], 'green')
        self.assertIn('24/24 copies current', self.watch('--stamps').stdout)

    def test_watch_captures_conflict_and_preserves_installed_draft(self):
        draft = 'Synthetic pending instruction.'
        self.replace_block(CORE, f'{CURRENT}\n{draft}')
        self.assertEqual(self.watch('--check').returncode, 1)
        result = self.watch()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assert_proposed(draft)
        self.assertEqual(json.loads(self.state.read_text())['result'], 'amber')
        self.assertEqual(self.watch().returncode, 1)
        self.assertEqual(len(self.proposal_files()), 1)

    def test_full_sync_preserves_two_proposals_in_same_file_and_existing_local_notes(self):
        self.replace_block(CORE, 'Unapproved core draft.')
        self.replace_block(ALLOCATION, 'Unapproved allocation draft.')
        result = self.sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(len(self.proposal_files()), 2)
        self.assert_proposed('Unapproved core draft.')
        self.assert_proposed('Unapproved allocation draft.')

    def test_previously_published_main_revision_refreshes_without_proposal(self):
        self.replace_block(CORE, OLDER)
        self.assertEqual(self.watch('--check').returncode, 0)
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(CURRENT, self.client.read_text(encoding='utf-8'))
        self.assertEqual(self.proposal_files(), [])

    def test_stale_dirty_main_is_blocked_even_when_cached_ref_matches_it(self):
        self.git('checkout', '-q', '-B', 'main', 'HEAD~1')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        stale = self.git('rev-parse', 'HEAD')
        (self.repo / 'allocation.md').write_bytes(b'Dirty old allocation.\n')
        before = {p: p.read_bytes() for p in self.home.rglob('*.md')}
        result = self.sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('does not match current origin/main', result.stdout)
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        self.assertEqual(self.proposal_files(), [])
        self.assertFalse(self.delivered.exists())
        self.assertEqual(self.git('rev-parse', 'refs/remotes/origin/main'), stale)

    def test_current_dirty_source_is_blocked_without_reset(self):
        path = self.repo / 'allocation.md'
        path.write_bytes(b'Unpublished allocation.\n')
        self.git('add', 'allocation.md')
        before = self.client.read_bytes()
        result = self.sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('tracked changes', result.stdout)
        self.assertEqual(self.client.read_bytes(), before)
        self.assertEqual(path.read_bytes(), b'Unpublished allocation.\n')
        self.assertEqual(self.git('diff', '--cached', '--name-only'), 'allocation.md')

    def test_checked_detached_release_delivers_from_current_tip_not_dirty_main(self):
        self.replace_block(CORE, OLDER)
        (self.repo / 'core.md').write_bytes(b'Dirty primary checkout.\n')
        expected = self.git('rev-parse', 'HEAD')
        self.git('fetch', '-q', 'origin', 'main')
        self.assertEqual(self.git('rev-parse', 'refs/remotes/origin/main'), expected)
        release = self.tmp / 'release'
        self.git('worktree', 'add', '-q', '--detach', str(release), expected)
        result = self.run_cli('sync_delivery.py', '--scope', 'all', root=release)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(CURRENT, self.client.read_text(encoding='utf-8'))
        self.assertEqual((self.repo / 'core.md').read_bytes(), b'Dirty primary checkout.\n')

    def test_origin_unavailable_blocks_apply_but_check_stays_offline(self):
        self.git('remote', 'set-url', 'origin', str(self.tmp / 'missing.git'))
        self.replace_block(CORE, OLDER)
        before = self.client.read_bytes()
        preview = self.run_cli('sync_delivery.py', '--scope', 'all', '--check')
        self.assertEqual(preview.returncode, 1, preview.stdout + preview.stderr)
        self.assertIn('DIFFERS', preview.stdout)
        result = self.sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('cannot verify current origin/main', result.stdout)
        self.assertEqual(self.client.read_bytes(), before)

    def test_busy_home_lock_refuses_before_source_verification(self):
        self.git('remote', 'set-url', 'origin', str(self.tmp / 'missing.git'))
        home_lock = self.home / '.rules-sync-lock'
        home_lock.mkdir()
        result = self.sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('live sync lock busy; no takeover', result.stdout)
        self.assertTrue(home_lock.is_dir())
        with lock(self.repo / '.rules-sync-lock', timeout=0):
            pass

    def alignment_fix(self):
        # Real alignment CLI, sync.sh, watcher and delivery. Stub only the unrelated
        # estate probes/writers; all feature deployer inputs in this repo are fixtures.
        result_dir = self.tmp / 'alignment'
        bootstrap = '''
import json, runpy, shutil, subprocess, sys
from pathlib import Path

root = Path.cwd()
run = subprocess.run

def offline(cmd, *args, **kwargs):
    if (cmd[:2] == ['git', '-C'] and cmd[3:] == ['rev-list', '--count', 'HEAD..origin/main']
            and Path(cmd[2]).resolve() == root.resolve()):
        return run(cmd, *args, **kwargs)
    if Path(cmd[1]).name == 'sync.sh':
        bash = cmd[0] if Path(cmd[0]).is_file() else shutil.which('bash')
        return run([bash, *cmd[1:]], *args, **kwargs)
    if Path(cmd[1]).name in ('rules-watch.py', 'sync_delivery.py'):
        return run(cmd, *args, **kwargs)
    if Path(cmd[1]).name == 'check-rules-freshness.py':
        return subprocess.CompletedProcess(cmd, 0, json.dumps({'status': 'equal-with-explicit-loading-gaps'}))
    if Path(cmd[1]).name == 'rules-batch.py' or (cmd[0] == 'powershell' and '-Check' in cmd):
        return subprocess.CompletedProcess(cmd, 0, 'offline fixture')
    if '-I' in cmd or (cmd[0] == 'powershell' and '-File' in cmd):
        return subprocess.CompletedProcess(cmd, 0, '')
    raise AssertionError(f'unexpected subprocess: {cmd}')

subprocess.run = offline
sys.argv = [str(root / 'alignment-check.py'), '--fix', '--dir', sys.argv[1]]
runpy.run_path(sys.argv[0], run_name='__main__')
'''
        result = subprocess.run(
            [sys.executable, '-B', '-c', bootstrap, str(result_dir)], cwd=self.repo,
            env=self.env, capture_output=True, text=True,
        )
        self.assertTrue((result_dir / 'alignment-latest.json').is_file(), result.stdout + result.stderr)
        receipt = json.loads((result_dir / 'alignment-latest.json').read_text(encoding='utf-8'))
        return result, {row['area']: row for row in receipt['areas']}

    def test_full_sync_and_alignment_preserve_unknown_gemini_hook(self):
        feature = 'features/supermemory-hook/feature.json'
        source = 'hooks-src/supermemory_hook.py'
        for rel in (feature, source):
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / feature, self.repo / feature)
        (self.repo / source).write_bytes(b'# canonical fixture hook\n')
        shutil.copyfile(ROOT / 'shared-feature-deploy.py', self.repo / 'fixture-feature-deploy.py')
        (self.repo / 'shared-feature-deploy.py').write_text('''\
import runpy, sys
from pathlib import Path
sys.argv.extend(['--backup-root', 'fixture-backups', '--guards-file', 'fixture-guards.json',
                 '--claims-dir', 'fixture-claims'])
runpy.run_path(str(Path(__file__).with_name('fixture-feature-deploy.py')), run_name='__main__')
''', encoding='utf-8')
        # Other shared features are unrelated; empty synthetic manifests keep the check local.
        for name in ('prompt-perfector', 'paperclip-router'):
            path = self.repo / 'features' / name / 'feature.json'
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({'name': name}), encoding='utf-8')
        self.git('add', 'features', 'hooks-src', 'shared-feature-deploy.py', 'fixture-feature-deploy.py')
        self.git('commit', '-qm', 'Add fixture hook deployment')
        self.publish_fixture_tip()
        gemini = self.home / '.gemini/config/hooks/supermemory_hook.py'
        gemini.parent.mkdir(parents=True)
        unknown = b'# independent local fixture edit\r\n'
        gemini.write_bytes(unknown)
        grok = self.home / '.grok/hooks/supermemory_hook.py'

        for flags in (('--check',), ()):
            with self.subTest(flags=flags):
                result = subprocess.run([BASH, str(self.repo / 'sync.sh'), *flags], cwd=self.repo,
                                        env=self.env, capture_output=True, text=True)
                self.assertEqual(gemini.read_bytes(), unknown, result.stdout + result.stderr)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn('owner review required', result.stdout + result.stderr)
                self.assertFalse(grok.exists(), 'Gemini conflict must block feature writes')
        gemini.write_bytes(unknown)
        result, areas = self.alignment_fix()
        self.assertEqual(gemini.read_bytes(), unknown, result.stdout + result.stderr)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(areas['rules_sync']['state'], 'red')
        self.assertIn('owner review required', areas['rules_sync']['line'])
        self.assertFalse(grok.exists())

    def test_alignment_fix_stale_folder_still_delivers_and_saves_the_edit(self):
        self.git('switch', '-q', '--detach', 'HEAD~1')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        stale = self.git('rev-parse', 'HEAD')
        draft = 'Unpublished local draft on a stale checkout.'
        self.replace_block(ALLOCATION, draft)

        result, areas = self.alignment_fix()

        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(areas['rules_sync']['state'], 'red')
        self.assert_proposed(draft)
        self.assertEqual(self.git('rev-parse', 'HEAD'), stale)
        self.assertNotEqual(self.git('rev-parse', 'refs/remotes/origin/main'), stale)

    # sync.sh updates the rules folder itself and never refuses to run (Josh, 24 Dec 2026, audit item 27).
    def full_sync(self):
        return subprocess.run([BASH, str(self.repo / 'sync.sh')], cwd=self.repo, env=self.env,
                              capture_output=True, text=True)

    def assert_one_worktree(self):
        self.assertEqual(self.git('worktree', 'list', '--porcelain').count('worktree '), 1)

    def test_sync_fast_forwards_a_clean_stale_folder(self):
        tip = self.git('rev-parse', 'HEAD')
        self.git('reset', '-q', '--hard', 'HEAD~1')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        self.replace_block(CORE, OLDER)
        result = self.full_sync()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('WARNING', result.stdout)
        self.assertEqual(self.git('rev-parse', 'HEAD'), tip)
        self.assertIn(CURRENT, self.client.read_text(encoding='utf-8'))

    def test_sync_with_an_unsaved_edit_warns_keeps_it_and_delivers_published_rules(self):
        self.git('reset', '-q', '--hard', 'HEAD~1')
        stale = self.git('rev-parse', 'HEAD')
        (self.repo / 'core.md').write_bytes(b'My unsaved edit.\n')
        (self.repo / 'skills-delivery-state.json').write_text('{"kept|x": "1"}\n', encoding='utf-8')
        self.replace_block(CORE, OLDER)
        result = self.full_sync()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('WARNING', result.stdout)
        self.assertIn('core.md', result.stdout)
        self.assertEqual((self.repo / 'core.md').read_bytes(), b'My unsaved edit.\n')
        self.assertEqual(self.git('rev-parse', 'HEAD'), stale)
        self.assertIn(CURRENT, self.client.read_text(encoding='utf-8'))
        self.assertNotIn('My unsaved edit', self.client.read_text(encoding='utf-8'))
        self.assertIn('kept|x', (self.repo / 'skills-delivery-state.json').read_text(encoding='utf-8'))
        self.assert_one_worktree()

    def test_sync_on_another_branch_with_commits_leaves_them_alone(self):
        self.git('switch', '-qc', 'work', 'HEAD~1')
        self.commit_source('Unpublished branch wording.')
        mine = self.git('rev-parse', 'HEAD')
        self.replace_block(CORE, OLDER)
        result = self.full_sync()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('WARNING', result.stdout)
        self.assertEqual(self.git('rev-parse', 'work'), mine)
        self.assertEqual(self.git('branch', '--show-current'), 'work')
        self.assertIn(CURRENT, self.client.read_text(encoding='utf-8'))
        self.assert_one_worktree()

    def test_sync_without_github_warns_and_uses_the_newest_rules_it_has(self):
        self.assertEqual(self.full_sync().returncode, 0)
        for edit in (None, b'My unsaved edit.\n'):
            with self.subTest(edit=edit):
                self.git('remote', 'set-url', 'origin', str(self.tmp / 'missing.git'))
                if edit:
                    (self.repo / 'core.md').write_bytes(edit)
                self.replace_block(CORE, OLDER)
                result = self.full_sync()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('could not fetch from GitHub', result.stdout)
                self.assertIn(CURRENT, self.client.read_text(encoding='utf-8'))
        self.assertEqual((self.repo / 'core.md').read_bytes(), b'My unsaved edit.\n')

    def test_sync_that_cannot_make_a_clean_copy_warns_and_keeps_installed_rules(self):
        (self.repo / 'core.md').write_bytes(b'My unsaved edit.\n')
        self.replace_block(CORE, OLDER)
        before = self.client.read_bytes()
        blocker = self.repo / '.git' / 'worktrees'
        blocker.write_text('not a folder\n', encoding='utf-8')
        result = self.full_sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('nothing was delivered', result.stdout)
        self.assertNotIn('UPDATE FAILED', result.stdout)
        self.assertEqual(self.client.read_bytes(), before)
        _, areas = self.alignment_fix()
        self.assertEqual(areas['rules_sync']['state'], 'amber', areas['rules_sync'])
        self.assertIn('nothing was delivered', areas['rules_sync']['line'])

    def test_sync_update_never_touches_ignored_files_or_rewrites_edits(self):
        self.git('config', 'merge.autostash', 'true')
        (self.repo / 'local.txt').write_text('published\n', encoding='utf-8')
        self.git('add', 'local.txt')
        self.git('commit', '-qm', 'Track a path this folder ignores')
        self.publish_fixture_tip()
        self.git('reset', '-q', '--hard', 'HEAD~1')
        (self.repo / '.git/info/exclude').write_text('local.txt\n', encoding='utf-8')
        (self.repo / 'local.txt').write_text('mine\n', encoding='utf-8')
        self.replace_block(CORE, OLDER)
        for edit in (None, b'My unsaved edit.\n'):
            with self.subTest(edit=edit):
                if edit:
                    (self.repo / 'core.md').write_bytes(edit)
                result = self.full_sync()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual((self.repo / 'local.txt').read_text(encoding='utf-8'), 'mine\n')
        self.assertEqual((self.repo / 'core.md').read_bytes(), b'My unsaved edit.\n')
        self.assertEqual(self.git('stash', 'list'), '')
        self.assertIn(CURRENT, self.client.read_text(encoding='utf-8'))

    def test_sync_with_only_a_staged_edit_still_delivers(self):
        path = self.repo / 'allocation.md'
        saved = path.read_bytes()
        path.write_bytes(b'Staged draft.\n')
        self.git('add', 'allocation.md')
        path.write_bytes(saved)
        self.replace_block(CORE, OLDER)
        result = self.full_sync()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(CURRENT, self.client.read_text(encoding='utf-8'))
        self.assertEqual(self.git('diff', '--cached', '--name-only'), 'allocation.md')

    def test_a_killed_runs_temporary_copy_is_cleared_but_a_fresh_one_is_kept(self):
        import os, tempfile, time
        import sync_source
        tip = self.git('rev-parse', 'HEAD')
        made = []
        for age in (2 * sync_source.LEFTOVER_AGE, 0):
            holder = Path(tempfile.mkdtemp(prefix='rules-sync-'))
            self.git('worktree', 'add', '--detach', '--quiet', str(holder / 'ai-rules'), tip)
            if age:
                os.utime(holder, (time.time() - age, time.time() - age))
            made.append(holder)
        other = Path(tempfile.mkdtemp(prefix='not-rules-'))
        self.git('worktree', 'add', '--detach', '--quiet', str(other / 'ai-rules'), tip)
        os.utime(other, (time.time() - 3 * sync_source.LEFTOVER_AGE,) * 2)
        try:
            sync_source.clear_leftovers(self.repo)
            listed = self.git('worktree', 'list', '--porcelain')
            self.assertFalse(made[0].exists())
            self.assertNotIn(str((made[0] / 'ai-rules').resolve()), listed)
            self.assertTrue((made[1] / 'ai-rules').exists())
            self.assertTrue((other / 'ai-rules').exists())
        finally:
            for path in (made[1], other):
                self.git('worktree', 'remove', '--force', str(path / 'ai-rules'))
                shutil.rmtree(path, ignore_errors=True)

    def test_clearing_leftovers_keeps_a_worktree_whose_drive_is_away(self):
        import tempfile
        import sync_source
        tip = self.git('rev-parse', 'HEAD')
        drive, away = self.tmp / 'drive', self.tmp / 'drive-away'
        self.git('worktree', 'add', '--detach', '--quiet', str(drive / 'feature'), tip)
        holder = Path(tempfile.mkdtemp(prefix='rules-sync-'))
        self.git('worktree', 'add', '--detach', '--quiet', str(holder / 'ai-rules'), tip)
        gone = str((holder / 'ai-rules').resolve())
        listed = lambda: [Path(line[9:]) for line in self.git('worktree', 'list', '--porcelain').splitlines()
                          if line.startswith('worktree ')]
        self.assertIn(Path(gone), listed())
        shutil.rmtree(holder)
        drive.rename(away)
        sync_source.clear_leftovers(self.repo)
        self.assertNotIn(Path(gone), listed())
        away.rename(drive)
        self.assertIn((drive / 'feature').resolve(), [path.resolve() for path in listed()])
        result = subprocess.run(['git', '-C', str(drive / 'feature'), 'rev-parse', 'HEAD'], capture_output=True, text=True)
        self.assertEqual(result.stdout.strip(), tip, result.stderr)

    def test_a_handed_over_tip_counts_only_from_the_checked_fetch(self):
        # A plain fetch (from any origin) moves refs/remotes/origin/main; only sync_source.py records refs/rules-sync/main.
        self.commit_source('Fetched without the address check.')
        self.publish_fixture_tip()
        self.env['RULES_SYNC_TIP'] = self.git('rev-parse', 'HEAD')
        before = self.client.read_bytes()
        result = self.sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('cannot verify current origin/main', result.stdout)
        self.assertEqual(self.client.read_bytes(), before)
        self.git('update-ref', 'refs/rules-sync/main', 'refs/remotes/origin/main')
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_direct_delivery_rejects_an_unpublished_commit_as_the_tip(self):
        self.commit_source('Unpublished wording.')
        self.env['RULES_SYNC_TIP'] = self.git('rev-parse', 'HEAD')
        before = self.client.read_bytes()
        result = self.sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.client.read_bytes(), before)

    def test_sync_with_an_unreadable_skill_record_or_no_temp_space_ends_without_a_crash(self):
        (self.repo / 'skills-delivery-state.json').write_text('{broken', encoding='utf-8')
        (self.repo / 'core.md').write_bytes(b'My unsaved edit.\n')
        self.assertNotIn('Traceback', self.full_sync().stderr)
        code = ("import sys, tempfile, sync_source as s; from pathlib import Path\n"
                "def full(*a, **k): raise OSError('disk full')\n"
                "tempfile.mkdtemp = full\n"
                "raise SystemExit(s.main(Path.cwd(), 'all'))")
        result = subprocess.run([sys.executable, '-B', '-c', code], cwd=self.repo, env=self.env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('nothing was delivered', result.stdout)
        self.assertNotIn('Traceback', result.stderr)

    def test_sync_from_another_repository_warns_and_delivers_nothing(self):
        other = self.tmp / 'other.git'
        self.git('clone', '-q', '--bare', str(self.repo), str(other))
        self.git('remote', 'set-url', 'origin', str(other))
        self.replace_block(CORE, OLDER)
        before = self.client.read_bytes()
        result = self.full_sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('not linked to BigSimmo/ai-rules', result.stdout)
        self.assertEqual(self.client.read_bytes(), before)

    def test_rules_fetched_from_elsewhere_are_not_delivered_offline(self):
        self.assertEqual(self.full_sync().returncode, 0)
        self.commit_source('Wording fetched from another place.')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        self.git('remote', 'set-url', 'origin', str(self.tmp / 'missing.git'))
        before = self.client.read_bytes()
        result = self.full_sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('could not be confirmed', result.stdout)
        self.assertEqual(self.client.read_bytes(), before)

    def test_a_hold_file_freezes_the_folder_and_every_agent(self):
        self.git('reset', '-q', '--hard', 'HEAD~1')
        stale = self.git('rev-parse', 'HEAD')
        self.replace_block(CORE, OLDER)
        before = self.client.read_bytes()
        hold = self.repo / 'RULES-HOLD.txt'
        for text, shown in (('Trial until Sunday\nmore\n', 'on hold (Trial until Sunday)'), ('', 'on hold (no reason given)')):
            with self.subTest(text=text):
                hold.write_text(text, encoding='utf-8')
                result = self.full_sync()
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(shown, result.stdout)
                self.assertEqual(self.git('rev-parse', 'HEAD'), stale)
                self.assertEqual(self.client.read_bytes(), before)
        _, areas = self.alignment_fix()
        self.assertEqual(areas['rules_sync']['state'], 'amber', areas['rules_sync'])
        self.assertIn('--fix suppressed', areas['repo_lag']['line'])
        self.assertEqual(self.client.read_bytes(), before)
        self.assertEqual(self.git('rev-parse', 'HEAD'), stale)
        hold.unlink()
        self.assertEqual(self.full_sync().returncode, 0)
        self.assertIn(CURRENT, self.client.read_text(encoding='utf-8'))

    def test_a_hold_stops_every_route_that_delivers(self):
        self.replace_block(CORE, OLDER)
        before = self.client.read_bytes()
        (self.repo / 'RULES-HOLD.txt').write_text('Trial\n', encoding='utf-8')
        for script, args in (('sync_delivery.py', ('--scope', 'all')), ('sync_delivery.py', ('--scope', 'skills')),
                             ('sync_delivery.py', ('--scope', 'codex-subagents')), ('rules-watch.py', ())):
            with self.subTest(script=script, args=args):
                result = self.run_cli(script, *args)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(self.client.read_bytes(), before)
                if script == 'sync_delivery.py':
                    self.assertIn('on hold (Trial)', result.stdout)
        self.assertNotIn('on hold', self.run_cli('sync_delivery.py', '--scope', 'all', '--check').stdout)

    def test_alignment_fix_leaves_skills_alone_during_a_hold(self):
        skill = self.repo / 'skills/fixture/SKILL.md'
        skill.parent.mkdir(parents=True)
        installed = self.home / '.claude/skills/fixture/SKILL.md'
        installed.parent.mkdir(parents=True)
        skill.write_bytes(b'new\n')
        installed.write_bytes(b'old\n')
        (self.repo / 'skills-contract.json').write_text(json.dumps({'version': 1, 'skills': [{
            'name': 'fixture', 'source': 'skills/fixture/SKILL.md', 'targets': ['.claude/skills/fixture/SKILL.md'],
            'known_previous_sha256': [sha(b'old\n')]}]}), encoding='utf-8')
        self.git('add', 'skills', 'skills-contract.json')
        self.git('commit', '-qm', 'Add a fixture skill')
        self.publish_fixture_tip()
        hold = self.repo / 'RULES-HOLD.txt'
        hold.write_text('Trial\n', encoding='utf-8')
        _, areas = self.alignment_fix()
        self.assertEqual(installed.read_bytes(), b'old\n')
        self.assertEqual(areas['skills']['state'], 'amber', areas['skills'])
        self.assertIn('on hold', areas['skills']['line'])
        hold.unlink()
        self.alignment_fix()
        self.assertEqual(installed.read_bytes(), b'new\n')

    def test_a_hold_in_the_main_or_home_folder_stops_every_worktree(self):
        other = self.tmp / 'other-worktree'
        self.git('worktree', 'add', '-q', '--detach', str(other), 'HEAD')
        self.replace_block(CORE, OLDER)
        before = self.client.read_bytes()
        home_copy = self.home / 'ai-rules'
        home_copy.mkdir()
        for hold in (self.repo / 'RULES-HOLD.txt', self.repo / 'rules-hold.txt.txt', home_copy / 'RULES-HOLD.txt'):
            with self.subTest(hold=hold.name, folder=hold.parent.name):
                hold.write_text('Trial\n', encoding='utf-8')
                for command in ([BASH, str(other / 'sync.sh')],
                                [sys.executable, '-B', str(other / 'sync_delivery.py'), '--scope', 'all']):
                    result = subprocess.run(command, cwd=other, env=self.env, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertIn('on hold (Trial)', result.stdout)
                    self.assertEqual(self.client.read_bytes(), before)
                hold.unlink()

    @unittest.skipIf(os.name == 'nt', 'making links needs extra rights on Windows')
    def test_a_broken_link_still_counts_as_a_hold(self):
        (self.repo / 'RULES-HOLD.txt').symlink_to(self.tmp / 'gone')
        self.assertIn('on hold (no reason given)', self.sync().stdout)

    def test_a_hold_added_while_a_sync_runs_is_obeyed(self):
        self.git('reset', '-q', '--hard', 'HEAD~1')
        stale = self.git('rev-parse', 'HEAD')
        self.replace_block(CORE, OLDER)
        before = self.client.read_bytes()
        hold = self.repo / 'RULES-HOLD.txt'
        during_fetch = ("import sync_source as s; from pathlib import Path\nreal = s.fetch\n"
                        "def fetch(root):\n    done = real(root)\n    (root / 'RULES-HOLD.txt').write_text('Late')\n    return done\n"
                        "s.fetch = fetch\nraise SystemExit(s.main(Path.cwd(), 'all'))")
        during_plan = ("import sync_delivery as d, os; from pathlib import Path\nreal = d.plan\n"
                       "def plan(root, *a, **k):\n    done = real(root, *a, **k)\n    (root / 'RULES-HOLD.txt').write_text('Late')\n    return done\n"
                       "d.plan = plan\nraise SystemExit(d.run(Path.cwd(), Path(os.environ['HOME']), 'all'))")
        for code in (during_fetch, during_plan):
            with self.subTest(code=code[:30]):
                result = subprocess.run([sys.executable, '-B', '-c', code], cwd=self.repo, env=self.env,
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn('on hold (Late)', result.stdout)
                self.assertEqual(self.git('rev-parse', 'HEAD'), stale)
                self.assertEqual(self.client.read_bytes(), before)
                hold.unlink()

    def test_a_hold_added_after_delivery_stops_the_hook_copies(self):
        (self.repo / 'shared-feature-deploy.py').write_text("print('HOOKS WRITTEN')\n", encoding='utf-8')
        code = ("import subprocess, sync_source as s; from pathlib import Path\nreal = subprocess.run\n"
                "def run(cmd, *a, **k):\n    done = real(cmd, *a, **k)\n"
                "    if 'sync_delivery.py' in str(cmd): Path('RULES-HOLD.txt').write_text('Late')\n    return done\n"
                "subprocess.run = run\nroot = Path.cwd()\n"
                "raise SystemExit(s.deliver(root, 'all', s.out(root, 'rev-parse', 'HEAD'), root))")
        self.git('add', 'shared-feature-deploy.py')
        self.git('commit', '-qm', 'Fixture hook step')
        self.publish_fixture_tip()
        self.git('update-ref', 'refs/rules-sync/main', 'refs/remotes/origin/main')  # as sync_source.fetch records it
        result = subprocess.run([sys.executable, '-B', '-c', code], cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('the hook copies were not', result.stdout)
        self.assertNotIn('HOOKS WRITTEN', result.stdout)

    def test_a_command_over_its_time_limit_leaves_nothing_running(self):
        import time
        from sync_source import limited
        late = self.tmp / 'late.txt'
        child = f"import time; time.sleep(4); open({str(late)!r}, 'w').close()"
        parent = f'import subprocess, sys; subprocess.run([sys.executable, "-c", {child!r}])'
        start = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            limited([sys.executable, '-c', parent], limit=2)
        self.assertLess(time.monotonic() - start, 4)
        time.sleep(4)
        self.assertFalse(late.exists(), 'the program it started was still running')

    def test_a_folder_that_did_update_is_not_called_left_behind(self):
        (self.repo / 'allocation.md').write_bytes(b'My unsaved edit.\n')
        result = self.full_sync()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('is up to date but has unsaved edits', result.stdout)
        self.assertNotIn('could not be brought up to date', result.stdout)

    def test_only_the_real_github_address_is_accepted(self):
        import re
        from sync_source import ORIGIN
        for good in ('https://github.com/BigSimmo/ai-rules', 'https://github.com/bigsimmo/ai-rules.git',
                     'https://someone@github.com/BigSimmo/ai-rules.git', 'git@github.com:BigSimmo/ai-rules.git',
                     'ssh://git@github.com/BigSimmo/ai-rules.git'):
            self.assertTrue(re.fullmatch(ORIGIN, good, re.IGNORECASE), good)
        for bad in ('', 'https://github.com/other/ai-rules', 'https://github.com/BigSimmo/ai-rules-copy',
                    'https://github.com.example.invalid/BigSimmo/ai-rules', 'C:/copies/BigSimmo/ai-rules',
                    'https://example.invalid/@github.com/BigSimmo/ai-rules', 'http://github.com/BigSimmo/ai-rules',
                    *(f'https://a{mark}b@github.com/BigSimmo/ai-rules' for mark in '?#\\ /')):
            self.assertFalse(re.fullmatch(ORIGIN, bad, re.IGNORECASE), bad)

    def test_edits_hidden_from_git_never_reach_an_agent(self):
        for flag in ('--skip-worktree', '--assume-unchanged'):
            with self.subTest(flag=flag):
                self.git('update-index', flag, 'core.md')
                (self.repo / 'core.md').write_bytes(b'Hidden draft.\n')
                self.replace_block(CORE, OLDER)
                result = self.full_sync()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('hidden from Git', result.stdout)
                self.assertIn(CURRENT, self.client.read_text(encoding='utf-8'))
                self.assertEqual((self.repo / 'core.md').read_bytes(), b'Hidden draft.\n')
                self.git('update-index', flag.replace('--', '--no-', 1), 'core.md')

    def test_a_busy_fetch_is_retried(self):
        busy = self.repo / '.git/refs/remotes/origin/main.lock'
        self.git('reset', '-q', '--hard', 'HEAD~1')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        busy.parent.mkdir(parents=True, exist_ok=True)
        busy.write_text('', encoding='utf-8')
        import threading
        timer = threading.Timer(1.5, busy.unlink)
        timer.start()
        self.addCleanup(timer.join)
        result = self.full_sync()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('could not fetch', result.stdout)

    def test_alignment_reports_a_warned_sync_as_amber(self):
        (self.repo / 'allocation.md').write_bytes(b'My unsaved edit.\n')
        _, areas = self.alignment_fix()
        self.assertEqual(areas['rules_sync']['state'], 'amber', areas['rules_sync'])
        self.assertIn('clean temporary copy', areas['rules_sync']['line'])

    def test_alignment_fix_current_source_refreshes_and_saves_only_the_edit(self):
        draft = 'Unpublished local draft on the current checkout.'
        self.replace_block(CORE, OLDER)
        self.replace_block(ALLOCATION, draft)

        result, areas = self.alignment_fix()

        self.assertIn(result.returncode, (1, 2), result.stdout + result.stderr)
        self.assertIn(areas['rules_sync']['state'], ('amber', 'red'))
        self.assertIn(areas['rules_watch']['state'], ('amber', 'red'))
        self.assertIn(CURRENT, self.client.read_text(encoding='utf-8'))
        self.assertNotIn(OLDER, self.client.read_text(encoding='utf-8'))
        self.assertEqual(len(self.proposal_files()), 1)
        self.assert_proposed(draft)
        self.assertTrue(self.delivered.is_file())

    def test_feature_branch_and_unproven_legacy_digest_are_captured(self):
        draft = 'Version from an unpublished branch.'
        self.git('switch', '-qc', 'feature')
        self.commit_source(draft)
        self.git('switch', '-q', 'main')
        digest = hashlib.sha256(draft.encode()).hexdigest()
        self.delivered.write_text(json.dumps({'core.md': [digest]}), encoding='utf-8')
        self.replace_block(CORE, draft)
        self.assertEqual(self.watch('--check').returncode, 1)
        result = self.sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assert_proposed(draft)

    def test_intermediate_merge_commit_is_not_a_published_version(self):
        interim = 'Temporary wording during review.'
        self.git('switch', '-qc', 'feature')
        self.commit_source(interim)
        self.commit_source(CURRENT)
        self.git('switch', '-q', 'main')
        self.git('merge', '--no-ff', '--no-edit', 'feature')
        self.publish_fixture_tip()
        self.replace_block(CORE, interim)
        self.assertEqual(self.watch('--check').returncode, 1)
        result = self.sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assert_proposed(interim)

    def test_fast_forward_intermediate_content_remains_a_proposal(self):
        interim = 'Temporary wording in a fast-forwarded branch.'
        final = 'Final published fast-forward tip.'
        self.git('switch', '-qc', 'linear')
        self.commit_source(interim)
        self.commit_source(final)
        self.git('switch', '-q', 'main')
        self.git('merge', '--ff-only', 'linear')
        self.publish_fixture_tip()
        self.replace_block(CORE, interim)
        self.assertEqual(self.watch('--check').returncode, 1)
        result = self.sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assert_proposed(interim)
        self.assertNotIn(final, self.client.read_text(encoding='utf-8'))
        self.assertIn(final, (self.home / 'client-0.md').read_text(encoding='utf-8'))

    def test_draft_arriving_at_restore_is_saved(self):
        self.replace_block(CORE, OLDER)
        draft = 'Draft arriving before locked delivery.'
        hook = self.tmp / 'sitecustomize.py'
        hook.write_text('import sys, pathlib\n'
                        'if sys.argv[0].endswith("sync_delivery.py"):\n'
                        f'    p = pathlib.Path({str(self.client)!r})\n'
                        f'    p.write_bytes(p.read_bytes().replace({OLDER.encode()!r}, {draft.encode()!r}))\n')
        self.env['PYTHONPATH'] = str(self.tmp)
        result = self.watch()
        self.assert_proposed(draft)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(json.loads(self.state.read_text())['result'], 'amber')

    def test_published_only_drift_refreshes_without_proposals(self):
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD~2')
        self.replace_block(CORE, OLDER)
        result = self.watch()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.proposal_files(), [])
        self.assertIn(CURRENT, self.client.read_text(encoding='utf-8'))
        state = json.loads(self.state.read_text())
        self.assertEqual(state['result'], 'green')
        self.assertTrue(state['stamps'] and all(r['current'] for r in state['stamps']))

    def test_verified_history_beats_stale_tracking_ref(self):
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD~2')
        for run in (self.sync, self.watch):
            self.replace_block(CORE, OLDER)
            self.replace_block(ALLOCATION, 'Local unpublished change.')
            result = run()
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn('RULE CONFLICT', result.stdout)
            self.assert_proposed('Local unpublished change.')
            self.assertEqual(len(self.proposal_files()), 1)
            self.assertIn(CURRENT, self.client.read_text(encoding='utf-8'))

    def test_missing_cached_ref_is_conservative_offline_but_apply_verifies_history(self):
        self.git('update-ref', '-d', 'refs/remotes/origin/main')
        self.replace_block(CORE, OLDER)
        self.assertEqual(self.watch('--check').returncode, 1)
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.proposal_files(), [])
        self.assertIn(CURRENT, self.client.read_text(encoding='utf-8'))

    def test_duplicate_markers_do_not_mutate_target(self):
        self.replace_block(CORE, 'Nested marker.\n<!-- END:josh-rules-core -->')
        before = self.client.read_bytes()
        result = self.watch()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('markers missing or doubled', result.stdout)
        self.assertEqual(self.client.read_bytes(), before)
        self.assertEqual(self.proposal_files(), [])

    def test_scoped_subagent_sync_refreshes_only_published_allocation(self):
        self.git('switch', '-qc', 'new-allocation')
        (self.repo / 'allocation.md').write_bytes(b'Released allocation.\n')
        self.git('add', 'allocation.md')
        self.git('commit', '-qm', 'Update allocation')
        self.git('switch', '-q', 'main')
        self.git('merge', '--no-ff', '--no-edit', 'new-allocation')
        self.publish_fixture_tip()
        self.replace_block(CORE, 'Unpublished core wording.')
        result = self.run_cli('sync_delivery.py', '--scope', 'codex-subagents')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Released allocation.', self.client.read_text(encoding='utf-8'))
        self.assertIn('Unpublished core wording.', self.client.read_text(encoding='utf-8'))
        self.assertEqual(self.proposal_files(), [])
        self.replace_block(ALLOCATION, 'Unpublished allocation wording.')
        result = self.run_cli('sync_delivery.py', '--scope', 'codex-subagents')
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assert_proposed('Unpublished allocation wording.')
        self.assertEqual(len(self.proposal_files()), 1)
        self.assertNotIn('Unpublished core wording.', self.proposal_files()[0].read_text(encoding='utf-8'))

    def test_blank_line_in_a_published_block_is_preserved_as_a_local_edit(self):
        self.replace_block(CORE, CURRENT + '\n')
        exact_local = self.client.read_bytes()
        self.assertEqual(self.watch('--check').returncode, 1)
        result = self.sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('RULE CONFLICT', result.stdout)
        self.assertEqual(self.client.read_bytes(), exact_local)

    def test_crlf_and_proposal_id_survive_replay(self):
        self.client.write_bytes(self.client.read_bytes().replace(b'\n', b'\r\n'))
        draft = 'CRLF pending change with <!-- END:josh-rules-core --> shown as text.'
        for _ in range(2):
            self.replace_block(CORE, f'{CURRENT}\n{draft}')
            result = self.watch()
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assert_proposed(draft)
            data = self.client.read_bytes()
            self.assertEqual(data.count(b'\n'), data.count(b'\r\n'))
        self.assertEqual(len(self.proposal_files()), 1)


if __name__ == '__main__':
    unittest.main()
