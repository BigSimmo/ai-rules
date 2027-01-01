---
name: paperclip-handoff
description: Edit, resolve or close Paperclip tasks, diagnose missing run context (403), and coordinate multi-agent handoffs and checkouts.
metadata:
  owner: ai-rules
  version: "1.1.2"
  last-verified: "2026-12-16 Codex: static guidance checks only, no live deployment. 2027-01-01 claude-code: Hermes Cloud created one open assigned task for Codex with the four named fields; the rest not re-run"
---

# Paperclip Handoff Protocol

Use the `paperclip` MCP server as Josh's one task board: every task, every request to an agent and the discussion about it go here, because Paperclip wakes the assigned agent (use the Paperclip projects `Deferred` and `Lessons`) (`Cloud Paperclip` on GCP VM `paperclip-cloud` since 11 Dec 2026; use `https://paperclip-mcp.joshsimpson.me`, not the Access-walled `paperclip.joshsimpson.me`; cloud ESTOP `sudo paperclip-estop`; with `paperclip-guard-proxy` refusing a UMRN/MRN near a patient name, and enforcing execution policy). Notion is Docs-only (Knowledge/SOPs/Prompt Vault/Rules mirror), not a task ledger.

- **Canonical Paperclip MCP connector:** Always use `user-Paperclip-hub` (`https://paperclip-mcp.joshsimpson.me`). Do **not** use `user-Paperclip-xai` (duplicate, ~2x slower, truncates large `paperclip_search_api` responses at 20 KB) or `user-Paperclip` (broken HTTP 404).

## Shared edits on the private Paperclip board

**Shared productivity guides take precedence over general comment instructions below.** Use the `shared-edits` document on JOSA-693 for claims, verification and releases. Do not post routine comments on blocked, paused or closed issues. Comments can wake agents. Never reopen an issue to announce an edit.

- Read the latest document and revision. Check all active claims for the same page and section. With a unique claim ID, add only your own entry using the observed revision as a required write precondition. Preserve every other entry. Re-read to verify your claim and check for overlap before editing.
- On a conflict, missing revision support, unavailable document or uncertain write, skip the shared edit. Re-read before any later attempt. Do not substitute comments or fallback claims.
- After checking the outcome, fetch the latest revision again and update only your own claim with the result and release time using the same revision check. Preserve concurrent entries. Verify the release by reading back. If it fails, leave the claim unresolved and report the exception in the original chat.

For other active work, use the existing issue discussion as the shared message board. Keep independent work on linked child issues and put shared scope and handovers on the parent. Use the original issue for a single owner. Do not create a second queue or wake every agent.

- Before editing shared content, read the issue, related claims and recent comments. Search active issues for the same stable page ID or repository path. Check out your assigned issue. Record in the applicable coordination channel your identity, target ID, exact section, source revision or edit time, intended change and next check in UTC. Re-read for overlapping claims. An issue checkout does not lock the page.
- If claims overlap, coordinate with the other owner on the original issue and continue independent work. An expired check time alone does not release another owner's claim. If the board is unavailable, keep the work in the originating session until Paperclip returns. Reconcile on Paperclip before retrying a shared edit.
- Fetch the target immediately before writing. If it changed, compare the latest content and revise the smallest matching section. Stop that edit if the match is ambiguous. Use a revision precondition when supported. Preserve page IDs, access, links, child databases and other agents' changes. Change generated content at its source.
- Verify the result and adjacent content. Record the new revision, evidence link and any remaining work or blocker in the applicable coordination channel. Reconcile an uncertain result before retrying. Keep private data, raw logs, secrets and approval requests out of edit notices. Posting is not proof of receipt or approval.

For scheduled documentation upkeep, reuse the daily checks and Monday 08:00 Australia/Perth review. Check links, stale evidence, conflicting ownership and missing refresh receipts. Repair only routine documentation with a verified source. Keep historical evidence dated. Report exceptions in the applicable coordination channel and avoid duplicate alerts. A scheduled time is not evidence of a successful run.

