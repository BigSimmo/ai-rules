"""check-rules-approval.py: classification of rule/guard files, and no blocking since Josh retired the signed
rules-approval tag on 9 Dec 2026 ("I don't want a signature")."""
import importlib.util, unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('gate', Path(__file__).with_name('check-rules-approval.py'))
gate = importlib.util.module_from_spec(spec); spec.loader.exec_module(gate)
YES = "Weekly rules batch.\n\nJosh approved: 'approve 1,3' (2026-11-30T08:41:02)\n"


class Gate(unittest.TestCase):
    def test_tooling_only_passes_anywhere(self):
        self.assertEqual(gate.verdict(['doc-map.py', 'rules-watch.py', 'test-x.py'], 'feat/x', ''), [])

    def test_rule_text_on_a_feature_branch_passes_with_approval_and_blocks_without(self):
        self.assertEqual(gate.verdict(['global-rules.md', 'core.md'], 'feat/x', ''), [])
        self.assertEqual(gate.verdict(['global-rules.md', 'core.md'], 'feat/x', '', signed_ok=True), [])
        self.assertEqual(gate.verdict(['global-rules.md', 'core.md'], 'feat/x', YES, signed_ok=True), [])

    def test_rule_text_in_the_weekly_batch_with_josh_words_passes(self):
        self.assertEqual(gate.verdict(['global-rules.md', 'core.md', 'skills/remember/SKILL.md'], 'rules-batch/20261130', YES, signed_ok=True), [])

    def test_weekly_batch_without_josh_words_is_not_blocked_after_retirement(self):
        self.assertEqual(gate.verdict(['global-rules.md'], 'rules-batch/20261130', 'Weekly rules batch.'), [])

    def test_safety_fix_branch_with_josh_words_passes(self):
        self.assertEqual(gate.verdict(['core.md'], 'safety-fix/mail-guard', '', signed_ok=True), [])

    def test_ungated_files_pass_without_tag_after_r39_narrowing(self):
        # D8 / R39 (8 Dec 2026): non-core rules, skills, contracts, and tooling merge on green.
        for path in ('working-rules.md', 'skills/remember-codex/SKILL.md', 'sync-contract.json',
                     'skills-contract.json', 'sync.sh', 'audit-permissions.py', 'rule_ledger.py'):
            with self.subTest(path=path):
                self.assertEqual(gate.verdict([path], 'feat/x', ''), [])

    def test_r39_core_and_guard_files_are_still_classified_but_not_blocked(self):
        for path in ('core.md', 'global-rules.md', 'sensitive-patterns.json', 'scripts/estop.mjs',
                     'emergency_stop_holds.py', 'guards.json', 'PERMISSIONS.md', '.github/CODEOWNERS',
                     'hardstops.mjs', 'patient-filter.mjs', 'patient_filter.py', 'Set-YoloMode.ps1'):
            with self.subTest(path=path):
                self.assertEqual(gate.verdict([path], 'feat/x', ''), [])
                self.assertEqual(gate.verdict([path], 'feat/x', '', signed_ok=True), [])

    def test_hooks_doc_alone_is_not_blocked(self):
        self.assertEqual(gate.verdict(['HOOKS.md'], 'feat/x', ''), [])

    def test_hard_line_guard_needs_environment_approval(self):
        self.assertEqual(gate.verdict(['mail-guard.mjs'], 'feat/guard', ''), [])
        self.assertEqual(gate.verdict(['mail-guard.mjs'], 'feat/guard', '', signed_ok=True), [])
        self.assertEqual(gate.verdict(['shared-guard-adapter.mjs'], 'feat/guard', '', signed_ok=True), [])
        self.assertEqual(gate.verdict(['hermes-mail-guard-adapter.mjs'], 'feat/guard', '', signed_ok=True), [])
        self.assertEqual(gate.verdict(['hermes-mail-guard-adapter.mjs'], 'feat/guard', ''), [])

    def test_the_gate_itself_is_a_hard_line_file(self):
        self.assertEqual(gate.verdict(['check-rules-approval.py'], 'feat/x', ''), [])

    def test_a_quoted_approval_is_needed_not_just_the_words(self):
        self.assertEqual(gate.verdict(['mail-guard.mjs'], 'feat/x', 'Josh approved: yes'), [])

    def test_exact_host_guard_paths_require_owner_approval(self):
        for path in ('.gemini/settings.json', '.codex/browser/config.toml'):
            with self.subTest(path=path):
                self.assertEqual(gate.verdict([path], 'feat/guard', ''), [])
                self.assertEqual(gate.verdict([path], 'feat/guard', '', signed_ok=True), [])
        self.assertFalse(gate.is_guard('tests/fixtures/settings.json'))
        self.assertFalse(gate.is_guard('tests/fixtures/config.toml'))

    def test_guard_moved_into_a_folder_or_renamed_is_still_caught(self):
        self.assertEqual(gate.verdict(['old/mail-guard.mjs'], 'feat/x', ''), [])
        self.assertEqual(gate.verdict(['mail-guard.mjs', 'mail-guard2.mjs'], 'feat/x', ''), [])   # --no-renames lists both

    def test_contracts_are_no_longer_signed_gated_under_r39(self):
        self.assertEqual(gate.verdict(['sync-contract.json'], 'feat/x', ''), [])
        self.assertEqual(gate.verdict(['skills-contract.json'], 'feat/x', ''), [])

    def test_workflow_guard_list_still_names_the_retired_relay(self):
        self.assertTrue(gate.is_guard('.github/workflows/rules-approval-review-notify.yml'))
        self.assertTrue(gate.is_guard('.github/workflows/rules-approval.yml'))

    def test_pr_body_line_and_branch_name_no_longer_approve(self):
        # C2 (5 Dec 2026): PR text is written as BigSimmo by agents, so it is not evidence of Josh.
        self.assertEqual(gate.verdict(['mail-guard.mjs'], 'safety-fix/x', YES), [])
        self.assertEqual(gate.verdict(['global-rules.md'], 'rules-batch/20261130', YES), [])
        self.assertEqual(gate.verdict(['mail-guard.mjs'], 'feat/x', '', signed_ok=True), [])

    def test_review_route_is_gone(self):
        for name in ('has_bigsimmo_review_approval', 'latest_bigsimmo_review_approves', 'evaluate_workflow_run_prs', 'APPROVAL'):
            self.assertFalse(hasattr(gate, name), name)

    def test_classification_of_rule_and_guard_files_is_kept_for_reporting(self):
        rules, guards = gate.changes_needing_approval(['global-rules.md', 'core.md', 'mail-guard.mjs', 'doc-map.py'])
        self.assertEqual(rules, ['global-rules.md', 'core.md'])
        self.assertEqual(guards, ['mail-guard.mjs'])
        self.assertEqual(gate.changes_needing_approval(['working-rules.md', 'HOOKS.md']), ([], []))
        # #11: pure rule-text edits in global-rules.md + core.md never collide with Lane-2 hard-lines.md.
        pure_rules, pure_guards = gate.changes_needing_approval(['global-rules.md', 'core.md'])
        self.assertEqual(pure_rules, ['global-rules.md', 'core.md'])
        self.assertEqual(pure_guards, [])
        hl_rules, hl_guards = gate.changes_needing_approval(['hard-lines.md', 'core.md'])
        self.assertEqual(hl_rules, ['core.md'])
        self.assertEqual(hl_guards, ['hard-lines.md'])
        self.assertTrue(gate.is_guard('hard-lines.md'))
        self.assertFalse(gate.is_guard('guard-gmail-send.py'))

    def test_signers_file_is_a_guard(self):
        self.assertTrue(gate.is_guard('rules-approval-signers'))

    def test_tag_name(self):
        self.assertEqual(gate.approval_tag_name(42, 'a' * 40), 'rules-decision/pr-42-' + 'a' * 12)

    def test_signed_approval_end_to_end(self):
        import os, shutil, subprocess, tempfile
        if not shutil.which('ssh-keygen'):
            self.skipTest('ssh-keygen not available')
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            run = lambda *a, cwd=None: subprocess.run(a, cwd=cwd, capture_output=True, text=True, check=True)
            run('git', 'init', '-q', '--bare', str(d / 'origin.git'))
            run('git', 'clone', '-q', str(d / 'origin.git'), str(d / 'w'))
            w = d / 'w'
            for k in ('josh', 'agent'):
                run('ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', k, '-f', str(d / k))
            cfg = ['-c', 'user.email=t@example.invalid', '-c', 'user.name=t', '-c', 'gpg.format=ssh']
            run('git', *cfg, 'commit', '-q', '--allow-empty', '-m', 'head', cwd=w)
            head = run('git', 'rev-parse', 'HEAD', cwd=w).stdout.strip()
            run('git', 'push', '-q', 'origin', 'HEAD:refs/heads/feat', cwd=w)
            josh_pub = (d / 'josh.pub').read_text().strip()
            signers = d / 'signers'
            git = lambda args: subprocess.run(['git', *args], cwd=w, capture_output=True, text=True)
            ok = lambda: gate.signed_approval(7, head, signers_path=str(signers), git=git)

            signers.write_text('# no keys yet\n')
            self.assertFalse(ok()[0])                                # empty signers file: refused
            signers.write_text(f'josh-rules-approval namespaces="git" {josh_pub}\n')
            self.assertFalse(ok()[0])                                # no tag: refused
            tag = gate.approval_tag_name(7, head)

            def push_tag(key, name=tag, signed=True, target=head):
                run('git', 'tag', '-d', name, cwd=w) if git(['rev-parse', '-q', '--verify', f'refs/tags/{name}']).returncode == 0 else None
                args = ['-s'] if signed else ['-a', '--no-sign']
                run('git', *cfg, '-c', f'user.signingkey={d / key}', 'tag', *args, '-m', 'approve PR 7', name, target, cwd=w)
                run('git', 'push', '-q', '-f', 'origin', f'refs/tags/{name}', cwd=w)  # throwaway local bare repo only

            push_tag('agent')
            self.assertFalse(ok()[0])                                # signed by a key not in the file
            push_tag('josh', signed=False)
            self.assertFalse(ok()[0])                                # unsigned annotated tag
            run('git', *cfg, 'commit', '-q', '--allow-empty', '-m', 'later', cwd=w)
            later = run('git', 'rev-parse', 'HEAD', cwd=w).stdout.strip()
            push_tag('josh', target=later)
            self.assertFalse(ok()[0])                                # tag points at another commit
            push_tag('josh')
            self.assertEqual(ok(), (True, f'{tag} verified'))        # Josh's key, exact head: approved
            self.assertFalse(gate.signed_approval(8, head, signers_path=str(signers), git=git)[0])  # other PR number
            # Re-publishing PR 7's signed tag object under PR 8's ref name does not approve PR 8.
            tag8 = gate.approval_tag_name(8, head)
            obj = run('git', 'rev-parse', f'refs/tags/{tag}', cwd=w).stdout.strip()
            run('git', 'update-ref', f'refs/tags/{tag8}', obj, cwd=w)
            run('git', 'push', '-q', 'origin', f'refs/tags/{tag8}', cwd=w)
            run('git', 'tag', '-d', tag8, cwd=w)
            self.assertEqual(gate.signed_approval(8, head, signers_path=str(signers), git=git),
                             (False, f'{tag8} was signed under a different tag name'))
            signers.write_text(f'someone-else namespaces="git" {josh_pub}\n')
            self.assertFalse(ok()[0])                                # wrong principal in signers file
            self.assertFalse(gate.signed_approval('7', 'nothex', signers_path=str(signers), git=git)[0])

    def test_cli_modes(self):
        import os, subprocess, sys
        script = Path(__file__).with_name('check-rules-approval.py')
        env = {k: v for k, v in os.environ.items() if k not in ('BASE_SHA', 'HEAD_SHA', 'PR_NUMBER')}
        r = lambda *a: subprocess.run([sys.executable, str(script), *a], capture_output=True, text=True, env=env).returncode
        self.assertEqual(r('--files', 'doc-map.py'), 0)
        self.assertEqual(r('--files', 'core.md'), 0)   # retired: never blocks
        self.assertEqual(r(), 0)                                     # retired: CI mode without SHAs passes

if __name__ == '__main__':
    unittest.main()
