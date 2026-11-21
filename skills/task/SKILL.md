---
name: task
description: Manage Database task lifecycle transitions safely, including start, status, handoff, landed proof, and cleanup planning. Use when
---

# Task

1. Use the required task-start script before repository changes.
2. Run `npm run workflow:lifecycle -- --phase <status|start|handoff|landed|cleanup> --write-evidence`.
3. Inspect branch, upstream, worktrees, status, and operation markers for the selected phase.
4. Preserve dirty, ambiguous, active, or unmerged work.
5. Keep fetch, push, PR, merge, and provider checks approval-gated.
6. Report the exact state transition proved and any action still requiring confirmation.

## Merged skills (18 Oct 2026)

These former skills were folded into this one. Their full original instructions, scripts and references are kept under `references/merged/<name>/`; open the one that fits the task.

- `ledger`: Sweep the session and repo context for outstanding work and record it in docs/outstanding-issues.md. Use when the user types Full original: `references/merged/ledger/ORIGINAL-SKILL.md`.
- `issues`: Durable cross-session outstanding-work memory. Use when the user types /issues or asks to add/close/update a task. Reads docs/outstanding-issues.md. Full original: `references/merged/issues/ORIGINAL-SKILL.md`.
- `issue-triage`: Triage Linear or Jira backlogs and run bug sweeps via the Composio CLI. Bulk-fetch issues, dedupe, relabel, reassign, and post summaries — all from the shell without clicking through the UI. Full original: `references/merged/issue-triage/ORIGINAL-SKILL.md`.