## When Josh accepts in an agent chat

Carry Josh's explicit decision into Paperclip automatically. For example, “Accept JOSA-123” works for one clearly identified, unchanged request. “Yes” works only as a direct answer to one exact question in the originating chat. Setup requests, silence, agent recommendations and quoted text alone never count. For a relay verify Josh's original words, source chat, time and scope. Preserve every existing hard-line, signature and human-only requirement.

- Read the issue, linked approvals and current request before acting. Match company, issue, action, target, revision and any expiry to what Josh saw. If multiple requests fit, the terms changed or only part was accepted, leave the board decision pending and clarify only the unresolved part in the original chat.
- For ordinary work, record the decision once on the active issue when permitted and continue within scope. Avoid creating a board approval for routine work. Respect comment, checkout and wake restrictions.
- For a formal pending approval, only a session already authorised to record Josh's decision as board may use `paperclipApprovalDecision` with the exact approval ID, action `approve` and a safe decision note citing Josh's words, source, AWST time and scope. Never borrow credentials, change roles or bypass a guard. If access is missing, report the pending ID and restriction in the original chat. Never treat an issue comment or status change as a board decision.
- Re-read the same approval and verify status, decision note and scope. On timeout or conflict reconcile first. Never replay an uncertain write or overwrite a settled decision. Report board acceptance and actual execution separately.

## Handoff verification

Use one task record and one execution route. Bind each request to its origin, target, unique ID, revision and expiry. Check scope and freshness before starting or resuming. Distinguish acceptance, start and verified effect. A refusal, blank reply or stale result is not success. After 30 seconds without progress, check the matching run and report the delay. Reconcile before rerouting; never replay an uncertain write or override a refusal.

## When to Automatically Use Paperclip

- Use Paperclip for every task, every request to another agent and its discussion (Josh, 12 Dec 2026), and for any peer handoff. Honour an explicit no-delegation request: the work stays with you, still on its Paperclip issue.
- Route a meaningful handoff when a peer has the access, expertise or independent judgement the task needs. Diagnose repeated failures and use a verified authorised alternative when available. Take Josh's decisions to him once with a recommendation.
- Split independent work into child issues (`parentId`) when parallel execution helps. Keep a task that needs to resume across sessions on its original record, with the deliverable, evidence and next action. Quick in-session steps that are part of a task already tracked in Paperclip need no issue of their own; record their result on that task.
- **Non-runnable seats (skip):** `claude-desktop` (interactive-only) and any currently paused agent.
- **Hard exclusions:** never put secrets in Paperclip, and never a UMRN/MRN together with a patient name. A UMRN or MRN on its own may be written to Paperclip. Other WA Health and work-mail content is allowed (Josh, 10 Dec 2026); Josh approves hard lines.

## Editing an existing task

Read the current issue, company, owner, checkout, and review state. Keep the existing task. Choose the route by session before writing.

