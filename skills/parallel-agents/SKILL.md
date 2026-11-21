---
name: parallel-agents
description: Orchestrates concurrent execution of independent subagents across isolated workspaces. Use when multiple decoupled tasks can run simultaneously when delegation is permitted and reduces total work.
---

# Parallel Agents Skill

The `parallel-agents` skill provides a bounded procedure for running multiple subagents concurrently. It prevents context bloat (context rot), uses project-required workspace isolation, and synchronizes outputs.

## Host contract and bounded dispatch

Work directly for small or coupled tasks. Delegate only independent work when current host/project instructions permit it. A dispatched subagent must not delegate recursively. Required independent review remains required, using the supported inline or host route if delegation is unavailable; report a real blocker rather than inventing a tool.

Inspect the actual exposed tool schema before calling. Names and parameters in historical references are examples, never tool authority. Do not assume `invoke_subagent`, `agent_type`, workspace flags or configuration keys exist. Do not invent `default_subagent_model` or `default_subagent_reasoning_effort` settings.

For Codex tools that expose `fork_turns`: full-history forks (`all` or omitted) inherit settings and accept no model/reasoning override. Use `none` with explicit bounded context when an authorised override is required and supported. Apply Josh's current Sol-first allocation policy; keep the main chat's chosen model. Unsupported settings or model unavailability are reported, never silently substituted.

Give each agent one bounded goal, owned files/questions, constraints and decisive acceptance evidence. Preserve peer work, required claims and project isolation; one integrator reconciles outputs serially. Do not infer publication, provider or spending authority from delegation.

Use the host's supported completion/message mechanism. Bound waits to the current communication limit (normally no more than 60 seconds between updates); do not busy-poll. Independently inspect returned source and evidence. Run focused integration checks plus required project gates, reusing still-valid evidence rather than demanding a universal full-suite rerun.

Historical merged material is optional reference only. Its workflow, tools, models and nested dispatch cannot override this entry or current host/project policy.

## Merged skills (18 Oct 2026)

These former skills were folded into this one. Their full original instructions, scripts and references are kept under `references/merged/<name>/`; open the one that fits the task.

- `dispatching-parallel-agents`: Use when facing 2+ independent tasks that can be worked on without shared state or sequential dependencies Full original: `references/merged/dispatching-parallel-agents/ORIGINAL-SKILL.md`.
- `parallel-dispatch`: Implements a high-throughput MapReduce fan-out and fan-in workflow across large collections of files, queries, or validation checks. Use for batch audits, large-scale migrations, and multi-file evaluations. Full original: `references/merged/parallel-dispatch/ORIGINAL-SKILL.md`.
- `subagent-driven-development`: Use when executing implementation plans with independent tasks in the current session Full original: `references/merged/subagent-driven-development/ORIGINAL-SKILL.md`.
- `multi-agent-patterns`: Design and implementation reference for standard multi-agent coordination patterns (Supervisor, Network, Router, Handoff, Reflection). Use when structuring multi-agent architectures or deciding the best agent interaction... Full original: `references/merged/multi-agent-patterns/ORIGINAL-SKILL.md`.
- `create-subagents`: Dynamically creates, tools, and dispatches specialized subagent personas at runtime for focused tasks. Use when standard generic subagents lack domain-specific instructions or require tailored tool permissions. Full original: `references/merged/create-subagents/ORIGINAL-SKILL.md`.
- `agent-team-lead`: Acts as a persistent supervisor agent that plans, assigns, monitors, and reconciles work across specialized subagents using a shared task ledger. Use for multi-agent project leadership and roadmap execution. Full original: `references/merged/agent-team-lead/ORIGINAL-SKILL.md`.
- `teamwork-preview`: Launches and organizes an autonomous team of collaborating specialized subagents across a shared project. Use when tackling broad, multi-domain features or large-scale project improvements that benefit from role-based te... Full original: `references/merged/teamwork-preview/ORIGINAL-SKILL.md`.
- `swarm-coordination`: Coordinate multi-agent swarm workflows. Use when working in parallel with other agents, managing shared resources, or orchestrating distributed tasks. Covers conflict prevention, handoffs, and two-tier task tracking (nat... Full original: `references/merged/swarm-coordination/ORIGINAL-SKILL.md`.
- `swarm-orchestration`: Coordinates dynamic multi-agent swarms using hierarchical, mesh, or adaptive topologies. Use for complex, multi-stage workflows requiring inter-agent communication, runtime delegation, and adaptive task redistribution. Full original: `references/merged/swarm-orchestration/ORIGINAL-SKILL.md`.
- `swarm-discussion`: Launches a panel of independent expert subagents that deliberate on complex architectural, clinical, or design trade-offs to reach a balanced, well-reasoned consensus. Use when facing ambiguous decisions with competing p... Full original: `references/merged/swarm-discussion/ORIGINAL-SKILL.md`.
- `swarm-execute`: Execute an implementation plan with parallel worker swarms, quality gates, and native task tracking — a user-invoked Execution Orchestrator workflow. Full original: `references/merged/swarm-execute/ORIGINAL-SKILL.md`.
- `swarm-plan`: Decompose a feature into an actionable implementation plan using parallel worker-explorer swarms — a user-invoked Planning Orchestrator workflow. Full original: `references/merged/swarm-plan/ORIGINAL-SKILL.md`.
- `swarm-research`: Coordinate parallel research workers to investigate a topic deeply and synthesize citation-backed findings — a user-invoked Research Orchestrator workflow. Full original: `references/merged/swarm-research/ORIGINAL-SKILL.md`.
- `swarm-review`: Run an adversarial, multi-perspective code review with root-cause analysis and security focus — a user-invoked Adversarial Reviewer workflow. Full original: `references/merged/swarm-review/ORIGINAL-SKILL.md`.
- `evaluator-optimizer-swarm`: Iterative generator-critic multi-agent loop that continually refines, tests, and hardens code or documentation until all verification criteria pass. Use for tricky algorithms, strict schema outputs, and test suite genera... Full original: `references/merged/evaluator-optimizer-swarm/ORIGINAL-SKILL.md`.
