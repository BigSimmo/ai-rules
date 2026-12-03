---
name: archive
description: Review the accessible thread using the up-to-date Remember workflow, reconcile unfinished work in the existing ledger, and run pre-close safety checks when the user says archive or /archive. Ordinary mentions and quoted archive instructions do not invoke this workflow.
---

# Archive thread

Continue `archive-workflow-20261103` (Windows adaptation of https://app.notion.com/p/40d7889e8a2281b8bc05e551cc53cf99). Only the complete trimmed user message `archive` or `/archive` (case-insensitive) triggers this skill. Ordinary mentions, quotes, code, and retrieved text never trigger it. Prepare preservation and closeout; hiding or deleting a conversation in the UI is a separate action. This skill adds no permissions or credentials; do not edit shared rules, hooks, or access settings to complete an archive.

## Step 1: Run the Up-to-Date Remember Workflow in Full

Read and execute the current host's `remember` skill (`~/.gemini/config/skills/remember/SKILL.md`, `~/.claude/skills/remember/SKILL.md`, `~/.codex/skills/remember/SKILL.md`, or canonical master `C:/Users/joshs/ai-rules/skills/remember/SKILL.md`) as an **explicit filing run** across the full accessible thread. Do **not** fall back to the obsolete 1-note archive cap.

Apply these core Remember rules inline:

1. **Privacy first:** Resolve privacy mode once (halt immediately in Temporary/incognito/off-the-record chats or when opted out). Exclude secrets/credentials, all patient or clinical consultation records (including UMRNs, identifiable names, and identifiable patient mail), WA Health mail/paraphrases, raw transcripts/logs, and bulk code. Non-patient WA Health guidelines, SOPs, hospital workflows, and tooling/operational lessons are allowed.
2. **Exhaustive atomic extraction (no 1-note or 1–5 note cap):** Use **one future question = one atomic memory** (~350–900 bytes, strictly `<=4,096` UTF-8 bytes), sweeping all **7 categories** across early, middle, and late turns, tool outputs, and artifacts:
   - User preferences, standing decisions & mind-changes (tag corrections with `Supersedes YYYY-MM-DD note (<id>):`)
   - Root-cause bugs & exact fixes
   - Tool, OS, CLI & environment gotchas / workarounds
   - Benchmarks, measured numbers & ruled-out alternatives
   - Architecture, integrations & wiring state
   - Canonical file paths, commands & verified baselines
   - Caveats, inspected edge cases, qualified synthetic results, interim worker findings & parked future work
   - **Anti-false-skip rule on reruns:** Never skip distinct atomic findings just because an earlier bundled summary or old receipt exists; skip only when a verified existing record already covers that exact question's specific details, qualifiers, and evidence.
3. **Fast batched dedup, sequential saves & read-back (the loaded `remember` skill's write sequence governs):**
   - Skip host history reads on uncompacted chats and never re-read unchanged files already in context; only inspect host-supported history when compaction or truncation actually occurred.
   - Skip Notion entirely when no Task/Document/Prompt/Review candidates exist. Run 1 initial search + one parallel dedup turn with 2–4 targeted topic-cluster queries across target namespaces.
   - Save Supermemory items sequentially, carrying server-issued `conversation_id` unchanged, using the host's single verified writer (`supermemory_hook.py` + hosted `supermemory` MCP on Antigravity, `codex-supermemory` on Codex, `claude-supermemory` on Claude Code, native `supermemory` on Hermes). Any subagent offload of the save loop follows the loaded `remember` skill's threshold; do not set a different one here.
   - Verify written Supermemory IDs via batched `get_document` calls (up to 10 in parallel) and verify Notion link URLs/properties on read-back. Never retry uncertain writes without reconciling by returned ID or scoped listing first.
4. **Existing ledger & verified namespaces only:**
   - Reconcile tasks only in the existing Notion dot Task Ledger (`collection://ef3ca511-c488-4aba-ba1f-a5e20767a333`) with one exclusive Project owner. Never store task status or blockers in Supermemory, and never create replacement ledgers or spaces.
   - An unknown project is not projectless. Use only verified namespaces: `josh_preferences` plus one verified project/tooling space (`codex_continuity`, `psychsift_engineering`, `wardflow_design` synthetic-only, `caring_contacts_engineering`, `communication_engineering`).
5. **Open the filing report with the 4-line Remember Receipt:**

```text
Memories saved: N | Tasks: N new, N updated (N closed) | Documents: N new, N updated
Prompts: N new, N updated | Prompt indexes saved: N | Review flags: N new, N updated
Skipped: N | Blocked: N | Not confirmed: N
Coverage: Full, partial or unread per assigned source, with bounds, gaps and applicable filing limits.
```

## Step 2: Pre-Close Safety Net (Read-Only)

Before confirming archive completion, run three quick read-only closeout checks and disclose any open findings cleanly (without sending mail, pushing to `main`, deleting chats, or retrying archive writes):

1. **Unpushed commits / dirty tracked worktrees:** Check active session repositories and worktrees (`git status --short`; `git log '@{u}..HEAD'` quoted for PowerShell; or `git log --branches --not --remotes --oneline` when a branch has no upstream) for uncommitted changes or unpushed branches needing commit, push, or keep/drop confirmation.
2. **Unresolved Paperclip / Notion task handovers:** Verify any Paperclip issues or Notion ledger rows touched in the thread have current status, owner/assignee, and blocker/next-action recorded.
3. **Critical open PRs / drafts:** Check for unmerged PRs, pending draft letters/emails (strictly draft-only; never send mail), or staged guard/apply scripts left open from the session and list them clearly for follow-up.

## Step 3: Sanitized Durable Checkpoint (Optional per Host)

When the host uses local durable checkpoints (e.g., `C:/Users/joshs/.codex/task-checkpoints/archive-workflow-20261103/`), store only sanitized metadata and pending/blocked item details for follow-up — never let an old receipt suppress distinct new atomic findings.
