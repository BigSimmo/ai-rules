---
name: plan
description: Plan safe risk-scoped Database work by inspecting the current change, selecting the smallest local verification ladder, and
---

# Plan

1. Complete the task-start preflight and preserve unrelated work.
2. Run `npm run workflow:flightplan -- --write-evidence`; add `--files pathA,pathB` for proposed paths.
3. Confirm the detected risk classes match behavior, not only filenames.
4. Start with the narrowest local check and widen only when warranted.
5. Never execute anything under `approvalRequired` without explicit confirmation.
6. Report the planned checks, approval gates, evidence path, and residual risk.

## Merged skills (18 Oct 2026)

These former skills were folded into this one. Their full original instructions, scripts and references are kept under `references/merged/<name>/`; open the one that fits the task.

- `create-plan`: Create a concise plan. Use when a user explicitly asks for a plan related to a coding task. Full original: `references/merged/create-plan/ORIGINAL-SKILL.md`.
- `writing-plans`: Use when you have a spec or requirements for a multi-step task, before touching code Full original: `references/merged/writing-plans/ORIGINAL-SKILL.md`.
- `executing-plans`: Use when executing an implementation plan in the current session as the implementer yourself — your human partner chose inline execution, or no subagent tool is available Full original: `references/merged/executing-plans/ORIGINAL-SKILL.md`.
- `planning-with-files`: Persistent file-based planning for multi-step AI-agent work. Keeps task_plan.md, findings.md, and progress.md on disk; lifecycle hooks inject selected project planning context. Automatic recovery reads project planning f... Full original: `references/merged/planning-with-files/ORIGINAL-SKILL.md`.
- `brief-to-tasks`: Break a design brief into an ordered checklist of independently buildable tasks using vertical slices. Saves as a markdown checklist. Use when user wants to break down work, create tasks from a brief, plan implementation... Full original: `references/merged/brief-to-tasks/ORIGINAL-SKILL.md`.
