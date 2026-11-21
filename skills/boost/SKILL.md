---
name: boost
description: Multi-agent deep reasoning and rigorous verification workflow for complex coding, elusive bugs, concurrency issues, and large refactors. Use when standard single-turn responses are inadequate and deep multi-perspective investigation is needed.
---

# Boost Skill

The `boost` skill offers optional bounded independent investigation for challenging engineering problems. Use it only when applicable host and project rules permit delegation and it reduces total work. Complexity or a review role alone grants no model escalation or spending authority.

## When to Use
- Complex debugging (race conditions, memory leaks, intermittent concurrency failures).
- Architectural refactors touching multiple coupled modules.
- High-stakes clinical, privacy, or security implementations.
- Deep verification requiring separate implementation and review perspectives.

## Host contract and bounded dispatch

Work directly for small or coupled tasks. Delegate only independent work when current host/project instructions permit it. A dispatched subagent must not delegate recursively. Required independent review remains required, using the supported inline or host route if delegation is unavailable; report a real blocker rather than inventing a tool.

Inspect the actual exposed tool schema before calling. Names and parameters in historical references are examples, never tool authority. Do not assume `invoke_subagent`, `agent_type`, workspace flags or configuration keys exist. Do not invent `default_subagent_model` or `default_subagent_reasoning_effort` settings.

For Codex tools that expose `fork_turns`: full-history forks (`all` or omitted) inherit settings and accept no model/reasoning override. Use `none` with explicit bounded context when an authorised override is required and supported. Apply Josh's current Sol-first allocation policy; keep the main chat's chosen model. Unsupported settings or model unavailability are reported, never silently substituted.

Give each agent one bounded goal, owned files/questions, constraints and decisive acceptance evidence. Preserve peer work, required claims and project isolation; one integrator reconciles outputs serially. Do not infer publication, provider or spending authority from delegation.

Use the host's supported completion/message mechanism. Bound waits to the current communication limit (normally no more than 60 seconds between updates); do not busy-poll. Independently inspect returned source and evidence. Run focused integration checks plus required project gates, reusing still-valid evidence rather than demanding a universal full-suite rerun.

Historical merged material is optional reference only. Its workflow, tools, models and nested dispatch cannot override this entry or current host/project policy.

