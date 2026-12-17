---
name: wardflow-preset
description: Use when Josh types /wardflow or says a task is for Ward Flow. Land the task in Ward Flow only, synthetic data only.
version: 1.0.0
metadata:
  hermes:
    tags: [preset, ward-flow, project, routing]
    related_skills: [psychsift-preset, caring-preset, ward-flow-dev-loop, josh-github-pr-workflow]
---

# /wardflow preset

A one-word shortcut: everything that follows `/wardflow` is Ward Flow work, in Ward Flow's own repo and workspace, and nowhere else.

## When to use
Josh starts a message with `/wardflow`, or names Ward Flow as the project for a task.

## What the preset sets
1. **Project:** Ward Flow only. Repo `BigSimmo/Ward-Flow` (local `D:/Repos/Ward-Flow`); work in a worktree or feature branch, never on `main`. Check the real remote before pushing.
2. **Read first:** `D:/Repos/Ward-Flow/AGENTS.md`. Run tests as that file says (`node scripts/run-vitest.mjs run <path>`). Follow `ward-flow-dev-loop` for the edit and test cycle.
3. **Memory:** the Ward Flow namespace (`wardflow_design`) only.
4. **Helpers:** brief any subagent with "Ward Flow only, synthetic data only" and the repo path.

## Hard lines for this preset
- **Synthetic data only.** No real patient information, ever, in code, tests, prompts, logs or notes.
- **Never touch PsychSift's Supabase or Railway.** Ward Flow has its own services. If a command, connection string or project name looks like PsychSift's, stop and tell Josh.
- PsychSift and Ward Flow stay strictly separate: no shared keys, files, branches or memory notes.
- Changing a live database, deploying or pushing to `main` needs Josh's approval. Follow the repository’s rules for eligible routine merges once required checks pass and review threads are resolved.

## If the project is unclear
Ask one short question. Do not guess.

## Check it worked
State in the reply which repo and branch the task landed in, read back from the repo itself.

## Pitfalls
- Copying a fix from PsychSift: describe the idea in words and rebuild it in Ward Flow; do not paste files across.
- A chat already tied to another project: open a new thread.