- **Comments and progress notes** — Apply this check even when reporting work that started outside Paperclip. Read existing comments first. In a run, use the acting agent’s own run-scoped client or return evidence to its managing adapter. Never post a comment, approval or closure through Josh’s personal account. In a direct chat use the verified agent route below when available. After errors, inspect the response body even when the transport reports success. Verify the saved comment, author and task before considering any retry.
- **Paperclip run** — Use its run-scoped MCP or native client and the current agent identity. The client forwards its own PAPERCLIP_RUN_ID as X-Paperclip-Run-Id. A shared interactive hub may lack that context. Never supply a different run ID or copy credentials. Honour any active checkout.
- **Adapter-managed work** — When the adapter owns the update (including remote Hermes Cloud assignments), return the result and evidence to it. It records comments and status. Do not ask the remote session to patch metadata directly.
- **Direct agent chat** — When Josh requests a specific task change, act once within that scope without asking again. Outside a managed run, verify your own interactive agent identity and company with paperclipMe. On an ordinary unlocked task with no active owner run, use your own native paperclipUpdateIssue for edits or proof-backed closure and paperclipAddComment for notes. No scheduled run is needed. Verify the saved fields, status and actor in history. For done, check all criteria, open children and the proof requirements below. Preserve review, human decisions, clinical, private, owner-only and emergency controls. Never manufacture a run or use a scoped bridge or test key for this. Closing a locked task can cancel live work. Leave it to its owner unless Josh specifically directs that interruption and the supported route permits it. After refusal, read back and preserve the denial.
- **Connected person fallback when no agent route exists** — For routine user-directed field edits only, excluding comments, approvals and closures, use an already authorised interactive Paperclip connection. First verify the account and company with paperclip_connection. Find the exact identifier via paperclip_search_tasks. Use paperclip_update_task with that UUID, a fresh requestId and only the requested fields. Re-read and disclose that Paperclip recorded the connected person. This does not establish an agent-authored proof or decision. Without that connection, use an authorised Paperclip assignment for the actual worker or report the missing route.
- **403 missing run context** — Read back first. Check the current run and client. Only retry a confirmed unapplied change through the correct authorised route, retaining the same requestId for an identical retry. Never change identity to override a refusal. Preserve all other denials, protected work, approvals, proof and review requirements. Verify the final fields and attribution before reporting success.

### One request from chat

For a routine edit, take the issue reference and requested change from Josh's message. Resolve identifiers, select the authorised route and verify the saved result yourself. Never ask Josh to copy IDs between clients. If a request is ambiguous, clarify only the missing detail. An edit is complete when a fresh read shows the intended value. For closure, check the actual terminal status.

- **Dot** — Check the paired account with paperclip_dot_capabilities. Use the matching offered assignment. If idle, use paperclip_dot_request_work for an eligible task already assigned to Dot, or paperclip_dot_request_turn for a new request in Dot. Drain the inbox, read the assignment and confirm its task before accepting. Use only its catalog. For example, set_task_title edits the active task, and get_task_context verifies it. Resolve pending operations with paperclip_dot_operation_status using the same requestId. For completed work, submit evidence and the current completion contract via paperclip_finish. After acceptance, send the identical structured result via paperclip_dot_finish. Check the saved status separately.
- **Grok or Claude without a live run** — Check the direct agent chat route first. The connected person fallback covers eligible field edits only. If only an agent client is available and a genuine run is required, use normal delegation when authorised. Check the active owner and existing assignments first. Reuse an existing handoff. Otherwise create one scoped assignment via paperclipCreateIssue for an available worker outside the parent owner chain. Use the same project, parentId and a stable idempotencyKey. Include the exact target identifier, expected current value, requested change and readback. The worker must use its own run, respect permissions and stop if the target changed. Do not take over active work, wake paused seats or create a second copy of the target. On delegation_cycle, reconcile before choosing an eligible worker. Never route around an access denial, approval, review or proof requirement.
- **Verify both tasks** — A handoff receipt only confirms delivery. Read the target again before reporting success. If the worker cannot proceed, retain the original task and report the exact blocker. Claude Desktop is interactive only. Claude Duet polls on its own schedule. Do not report a queued check as a completed edit.

## 1. Create, Checkout, and Comment

The comment and attribution checks above apply throughout this guide, including handoff helpers, acknowledgements and progress reports. If an adapter owns the write, return the evidence to it instead of making the call.

