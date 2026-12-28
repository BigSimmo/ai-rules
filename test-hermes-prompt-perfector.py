#!/usr/bin/env python3
"""Offline tests for plugins/hermes/prompt-perfector (v2)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parent
CASES_PATH = ROOT / "tests" / "prompt-perfector-cases.json"
CANONICAL_GATE = ROOT / "rules" / "prompt-perfector-gate.json"
PLUGIN_GATE = ROOT / "plugins" / "hermes" / "prompt-perfector" / "gate.json"


def load_plugin():
    path = ROOT / "plugins" / "hermes" / "prompt-perfector" / "__init__.py"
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
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = load_plugin()
        cls.cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))["cases"]
        assert len(cls.cases) == 20

    def test_register_only_pre_llm_call(self) -> None:
        ctx = DummyCtx()
        self.mod.register(ctx)
        self.assertEqual([h[0] for h in ctx.hooks], ["pre_llm_call"])
        self.assertEqual(ctx.providers, [])

    def test_gate_json_parity(self) -> None:
        canonical = CANONICAL_GATE.read_bytes().replace(b"\r\n", b"\n").rstrip(b"\n")
        plugin = PLUGIN_GATE.read_bytes().replace(b"\r\n", b"\n").rstrip(b"\n")
        self.assertEqual(
            hashlib.sha256(canonical).hexdigest(),
            hashlib.sha256(plugin).hexdigest(),
            "rules/prompt-perfector-gate.json and plugins/hermes/prompt-perfector/gate.json must be byte-identical",
        )
        self.assertEqual(json.loads(canonical), json.loads(plugin))

    def test_twenty_prompt_fixture_evaluate_and_hook(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hermes-pp-empty-") as tmp_home:
            with mock.patch.dict(os.environ, {"HERMES_HOME": tmp_home}):
                for case in self.cases:
                    cid = case["id"]
                    prompt = case["prompt"]
                    expect_trigger = case["expect_trigger"]
                    with self.subTest(id=cid):
                        gate = self.mod.evaluate_gate(prompt)
                        self.assertEqual(gate["trigger"], expect_trigger, f"{cid}: {gate}")
                        self.assertEqual(gate["reason"], case["expected_reason"], f"{cid}: {gate}")
                        if "expected_min_score" in case:
                            self.assertGreaterEqual(gate["score"], case["expected_min_score"])
                        if "expected_score" in case:
                            self.assertEqual(gate["score"], case["expected_score"])

                        hook_res = self.mod.prompt_perfector_hook(session_id="s1", user_message=prompt)
                        if expect_trigger:
                            self.assertIsNotNone(hook_res)
                            assert hook_res is not None
                            ctx = hook_res["context"]
                            self.assertIn('<prompt-perfection-protocol v="2">', ctx)
                            self.assertIn("Perfected Brief", ctx)
                            self.assertLessEqual(len(ctx), 620, f"{cid}: directive too long ({len(ctx)} chars)")
                        else:
                            self.assertIsNone(hook_res)

    def test_keyword_boundary_matches_javascript_next_to_unicode_letters(self) -> None:
        gate = self.mod.evaluate_gate("Please compare caféCodex with GitHub based on reliability")
        self.assertEqual(gate["score"], 2)
        self.assertEqual(gate["signals"], ["multi_system"])

    def test_skips_subagents_background_sentinel_and_invalid(self) -> None:
        cases = [
            {"user_message": "Design a unified architecture across Antigravity, Codex, Claude, and Hermes.", "parent_session_id": "p1"},
            {"user_message": "Design a unified architecture across Antigravity, Codex, Claude, and Hermes.", "is_subagent": True},
            {"user_message": "Design a unified architecture across Antigravity, Codex, Claude, and Hermes.", "is_background": True},
            {"user_message": "Design a unified architecture across Antigravity, Codex, Claude, and Hermes.", "existing_context": '<prompt-perfection-protocol v="2">already</prompt-perfection-protocol>'},
            {"user_message": 'Design a unified architecture <prompt-perfection-protocol v="2">'},
            {"user_message": "raw prompt: perfect this: write a welcome email"},
            {"user_message": ""},
            {"user_message": "   \n  "},
            {"user_message": None},
            {"user_message": "a" * 70000},
        ]
        for ev in cases:
            with self.subTest(ev=ev):
                self.assertIsNone(self.mod.prompt_perfector_hook(**ev))

    def test_skips_cron_sessions(self) -> None:
        complex_prompt = next(c["prompt"] for c in self.cases if c["id"] == "C01")
        with mock.patch.dict(os.environ, {"HERMES_CRON_SESSION": ""}, clear=False):
            for ev in (
                {"user_message": complex_prompt, "platform": "cron"},
                {"user_message": complex_prompt, "platform": "CRON"},
                {"user_message": complex_prompt, "task_id": "cron:abc:def"},
                {"user_message": complex_prompt, "taskId": "cron:xyz"},
            ):
                with self.subTest(ev=ev):
                    gate = self.mod.evaluate_gate(complex_prompt, ev)
                    self.assertFalse(gate["trigger"])
                    self.assertEqual(gate["reason"], "skip:cron_session")
                    self.assertIsNone(self.mod.prompt_perfector_hook(**ev))

            # Non-cron session still triggers
            self.assertTrue(
                self.mod.evaluate_gate(complex_prompt, {"platform": "telegram", "task_id": "chat:1"})["trigger"]
            )

        # Unset and falsy env values (matching shared-guard-adapter.mjs) do NOT skip.
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HERMES_CRON_SESSION", None)
            gate = self.mod.evaluate_gate(complex_prompt, {"platform": "telegram"})
            self.assertTrue(gate["trigger"], gate)
            self.assertIsNotNone(self.mod.prompt_perfector_hook(user_message=complex_prompt))

        for env_val in ("", "   ", "0", "false", "FALSE", "no", "off", " Off "):
            with self.subTest(HERMES_CRON_SESSION_falsy=env_val):
                with mock.patch.dict(os.environ, {"HERMES_CRON_SESSION": env_val}, clear=False):
                    gate = self.mod.evaluate_gate(complex_prompt, {"platform": "telegram"})
                    self.assertTrue(gate["trigger"], gate)
                    self.assertNotEqual(gate["reason"], "skip:cron_session")
                    self.assertIsNotNone(self.mod.prompt_perfector_hook(user_message=complex_prompt))

        for env_val in ("1", "true", "TRUE", "yes", "on", "nightly-job"):
            with self.subTest(HERMES_CRON_SESSION_truthy=env_val):
                with mock.patch.dict(os.environ, {"HERMES_CRON_SESSION": env_val}, clear=False):
                    gate = self.mod.evaluate_gate(complex_prompt, {"platform": "telegram"})
                    self.assertFalse(gate["trigger"])
                    self.assertEqual(gate["reason"], "skip:cron_session")
                    self.assertIsNone(self.mod.prompt_perfector_hook(user_message=complex_prompt))

    def test_gap_analysis_and_clinical_domain(self) -> None:
        c04 = next(c for c in self.cases if c["id"] == "C04")
        gaps = self.mod.analyze_prompt_gaps(c04["prompt"])
        self.assertIn("domain-clinical", gaps)
        self.assertIn("missing-output-shape", gaps)
        self.assertLessEqual(len(gaps), 3)

        c07 = next(c for c in self.cases if c["id"] == "C07")
        self.assertIn("vague-scope", self.mod.analyze_prompt_gaps(c07["prompt"]))

    def test_requested_output_shape_through_registered_hook(self) -> None:
        cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))["output_shape_cases"]
        ctx = DummyCtx()
        self.mod.register(ctx)
        hook = ctx.hooks[0][1]
        with tempfile.TemporaryDirectory(prefix="hermes-pp-shape-") as tmp_home:
            with mock.patch.dict(os.environ, {"HERMES_HOME": tmp_home}):
                for case in cases:
                    prompt = case["prompt"]
                    with self.subTest(prompt=prompt):
                        directive = hook(user_message=prompt)["context"]
                        self.assertEqual(
                            "missing-output-shape" in self.mod.analyze_prompt_gaps(prompt),
                            case["missing_shape"],
                        )
                        self.assertEqual("use answer-first plain English structure" in directive, case["missing_shape"])
                        self.assertIn("the requested output format permits it", directive)
                        self.assertNotIn(prompt, directive)

    def test_last_enhanced_json_120s_bypass(self) -> None:
        complex_prompt = next(c["prompt"] for c in self.cases if c["id"] == "C01")
        sha_16 = hashlib.sha256(complex_prompt.strip().encode("utf-8")).hexdigest()[:16]

        with tempfile.TemporaryDirectory(prefix="hermes-pp-enh-") as tmp_home:
            marker = Path(tmp_home) / "plugin-data" / "prompt-enhancer" / "last_enhanced.json"
            marker.parent.mkdir(parents=True, exist_ok=True)

            # 1. Fresh marker (<120s) suppresses trigger via HERMES_HOME
            marker.write_text(json.dumps({"sha256_16": sha_16, "ts": time.time()}), encoding="utf-8")
            with mock.patch.dict(os.environ, {"HERMES_HOME": tmp_home}):
                gate_fresh = self.mod.evaluate_gate(complex_prompt)
                self.assertFalse(gate_fresh["trigger"])
                self.assertEqual(gate_fresh["reason"], "skip:recently_enhanced")
                self.assertIsNone(
                    self.mod.prompt_perfector_hook(session_id="s-enh", user_message=complex_prompt)
                )

                # Non-matching prompt is unaffected
                c02_prompt = next(c["prompt"] for c in self.cases if c["id"] == "C02")
                self.assertTrue(self.mod.evaluate_gate(c02_prompt)["trigger"])

            # 2. Expired marker (>120s) no longer suppresses
            marker.write_text(json.dumps({"sha256_16": sha_16, "ts": time.time() - 125.0}), encoding="utf-8")
            with mock.patch.dict(os.environ, {"HERMES_HOME": tmp_home}):
                gate_expired = self.mod.evaluate_gate(complex_prompt)
                self.assertTrue(gate_expired["trigger"])
                self.assertEqual(gate_expired["reason"], "trigger:complex")

            # 3. Direct meta.recent_enhanced_hash override also bypasses
            gate_meta = self.mod.evaluate_gate(complex_prompt, {"recent_enhanced_hash": sha_16})
            self.assertFalse(gate_meta["trigger"])
            self.assertEqual(gate_meta["reason"], "skip:recently_enhanced")


if __name__ == "__main__":
    unittest.main()
