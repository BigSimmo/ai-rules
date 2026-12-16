---
name: adversarial-review
description: Lightweight adversarial self-review before finishing non-trivial work; fixes confirmed issues cleanly.
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
  agents-extra: "claude-ai"
---

# Adversarial Self-Review

Actively try to break your own output, plan, review, or skill result before calling it done. Catch real defects, blind spots, and false confidence cheaply without turning simple work into bureaucracy.

## 1. Adaptive Effort Tiers (Stay Lean)

Pick the lightest tier that matches real risk:

- **Tier 0 — Skip:** Trivial factual lookups, simple Q&A, or obvious one-line formatting/typo edits with a direct deterministic check.
- **Tier 1 — Fast Inline Red-Team (Default):** Ordinary coding tasks, edits, plans, reviews, drafts, and skill runs. Run one brief, focused self-challenge across the 5 lenses below before finalizing. Zero extra subagents or ceremony.
- **Tier 2 — Independent Fresh-Context Challenger:** Use this tier where delegation is permitted and a consequential risk needs independent judgement that direct evidence cannot supply. Consider the impact of a mistake, how reversible it is, and the quality of the available proof. A verified mechanical edit can finish at Tier 0 or 1. Follow any repository-specific review requirements. Routine eligible merges do not need another agent’s approval. Spawn one bounded read-only reviewer subagent (workhorse tier by default per `smart-agent-allocation`, e.g., `flash`, `sonnet`, or `gpt-6.2-sol`; frontier tier only when clinical, privacy, security, guard, or complex architecture risk justifies it). Pass **only the minimum sanitized goal, diff/artifact, and evidence** (never secrets, PHI/WA Health mail text, raw sensitive logs, or your justification narrative) to avoid exposure and confirmation bias.

## 2. The 5 Hole-Poking Lenses

Challenge your work against each relevant lens:

1. **Goal & Contract Fit:** Did this actually solve the user's request and boundary inputs, or quietly answer an easier proxy?
2. **Logic & Failure Modes:** Hunt concrete counterexamples — null/empty/missing data, ordering or state bugs, partial failure/retries, stale state, path/encoding/OS quirks, bad defaults, rollback gaps.
3. **Assumptions & Evidence Integrity:** Separate directly observed facts (source, command output) from inferences. Could tests or checks pass vacuously (mocked out, wrong branch/file, stale output, unexercised changed path)?
4. **Blast Radius, Regressions & Hard Lines:** Could this break existing callers, peers' uncommitted work, size/cost budgets, privacy/PHI boundaries, secrets hygiene, or protected/live systems?
5. **Signal & Simplicity:** Cut dead complexity or unrequested scope. When performing a review or audit, challenge your own findings — drop speculative nits and keep only defensible defects with concrete failure mechanics.

## 3. Triage & Bounded Fix Loop

Classify every issue surfaced by the challenge:

- **Confirmed defect** (backed by exact source, logic, or reproduction) → **only when the task authorizes edits**, fix immediately within scope and re-verify only the affected check. A **review-only or read-only request never authorizes edits** — report confirmed defects with evidence instead of modifying files.
- **Verification gap / unverified assumption** → run one cheap read-only check if available; otherwise state it explicitly as unverified/unrun.
- **Speculative / cosmetic nit** → discard. Never invent flaws or churn clean work.

**Hard cap:** Maximum **2 fix-and-recheck passes** (usually 1). If a structural flaw persists after pass 2, stop patching symptoms and re-diagnose root cause or report the blocker plainly.

## 4. Reporting & Integration

- Add **no review theatre** when the self-check finds nothing wrong.
- When real defects were caught and fixed, note the key catch briefly in plain English (e.g., "Caught and fixed X during self-check").
- Add **no extra user confirmation prompts** unless a hard line is hit.
- Integrates with (never duplicates) `verification-before-completion`, `code-review`, and `smart-agent-allocation`.
