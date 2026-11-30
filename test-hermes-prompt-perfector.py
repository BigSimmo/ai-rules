#!/usr/bin/env python3
"""Offline tests for plugins/hermes/prompt-perfector."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest


def load_plugin():
    path = Path(__file__).resolve().parent / "plugins" / "hermes" / "prompt-perfector" / "__init__.py"
    spec = importlib.util.spec_from_file_location("hermes_prompt_perfector_test", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


class DummyCtx:
    def __init__(self) -> None:
        self.hooks: list[tuple[str, object]] = []
        self.providers: list[object] = []

    def register_hook(self, name: str, fn: object) -> None:
        self.hooks.append((name, fn))

    def register_memory_provider(self, provider: object) -> None:
        self.providers.append(provider)


class HermesPromptPerfectorTests(unittest.TestCase):
    def test_register_only_pre_llm_call(self) -> None:
        mod = load_plugin()
        ctx = DummyCtx()
        mod.register(ctx)
        self.assertEqual([h[0] for h in ctx.hooks], ["pre_llm_call"])
        self.assertEqual(ctx.providers, [])

    def test_fires_on_rough_and_short_verb_prompts(self) -> None:
        mod = load_plugin()
        res = mod.prompt_perfector_hook(
            session_id="s1",
            user_message="Please improve my backup script and fix issues etc",
        )
        self.assertIsNotNone(res)
        assert res is not None
        self.assertIn("<prompt-perfection-protocol>", res["context"])
        self.assertIn("vague-scope", res["context"])
        self.assertIn("missing-verification", res["context"])

        for short_prompt in ("Change it", "Delete it", "Improve it", "Compare it"):
            with self.subTest(short_prompt=short_prompt):
                short_res = mod.prompt_perfector_hook(session_id="s1", user_message=short_prompt)
                self.assertIsNotNone(short_res)

        for analysis_prompt in ("Analyze this log", "Write an analysis of these findings"):
            with self.subTest(analysis_prompt=analysis_prompt):
                a_res = mod.prompt_perfector_hook(session_id="s1", user_message=analysis_prompt)
                self.assertIsNotNone(a_res)
                assert a_res is not None
                self.assertIn("missing-output-shape", a_res["context"])

    def test_skips_subagents_background_acks_and_optouts(self) -> None:
        mod = load_plugin()
        cases = [
            {"user_message": "Build a new script", "parent_session_id": "p1"},
            {"user_message": "Build a new script", "is_subagent": True},
            {"user_message": "Build a new script", "is_background": True},
            {"user_message": "/new"},
            {"user_message": "yes"},
            {"user_message": "ok thanks"},
            {"user_message": "Run this verbatim as-is please"},
            {"user_message": ""},
            {"user_message": None},
        ]
        for ev in cases:
            with self.subTest(ev=ev):
                self.assertIsNone(mod.prompt_perfector_hook(**ev))


if __name__ == "__main__":
    unittest.main()
