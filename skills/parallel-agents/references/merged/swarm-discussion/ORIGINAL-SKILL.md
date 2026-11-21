---
name: swarm-discussion
description: Launches a panel of independent expert subagents that deliberate on complex architectural, clinical, or design trade-offs to reach a balanced, well-reasoned consensus. Use when facing ambiguous decisions with competing priorities.
---

# Swarm Discussion Skill

The `swarm-discussion` skill convenes a multi-perspective deliberation between specialized subagents to resolve difficult architectural dilemmas, UX choices, or safety trade-offs.

## When to Use
- Choosing between fundamental technical architectures (e.g., client-side cache vs. server state vs. edge streaming).
- Balancing clinical safety standards against user ergonomics or performance.
- Resolving disputed pull request feedback or refactoring plans.

## Deliberation Process

### Round 1: Independent Position Papers
The orchestrator dispatches 2–4 domain experts concurrently (e.g., Clinical Safety Expert, Lead Performance Architect, Developer Experience Advocate).
- Each subagent independently analyzes the problem and writes a concise position covering:
  - Proposed choice.
  - Anticipated benefits.
  - Primary risks and second-order failure modes.

### Round 2: Adversarial Rebuttal & Critique
- The orchestrator shares the summarized positions across the panel using `send_message`.
- Each expert provides targeted critiques of competing proposals, identifying unstated assumptions or blind spots.

### Round 3: Consensus & Recommendation Synthesis
The orchestrator synthesizes the discussion:
1. Identifies unanimous areas of agreement.
2. Formulates the single winning recommendation and justifies why it outweighs alternatives.
3. Outlines the concrete mitigation plan for the trade-offs identified during deliberation.
