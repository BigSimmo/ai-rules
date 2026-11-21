---
name: multi-agent-patterns
description: Design and implementation reference for standard multi-agent coordination patterns (Supervisor, Network, Router, Handoff, Reflection). Use when structuring multi-agent architectures or deciding the best agent interaction model.
---

# Multi-Agent Patterns Skill

The `multi-agent-patterns` skill provides architectural blueprints for structuring multi-agent systems, selecting appropriate communication topologies, and managing context handoffs.

## Pattern Catalog

### 1. Supervisor (Router / Manager) Pattern
- **Structure:** One central orchestrator directs traffic. Leaf agents only report back to the supervisor.
- **When to Use:** Code generation, structured feature development, and CI/CD verification where central accountability is mandatory.
- **Context Handling:** The supervisor extracts and cleans the essence of leaf outputs, preventing context explosion.

### 2. Network (Peer-to-Peer Mesh) Pattern
- **Structure:** Subagents have bidirectional communication lines and can pass questions directly to peers.
- **When to Use:** Multi-perspective brainstorming, complex threat modeling, and exploratory diagnosis.
- **Safety Rule:** Require a designated moderator agent or hop limit to synthesize the final verdict.

### 3. Sequential Pipeline (Relay / Handoff) Pattern
- **Structure:** Agent A -> Agent B -> Agent C. Each agent consumes the output artifact of its predecessor.
- **When to Use:** Strict multistage lifecycles (e.g., Code -> Security Review -> Documentation -> PR Packaging).
- **Handoff Contract:** Every step must yield a concrete, validated artifact before the next agent is spawned.

### 4. Reflection / Evaluator-Optimizer Pattern
- **Structure:** Generator Agent produces a solution; Critic Agent evaluates it against deterministic rubrics and returns actionable critiques; Generator revises.
- **When to Use:** Algorithmic optimization, writing comprehensive test suites, and strict schema compliance.

## Implementation Guidelines
- **Context Hygiene:** Never pass full conversational history to child agents. Pass only the objective, bounded files, and acceptance criteria.
- **Tool Scoping:** Grant child agents only the minimal tools needed for their specific role.
- **Deterministic Gates:** Anchor agent conclusions in executable test results, compiler checks, or linters rather than verbal confidence.
