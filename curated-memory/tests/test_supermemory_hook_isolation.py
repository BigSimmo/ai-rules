"""Regression tests for supermemory_hook.py cross-agent recall and isolation."""
import importlib.util
import pathlib
import unittest
from unittest.mock import patch


def _load_supermemory_hook():
    hook_path = pathlib.Path(__file__).resolve().parents[2] / 'hooks-src' / 'supermemory_hook.py'
    spec = importlib.util.spec_from_file_location('supermemory_hook', hook_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


HOOK = _load_supermemory_hook()


class SupermemoryHookIsolationTests(unittest.TestCase):
    def test_isolated_project_and_clinical_namespaces_never_fan_out(self):
        expected_isolated = {
            'psychsift_engineering',
            'wardflow_design',
            'caring_contacts_engineering',
            'communication_engineering',
            'clinical_notes',
            'healthwa_documents',
            'wa_health',
        }
        self.assertEqual(HOOK.ISOLATED_NAMESPACES, expected_isolated)
        for ns in sorted(HOOK.ISOLATED_NAMESPACES):
            for client in ('antigravity', 'grok'):
                with self.subTest(ns=ns, client=client):
                    self.assertEqual(
                        HOOK.resolve_recall_spaces(ns, client=client),
                        [ns, 'josh_preferences'],
                    )

    def test_shared_continuity_spaces_fan_out_without_isolated_leakage(self):
        for primary in HOOK.SHARED_CONTINUITY_SPACES:
            for client in ('antigravity', 'grok'):
                with self.subTest(primary=primary, client=client):
                    spaces = HOOK.resolve_recall_spaces(primary, client=client)
                    self.assertEqual(len(spaces), len(set(spaces)))
                    for shared in HOOK.SHARED_CONTINUITY_SPACES:
                        self.assertIn(shared, spaces)
                    self.assertFalse(set(spaces) & HOOK.ISOLATED_NAMESPACES)

    def test_capture_namespace_routing_for_antigravity_and_grok(self):
        self.assertEqual(HOOK.resolve_capture_namespace('codex_continuity', client='antigravity'), 'repo_antigravity_personal')
        self.assertEqual(HOOK.resolve_capture_namespace('codex_continuity', client='grok'), 'grok_bot')
        for ns in sorted(HOOK.ISOLATED_NAMESPACES):
            self.assertEqual(HOOK.resolve_capture_namespace(ns, client='antigravity'), ns)
            self.assertEqual(HOOK.resolve_capture_namespace(ns, client='grok'), ns)

    def test_build_session_context_block_shared_vs_isolated_profiles(self):
        calls = []

        def fake_api_post(api_key, path, body, timeout=8, source='antigravity'):
            calls.append((path, source))
            if path == '/ns/codex_continuity/profile':
                return {'profile': {'static': ['shared item', 'dup item'], 'dynamic': ['recent shared']}}
            if path == '/ns/repo_antigravity_personal/profile':
                return {'profile': {'static': ['dup item', 'personal item'], 'dynamic': []}}
            if path == '/ns/josh_preferences/profile':
                return {'profile': {'static': ['pref item'], 'dynamic': []}}
            if path == '/ns/wardflow_design/profile':
                return {'profile': {'static': ['ward item'], 'dynamic': []}}
            return None

        with patch.object(HOOK, 'api_post', side_effect=fake_api_post):
            ctx_shared, total_shared = HOOK._build_session_context_block(
                'k', 'codex_continuity', 'repo_antigravity_personal', 'ai-rules', 'antigravity',
                blocked=lambda: False,
            )
            self.assertIn('namespace="codex_continuity,repo_antigravity_personal"', ctx_shared)
            self.assertIn('pref item', ctx_shared)
            self.assertIn('personal item', ctx_shared)
            self.assertEqual(ctx_shared.count('dup item'), 1)
            self.assertEqual(total_shared, 5)
            self.assertIn(('/ns/repo_antigravity_personal/profile', 'antigravity'), calls)

            calls.clear()
            ctx_iso, total_iso = HOOK._build_session_context_block(
                'k', 'wardflow_design', 'wardflow_design', 'Ward-Flow', 'grok-cli',
                blocked=lambda: False,
            )
            self.assertIn('namespace="wardflow_design"', ctx_iso)
            self.assertNotIn('repo_antigravity_personal', ctx_iso)
            self.assertEqual(total_iso, 2)
            self.assertTrue(all(src == 'grok-cli' for _, src in calls))
            self.assertEqual(
                {p for p, _ in calls},
                {'/ns/wardflow_design/profile', '/ns/josh_preferences/profile'},
            )

    def test_blocked_session_skips_all_profile_requests(self):
        with patch.object(HOOK, 'api_post') as post:
            result = HOOK._build_session_context_block(
                'k', 'codex_continuity', 'repo_antigravity_personal', 'ai-rules', 'antigravity',
                blocked=lambda: True,
            )
        post.assert_not_called()
        self.assertEqual(result, (None, 0))

    def test_database_repo_isolation_maps_to_psychsift_engineering(self):
        self.assertEqual(
            HOOK._VERIFIED_REPOS.get('github.com/bigsimmo/database'),
            ('psychsift_engineering', 'PsychSift'),
        )
        for remote in (
            'https://github.com/BigSimmo/Database.git',
            'git@github.com:BigSimmo/Database.git',
            'https://github.com/bigsimmo/database',
        ):
            with self.subTest(remote=remote), patch.object(
                HOOK,
                '_git_output',
                side_effect=lambda cwd, args, _r=remote: (
                    r'D:\Worktrees\Database\feat-x' if args[:2] == ['rev-parse', '--show-toplevel'] else _r
                ),
            ):
                ns, display, ident = HOOK.resolve_scope(r'D:\Worktrees\Database\feat-x', client='antigravity')
                self.assertEqual(ns, 'psychsift_engineering')
                self.assertEqual(display, 'PsychSift')
                self.assertEqual(len(ident), 16)
                self.assertEqual(HOOK.resolve_recall_spaces(ns, client='antigravity'), ['psychsift_engineering', 'josh_preferences'])
                self.assertEqual(HOOK.resolve_capture_namespace(ns, client='antigravity'), 'psychsift_engineering')
                self.assertEqual(HOOK.resolve_capture_namespace(ns, client='grok'), 'psychsift_engineering')

    def test_mail_turn_guard_suppresses_mail_turns_and_subagents(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            root = pathlib.Path(tmpdir)
            tp = root / 'transcript.jsonl'
            rows = [
                {'step_index': 0, 'type': 'USER_INPUT', 'content': 'Explain git worktrees briefly.'},
                {'step_index': 1, 'type': 'PLANNER_RESPONSE', 'source': 'MODEL', 'content': 'Worktrees keep branches isolated.'},
                {'step_index': 2, 'type': 'USER_INPUT', 'content': 'Check my inbox for messages.'},
                {
                    'step_index': 3,
                    'type': 'PLANNER_RESPONSE',
                    'source': 'MODEL',
                    'tool_calls': [{'name': 'call_mcp_tool', 'args': {'ServerName': 'outlook-local', 'ToolName': 'outlook_search'}}],
                },
                {'step_index': 4, 'type': 'PLANNER_RESPONSE', 'source': 'MODEL', 'content': 'Found an inbox summary.'},
                {'step_index': 5, 'type': 'USER_INPUT', 'content': 'Metadata check only.'},
                {
                    'step_index': 6,
                    'type': 'PLANNER_RESPONSE',
                    'source': 'MODEL',
                    'tool_calls': [{'name': 'outlook_stores', 'args': {}}],
                },
                {'step_index': 7, 'type': 'PLANNER_RESPONSE', 'source': 'MODEL', 'content': 'Store list verified.'},
            ]
            tp.write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')
            posted = []
            with patch.multiple(
                HOOK,
                _state_dir_for=lambda client='antigravity': root / 'state',
                load_api_key=lambda client='antigravity': 'test-dummy-auth',
                resolve_scope=lambda *a, **kw: ('codex_continuity', 'ai-rules', '0123456789abcdef'),
                api_post=lambda api_key, path, doc, **kw: posted.append(doc) or {'id': 'd1', 'status': 'done'},
            ):
                # Subagent Stop must no-op immediately without capturing.
                self.assertEqual(
                    HOOK._handle_stop_antigravity({'conversationId': 'c1', 'transcriptPath': str(tp), 'subagentType': 'explorer'}),
                    {},
                )
                self.assertEqual(posted, [])

                HOOK._handle_stop_antigravity({'conversationId': 'c1', 'transcriptPath': str(tp)})
                self.assertEqual(len(posted), 1)
                body = posted[0]['content']
                self.assertIn('Worktrees keep branches isolated.', body)
                self.assertNotIn('Check my inbox', body)
                self.assertNotIn('Found an inbox summary.', body)
                self.assertIn('Store list verified.', body)

    def test_cross_space_supersession_during_shared_continuity_fanout(self):
        fake_spaces = {
            'josh_preferences': {
                'results': [
                    {
                        'documentId': 'doc_old_gpu',
                        'similarity': 0.91,
                        'memory': '[2026-12-10 | prefs | colab-gpu-order] Colab GPU order: lightest first T4 then L4.',
                    },
                    {
                        'documentId': 'doc_unrelated',
                        'similarity': 0.85,
                        'memory': '2026-12-10. Decision: Paperclip is the single task board for agents.',
                    },
                ]
            },
            'codex_continuity': {
                'results': [
                    {
                        'documentId': 'doc_new_gpu',
                        'similarity': 0.88,
                        'memory': '[2026-12-16 | codex | colab-gpu-order] Supersedes 2026-12-10 note (doc_old_gpu): Colab GPU cascade is L4 -> G4 -> A100 -> H100 -> T4.',
                    },
                    {
                        'documentId': 'doc_rag_new',
                        'similarity': 0.89,
                        'memory': '2026-12-16. Clinical RAG Cloud Tier: B1 and B2 clean only; B3 stays PC-only.',
                    },
                ]
            },
            'hermes': {
                'results': [
                    {
                        'documentId': 'doc_rag_old',
                        'similarity': 0.92,
                        'memory': '2026-12-10. Clinical RAG Cloud Tier: B1+B2+clean B3 in cloud.',
                    },
                    {
                        'documentId': 'doc_text_old',
                        'similarity': 0.87,
                        'memory': '2026-12-10. Colab VM idle timeout policy requires manual stop.',
                    },
                ]
            },
            'repo_antigravity_personal': {
                'results': [
                    {
                        'documentId': 'doc_text_new',
                        'similarity': 0.86,
                        'memory': '2026-12-16. Supersedes 2026-12-10 decision: Colab VM idle timeout policy auto-reaps expired leases.',
                    },
                ]
            },
        }

        def fake_api_post(api_key, path, body, timeout=4, source='antigravity'):
            ns = path.split('/')[2]
            return fake_spaces.get(ns, {'results': []})

        with patch.object(HOOK, 'api_post', side_effect=fake_api_post):
            kept, _ = HOOK._search_all_spaces(
                'k',
                'colab gpu clinical rag cloud tier',
                'codex_continuity',
                'conv-test',
                set(),
                client='antigravity',
            )
        joined = '\n'.join(kept)
        self.assertIn('L4 -> G4 -> A100 -> H100 -> T4', joined)
        self.assertNotIn('lightest first T4', joined)
        self.assertIn('B1 and B2 clean only', joined)
        self.assertNotIn('B1+B2+clean B3 in cloud', joined)
        self.assertIn('auto-reaps expired leases', joined)
        self.assertNotIn('requires manual stop', joined)
        self.assertIn('Paperclip is the single task board', joined)

    def _kept_texts(self, snapshot):
        filtered = HOOK._adjudicate_cross_space_hits(snapshot, 'codex_continuity')
        return [txt for rows in filtered.values() for _sim, _ns, txt in rows]

    def test_generic_labels_do_not_count_as_the_same_topic(self):
        paper = '2026-12-10. Decision: Paperclip is the single task board for agents.'
        gpu = '2026-12-16. Decision: All GPU compute must run on Colab.'
        short = '2026-12-01. Preference: keep replies short.'
        long = '2026-12-16. Preference: use numbered steps when Josh must act.'
        for text in (paper, gpu, short, long):
            info = HOOK._parse_hit_supersession_info({}, text)
            self.assertEqual(info['subject'], '', text)
        snapshot = {
            'josh_preferences': [
                {'sim': 0.9, 'ns': 'josh_preferences', 'txt': paper, **HOOK._parse_hit_supersession_info({}, paper)},
                {'sim': 0.8, 'ns': 'josh_preferences', 'txt': short, **HOOK._parse_hit_supersession_info({}, short)},
            ],
            'codex_continuity': [
                {'sim': 0.9, 'ns': 'codex_continuity', 'txt': gpu, **HOOK._parse_hit_supersession_info({}, gpu)},
                {'sim': 0.8, 'ns': 'codex_continuity', 'txt': long, **HOOK._parse_hit_supersession_info({}, long)},
            ],
        }
        kept = self._kept_texts(snapshot)
        self.assertIn(paper, kept)
        self.assertIn(gpu, kept)
        self.assertIn(short, kept)
        self.assertIn(long, kept)

    def test_specific_shared_subject_still_suppresses_the_older_memory(self):
        older = '2026-12-10. Clinical RAG Cloud Tier: B1+B2+clean B3 in cloud.'
        newer = '2026-12-16. Clinical RAG Cloud Tier: B1 and B2 clean only; B3 stays PC-only.'
        snapshot = {
            'hermes': [{'sim': 0.9, 'ns': 'hermes', 'txt': older, **HOOK._parse_hit_supersession_info({}, older)}],
            'codex_continuity': [{'sim': 0.9, 'ns': 'codex_continuity', 'txt': newer, **HOOK._parse_hit_supersession_info({}, newer)}],
        }
        kept = self._kept_texts(snapshot)
        self.assertIn(newer, kept)
        self.assertNotIn(older, kept)

    def test_different_explicit_topic_keys_are_not_lexically_suppressed(self):
        older = '2026-12-10. Colab GPU sessions must be stopped after completion.'
        newer = '2026-12-16. Supersedes 2026-12-10: Colab GPU sessions select L4 before T4.'
        older_info = HOOK._parse_hit_supersession_info(
            {'metadata': {'topic_key': 'colab-session-cleanup'}, 'documentId': 'cleanup'},
            older,
        )
        newer_info = HOOK._parse_hit_supersession_info(
            {'metadata': {'topic_key': 'colab-gpu-order'}, 'documentId': 'order'},
            newer,
        )
        self.assertEqual(older_info['topic_key'], 'colab-session-cleanup')
        self.assertEqual(newer_info['topic_key'], 'colab-gpu-order')
        self.assertTrue(newer_info['is_superseding'])
        self.assertGreaterEqual(len(older_info['tokens'] & newer_info['tokens']), 3)
        snapshot = {
            'hermes': [{'sim': 0.8, 'ns': 'hermes', 'txt': older, **older_info}],
            'codex_continuity': [{'sim': 0.8, 'ns': 'codex_continuity', 'txt': newer, **newer_info}],
        }
        kept = self._kept_texts(snapshot)
        self.assertIn(older, kept)
        self.assertIn(newer, kept)

    def test_same_explicit_topic_key_still_suppresses_the_older_memory(self):
        older = '[2026-12-10 | prefs | colab-gpu-order] Colab GPU order: lightest first T4 then L4.'
        newer = '[2026-12-16 | codex | colab-gpu-order] Colab GPU cascade is L4 then G4.'
        snapshot = {
            'josh_preferences': [{'sim': 0.9, 'ns': 'josh_preferences', 'txt': older, **HOOK._parse_hit_supersession_info({}, older)}],
            'codex_continuity': [{'sim': 0.8, 'ns': 'codex_continuity', 'txt': newer, **HOOK._parse_hit_supersession_info({}, newer)}],
        }
        kept = self._kept_texts(snapshot)
        self.assertIn(newer, kept)
        self.assertNotIn(older, kept)

    def test_named_supersession_target_does_not_drop_an_overlapping_other_fact(self):
        named = '2026-12-10. Colab GPU sessions must be stopped after completion.'
        replacement = '2026-12-16. Supersedes 2026-12-10 (doc_old_stop): Colab GPU sessions auto-stop after completion.'
        other = '2026-12-11. Colab GPU sessions select L4 before T4 for new jobs.'
        named_info = HOOK._parse_hit_supersession_info({'documentId': 'doc_old_stop'}, named)
        replacement_info = HOOK._parse_hit_supersession_info(
            {'metadata': {'topic_key': 'colab-session-cleanup'}, 'documentId': 'doc_new_stop'},
            replacement,
        )
        other_info = HOOK._parse_hit_supersession_info(
            {'metadata': {'topic_key': 'colab-gpu-order'}, 'documentId': 'doc_order'},
            other,
        )
        self.assertEqual(replacement_info['supersedes_id'], 'doc_old_stop')
        snapshot = {
            'hermes': [{'sim': 0.9, 'ns': 'hermes', 'txt': named, **named_info}],
            'codex_continuity': [
                {'sim': 0.9, 'ns': 'codex_continuity', 'txt': replacement, **replacement_info},
                {'sim': 0.8, 'ns': 'codex_continuity', 'txt': other, **other_info},
            ],
        }
        kept = self._kept_texts(snapshot)
        self.assertNotIn(named, kept)
        self.assertIn(replacement, kept)
        self.assertIn(other, kept)


if __name__ == '__main__':
    unittest.main()