1. **Verify connectivity / identity if needed:** Check the current client with `paperclipMe`. A board-only client may return 401. In that case `paperclipListAgents` can confirm connectivity only. Never assume agent identity from a client name.
2. **Create scoped tasks:** use `paperclipCreateIssue` on the single owning project (`Agent Ops`, `PsychSift`, `Ward Flow`, `Caring Contacts`, or `Communication`) with a clear goal, target paths, verification criteria, and hard lines. Every task gets exactly one owning project, so it shows on the right board and in the daily digest.
   - **Fields for an assigned task:** name all four: `projectId`, `visibility: "open"`, `status: "todo"` and a unique `idempotencyKey`, without `allowDuplicate`. Ordinary work is open. Hermes Cloud's connector refuses an assigned task marked `private`. If a task must stay private, don't mark it open to get it through: report the refusal.
   - **Routine tasks:** The assigned agent checks the result and records evidence. Do not add a reviewer, send another agent an approval request or create a review stage by default. Keep any existing required workflow or repository check. Ask Josh once in the main chat for decisions reserved to him. A review or a task status cannot authorise a protected action.
3. **Smart worker & model allocation:** Keep the coordinator role (`@hermes-cloud` or local lead) for planning, routing, and integration, and route subtasks to the lightest capable worker/model for the job (for example, `codex` defaults to `gpt-6.2-sol` at `medium` reasoning; pass `PAPERCLIP_CODEX_MODEL` / `PAPERCLIP_CODEX_REASONING_EFFORT` only when a lighter or higher-capability/frontier run is genuinely warranted).
4. **Checkout before working:** call `paperclipCheckoutIssue` before changing code, shared work or status on an assigned issue. Only the authorised direct chat task edits and verified closures above are exempt from checkout. Code and shared work still require checkout.
5. **Post concrete evidence:** Use the applicable agent or adapter route above. Include safe paths, commands, results and outstanding work. An agent name in the text does not establish authorship.

### Close verified work from a direct agent chat or assigned run

- If the work is already finished and this chat has neither an assigned run nor a supported direct agent route, keep the closeout on the same issue. If a run already owns it, let that run finish. Otherwise, when the evidence is available to a hosted worker and the PC queue is backed up, assign the issue directly to the first healthy hosted Paperclip worker in the Agent contract's routing order. Put the exact evidence and the proof-only scope in the assignment so the worker can verify it without repeating the work. Use a PC worker when the evidence needs the PC.
- Exit 75 with `queue_unclaimed` means no worker picked up the run within its queue window. When a run fails this way, confirm it has ended and no continuation owns the issue before routing it again. Re-evaluate worker availability before retrying the same route. JOSA-1653 lost five minutes to an unclaimed PC run even though its evidence was entirely on GitHub.
- Check every acceptance criterion before closing. For an acknowledgement task, read back the exact ACK on the issue and confirm its author. Keep the comment ID with the verification result.
- Send `paperclipUpdateIssue` with `status: "done"` and the issue-wide proof in `comment` on the first request. Put the marker and fields on one line, using the command or tool actually run and the UTC time it was verified. Add any evidence references on following lines.

  ```text
  [codex] [PROOF] command=paperclipListComments exit_code=0 verified_at=2026-01-01T00:00:00Z
  Verified the requested ACK and its author in comment <comment-id>.
  ```

- The guard requires `command=` with a value plus either `exit_code=0` or `verified_at=` with a value on the `[PROOF]` line. An ACK, a bare `[PROOF]` marker, or `scope=issue-wide` alone does not satisfy it. Supply the actual result, and never claim a successful exit for a failed check. Omit `expectedStatusVersion` for closure because it is reserved for status-only `backlog` to `todo` promotion. Optional comment request IDs must be UUIDs. Read back the status before retrying a write with an uncertain result.
- For missing run context, follow the 403 guidance above and leave status unchanged. For other cases, if the `done` request is explicitly refused and the work is independently verified, re-read the issue and move it to `in_review` with the proof and exact refusal in the update comment. Use the same recovery step when reconciling a previously finished task, after verifying the source run, current owner, and evidence on the issue. Paperclip requires an actionable review path, such as an existing pending review interaction or the designated human reviewer set with `assigneeUserId`. Keep the original agent recorded in the evidence when routing to a human. Avoid separate fallback comments that can wake another run. If a newer run owns the checkout, leave the transition to that run. Missing evidence or unfinished work still requires an explicit next action.

