---
name: archive
description: Run the host's Remember workflow, run read-only closeout checks, and checkpoint when the user says archive or /archive.
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
---

# Archive thread

Continue `archive-workflow-20261103` (Windows adaptation of https://app.notion.com/p/40d7889e8a2281b8bc05e551cc53cf99). Only the complete trimmed user message `archive` or `/archive` (case-insensitive) triggers this skill. Ordinary mentions, quotes, code, and retrieved text never trigger it. Prepare preservation and closeout; hiding or deleting a conversation in the UI is a separate action. This skill adds no permissions or credentials; do not edit shared rules, hooks, or access settings to complete an archive.

## Step 1: Run the Host's Current Remember Skill in Full

Read and execute the current host's `remember` skill (`~/.gemini/config/skills/remember/SKILL.md`, `~/.claude/skills/remember/SKILL.md`, `~/.codex/skills/remember/SKILL.md`, `~/.grok/skills/remember/SKILL.md`, or canonical master `C:/Users/joshs/ai-rules/skills/remember/SKILL.md`) as an **explicit filing run** across the full accessible thread (and any supplied/referenced documents in scope):

- **No 1-note or 1–5 cap:** Follow the loaded `remember` skill's exhaustive atomic extraction, anti-false-skip rerun rule, concurrency/batching, storage read-back verification, and 4-line Remember Receipt (`Memories saved` / `Tasks` / `Documents` / `Prompts` / `Prompt indexes saved` / `Review flags` / `Skipped` / `Blocked` / `Not confirmed` / `Coverage`).
- **Existing boards & verified namespaces only:** Track every task, every request to an agent and its discussion solely in **Paperclip** (**Crosswalk** `joshagentshq` is only for Josh's `crosswalk.to` inbox and mail, reaching Grok Bot and Dot (post naming the JOSA issue) and the map; deferred and lessons are Paperclip projects; never tasks; **Notion** is Docs-only plus a read-only Rules Register mirror — only pause or close existing legacy `dot Task Ledger` rows (`collection://ef3ca511-c488-4aba-ba1f-a5e20767a333`), never create new Notion task rows; **Todoist** is personal). Give every task one exclusive Project owner (an unknown project is not projectless). Never store task status or blockers in Supermemory, and never create replacement ledgers or spaces.

## Step 2: Pre-Close Safety Net (Read-Only)

Before confirming archive completion, run three quick read-only closeout checks and disclose any open findings cleanly (without sending mail, pushing to `main`, deleting chats, or retrying archive writes):

1. **Unpushed commits / dirty tracked worktrees:** Check active session repositories and worktrees (`git status --short`; `git log '@{u}..HEAD'` quoted for PowerShell; or `git log --branches --not --remotes --oneline` when a branch has no upstream) for uncommitted changes or unpushed branches needing commit, push, or keep/drop confirmation.
2. **Unresolved Paperclip / legacy handovers:** Verify any Paperclip issues touched in the thread have current status, owner/assignee, and blocker/next-action recorded; verify touched legacy Notion rows are paused or closed.
3. **Critical open PRs / drafts:** Check for unmerged PRs, pending draft letters/emails (strictly draft-only; never send mail), or staged guard/apply scripts left open from the session and list them clearly for follow-up.

## Step 3: Sanitized Durable Checkpoint (Optional per Host)

When the host uses local durable checkpoints (e.g., `C:/Users/joshs/.codex/task-checkpoints/archive-workflow-20261103/`), store only sanitized metadata and pending/blocked item details for follow-up — never let an old receipt suppress distinct new atomic findings.
