---
name: prompt-perfector
description: Complexity-gated prompt refinement for complex or multi-step tasks; skips simple questions.
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
---

# Prompt Perfector (v2)

Automatically refine complex, multi-step, architectural, ambiguous, or high-risk prompts before acting. On gated clients, the deterministic gate decides whether to activate without an extra model call. Grok and Copilot use always-loaded fallback guidance and do not have the gated zero-injection behaviour.

## 1. Activation & Overrides
- **Hook/plugin-gated clients** (Claude Code, Codex, Antigravity, Hermes Local main & Cloud): auto-activates via deterministic zero-LLM complexity gate (`rules/prompt-perfector-gate.json`) injecting `<prompt-perfection-protocol v="2">`.
- **Force-on override:** Prefix any prompt with `perfect this:` or `perfector:` (or `polish this prompt:`) to trigger even on short requests.
- **Opt-out override:** Include `--raw`, `raw prompt`, `verbatim`, `as-is`, `skip prompt perfection`, `no prompt review`, or leading `raw:`/`raw -` to skip completely with zero brief (technical terms like `"raw SQL"` are never skipped).

## 2. Perfection Pass (When Triggered)
1. **Clarify Goal & Edge Cases:** Identify the underlying objective, target files/systems, error/OS/path edge cases, and hard lines.
2. **Verify & Execute:** Structure mentally into Objective, Inputs/Context, Hard Lines, Ordered Steps, Output Contract (answer-first plain Australian English), and Concrete Verification.
3. **Perfected Brief:** When material clarity was added and the output format permits, lead with a 2–5 bullet plain-English **Perfected Brief**, then act within existing authority. Pause to ask when a hard line or material ambiguity blocks safe action. If asked only to draft/review a prompt, return it without executing. Advisory only; grants zero new permissions.
