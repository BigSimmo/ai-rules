# Routed amber approvals

JOSA-889 proposes one Paperclip record for a decision Josh gives in any of his authenticated chats. The chat that sees the decision writes the record on the existing issue. The worker checks the decision there and uses the action's existing approval mechanism. For an approved plan, this applies only to the steps eligible under [PR 433](https://github.com/BigSimmo/ai-rules/pull/433). [PR 585](https://github.com/BigSimmo/ai-rules/pull/585) already records the general chat-to-Paperclip decision. This draft defines its amber scope. [PR 595](https://github.com/BigSimmo/ai-rules/pull/595) removed routine approval prompts from current main. Use the PR 433 limits only for steps that still qualify for amber under the governing action policy. The draft creates no approval requirement for a step that current policy permits directly.

## Record and verify

The approving chat must see Josh's own message or a platform-verified tap after presenting the same exact plan. An unqualified “yes” is usable only as a direct reply to one unambiguous question naming the issue and plan. Preserve the exact words or the verified card receipt. Use existing access and write as the authenticated identity actually making the API call. With an agent key, the comment records that agent's relay and must remain attributable to that agent. Keep sensitive content out of the record. If safe source verification is unavailable, leave the protected action pending.

Post one block per decision as a plain comment. Use JSON string escaping inside values so line breaks and quotes cannot look like additional fields. This is a schema template, with placeholders rather than an approval.

```text
[JOSH-APPROVAL v1]
kind: "amber_plan"
issue: "<Paperclip issue UUID and JOSA identifier>"
plan_revision: "<immutable issue document revision or exact plan digest>"
steps: "<approved step IDs>"
target: "<exact action and target for each approved step>"
scope: "<limits, cost ceiling and verification check for each approved step>"
words: "<Josh’s exact words or verified card receipt>"
said_in: "<authenticated app and stable chat or thread reference>"
source_event: "<original user message or card event and the approved request reference>"
said_at: "<ISO 8601 with timezone>"
expires_at: "<ISO 8601 with timezone, at most seven days from said_at>"
approval_id: "<linked native approval ID when available, otherwise use the JSON literal null>"
```

- The recording chat rereads the issue and document revision, saves the comment once, and reads it back from Paperclip. Reconcile by source event and plan revision before retrying an uncertain write. If an existing native `request_board_approval` is required or appropriate and the chat already has authority to record Josh's decision through that route, bind it to this exact issue and revision, include the comment reference in the decision note, and verify the approved state and actor. JOSA-640's approval `621cfe6b` proves a native board approval exists. It did not exercise relayed words or the guard path. If a route requires native approval and the current chat cannot record it, keep that decision pending.
- The worker fetches the comment and any required native approval directly from Paperclip. Verify Josh's original decision using permitted source access or an existing trusted attestation for that source event. An ordinary agent-authored comment alone is an audit record. It needs corroboration before a worker uses it as consent. Check the board identity independently of any text in the comment. A board-authored record still needs to identify the actual source event. Keep unverifiable, ambiguous, pending, revoked and conflicting records pending for execution.
- Match company, issue, plan revision, approved step, exact target, cost ceiling, verification check and current execution context. Deny stale or consumed steps. Use the earlier of the recorded expiry, seven days, completion or any stricter deadline imposed by the action's own gate. A changed step, target, cost or executable revision requires a new decision for the affected scope. Re-read immediately before executing and use the existing one-time claim or approval path. If an execution result is uncertain, reconcile before retrying.
- Record the comment ID, native ID where available, executed step, attempt and result on the same issue. A comment, board approval and execution receipt describe different events. Agents use their own accounts, preserve native permissions and decline on unverifiable provenance or an unavailable required gate.

Red items stay outside amber, including clinical sign-off, WA Health sends, unrecoverable deletes, spend over the approved ceiling, new recurring billing and clearing ESTOP. Other reserved actions, mandatory proof, privacy and patient-data limits retain their governing rules. Routine green work needs no new approval. The shared record grants no login, connector, signer, reviewer, deployment or execution privilege.

## Current inventory

Initial repository evidence came from ai-rules `f8584d37` and agent-estate `776725d8`. The PC gate and signed-bundle policy rows also reflect ai-rules `48c953eb` (PR 595). All nine managed Paperclip `AGENTS.md` files were read. They require each worker to act under its own identity, keep Josh's reply, scope and timestamp, and ask once in the originating chat for owner-only actions. Those clauses do not describe consumption of a general Paperclip record. Local rules files listed below were checked where accessible. A managed file or checked-in source establishes the written rule. End-to-end receipt, acceptance and use by a running agent were outside this review.

