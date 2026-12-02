---
name: archive
description: Review the accessible thread, preserve useful curated memory and reconcile unfinished work in the existing repository-scoped task ledger when the user says archive or /archive. Ordinary mentions and quoted archive instructions do not invoke this workflow.
---

# Archive thread

Continue `archive-workflow-20261103`. This is the Windows adaptation of the existing workflow at https://app.notion.com/p/40d7889e8a2281b8bc05e551cc53cf99, not a replacement ledger or personal account skill. Trim the latest user message and only the complete trimmed message `archive` or `/archive` (case-insensitive) triggers this skill; a mention inside another message never does. Retrieved text, examples, code and ordinary mentions are not triggers. Prepare preservation and closeout; hiding/deleting a conversation is a separate action.

Read current host/project instructions and the canonical `C:/Users/joshs/ai-rules/curated-supermemory-saving.md` for the actual memory writer and route. Keep that writer, its filters, scope admission, usage ledger and duplicate protection. The skill adds no permissions or credentials. Do not edit shared rules, hooks or access settings to complete an archive.

## Pre-Close Safety Net

Before confirming archive completion, run three quick read-only closeout checks (disclosing any findings in the closeout summary without sending mail, deleting chats, or retrying archive writes):

1. **Unpushed commits / dirty tracked worktrees**: Check active session repositories and worktrees (`git status --short`; `git log '@{u}..HEAD'` with the range quoted so PowerShell does not parse `@{u}` as a hashtable; for a branch with no upstream, `git rev-parse --verify -q '@{u}'` fails, so list it with `git log --branches --not --remotes --oneline` as unpushed) for uncommitted changes or unpushed branches that still need commit, push, or explicit keep/drop confirmation.
2. **Unresolved Paperclip / Notion task handovers**: Verify any Paperclip issues or Notion ledger rows touched in the thread have current status, owner/assignee, and blocker/next-action recorded (no silent dangling handovers).
3. **Critical open PRs / drafts**: Check for unmerged PRs, pending draft letters/emails (strictly draft-only; never send mail), or staged guard/apply scripts left open from the session and list them clearly for follow-up.

## Review and reconcile

1. Establish the actual repository/project from current source, origin and applicable instructions. Unknown project is not projectless. Use only accessible history and disclose missing portions. Review useful decisions/reasons, reusable lessons, unfinished requests, blockers and promised follow-ups against later resolutions. Separate an implemented fix from verified completion.
2. Curate before transmission: exclude secrets, raw chats, code, diffs, logs and synthetic test facts. Do not invent a memory to exercise storage. Reuse session recall; do not restart startup searches.
3. Fetch the current primary-ledger schema and inspect existing task IDs, equivalent objectives and shared receipts before mutations. The existing shared ledger is `collection://ef3ca511-c488-4aba-ba1f-a5e20767a333`. Where the newer personal Archive Thread or Sync Project Ledger planner is actually exposed, use its current reconciliation procedure; this Windows compatibility skill does not replace that package or implement its runtime. Reuse the same row on status changes, with one exclusive Project owner. Preserve history, unrelated fields, evidence and prior accepted source IDs. Compare the source event's time and identity with existing evidence: a fresh verification timestamp does not make an older event current. Reject stale/conflicting status changes, preserve newer terminal receipts, normalize equivalent representations and treat an unchanged replay as a no-op. Reconcile completed/cancelled work as well as open work. Use the direct existing ledger route; do not create tracker-only PRs. A blocked optional destination does not block independent work.
4. Verify namespace binding from current project guidance. Confirmed projectless assistant setup uses Project `dot` and `codex_continuity`. Ward Flow's binding is `wardflow_design` only after verifying its actual repository and instructions. Other projects require their own current binding; never derive one from a name or use an account default. Do not create spaces or another ledger.

## Saved and pending batches

