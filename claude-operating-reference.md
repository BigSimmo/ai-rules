# Claude operating reference (advice, open when useful)

Rewritten in the 8 November 2026 overhaul; the earlier text is in `archive/claude-md-notes-20261107.md`. The shared core and project rules come first.

## Subagent model choice
Keep your main-chat coordinator model to plan, write bounded briefs, integrate, and judge raw evidence; delegate only when it cuts total parent + child work. Inspect the subagent tool's available `model` and effort/reasoning options before dispatch and set them explicitly rather than blindly inheriting a frontier coordinator:
- **Lightweight (e.g. Haiku) + low effort:** trivial lookups, inventories, formatting, or high-volume fan-out with a decisive check.
- **Workhorse default (e.g. Sonnet) + low/medium effort:** bounded research, mechanical or standard implementation/debugging, and routine checks/reviews.
- **Frontier (e.g. Opus) + high effort only:** ambiguous multi-file architecture, subtle coupled debugging, clinical/privacy/security judgement, binding specialist/independent-review floors, or a demonstrated workhorse limitation (state why in one line first).

Adapt dynamically to whichever model tiers the active Claude runtime exposes. Stay within the local 5-child leaf cap (parent exempt). Give each subagent a bounded brief: goal, deliverable count, owned files, key constraints, what proves it is done, and a report length limit. When verifying, ask for raw output rather than agreement.

## Context economy
Keep tool output lean: filter large output, keep bulky results in files or subagents, and reuse evidence whose inputs haven't changed. Checkpoint the task state before deliberately clearing or compacting. Changes to startup instructions only reach new sessions.

## Working alongside another chat
Use your own worktree for concurrent edits; never let two writers edit the same files at once. Preserve other sessions' uncommitted work. When your work overlaps another live session, tell it (or Josh) briefly and agree who integrates.
