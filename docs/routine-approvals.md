# Routine pre-approvals, escalation ladder and smart defaults

This page adds no new authority. It restates what the [Agent contract](../AGENT-CONTRACT.md) and [standing decisions](STANDING-DECISIONS.md) already allow, so agents stop asking about small, reversible things. It never loosens a hard line, ESTOP, an agent pause or an [approval record](approval-records.md). If this page and the Agent contract differ, the Agent contract wins.

## Pre-approved routine list

Any agent may do these without asking. Each is reversible and outside the hard lines. Record what you did and the undo on the task.

| Action | Limit | Undo |
| --- | --- | --- |
| Re-run a failed CI job | If it fails again the same way, find the cause before another run | Cancel the run |
| Restart a stuck non-production worker | After a backup; if it sticks again, find the cause first | Restore the backup and restart again |
| Open or close your own draft PR | Your own PRs only; never merge or close another agent's | Reopen or re-close |
| Rotate logs | Keep the newest copy; no deleting anything unrecoverable | Restore the rotated file |
| Retry a failed delivery | Retry after diagnosing the failure or switching to an authorised alternative (24 Dec `keep-going`); never resend unknown-result writes without reconciling first, and never send WA Health mail (draft only) | Recall or delete the retry where the route allows |
| Refresh a stale cache | Caches only, never records or databases | Rebuild from source |

Live changes still need a backup, a one-step undo and a check that it works afterwards. A routine action that touches a hard line is no longer routine. One that fails twice for the same reason needs its cause found: use the ladder below.

## Escalation ladder when blocked

Go in order. Do not skip a step.

1. Diagnose, then retry with a change (a different input, a smaller step or a fresh check). The same action again is not a retry.
2. Try another authorised route, or another agent already authorised for that step.
3. Ask the coordinator or hub thread.
4. Only then ask the owner, once, with your recommendation, in the chat the owner is using. Put the question in plain text alongside any card. Do not repeat the question in other chats.

A refusal from a guard, hook, sandbox, ESTOP or agent pause, a permission denial or a usage limit is not a block to route around. Stop that step, report it and finish the rest.

## Smart defaults

When the owner has not answered a question that is not a hard line, the recommended option applies after the standing 24-hour default in [standing decisions](STANDING-DECISIONS.md). The agent records the choice and its one-step undo on the task and lists it in the next morning brief.

Never a default, always the owner's own words:

- clinical sign-off
- sending work health-service mail (draft only)
- patient data
- secrets outside the password manager
- new spend beyond the caps
- unrecoverable deletes
- lifting ESTOP or an agent pause

Silence on any of these means no.
