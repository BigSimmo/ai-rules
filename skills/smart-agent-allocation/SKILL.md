---
name: smart-agent-allocation
description: Apply the active host's delegation and model policy, isolate writers, and follow applicable review requirements when dispatching subagents.
---

# Smart Agent Allocation Skill

Use the active host's governing instructions and the project's rules when deciding whether and how to delegate.

## Core Rules

1. **Delegate Only When Worthwhile:** Small, direct, or deterministic tasks should be handled directly in the primary session. Delegate only when parallel execution, fresh context, or independent review provides a net benefit.
2. **Single-Writer Boundary:** Exactly one subagent may edit a given file or coupled interface at any time. Parallel subagents editing the same files cause corrupt merges and lost work.
3. **Workspace Isolation:** For parallel or long Git repository work, use a task-owned worktree under `D:\Worktrees` on Windows and follow project safeguards. Use the checkout controls available on the active host. For non-Git work, give each writer explicit file ownership and serialize coupled edits.
4. **Independent Review:** Follow the project's independent-review requirements. Use a review subagent when delegation is permitted and meets those requirements.

## Model Selection

Use the active host's supported model and reasoning options. In Codex, follow [Josh's Codex allocation policy](C:/Users/joshs/ai-rules/codex-subagent-allocation.md) for subagents. In Claude Code, follow the Claude-specific guidance in [Josh's working rules](C:/Users/joshs/ai-rules/working-rules.md).

## Dispatch Checklist
- [ ] Clear objective and non-overlapping file ownership defined.
- [ ] Model and reasoning choices follow the active host and applicable policy.
- [ ] Bounded context provided (no bloated conversational history passed).
- [ ] Decisive verification command specified.

## Merged skills (18 Oct 2026)

Historical copies remain under `references/merged/<name>/`. Use the current policy and supported host controls for model selection.

- `choose-model`: Historical model-selection rubric at `references/merged/choose-model/ORIGINAL-SKILL.md`.
