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

from sync_delivery import marker, span


ROOT = Path(__file__).resolve().parent
CORE = 'josh-rules-core'
ALLOCATION = 'codex-subagent-allocation'
OLDER = 'Previously published rules.'
CURRENT = 'Currently published rules.'
LOCAL = 'An independently written client-local note.'


class RulesWatch(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.home = self.tmp / 'home'
        self.repo = self.tmp / 'repo'
        self.repo.mkdir()
        for script in ('rules-watch.py', 'sync_delivery.py'):
            shutil.copyfile(ROOT / script, self.repo / script)

        target = '.codex/AGENTS.md'
        rows = [
            {'target': target, 'name': CORE, 'source': 'core.md'},
            {'target': target, 'name': ALLOCATION, 'source': 'allocation.md'},
        ]
        rows.extend({'target': f'client-{i}.md', 'name': CORE, 'source': 'core.md'} for i in range(11))
        (self.repo / 'sync-contract.json').write_text(
            json.dumps({'version': 1, 'expected_block_count': len(rows), 'blocks': rows}), encoding='utf-8'
        )
        (self.repo / 'allocation.md').write_bytes(b'Existing allocation.\n')
        self.git('init', '-q', '-b', 'main')
        self.git('add', 'rules-watch.py', 'sync_delivery.py', 'sync-contract.json', 'allocation.md')
        self.commit_source('Initial fixture rules.')
        self.merge_source('published-first', OLDER)
        self.merge_source('published-second', CURRENT)
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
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
                        PYTHONIOENCODING='utf-8')
        self.env.pop('RULES_WATCH_INNER', None)

    def git(self, *args):
        return subprocess.run(
            ['git', '-c', 'user.email=fixture@example.invalid', '-c', 'user.name=Fixture',
             '-c', 'commit.gpgSign=false', '-C', str(self.repo), *args],
            check=True, capture_output=True, text=True,
        ).stdout.strip()

    def commit_source(self, core):
        source = {
            'core': ('core.md', core),
            'detail': ('working-rules.md', 'Detailed rules.'),
            'curated': ('curated-supermemory-saving.md', 'Curated rules.'),
        }
        parts = []
        for name, (filename, content) in source.items():
            (self.repo / filename).write_bytes((content + '\n').encode('utf-8'))
            parts.append(f'<!-- BEGIN:global-rules-{name} -->\n{content}\n<!-- END:global-rules-{name} -->\n')
        (self.repo / 'global-rules.md').write_bytes(''.join(parts).encode('utf-8'))
        self.git('add', 'core.md', 'global-rules.md', 'working-rules.md', 'curated-supermemory-saving.md')
        self.git('commit', '-qm', 'Publish fixture rules')

    def merge_source(self, branch, core):
        self.git('switch', '-qc', branch)
        self.commit_source(core)
        self.git('switch', '-q', 'main')
        self.git('merge', '--no-ff', '--no-edit', branch)

    def run_cli(self, script, *args):
        return subprocess.run(
            [sys.executable, '-B', str(self.repo / script), *args],
            env=self.env, capture_output=True, text=True,
        )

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
        self.assertNotIn(text, self.client.read_text(encoding='utf-8'))
        self.assertTrue(any(text in path.read_text(encoding='utf-8') for path in self.proposal_files()))
        self.assertIn(LOCAL, self.client.read_text(encoding='utf-8'))

    def test_clean_copies_are_green(self):
        result = self.watch()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(self.state.read_text())['result'], 'green')
        self.assertIn('13/13 copies current', self.watch('--stamps').stdout)

    def test_watch_captures_proposal_and_restores_without_activating_draft(self):
        draft = 'Synthetic pending instruction.'
        self.replace_block(CORE, f'{CURRENT}\n{draft}')
        self.assertEqual(self.watch('--check').returncode, 1)
        result = self.watch()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assert_proposed(draft)
        self.assertEqual(json.loads(self.state.read_text())['result'], 'amber')
        self.assertEqual(self.watch().returncode, 0)
        self.assertEqual(len(self.proposal_files()), 1)

    def test_full_sync_preserves_two_proposals_in_same_file_and_existing_local_notes(self):
        self.replace_block(CORE, 'Unapproved core draft.')
        self.replace_block(ALLOCATION, 'Unapproved allocation draft.')
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(self.proposal_files()), 2)
        self.assert_proposed('Unapproved core draft.')
        self.assert_proposed('Unapproved allocation draft.')

    def test_full_sync_requires_the_published_watcher(self):
        self.replace_block(CORE, 'A new managed edit awaiting proposal capture.')
        original = self.client.read_bytes()
        (self.repo / 'rules-watch.py').unlink()
        result = self.sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('rules-watch.py', result.stdout)
        self.assertEqual(self.client.read_bytes(), original)
        self.assertEqual(self.proposal_files(), [])

    def test_previously_published_main_revision_refreshes_without_proposal(self):
        self.replace_block(CORE, OLDER)
        self.assertEqual(self.watch('--check').returncode, 0)
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(CURRENT, self.client.read_text(encoding='utf-8'))
        self.assertEqual(self.proposal_files(), [])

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
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_proposed(draft)

    def test_intermediate_merge_commit_is_not_a_published_version(self):
        interim = 'Temporary wording during review.'
        self.git('switch', '-qc', 'feature')
        self.commit_source(interim)
        self.commit_source(CURRENT)
        self.git('switch', '-q', 'main')
        self.git('merge', '--no-ff', '--no-edit', 'feature')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        self.replace_block(CORE, interim)
        self.assertEqual(self.watch('--check').returncode, 1)
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_proposed(interim)

    def test_fast_forward_intermediate_content_remains_a_proposal(self):
        interim = 'Temporary wording in a fast-forwarded branch.'
        final = 'Final published fast-forward tip.'
        self.git('switch', '-qc', 'linear')
        self.commit_source(interim)
        self.commit_source(final)
        self.git('switch', '-q', 'main')
        self.git('merge', '--ff-only', 'linear')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        self.replace_block(CORE, interim)
        self.assertEqual(self.watch('--check').returncode, 1)
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_proposed(interim)
        self.assertIn(final, self.client.read_text(encoding='utf-8'))

    def test_missing_publication_ref_preserves_unknown_version_for_review(self):
        self.git('update-ref', '-d', 'refs/remotes/origin/main')
        self.replace_block(CORE, OLDER)
        self.assertEqual(self.watch('--check').returncode, 1)
        before = self.client.read_bytes()
        result = self.sync()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('published origin/main', result.stdout)
        self.assertEqual(self.client.read_bytes(), before)
        self.assertEqual(self.proposal_files(), [])

    def test_duplicate_markers_do_not_mutate_target(self):
        self.replace_block(CORE, 'Nested marker.\n<!-- END:josh-rules-core -->')
        before = self.client.read_bytes()
        result = self.watch()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('markers missing or doubled', result.stdout)
        self.assertEqual(self.client.read_bytes(), before)
        self.assertEqual(self.proposal_files(), [])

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
