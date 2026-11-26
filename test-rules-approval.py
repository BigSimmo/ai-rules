"""check-rules-approval.py verdicts (no git, no network)."""
import importlib.util, unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('gate', Path(__file__).with_name('check-rules-approval.py'))
gate = importlib.util.module_from_spec(spec); spec.loader.exec_module(gate)
YES = "Weekly rules batch.\n\nJosh approved: 'approve 1,3' (2026-11-30T08:41:02)\n"


class Gate(unittest.TestCase):
    def test_tooling_only_passes_anywhere(self):
        self.assertEqual(gate.verdict(['sync_delivery.py', 'rules-watch.py', 'test-x.py'], 'feat/x', ''), [])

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


    def test_guard_moved_into_a_folder_or_renamed_is_still_caught(self):
        self.assertTrue(gate.verdict(['old/mail-guard.mjs'], 'feat/x', ''))
        self.assertTrue(gate.verdict(['mail-guard.mjs', 'mail-guard2.mjs'], 'feat/x', ''))   # --no-renames lists both

    def test_contracts_that_route_rule_text_are_rule_text(self):
        self.assertTrue(gate.verdict(['sync-contract.json'], 'feat/x', ''))
        self.assertTrue(gate.verdict(['skills-contract.json'], 'feat/x', ''))

if __name__ == '__main__':
    unittest.main()
