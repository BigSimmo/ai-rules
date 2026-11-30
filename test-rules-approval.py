"""check-rules-approval.py verdicts (no git, no network)."""
import importlib.util, json, unittest
from pathlib import Path
from unittest import mock

spec = importlib.util.spec_from_file_location('gate', Path(__file__).with_name('check-rules-approval.py'))
gate = importlib.util.module_from_spec(spec); spec.loader.exec_module(gate)
YES = "Weekly rules batch.\n\nJosh approved: 'approve 1,3' (2026-11-30T08:41:02)\n"


class Gate(unittest.TestCase):
    def test_tooling_only_passes_anywhere(self):
        self.assertEqual(gate.verdict(['doc-map.py', 'rules-watch.py', 'test-x.py'], 'feat/x', ''), [])

    def test_rule_text_on_a_feature_branch_passes_with_approval_and_blocks_without(self):
        self.assertTrue(gate.verdict(['global-rules.md', 'core.md'], 'feat/x', ''))
        self.assertEqual(gate.verdict(['global-rules.md', 'core.md'], 'feat/x', YES), [])
        self.assertEqual(gate.verdict(['global-rules.md', 'core.md'], 'feat/x', '', bigsimmo_approved=True), [])

    def test_rule_text_in_the_weekly_batch_with_josh_words_passes(self):
        self.assertEqual(gate.verdict(['global-rules.md', 'core.md', 'skills/remember/SKILL.md'], 'rules-batch/20261130', YES), [])

    def test_weekly_batch_without_josh_words_is_blocked(self):
        self.assertTrue(gate.verdict(['global-rules.md'], 'rules-batch/20261130', 'Weekly rules batch.'))

    def test_safety_fix_branch_with_josh_words_passes(self):
        self.assertEqual(gate.verdict(['core.md'], 'safety-fix/mail-guard', YES), [])

    def test_skill_text_counts_as_rule_text(self):
        self.assertTrue(gate.verdict(['skills/remember-codex/SKILL.md'], 'feat/x', ''))

    def test_hooks_doc_alone_is_not_blocked(self):
        self.assertEqual(gate.verdict(['HOOKS.md'], 'feat/x', ''), [])

    def test_hard_line_guard_needs_josh_words_or_bigsimmo_approval(self):
        self.assertTrue(gate.verdict(['mail-guard.mjs'], 'feat/guard', ''))
        self.assertEqual(gate.verdict(['mail-guard.mjs'], 'feat/guard', YES), [])
        self.assertEqual(gate.verdict(['shared-guard-adapter.mjs'], 'feat/guard', '', bigsimmo_approved=True), [])
        self.assertEqual(gate.verdict(['hermes-mail-guard-adapter.mjs'], 'feat/guard', YES), [])
        self.assertTrue(gate.verdict(['hermes-mail-guard-adapter.mjs'], 'feat/guard', ''))

    def test_the_gate_itself_is_a_hard_line_file(self):
        self.assertTrue(gate.verdict(['check-rules-approval.py'], 'feat/x', ''))

    def test_a_quoted_approval_is_needed_not_just_the_words(self):
        self.assertTrue(gate.verdict(['mail-guard.mjs'], 'feat/x', 'Josh approved: yes'))

    def test_bigsimmo_review_approval_requires_exact_commit_and_non_owner_ignored(self):
        sha = 'abc123'
        self.assertFalse(gate.latest_bigsimmo_review_approves([
            {'user': {'login': 'someone-else'}, 'state': 'APPROVED', 'commit_id': sha}
        ], sha))
        self.assertFalse(gate.latest_bigsimmo_review_approves([
            {'user': {'login': 'BigSimmo'}, 'state': 'APPROVED', 'commit_id': 'oldsha'}
        ], sha))
        self.assertTrue(gate.latest_bigsimmo_review_approves([
            {'user': {'login': 'BigSimmo'}, 'state': 'APPROVED', 'commit_id': sha},
            {'user': {'login': 'BigSimmo'}, 'state': 'COMMENTED', 'commit_id': sha},
        ], sha))
        self.assertFalse(gate.latest_bigsimmo_review_approves([
            {'user': {'login': 'BigSimmo'}, 'state': 'APPROVED', 'commit_id': sha},
            {'user': {'login': 'BigSimmo'}, 'state': 'CHANGES_REQUESTED', 'commit_id': sha},
        ], sha))


    def test_exact_host_guard_paths_require_owner_approval(self):
        for path in ('.gemini/settings.json', '.codex/browser/config.toml'):
            with self.subTest(path=path):
                self.assertTrue(gate.verdict([path], 'feat/guard', ''))
                self.assertEqual(gate.verdict([path], 'feat/guard', YES), [])
        self.assertFalse(gate.is_guard('tests/fixtures/settings.json'))
        self.assertFalse(gate.is_guard('tests/fixtures/config.toml'))

    def test_guard_moved_into_a_folder_or_renamed_is_still_caught(self):
        self.assertTrue(gate.verdict(['old/mail-guard.mjs'], 'feat/x', ''))
        self.assertTrue(gate.verdict(['mail-guard.mjs', 'mail-guard2.mjs'], 'feat/x', ''))   # --no-renames lists both

    def test_contracts_that_route_rule_text_are_rule_text(self):
        self.assertTrue(gate.verdict(['sync-contract.json'], 'feat/x', ''))
        self.assertTrue(gate.verdict(['skills-contract.json'], 'feat/x', ''))

    def _fake_resp(self, payload, link=''):
        resp = mock.MagicMock()
        resp.read.return_value = json.dumps(payload).encode('utf-8')
        resp.headers = {'Link': link} if link else {}
        resp.__enter__.return_value = resp
        resp.__exit__.return_value = False
        return resp

    def test_paginated_reviews_fetches_all_pages_and_respects_later_changes_requested(self):
        sha = 'head123'
        page1_url = 'https://api.github.com/repos/BigSimmo/ai-rules/pulls/122/reviews?per_page=100'
        page2_url = 'https://api.github.com/repos/BigSimmo/ai-rules/pulls/122/reviews?per_page=100&page=2'
        page1 = [{'user': {'login': 'other'}, 'state': 'COMMENTED', 'commit_id': sha} for _ in range(99)]
        page1.append({'user': {'login': 'BigSimmo'}, 'state': 'APPROVED', 'commit_id': sha})
        page2 = [{'user': {'login': 'BigSimmo'}, 'state': 'CHANGES_REQUESTED', 'commit_id': sha}]
        seen_urls = []

        def fake_urlopen(req, timeout=15):
            seen_urls.append(req.full_url)
            if req.full_url == page1_url:
                return self._fake_resp(page1, f'<{page2_url}>; rel="next"')
            if req.full_url == page2_url:
                return self._fake_resp(page2)
            raise AssertionError(f'Unexpected URL: {req.full_url}')

        with mock.patch('urllib.request.urlopen', side_effect=fake_urlopen):
            self.assertFalse(gate.has_bigsimmo_review_approval('BigSimmo/ai-rules', '122', sha, 'tok'))
        self.assertEqual(seen_urls, [page1_url, page2_url])

    def test_paginated_reviews_finds_approval_on_later_page(self):
        sha = 'head123'
        page2_url = 'https://api.github.com/repos/BigSimmo/ai-rules/pulls/122/reviews?per_page=100&page=2'
        page1 = [{'user': {'login': 'other'}, 'state': 'COMMENTED', 'commit_id': sha} for _ in range(100)]
        page2 = [{'user': {'login': 'BigSimmo'}, 'state': 'APPROVED', 'commit_id': sha}]

        def fake_urlopen(req, timeout=15):
            if req.full_url == page2_url:
                return self._fake_resp(page2)
            return self._fake_resp(page1, f'<{page2_url}>; rel="next"')

        with mock.patch('urllib.request.urlopen', side_effect=fake_urlopen):
            self.assertTrue(gate.has_bigsimmo_review_approval('BigSimmo/ai-rules', '122', sha, 'tok'))

    def test_paginated_reviews_fails_closed_on_page_error_or_untrusted_link_or_cap(self):
        sha = 'head123'
        page2_url = 'https://api.github.com/repos/BigSimmo/ai-rules/pulls/122/reviews?per_page=100&page=2'

        def err_on_page2(req, timeout=15):
            if req.full_url == page2_url:
                raise OSError('network down')
            return self._fake_resp([{'user': {'login': 'BigSimmo'}, 'state': 'APPROVED', 'commit_id': sha}],
                                   f'<{page2_url}>; rel="next"')

        with mock.patch('urllib.request.urlopen', side_effect=err_on_page2):
            self.assertFalse(gate.has_bigsimmo_review_approval('BigSimmo/ai-rules', '122', sha, 'tok'))

        def untrusted_link(req, timeout=15):
            return self._fake_resp([{'user': {'login': 'BigSimmo'}, 'state': 'APPROVED', 'commit_id': sha}],
                                   '<https://evil.example/reviews?page=2>; rel="next"')

        with mock.patch('urllib.request.urlopen', side_effect=untrusted_link):
            self.assertFalse(gate.has_bigsimmo_review_approval('BigSimmo/ai-rules', '122', sha, 'tok'))

        def endless_links(req, timeout=15):
            return self._fake_resp([{'user': {'login': 'BigSimmo'}, 'state': 'APPROVED', 'commit_id': sha}],
                                   f'<{page2_url}>; rel="next"')

        with mock.patch('urllib.request.urlopen', side_effect=endless_links):
            self.assertFalse(gate.has_bigsimmo_review_approval('BigSimmo/ai-rules', '122', sha, 'tok'))

    def test_workflow_run_pr_resolution_and_guard_list(self):
        self.assertTrue(gate.is_guard('.github/workflows/rules-approval-review-notify.yml'))
        sha = 'head123'
        pulls_p1 = [{'number': 121, 'head': {'sha': 'other', 'ref': 'feat/old'}, 'base': {'sha': 'base0'}, 'body': ''}]
        pulls_p2 = [{'number': 122, 'head': {'sha': sha, 'ref': 'safety-fix/x'}, 'base': {'sha': 'base1'}, 'body': ''}]
        page2_url = 'https://api.github.com/repos/BigSimmo/ai-rules/pulls?state=open&per_page=100&page=2'

        def fake_pulls(req, timeout=15):
            if req.full_url == page2_url:
                return self._fake_resp(pulls_p2)
            return self._fake_resp(pulls_p1, f'<{page2_url}>; rel="next"')

        with mock.patch('urllib.request.urlopen', side_effect=fake_pulls):
            matched = gate.resolve_open_prs_for_head('BigSimmo/ai-rules', sha, 'tok')
        self.assertEqual([pr['number'] for pr in matched], [122])

        unmatched_problems, total = gate.evaluate_workflow_run_prs([], 'BigSimmo/ai-rules', sha, 'tok', diff_fn=lambda b, h: [])
        self.assertEqual(total, 0)
        self.assertTrue(unmatched_problems)
        self.assertIn('could not resolve an open pull request for workflow_run head', unmatched_problems[0])

        with mock.patch.object(gate, 'has_bigsimmo_review_approval', return_value=False):
            blocked, total_blocked = gate.evaluate_workflow_run_prs(
                matched, 'BigSimmo/ai-rules', sha, 'tok', diff_fn=lambda b, h: ['mail-guard.mjs']
            )
        self.assertEqual(total_blocked, 1)
        self.assertTrue(blocked)

        with mock.patch.object(gate, 'has_bigsimmo_review_approval', return_value=True):
            allowed, total_allowed = gate.evaluate_workflow_run_prs(
                matched, 'BigSimmo/ai-rules', sha, 'tok', diff_fn=lambda b, h: ['mail-guard.mjs']
            )
        self.assertEqual(total_allowed, 1)
        self.assertEqual(allowed, [])

if __name__ == '__main__':
    unittest.main()