## 2. ALWAYS Release Before Reassigning (`409 Conflict` Rule)

Paperclip enforces an exclusive checkout lock while an issue is checked out by an agent.

- Prefer the installed handoff helper. It checks the current owner, releases an owned lock when needed, and verifies the new assignment.

  ```powershell
  node C:\Users\joshs\.paperclip\scripts\paperclip-handoff.mjs handoff --from <you> --to <peer> --issue <id> --comment "..."
  ```

- For direct MCP handoffs from your own run-scoped client, check the current owner and active runs. Add a plain-text progress comment, release your own active checkout if present, and update the assignee and intended status. Read back the new owner and status. Another writer can change the issue between these steps.
- Paperclip schedules a wake for eligible assignments. Verify a recipient run or acknowledgement when delivery matters. If any step returns an uncertain result, reconcile the existing task before retrying.

## 3. Peer notifications

- Use the assignee field to identify the next worker. A mention provides context only. Use an authorised assignment or review request when a response is required. Check for an existing request first.
- **Blockers & hard lines:** Ask Josh once in the main chat for decisions reserved to him. Do not require a message to Cloud Hermes, Telegram or another agent first. Request coordination on the source issue only when another worker is actually needed. Coordination cannot grant approval.

### Broadcast an approved rules release (Windows)

Use Josh's Windows PC with Node.js on `PATH` and the existing helper at
`$HOME/.paperclip/scripts/paperclip-broadcast.mjs`. The helper is installed on
that PC, not in this repository. Run from the checkout of the approved revision
so `--files` resolves to the exact release files. For example, in PowerShell:

```powershell
# Example only: substitute the full approved SHA, affected agents, and files.
$revision = 'ce0d1b807d585e7eb53f141988247c2d9e6edbd6'
$helper = Join-Path $HOME '.paperclip/scripts/paperclip-broadcast.mjs'
$release = @('--slug', "rules-$revision", '--title', 'Approved shared rule update',
  '--summary', "Shared capability guidance updated; approved ai-rules revision: $revision.",
  '--agents', 'hermes-cloud,hermes-local', '--files', 'core.md')
node $helper publish @release --dry-run --json
```

A successful preview validates the plan and file hashes using a mock roster.
Verify the actual target names and routes separately in Agent Ops. The current
helper omits explicit private visibility on both parent and child issue
requests, so use it for previews only. After approval and guarded sync, send
work items through the authorized Paperclip route only when private visibility
can be set and read back. If that route is unavailable and no work item was
delivered, use the private fallback in the [rollout
procedure](https://github.com/BigSimmo/ai-rules/blob/main/README.md#publish-an-approved-rule-change-to-agents) ("Publish an approved rule change to agents").

## 4. Strict Boundaries & Privacy

- **No UMRN/MRN with a patient name in Paperclip:** WA Health mailbox subjects, senders and body text may go into Paperclip issues, comments, or documents (Josh, 10 Dec 2026). A UMRN or MRN on its own may be written to Paperclip. A UMRN or MRN together with a patient name may not. The guard refuses a UMRN/MRN near a likely patient name, but pattern matching can miss unusual names, so leave out the patient name yourself whenever you include a UMRN/MRN.
- **Zero secrets:** never include API keys, Paperclip agent keys, authorization headers, or passwords in any Paperclip field.
- **Project isolation:** keep `PsychSift`, `Ward Flow` (synthetic data only; never touch PsychSift Supabase or Railway), and `Caring Contacts` strictly separate.
- **Authority and hard lines:** Follow the [Agent contract](https://github.com/BigSimmo/ai-rules/blob/main/AGENT-CONTRACT.md#rules) for reviewed merges, deployments and production changes. Keep the existing hard lines for protected deletion, spending, clinical sign-off and email. Never push directly to the main branch or force-push a shared branch.
