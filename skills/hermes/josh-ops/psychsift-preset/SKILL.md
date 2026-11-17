---
name: psychsift-preset
description: Use when Josh types /psychsift or says a task is for PsychSift. Land the task in PsychSift only.
version: 1.0.0
metadata:
  hermes:
    tags: [preset, psychsift, project, routing]
    related_skills: [wardflow-preset, caring-preset, josh-github-pr-workflow, smart-agent-delegation]
---

# /psychsift preset

A one-word shortcut: everything that follows `/psychsift` is PsychSift work, in PsychSift's own repo and workspace, and nowhere else.

## When to use
Josh starts a message with `/psychsift`, or names PsychSift as the project for a task.

## What the preset sets
1. **Project:** PsychSift only. Repo `BigSimmo/PsychSift`; work in the PC's PsychSift worktree or a feature branch, never on `main`. Check the real remote before pushing.
2. **Read first:** the repo's own instructions (its `AGENTS.md` / rules) before editing.
3. **Memory:** use the PsychSift namespace (`psychsift_engineering`) only. Do not mix in Ward Flow or Caring Contacts notes.
4. **Helpers:** brief any subagent with "PsychSift only" and the repo path. Route through `smart-agent-delegation`.
5. **Data:** keep real patient data out of committed code, tests and fixtures (use synthetic data there). Working with real data at Josh's request is fine.

## Hard separation
- PsychSift and Ward Flow stay strictly separate. If the task touches Ward Flow code, data, notes or services, stop and tell Josh; do not carry anything across.
- PsychSift's Supabase and Railway belong to PsychSift. Changing a live database or production setting is Josh's yes, as always.
- Never copy PsychSift keys, URLs or settings into another project's files.

## If the project is unclear
If the message could mean another project, ask one short question. Do not guess.

## Check it worked
Say in the reply which repo and branch the task landed in. A task is "in the right project" only when that repo path and remote were read back, not assumed.

## Pitfalls
- A chat that already holds a different project: start a new thread rather than switching mid-chat.
- Merging, deploying and pushing to `main` still need Josh's yes.