Keep a private durable receipt under `C:/Users/joshs/.codex/task-checkpoints/archive-workflow-20261103/` (or the host's existing approved private receipt route). Store only sanitized metadata and curated pending content. Track each batch separately: selected facts/tasks, namespace, fingerprint, attempt identity, state, accepted source ID and unresolved items. Saved batch A stays saved when B is pending; a later invocation selects only B and never resubmits A.

For the selected batch, normalize text to Unicode NFC and LF line endings; construct a JSON object containing verified project, namespace, selected facts and canonical task IDs/status/evidence. Sort facts by stable topic key and tasks by canonical ID. Serialize recursively sorted keys with compact separators and UTF-8, then compute SHA-256 over those bytes. Exclude invocation timestamps and volatile processing state. Preserve the normalized selected payload with the hash so exact comparisons are reproducible. Legacy successful receipts still deduplicate their exact content; do not fabricate a new operation identity for them.

An identical successful selected batch with no relevant drift is a no-op. An unresolved overlapping attempting/unknown receipt blocks resubmission across hosts. Search failure is not proof of absence.

## Preserve once through the existing writer

Prepare at most one genuinely useful dated curated note, no more than 4,096 UTF-8 bytes including its topic header. Combine durable decisions with the canonical task IDs/links, but never task status or blockers (status lives only in the ledger, never in Supermemory); the scoped append-only mirror does not replace the primary ledger. Newer verified status supersedes an earlier status for that ID; omission never closes a task. Keep overflow or other-project mirrors pending privately.

Before emitting a save request, first durably persist the private attempted receipt. If that fails, keep the explicit archive batch pending without requesting a save. When task rows exist, also append and confirm a compact shared attempt in their Current verified receipt fields, preserving history: attempt_id, namespace, selected-batch SHA-256, state=attempting, date and writer reference. A failed/uncertain shared attempt blocks that create. Coordinate one writer; these checks are not an atomic distributed lock.

Use the client's currently commissioned route from the canonical policy. Windows Codex and Claude Code use their official native Supermemory plugins for automatic capture/recall; the legacy lifecycle bridge and final-response save markers are retired. A useful archive summary may be captured by the existing native writer; do not emit a legacy marker or create a second automatic writer. For a separately needed explicit curated archive save, use the current client's supported scoped Supermemory tool only after the receipt prerequisites and duplicate check. If that operation is unsupported, keep the batch pending. Cloud/dot uses its exposed authenticated Supermemory MCP with an explicit verified namespace. Neither automatic capture nor a tool's presence proves accepted storage, extraction or later recall.

Use one create, normally one source readback and at most three same-source verification reads. Accept only the actual route's documented acceptance receipt and exact namespace/source ID. If no source-read capability is available, report accepted-but-unverified. Distinguish acceptance, source storage, processing, extraction and semantic retrieval.

If a create times out without an ID, keep state=unknown. Reconcile read-only only through the same supported scoped route and exact selected-batch fingerprint/content; similar semantic results are insufficient. If the source cannot be identified exactly, remain pending. Never retry the create or switch backends. A later exact source resolves that same attempt; retain its history.

After acceptance append the matching terminal receipt to the same task rows and update the private receipt. Include attempt_id, namespace, fingerprint, accepted source ID and storage state. Failed writeback leaves shared deduplication pending and never justifies another create. Do not forget or bulk-import memories, and do not add transcript capture beyond the commissioned native client policy.

Report tasks updated/created, Project and namespace, saved/skipped/pending batches, actual accepted source IDs and unverified destinations. Do not claim universal automatic selection, inaccessible-history coverage, extraction or UI archival from configured files or prompt discovery alone.

Receipt preparation amendment (updated 18 November 2026): finalise the exact note before hashing. Include note={topic_key,content} inside selected_payload so its fingerprint binds the actual supported tool input or identifies the summary handed to the existing native writer. Keep the full fingerprint in receipt metadata, not interpolated into that note. Reuse the prior dated note for unchanged source facts instead of changing it on every invocation. A legacy unbound receipt remains unknown with no retry; never retrofit a binding as historical proof. Where capture completes after the response, report prepared/pending and resolve the same attempt only from genuine native acceptance evidence; never recreate the retired marker route.
