---
name: paperclip-handoff
description: Paperclip multi-agent handoff, auto-routing, and checkout protocol.
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
---

# Paperclip Handoff Protocol

Use the `paperclip` MCP server as Josh's one task board: every task, every request to an agent and the discussion about it go here, because Paperclip wakes the assigned agent (Crosswalk is only Josh's inbox and mail, reaching Grok Bot and Dot, and the map; never tasks, deferred or lessons, which are Paperclip projects `Deferred` and `Lessons`) (`Cloud Paperclip` on GCP VM `paperclip-cloud` since 11 Dec 2026; use `https://paperclip-mcp.joshsimpson.me`, not the Access-walled `paperclip.joshsimpson.me`; cloud ESTOP `sudo paperclip-estop`; with `paperclip-guard-proxy` refusing a UMRN/MRN near a patient name, and enforcing execution policy). Notion is Docs-only (Knowledge/SOPs/Prompt Vault/Rules mirror), not a task ledger.

## Handoff verification

Use one task record and one execution route. Bind each request to its origin, target, unique ID, revision and expiry. Check scope and freshness before starting or resuming. Distinguish acceptance, start and verified effect. A refusal, blank reply or stale result is not success. After 30 seconds without progress, check the matching run and report the delay. Reconcile before rerouting; never replay an uncertain write or override a refusal.

## When to Automatically Use Paperclip

- Use Paperclip for every task, every request to another agent and its discussion (Josh, 12 Dec 2026), and for any peer handoff. Honour an explicit no-delegation request: the work stays with you, still on its Paperclip issue.
- Route a meaningful handoff when a peer has the access, expertise or independent judgement the task needs. Diagnose repeated failures and use a verified authorised alternative when available. Take Josh's decisions to him once with a recommendation.
- Split independent work into child issues (`parentId`) when parallel execution helps. Keep a task that needs to resume across sessions on its original record, with the deliverable, evidence and next action. Quick in-session steps that are part of a task already tracked in Paperclip need no issue of their own; record their result on that task.
- **Non-runnable seats (skip):** `claude-desktop` (interactive-only) and any currently paused agent.
- **Hard exclusions:** never put secrets in Paperclip, and never a UMRN/MRN together with a patient name. A UMRN or MRN on its own may be written to Paperclip. Other WA Health and work-mail content is allowed (Josh, 10 Dec 2026); Josh approves hard lines.

## 1. Create, Checkout, and Comment

1. **Verify connectivity / identity if needed:** interactive board-key sessions (`antigravity`, `claude-cli`, `claude-desktop`, `grokbot`) intentionally get `401` on `paperclipMe` — verify connectivity with `paperclipListAgents` instead, and always prefix comments with `[<agent-name>]`. Agent-key or active Paperclip-run sessions (`codex`, `hermes-local`, `hermes-cloud`, `openclaw-local`, `openclaw-cloud`) can call `paperclipMe` to confirm their agent identity.
2. **Create scoped tasks:** use `paperclipCreateIssue` on the single owning project (`Agent Ops`, `PsychSift`, `Ward Flow`, `Caring Contacts`, or `Communication`) with a clear goal, target paths, verification criteria, and hard lines. Every task gets exactly one owning project, so it shows on the right board and in the daily digest.
   - **Cross-agent review gate (Josh, 14 Dec 2026):** give every agent-assigned task an agent reviewer so Josh does not clear routine review gates. Set `reviewPolicy: "not_creator"` and `executionPolicy: {"mode":"normal","commentRequired":true,"stages":[{"type":"review","participants":[{"type":"agent","agentId":"<reviewer>"}]}]}`. Reviewer: `claude-cli` when the executor is `codex`; `codex` for every other executor. If the task itself reviews another agent's work, pick a reviewer who is neither the executor nor that work's author (for example `hermes-cloud`). Never name the executor as its own reviewer (Paperclip skips a stage whose only participant is the executor, so the task would close unreviewed). Tasks Josh must sign off (clinical, hard-line, Lane-2) keep Josh as reviewer instead: leave the stage out and use `reviewPolicy: "human_only"`. An agent review decides the Paperclip task only; merges, deploys and other hard lines still need Josh's words.
