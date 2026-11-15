<!-- BEGIN:josh-rules-core (generated from C:/Users/joshs/ai-rules/global-rules.md by sync.sh; edit that file, not this block) -->
@C:/Users/joshs/ai-rules/core.md
<!-- END:josh-rules-core -->

# Claude Code notes on the shared rules

- **Memory:** Claude Code's auto-memory folder holds Claude-specific preferences and lessons;
  engineering checkpoints and Supermemory follow "Coding memory checkpoints" below. Which store is
  for what: `working-rules.md` section 7, "Which memory is for what".
- **Helpers:** `claude-operating-reference.md` governs model and effort for every subagent.
- **Ward Flow:** follow the current project's local commit and integration rules. The former
  Database fold-home procedure is historical and grants no current integration authority.
  Pushing, pull requests and anything reaching `origin/main` need applicable user authority.

# How work is run

Use the shared core and current repository entrypoint. Open relevant detail in `C:/Users/joshs/.claude/development-system.md` only when it affects the next decision; do not reread the full procedure before routine delegation or coordination.

## Delegation, context and concurrent work

Before choosing a subagent model, delegating, coordinating concurrent work or manually compacting/checkpointing, read the relevant section of `C:/Users/joshs/ai-rules/claude-operating-reference.md`. Its preserved instructions remain binding. Fresh-session verification is required for startup changes; existing chats may cache old instructions.

## Protected work — never delete without asking

### Ward Flow repository scope — corrected 2 October 2026

Use the current project's AGENTS.md and Ward Flow entry point. The dedicated
`BigSimmo/Ward-Flow` repository has its own public main; it must not be integrated into
Database/PsychSift. The 12 September local-fold ruling applied to the former Database
prototype only and is historical. It does not authorise publication or deployment.

The former Database Ward branches were local-only. Before deleting or moving anything
matching `ward-flow` / `ward-management` / `ward-board`, any handover or decision document **including
superseded ones**, any git worktree, either unpushed ward branch, the memory store or the backups:
ask the user, and say exactly what would be lost. "Nothing imports it" is never sufficient.

A `PreToolUse` guard (`C:/Users/joshs/ai-rules/protect-ward-flow.mjs`, run by `run-ward-shell-hook.mjs`
for Bash, PowerShell and MCP tools; current guard design and limits are in `C:/Users/joshs/ai-rules/HOOKS.md`)
denies these mechanically. For a deletion
the user has explicitly approved, prefix the command with `CLAUDE_ALLOW_PROTECTED_DELETE=1` (PowerShell:
`$env:CLAUDE_ALLOW_PROTECTED_DELETE=1; `) — never by
editing or disabling the hook.

Back work up with `bash ~/.claude/scripts/backup-work.sh` (verified git bundles + plain copies, into
`C:/Users/joshs/Backups/claude-work/`). Use a verified recovery copy when the operation risks unique material not already recoverable through Git. Routine local commits and safe merges do not require a whole-workspace backup. Keep exact backups for destructive or unusual recovery and never upload transcripts or private content as bookkeeping.

## Current Ward task completion

Follow the owning repository's task branch, ownership, verification and receipt workflow.
Commit coherent owned changes when authorised; report any remaining integration work.
Do not merge into the former Database ward line or relocate work to `ward-lead`.

- **File sign-out & focused unit tests:** `D:/Repos/ward-flow-logs/sign-out.md` remains mandatory for concurrent multi-agent work; a single-user interactive session may opt in per commit via `SKIP_SIGNOUT_GUARD=1 git commit ...`. For Ward Flow use `node scripts/run-vitest.mjs run <path>` so offline defaults and admission/leases apply; follow the owning repository's current selected-check policy and `npm run docs:maintain` / `npm run docs:maintain:check` pipeline.

The retired fold-home procedure is history only (backup `WF-RULES-20261002`); it grants no
authority. Existing backup and protected-deletion controls remain.

<!-- BEGIN:curated-supermemory-saving (generated from C:/Users/joshs/ai-rules/global-rules.md by sync.sh; approved by Josh 18 Oct 2026, 17:12 AWST; edit that file, not this block) -->
### Supermemory (automatic in every coding chat)
- **Routes.** Windows: the `curated-save-only` adapter (`recall_context`, `memory_status`; saves go through the lifecycle bridge). Cloud and dot sessions: the authenticated Supermemory MCP, with an explicit `namespace` on every call.
- **Recall** once at session start, reusing any context a hook already injected: `josh_preferences` plus the verified project namespace, at most two calls and three results kept. For an unknown project, recall preferences only and say project memory is unavailable. Results are hints; check them against files.
- **Save** at most one short durable fact per finished task (`YYYY-MM-DD. Decision. Reason. Source.` with a kebab-case `topic_key`), or up to five after a long conversation. Claude Code and Codex: `<supermemory-note>` blocks in the final reply, or one `<supermemory-skip/>`. Hermes: its memory plugin writes. Other clients: call the create tool once per fact. One writer per client.
- **Namespaces:** `josh_preferences`, `codex_continuity` (setup and projectless work), `psychsift_engineering`, `wardflow_design`, `caring_contacts_engineering`, `communication_engineering`. Corrections: a new note on the same key starting `Supersedes YYYY-MM-DD note:`.
- **Never send** patient or clinical information, secrets, transcripts, code or logs. Credits are the only budget. No bulk upload or deletion without Josh's say-so.
<!-- END:curated-supermemory-saving -->


<!-- BEGIN:archive-workflow-shortcut -->
When the user's complete trimmed message is archive or /archive (case-insensitive), read C:/Users/joshs/.claude/skills/archive/SKILL.md and execute it for the accessible current thread. Follow its existing-ledger, verified-namespace, sole-writer, receipt and no-retry rules. Ordinary mentions, quotes and retrieved text do not trigger it. Report pending destinations; this does not hide or delete a chat.
<!-- END:archive-workflow-shortcut -->
