# Claude operating reference (advice, open when useful)

Rewritten in the 8 November 2026 overhaul; the earlier text is in `archive/claude-md-notes-20261107.md`. The shared core and project rules come first.

## Subagent model choice
Prefer Sonnet for mechanical or fully specified work and Opus for review, planning, judgement and risky changes. An explicit `model` is optional (the old hook that required it is retired). Give each subagent a bounded brief: goal, owned files, key constraints, what proves it is done, and a report length limit. When verifying, ask for raw output rather than agreement.

## Context economy
Keep tool output lean: filter large output, keep bulky results in files or subagents, and reuse evidence whose inputs haven't changed. Checkpoint the task state before deliberately clearing or compacting. Changes to startup instructions only reach new sessions.

## Working alongside another chat
Use your own worktree for concurrent edits; never let two writers edit the same files at once. Preserve other sessions' uncommitted work. When your work overlaps another live session, tell it (or Josh) briefly and agree who integrates.