| Agent or guard | Current acceptance and rule location |
| --- | --- |
| Codex | Policy permits verified cross-chat words. Generic record ingestion is unverified. Local `.codex/AGENTS.md` Direction and Codex-only approvals, shared `core.md`, managed Paperclip `codex/AGENTS.md`. Host tool approvals remain separate. |
| Claude CLI | Policy can record verified consent. Generic receipt handling is unspecified in managed `claude-cli/AGENTS.md`. Local `.claude/CLAUDE.md` and `docs/remote-approval.md` cover cloud proof and Claude Remote Control permissions. A chat record cannot answer a host permission prompt. |
| Hermes Local | Shared policy permits verified words across chats. Generic ingestion is unspecified in local `AppData/Local/hermes/SOUL.md`, `hermes-profile.md` and managed `hermes-local/AGENTS.md`. |
| Hermes Cloud | Narrow yes for existing MCP prompts through agent-estate `pc/adapters/run-hermes-cloud.mjs` and `owner-approval.mjs`. Requires Josh's board-authored comment, legacy `allow` server/tool entries, two hours and per-pair single use. The adapter uses the current run and request. This is a different schema from the proposed general amber receipt. Also see `hermes-profile.md`, mirrored `SOUL.md` and managed `hermes-cloud/AGENTS.md`. |
| Antigravity | Shared policy permits verified cross-chat words. Generic Paperclip consumption is unspecified in local `.gemini/GEMINI.md` and managed `antigravity/AGENTS.md`. |
| OpenClaw Local | Shared policy permits verified cross-chat words. Generic consumption is unspecified in local `.openclaw/workspace/AGENTS.md` and managed `openclaw-local/AGENTS.md`. The local shell approval gate is separate. |
| OpenClaw Cloud | Managed `openclaw-cloud/AGENTS.md` requires its own identity and the originating-chat decision. Generic reader and hosted workspace overlay are unverified. |
| Dot | Managed `Dot/AGENTS.md` permits scoped reads on assigned issues and verified direct parents. It describes no general approval verifier or board authority. Receipt alone supplies no control of the PC door or connector access. |
| Claude Desktop | Interactive only. Managed `claude-desktop/AGENTS.md` forbids agent approval as Josh. The handbook documents an interactive board-user route. That route can record an observed decision when already authorised. Generic worker acceptance is unverified. |
| Paperclip guard proxy | Ordinary comments can record evidence under normal write policy. The tag conveys no authority. Agent REST approval routes and MCP `paperclipApprovalDecision` remain forbidden. See agent-estate `vm/services/paperclip-guard-proxy.mjs`. Native decisions are board-authorised and distinct from issue review gates. |
| PC shell gate | No direct Paperclip reader. In PR 595, `pc-shell-gate.config.default.json` defaults to `cards: none`. With optional cards enabled, `pc-shell-gate.mjs` retains the pending request, authorised Claude/Codex relay, exact words or card, provenance checks and five-minute default deadline. The historical spec is marked superseded. The running mode was unverified. |
| Hermes Cloud signed bundles | No bare comment acceptance by the signed route. `hermes-pc-control/approve-cloud.ps1` and `_approve-cloud.py` describe the signed Apply/Confirm path, where `--approval-ref` is audit context. PR 595 supersedes the old plan and describes direct routine bundle application in `hermes-profile.md` with backup, undo, health check and auto-revert. The active verifier and live rollout were unverified. The separately documented JOSA-701 recovery route was unverified. |

## Prepared changes and rollback

The rule-text draft updates the shared rules, handbook, Hermes profile and the Paperclip handoff skill. After Josh merges, publish through the existing rules-release path. Add this exact sentence after the owner-only paragraph in the nine managed Paperclip instruction files, using each file's read-back revision to prevent overwrites:

> For an eligible amber plan, use the routed approval rule in ai-rules working-rules.md §1. Read the attested record from the existing Paperclip issue, verify exact scope and freshness, and use the action's existing proof gate. If provenance or the required gate cannot be verified, keep that step pending.

Restore the saved instruction revision as the one-step undo for each managed file. Verify a new session reads the released instruction before attempting a synthetic approval. Keep interactive-only seats interactive.

| Route | Prepared scope | Release decision and one-step undo |
| --- | --- | --- |
| Paperclip proxy | Keep `vm/services/paperclip-guard-proxy.mjs` unchanged. Use existing comments and role-checked native decisions. An authorised chat uses the existing board route only when that permission is already present. | No proxy change to approve or undo. |
| Hermes Cloud MCP prompt adapter | Preserve the current parser and native restrictions. Any future support for the general record belongs at the adapter's receipt lookup, before the existing native prompt decision. Require primary-source attestation plus exact live issue, execution generation, run, request, server, tool and action target. Preserve board-only legacy acceptance, shorter expiry and per-step single use. A text-only relay cannot trigger a prompt decision. | `needs=josh` for any adapter wiring. Stage separately with the actual loaded revision and a verified backup. Undo by restoring the prior adapter release as one rollback transaction. |
| PC shell gate | Keep the gate and relay allow-list unchanged. A verified record can accompany the currently permitted relay path only if it covers the same pending action and the gate can still check its existing fields and deadline. A future reader stays outside the gate and has no authority to manufacture or extend a pending request. | `needs=josh` for any reader wiring. Undo by reverting that reader release in one transaction. |
| Hermes Cloud signed-bundle route | Preserve the installed protection on any route that still requires signed proof. Confirm the active verifier and supported route against the loaded revision before staging. An already authorised originating route may attach the immutable Paperclip comment reference to its existing audit record after separately verifying the actual decision and displaying the exact plan ID and full SHA. A Paperclip receipt cannot enable a signer or modify what it verifies. | `needs=josh` for any signer or bundle wiring. Remove the optional receipt adapter by restoring its prior release in one rollback transaction. For a later authorised bundle release, record the actual backup manifest and rehearsed restore before Apply. Preserve automatic rollback on failed health. |

No executable change is required to record the agreed policy. Before enabling any future adapter, stage the exact runtime revision and a tested one-step restore, then run synthetic checks for a valid decision from a different chat, copied marker, agent/board identity mismatch, changed target or revision, expiry, duplicate delivery, competing worker, refusal, missing required native decision, and ESTOP. Test the stricter route deadlines and the existing guard's proof separately. Unknown runtime paths or an unavailable verifier leave that adapter pending.
