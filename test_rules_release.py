"""Exercise real Git signatures and refs with an isolated remote and a simulated PR API."""
import importlib.util
import hashlib
import json
import io
import os
import sys
from contextlib import chdir, redirect_stdout
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import rules_release as release


spec = importlib.util.spec_from_file_location('rules_gate', Path(__file__).with_name('check-rules-approval.py'))
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

batch_spec = importlib.util.spec_from_file_location('rules_batch', Path(__file__).with_name('rules-batch.py'))
batch_worker = importlib.util.module_from_spec(batch_spec)
batch_spec.loader.exec_module(batch_worker)


class ProjectionAndFiling(unittest.TestCase):
    def test_projection_policy_preserves_coverage_and_private_approvals(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / 'manifest.json'
            policy = {'reviewed_private_sections_sha256': {'core': 'a' * 64, 'detail': 'b' * 64},
                      'references': [{'section': 'cloud', 'output': 'public/shared-context-and-memory.md',
                                      'approved_sha256': 'c' * 64}], 'approved_public_sha256': 'd' * 64}

            def stable():
                manifest.write_text(json.dumps({'public_projection': policy}), encoding='utf-8')
                return release.stable_projection_policy(release.projection_policy(manifest))

            baseline = stable()
            policy['approved_public_sha256'] = 'e' * 64
            self.assertEqual(baseline, stable())
            policy['reviewed_private_sections_sha256']['core'] = 'f' * 64
            self.assertNotEqual(baseline, stable())
            policy['references'].clear()
            with self.assertRaises(release.Blocked):
                stable()

    def test_filing_collision_retains_weekly_entry_and_both_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            proposals = Path(tmp)
            name = '20261125-200000-example.md'
            source = proposals / name
            dest = proposals / 'rejected' / name
            dest.parent.mkdir()
            source.write_bytes(b'pending')
            dest.write_bytes(b'previously filed')
            head = 'a' * 40
            message = f'Proposal-Fingerprint: {hashlib.sha256(b"pending").hexdigest()} {name}'
            args = type('Args', (), dict(action='release', revision=head, dry_run=False))
            with patch.object(batch_worker, 'PROPOSALS', proposals), \
                    patch.object(release, 'git', return_value=message), \
                    patch.object(release, 'release', side_effect=lambda _r, h, _o, file: file(h, 'rejected')), \
                    patch.object(batch_worker, 'save') as saved:
                with self.assertRaisesRegex(release.Blocked, 'filing collision'):
                    batch_worker.verified_command(args)
                saved.assert_not_called()
            self.assertEqual(source.read_bytes(), b'pending')
            self.assertEqual(dest.read_bytes(), b'previously filed')


class RulesRelease(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name)
        self.remote = self.top / 'remote.git'
        self.owner = self.top / 'owner'
        self.worker = self.top / 'worker'
        release.git(self.top, 'init', '--bare', '--initial-branch=main', str(self.remote))
        for checkout in (self.worker, self.owner):
            release.git(self.top, 'clone', str(self.remote), str(checkout))
            release.git(checkout, 'config', 'user.name', 'Synthetic Operator')
            release.git(checkout, 'config', 'user.email', 'synthetic@example.invalid')
        self.key = self.top / 'owner-key'
        release.run(self.top, 'ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(self.key))
        public = self.key.with_suffix('.pub').read_text(encoding='utf-8').split()[:2]
        self.signers = f'josh namespaces="git" {" ".join(public)}\n'
        release.git(self.owner, 'config', 'user.signingkey', str(self.key))
        (self.worker / release.SIGNERS).write_text(self.signers, encoding='utf-8')
        (self.worker / 'core.md').write_text('Old rule.\n', encoding='utf-8')
        release.git(self.worker, 'add', '.')
        self.base = self.commit(self.worker, 'base')
        release.git(self.worker, 'push', 'origin', 'HEAD:refs/heads/main')
        self.head = self.new_preview('New rule.\n')
        self.prs = {}
        self.request_count = 0
        self.lose_response = False
        self.wrong_pr_head = False
        self.real_run = release.run
        self.addCleanup(patch.stopall)
        patch.object(release, 'official_main', side_effect=lambda _root: self.base).start()
        patch.object(release, 'run', side_effect=self.service).start()

    def commit(self, checkout, message):
        release.git(checkout, '-c', 'commit.gpgsign=false', 'commit', '-am', message)
        return release.git(checkout, 'rev-parse', 'HEAD')

    def new_preview(self, wording):
        release.git(self.worker, 'checkout', '--detach', self.base)
        (self.worker / 'core.md').write_text(wording, encoding='utf-8')
        head = self.commit(self.worker, 'preview')
        release.publish(self.worker, head, release.PREVIEW + head)
        return head

    def sign(self, head=None, action='approve-pr-now', *, key=None, text=None, target=None, guard=False):
        head = head or self.head
        tag = (release.GUARD_TAG if guard else release.TAG) + head
        release.git(self.owner, 'fetch', 'origin', f'refs/heads/{release.PREVIEW}{head}')
        release.git(self.owner, '-c', 'gpg.format=ssh', '-c', 'user.signingkey=' + str(key or self.key),
                    'tag', '-s', tag, target or head, '-m', text or release.decision_text(head, action))
        release.git(self.owner, 'push', 'origin', 'refs/tags/' + tag)

    def service(self, root, *args, **kwargs):
        if args[0] != 'gh':
            return self.real_run(root, *args, **kwargs)
        if args[1] == 'api':
            ref = args[args.index('-f') + 1].removeprefix('ref=')
            head = args[-1].removeprefix('sha=')
            self.real_run(self.remote, 'git', 'update-ref', ref, head, '0' * 40)
            return '{}'
        branch = args[args.index('--head') + 1]
        if args[2] == 'list':
            return json.dumps(self.prs.get(branch, []))
        self.request_count += 1
        if self.prs.get(branch):
            raise release.Blocked('duplicate simulated API call')
        self.prs[branch] = [dict(url='https://example.invalid/pull/1', state='OPEN',
                                 headRefOid=self.base if self.wrong_pr_head else branch.removeprefix(release.RELEASE),
                                 isCrossRepository=False, baseRefName='main')]
        if self.lose_response:
            raise release.Blocked('simulated lost response after creation')
        return self.prs[branch][0]['url']

    def run_release(self, head=None, pending=lambda _: []):
        return release.release(self.worker, head or self.head, pending, lambda *_: None)

    def run_gate(self, head, branch, body='', head_repo=release.REPO):
        values = dict(BASE_SHA=self.base, HEAD_SHA=head, HEAD_REF=branch, PR_BODY=body,
                      TARGET_REPO=release.REPO, HEAD_REPO=head_repo)
        output = io.StringIO()
        with patch.dict(os.environ, values), patch.object(sys, 'argv', ['check-rules-approval.py']), chdir(self.worker):
            with patch.object(gate, '__file__', str(self.worker / 'check-rules-approval.py')), redirect_stdout(output):
                status = gate.main()
        return status, output.getvalue()

    def test_guard_acceptance_is_a_separate_signed_decision(self):
        self.sign()
        with self.assertRaises(release.NoDecision):
            release.trusted_decision(self.worker, self.head, self.signers, guard=True)
        self.sign(action='accept-guard', guard=True)
        self.assertEqual(release.trusted_decision(self.worker, self.head, self.signers, guard=True)[0], 'accept-guard')

    def test_projection_change_cannot_skip_missing_baseline(self):
        (self.worker / 'global-rules.md').write_text('Unexpected projection.\n', encoding='utf-8')
        release.git(self.worker, 'add', 'global-rules.md')
        head = self.commit(self.worker, 'hand prepared')
        changed = release.PROJECTION_FILES[:1]
        with self.assertRaisesRegex(release.Blocked, 'regular projection file'):
            release.validate_projection(self.worker, self.head, head, set(changed))

    def test_direct_rejection_clears_only_the_handled_weekly_entry(self):
        self.sign(action='reject')
        other = {'revision': 'b' * 40}
        args = type('Args', (), dict(action='release', revision=self.head, dry_run=False))
        with patch.object(batch_worker, 'ROOT', self.worker), \
                patch.object(batch_worker, 'weekly_previews', return_value=[{'revision': self.head}, other]), \
                patch.object(batch_worker, 'file_verified_proposals') as filed, \
                patch.object(batch_worker, 'save') as saved:
            self.assertIn('rejected', batch_worker.verified_command(args))
            filed.assert_called_once_with(self.head, 'rejected')
            saved.assert_called_once_with([other], batch_worker.WEEKLY_PREVIEW)
        self.assertEqual(0, self.request_count)

    def test_two_directions_and_lost_response_reconcile_exactly_one_release(self):
        for origin in ('Codex Local', 'Hermes Cloud'):
            with self.subTest(origin=origin):
                head = self.new_preview(f'Change requested in {origin}.\n')
                shown = io.StringIO()
                with patch.object(sys.stdin, 'isatty', return_value=True), patch('builtins.input', return_value='approve-pr-now'):
                    with redirect_stdout(shown):
                        self.assertEqual(release.decision_text(head, 'approve-pr-now'),
                                         release.owner_review(self.owner, self.base, head, self.signers))
                self.assertIn(f'Change requested in {origin}.', shown.getvalue())
                self.lose_response = True
                self.assertIn('/pull/1', self.run_release(head))
                self.assertEqual(0, self.run_gate(head, release.RELEASE + head)[0])
                self.assertIn('existing release', self.run_release(head))
                # Closed or already-merged releases are receipts, even when a retry happens much later.
                self.prs[release.RELEASE + head][0]['state'] = 'MERGED'
                self.assertIn('MERGED; existing release', self.run_release(head))
        self.assertEqual(2, self.request_count)

    def test_simultaneous_attempts_make_one_pr(self):
        with ThreadPoolExecutor(max_workers=2) as agents:
            for number in range(20):
                with self.subTest(race=number):
                    head = self.new_preview(f'Race {number}.\n')
                    self.sign(head)
                    outcomes = list(agents.map(lambda _: self.run_release(head), range(2)))
                    self.assertEqual(number + 1, self.request_count)
                    self.assertEqual(1, sum('existing release' in result for result in outcomes))

    def test_wrong_pr_head_never_files_the_proposal(self):
        self.sign()
        self.wrong_pr_head = True
        filed = []
        with self.assertRaisesRegex(release.Blocked, 'needs reconciliation'):
            release.release(self.worker, self.head, lambda _: [], lambda *args: filed.append(args))
        self.assertEqual([], filed)

    def test_weekly_rollover_keeps_earlier_signed_revision_available(self):
        next_head = self.new_preview('Another proposal arrived.\n')
        self.sign()
        pending = [dict(revision=self.head), dict(revision=next_head)]
        with patch.object(batch_worker, 'ROOT', self.worker):
            chosen = batch_worker.weekly_ready(self.base, pending)
        self.assertEqual(self.head, chosen['revision'])
        self.assertIn('/pull/1', self.run_release(chosen['revision']))
        self.assertEqual(1, self.request_count)

    def test_stale_signed_preview_does_not_block_new_weekly_decision(self):
        self.sign()
        self.base = self.new_preview('Main updated an affected rule.\n')
        next_head = self.new_preview('Ready on the new base.\n')
        self.sign(next_head)
        pending = [dict(revision=self.head), dict(revision=next_head)]
        with patch.object(batch_worker, 'ROOT', self.worker):
            self.assertEqual(next_head, batch_worker.weekly_ready(self.base, pending)['revision'])

    def test_invalid_immutable_ref_does_not_block_new_weekly_decision(self):
        release.git(self.worker, 'push', 'origin', f'{self.head}:refs/tags/{release.TAG}{self.head}')
        next_head = self.new_preview('A separately approved proposal.\n')
        self.sign(next_head)
        pending = [dict(revision=self.head), dict(revision=next_head)]
        with self.assertRaisesRegex(release.InvalidDecision, 'does not name a signed tag'):
            self.run_release(self.head)
        with patch.object(batch_worker, 'ROOT', self.worker):
            self.assertEqual(next_head, batch_worker.weekly_ready(self.base, pending)['revision'])
            with self.assertRaisesRegex(release.Blocked, 'invalid decision'):
                batch_worker.verified_weekly_status([
                    dict(revision=self.head, sent_at='2026-11-25T12:00:00', count=1)])

    def test_missing_ssh_verifier_is_an_outage(self):
        self.sign()
        with patch.object(release.os, 'access', return_value=False):
            with self.assertRaisesRegex(release.Blocked, 'verifier is unavailable') as blocked:
                self.run_release()
        self.assertIs(type(blocked.exception), release.Blocked)
        self.assertEqual(0, self.request_count)

    def test_changed_revision_and_pasted_text_fail(self):
        self.sign()
        changed = self.new_preview('Changed after approval.\n')
        body = "Josh approved: 'approve all'\n" + release.decision_text(self.head, 'approve-pr-now')
        self.assertTrue(gate.verdict(['global-rules.md'], release.RELEASE + changed, body, require_signed=True))
        self.assertEqual(1, self.run_gate(changed, release.RELEASE + changed, body)[0])
        self.assertEqual(1, self.run_gate(self.head, release.RELEASE + self.head, body, head_repo='Other/ai-rules')[0])
        with self.assertRaisesRegex(release.Blocked, 'no signed decision'):
            self.run_release(changed)
        self.assertEqual(0, self.request_count)

    def test_wrong_key_or_wrong_repository_fails(self):
        other_key = self.top / 'other-key'
        release.run(self.top, 'ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(other_key))
        self.sign(key=other_key)
        with self.assertRaisesRegex(release.Blocked, 'not signed by the enrolled owner'):
            self.run_release()
        head = self.new_preview('Different private repo.\n')
        self.sign(head, text=f'Rules decision v1: approve-pr-now Other/repo {head}')
        with self.assertRaisesRegex(release.Blocked, 'does not permit'):
            self.run_release(head)

    def test_tag_on_different_commit_and_rejection_fail_closed(self):
        self.sign(target=self.base)
        with self.assertRaisesRegex(release.Blocked, 'exact proposal'):
            self.run_release()
        rejected = self.new_preview('Explicit refusal.\n')
        self.sign(rejected, action='reject')
        self.assertIn('rejected by owner', self.run_release(rejected))
        self.assertEqual(1, self.run_gate(rejected, release.RELEASE + rejected)[0])
        self.assertEqual(0, self.request_count)

    def test_channel_outage_does_not_reuse_a_cached_signed_tag(self):
        self.sign()
        self.assertEqual('approve-pr-now', release.trusted_decision(self.worker, self.head, self.signers)[0])
        release.git(self.worker, 'remote', 'set-url', 'origin', str(self.top / 'unavailable'))
        with self.assertRaisesRegex(release.Blocked, 'channel is unavailable'):
            self.run_release()
        self.assertEqual(0, self.request_count)

    def test_main_overlap_fails_and_busy_pr_holds_without_consuming_approval(self):
        self.sign()
        with self.assertRaisesRegex(release.Blocked, 'already open'):
            self.run_release(pending=lambda _: ['https://example.invalid/pull/115'])
        with self.assertRaisesRegex(release.Blocked, 'could not confirm'):
            self.run_release(pending=lambda _: None)
        self.base = self.new_preview('Main changed the same rule.\n')
        with self.assertRaisesRegex(release.Blocked, 'affected files changed'):
            self.run_release()
        self.assertEqual(0, self.request_count)

    def test_enrolled_gate_rejects_legacy_body_even_on_a_legacy_branch(self):
        body = "Josh approved: 'approve all'"
        for path in ('global-rules.md', 'rules_release.py', 'rules-approval-signers', 'rules-batch.py'):
            self.assertTrue(gate.verdict([path], 'rules-batch/20261130', body, require_signed=True))
        self.assertEqual([], gate.verdict(['test_rules_release.py'], 'feature/tests', '', require_signed=True))


if __name__ == '__main__':
    unittest.main()
