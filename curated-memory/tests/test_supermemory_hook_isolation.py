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
                'k', 'codex_continuity', 'repo_antigravity_personal', 'ai-rules', 'antigravity'
            )
            self.assertIn('namespace="codex_continuity,repo_antigravity_personal"', ctx_shared)
            self.assertIn('pref item', ctx_shared)
            self.assertIn('personal item', ctx_shared)
            self.assertEqual(ctx_shared.count('dup item'), 1)
            self.assertEqual(total_shared, 5)
            self.assertIn(('/ns/repo_antigravity_personal/profile', 'antigravity'), calls)

            calls.clear()
            ctx_iso, total_iso = HOOK._build_session_context_block(
                'k', 'wardflow_design', 'wardflow_design', 'Ward-Flow', 'grok-cli'
            )
            self.assertIn('namespace="wardflow_design"', ctx_iso)
            self.assertNotIn('repo_antigravity_personal', ctx_iso)
            self.assertEqual(total_iso, 2)
            self.assertTrue(all(src == 'grok-cli' for _, src in calls))
            self.assertEqual(
                {p for p, _ in calls},
                {'/ns/wardflow_design/profile', '/ns/josh_preferences/profile'},
            )


if __name__ == '__main__':
    unittest.main()
