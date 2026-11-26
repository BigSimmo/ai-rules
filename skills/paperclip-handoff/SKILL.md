---
name: paperclip-handoff
description: Protocol for Paperclip MCP multi-agent task handoffs, checkout lock release, peer mentions, Notion mirroring, and strict privacy boundaries.
---

# Paperclip Handoff Protocol

Use the `paperclip` MCP server for short-lived multi-agent execution handoffs under Josh's local Paperclip org. Notion `dot Task Ledger` remains the sole durable task ledger for long-lived work.

## 1. Create, Checkout, and Comment

1. **Verify identity if needed:** call `paperclipMe` to confirm you are acting under your own agent identity (`antigravity`, `claude-cli`, `claude-desktop`, `codex`, `grokbot`, `hermes-local`, `hermes-cloud`, `openclaw-local`, `openclaw-cloud`).
2. **Create scoped tasks:** use `paperclipCreateIssue` on the single owning project (`Agent Ops`, `PsychSift`, `Ward Flow`, or `Caring Contacts`) with a clear goal, target paths, verification criteria, and hard lines.
3. **Smart worker & model allocation:** Keep the coordinator role (`@hermes-cloud` or local lead) for planning, routing, and integration, and route subtasks to the lightest capable worker/model for the job (for example, `codex` defaults to `gpt-6.2-sol` at `medium` reasoning; pass `PAPERCLIP_CODEX_MODEL` / `PAPERCLIP_CODEX_REASONING_EFFORT` only when a lighter or higher-capability/frontier run is genuinely warranted).
4. **Checkout before working:** call `paperclipCheckoutIssue` before changing code or status on an assigned issue.
5. **Post concrete evidence:** call `paperclipAddComment` with exact paths, commands run, results, and what remains undone. In interactive MCP sessions, prefix handoff comments with `[<agent-name>]` for audit readability alongside the named board key.

## 2. ALWAYS Release Before Reassigning (`409 Conflict` Rule)

Paperclip enforces an exclusive checkout lock while an issue is checked out by an agent.

- **ALWAYS call `paperclipReleaseIssue` BEFORE calling `paperclipUpdateIssue` to reassign `assigneeAgentId`** or hand off to another agent.
- Skipping `paperclipReleaseIssue` leaves your checkout lock active and causes a `409 Conflict` error when the next agent tries to check out or work the issue.
- Standard handoff sequence:
  1. `paperclipAddComment` — summarize completed work, verification evidence, and exact next action.
  2. `paperclipReleaseIssue` — release your checkout lock.
  3. `paperclipUpdateIssue` — set the next `assigneeAgentId` (and `status`, e.g. `todo`).

## 3. `@mention` Routing

- **Peer handoff:** `@mention` only the next acting peer in your comment (for example `@codex`, `@antigravity`, `@claude-cli`, `@hermes-local`, `@openclaw-local`, `@openclaw-cloud`) so wakeups stay targeted.
- **Blockers & hard lines:** `@mention` `@hermes-cloud` (CEO / Master Controller) when blocked, when scope spans projects or needs architecture resolution, or when Josh's explicit approval is required for a hard line.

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

## 4. Mirror Tasks >24h to Notion `dot Task Ledger`

- Tasks open longer than **24 hours** (or multi-session / estate-tracked work) must be mirrored to Notion `dot Task Ledger` (`collection://ef3ca511-c488-4aba-ba1f-a5e20767a333`) following `notion-task-ledger` (or the Notion sync bridge) so Notion stays authoritative without duplicate rows.
- Update closure status back across both systems when resolved.

## 5. Strict Boundaries & Privacy

- **Zero WA Health PHI ever in Paperclip:** never place patient details, clinical notes, or WA Health mailbox subjects, senders, or body text into Paperclip issues, comments, or documents.
- **Zero secrets:** never include API keys, Paperclip agent keys, authorization headers, or passwords in any Paperclip field.
- **Project isolation:** keep `PsychSift`, `Ward Flow` (synthetic data only; never touch PsychSift Supabase or Railway), and `Caring Contacts` strictly separate.
- **Hard lines remain Josh's alone:** pushing to `main`, force-pushing, deploying merges, live database or production changes, deleting protected work, unbudgeted spending, clinical sign-off, and sending emails.