3. **Smart worker & model allocation:** Keep the coordinator role (`@hermes-cloud` or local lead) for planning, routing, and integration, and route subtasks to the lightest capable worker/model for the job (for example, `codex` defaults to `gpt-6.2-sol` at `medium` reasoning; pass `PAPERCLIP_CODEX_MODEL` / `PAPERCLIP_CODEX_REASONING_EFFORT` only when a lighter or higher-capability/frontier run is genuinely warranted).
4. **Checkout before working:** call `paperclipCheckoutIssue` before changing code or status on an assigned issue.
5. **Post concrete evidence:** call `paperclipAddComment` with exact paths, commands run, results, and what remains undone. Always prefix comments with `[<agent-name>]` for audit readability alongside the named board key.

### Close verified work from its assigned run

- Check every acceptance criterion before closing. For an acknowledgement task, read back the exact ACK on the issue and confirm its author. Keep the comment ID with the verification result.
- Send `paperclipUpdateIssue` with `status: "done"` and the issue-wide proof in `comment` on the first request. Put the marker and fields on one line, using the command or tool actually run and the UTC time it was verified. Add any evidence references on following lines.

  ```text
  [codex] [PROOF] command=paperclipListComments exit_code=0 verified_at=2026-01-01T00:00:00Z
  Verified the requested ACK and its author in comment <comment-id>.
  ```

- The guard requires `command=` with a value plus either `exit_code=0` or `verified_at=` with a value on the `[PROOF]` line. An ACK, a bare `[PROOF]` marker, or `scope=issue-wide` alone does not satisfy it. Supply the actual result, and never claim a successful exit for a failed check. Omit `expectedStatusVersion` for closure because it is reserved for status-only `backlog` to `todo` promotion. Optional comment request IDs must be UUIDs. Read back the status before retrying a write with an uncertain result.
- If the `done` request is explicitly refused and the work is independently verified, re-read the issue and move it to `in_review` with the proof and exact refusal in the update comment. Use the same recovery step when reconciling a previously finished task, after verifying the source run, current owner, and evidence on the issue. Paperclip requires an actionable review path, such as an existing pending review interaction or the designated human reviewer set with `assigneeUserId`. Keep the original agent recorded in the evidence when routing to a human. Avoid separate fallback comments that can wake another run. If a newer run owns the checkout, leave the transition to that run. Missing evidence or unfinished work still requires an explicit next action.

## 2. ALWAYS Release Before Reassigning (`409 Conflict` Rule)

Paperclip enforces an exclusive checkout lock while an issue is checked out by an agent.

- Prefer the installed handoff helper. It checks the current owner, releases an owned lock when needed, and verifies the new assignment.

  ```powershell
  node C:\Users\joshs\.paperclip\scripts\paperclip-handoff.mjs handoff --from <you> --to <peer> --issue <id> --comment "..."
  ```

- For direct MCP handoffs, check the current owner and active runs. Add a plain-text progress comment, release your own active checkout if present, and update the assignee and intended status. Read back the new owner and status. Another writer can change the issue between these steps.
- Paperclip schedules a wake for eligible assignments. Verify a recipient run or acknowledgement when delivery matters. If any step returns an uncertain result, reconcile the existing task before retrying.

## 3. Peer notifications

- Use the assignee field to identify the next worker. A linked agent mention in the handoff comment can wake the recipient before assignment.
- **Blockers & hard lines:** `@mention` `@hermes-cloud` (CEO; coordinates, does not direct) when blocked, when scope spans projects or needs architecture resolution, or when Josh's explicit approval is required for a hard line.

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
procedure](../../README.md#publish-an-approved-rule-change-to-agents).

## 4. Strict Boundaries & Privacy

- **No UMRN/MRN with a patient name in Paperclip:** WA Health mailbox subjects, senders and body text may go into Paperclip issues, comments, or documents (Josh, 10 Dec 2026). A UMRN or MRN on its own may be written to Paperclip. A UMRN or MRN together with a patient name may not. The guard refuses a UMRN/MRN near a likely patient name, but pattern matching can miss unusual names, so leave out the patient name yourself whenever you include a UMRN/MRN.
- **Zero secrets:** never include API keys, Paperclip agent keys, authorization headers, or passwords in any Paperclip field.
- **Project isolation:** keep `PsychSift`, `Ward Flow` (synthetic data only; never touch PsychSift Supabase or Railway), and `Caring Contacts` strictly separate.
- **Hard lines remain Josh's alone:** pushing to `main`, force-pushing, deploying merges, live database or production changes, deleting protected work, unbudgeted spending, clinical sign-off, and sending emails.
