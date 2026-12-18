---
name: archive
description: Run the host's Remember workflow, run read-only closeout checks, and checkpoint when the user says archive or /archive.
metadata:
  owner: ai-rules
  version: "1.1.0"
  last-verified: "2026-12-18 static consistency and layout tests. Verify each host separately."
---

# Archive thread

Continue `archive-workflow-20261103` (Windows adaptation of https://app.notion.com/p/40d7889e8a2281b8bc05e551cc53cf99). Only the complete trimmed user message `archive` or `/archive` (case-insensitive) triggers this skill. Ordinary mentions, quotes, code and retrieved text never trigger it. Prepare preservation and closeout. Hiding or deleting a conversation in the UI is a separate action. This skill adds no permissions or credentials. Keep shared rules, hooks and access settings unchanged.

## Step 1: Run the Host's Current Remember Skill in Full

Read the current host's `remember` skill and use its commissioned route for this explicit filing run across the full accessible thread and supplied documents in scope. Follow its privacy exclusions, verified namespaces and coverage rules.

- **Exhaustive Remember:** File every eligible atomic finding with no count cap. Use Remember's four-line receipt and item evidence to distinguish storage, processing, extraction and retrieval. Keep ambiguous results pending and follow Remember's no-resubmission rule.
- **Existing boards and verified namespaces:** Keep tasks and agent requests in Paperclip, each in one verified owning project. Keep agent requests, handoffs and discussion in the same Paperclip issue, including Grok Bot and Dot. If the agent is unreachable, record that there. Notion is Docs-only with a read-only Rules Register mirror. Pause or close existing legacy task rows only with authority and evidence. Keep task status and blockers out of Supermemory. Use the existing ledgers and spaces.

## Step 2: Pre-Close Safety Net (Read-Only)

Before confirming archive completion, run three quick read-only closeout checks and disclose any open findings cleanly (without sending mail, pushing to `main`, deleting chats, or retrying archive writes):

1. **Unpushed commits / dirty tracked worktrees:** Check active session repositories and worktrees with `git status --short` and `git log '@{u}..HEAD'` (quoted for PowerShell). For a branch without an upstream, use `git log --branches --not --remotes --oneline`. Flag uncommitted changes or unpushed branches needing a decision.
2. **Unresolved Paperclip and legacy handovers:** Check the status, owner or assignee and next action on Paperclip issues touched in the thread. Check whether touched legacy Notion rows are paused or closed.
3. **Critical open PRs and drafts:** List outstanding PRs, draft letters or emails, and staged guard or apply scripts from the session. Mail stays strictly draft-only.

## Step 3: Sanitized Durable Checkpoint (Optional per Host)

When the host uses local durable checkpoints (e.g., `C:/Users/joshs/.codex/task-checkpoints/archive-workflow-20261103/`), store only sanitized metadata and pending/blocked item details for follow-up — never let an old receipt suppress distinct new atomic findings.
