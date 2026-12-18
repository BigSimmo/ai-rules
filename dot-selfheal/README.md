# Dot self-heal watcher

Josh, 14 Dec 2026: "Make Dot self-healing. Add a check that spots 'error' and runs the reconnect
steps already drafted (PR 401), and alert you only if that fails."

`dot-selfheal.ps1` runs every 15 minutes from the PC scheduled task `Estate_Dot_Selfheal`, which is
hidden. It reads Dot's Paperclip state with one read-only IAP SSH call to `paperclip-cloud`. That call
queries `agents` and `dot_agent_bindings`, checks whether the grant has a refresh token, and greps
`oauth.js` for the renewal-patch marker. When a problem needs Josh, it alerts him through
`notify-josh.ps1` with the exact fix, at most once every 12 hours per problem.

| State | Meaning | Action |
|---|---|---|
| ok | connected, subscribed (`ready_at` set), no error or confirmed latest miss | none |
| error | connected, subscribed, agent status `error` or confirmed latest miss even while idle or running | Check the latest run. If the latest offer on this binding generation was delivered before its deadline and fenced without acceptance, inspect hosted pickup. HTTP delivery alone does not prove a Dot turn ran. |
| unsub | connected, no live event subscription | alert: the exact Dot message, with the live binding ID filled in |
| door | PC door down 2 checks in a row (local 127.0.0.1:8750 not 401, or tunnel /pc-door/mcp not 401/403) | one Start-ScheduledTask "Dot PC Door" try, then alert |
| expiring | live subscription ends within 2 h (Paperclip caps it at 24 h; ChatGPT does not renew it by itself) | alert: the re-subscribe message, before it lapses |
| gone | no live binding, still pairing, or no refresh token | alert: 3-step reconnect with the direct ChatGPT link |
| patch | `PAPERCLIP_DOT_AGENT_REFRESH_PATCH_V1` missing after an upgrade | alert: re-run the ensure patch |

## Why it alerts instead of fixing

Paperclip's Dot routes (`dot-binding` POST/DELETE and `/event-test`) only accept a signed-in board
session (`companyScope`: source `session` or `cloud_tenant`). A scheduled task does not hold Josh's
session, and should not. The watcher therefore never calls them.

It also never makes a pairing code. A code lasts 15 minutes, and making a new one cancels the old.
Clearing the agent's `error` status automatically would need either a VM-side hook or a prod DB write;
that change has not been made.

## Install (PC)

Copy `dot-selfheal.ps1` to `%LOCALAPPDATA%\hermes\pc-control\`, then register the task. It runs
through `Run-HiddenPs1.vbs` every 15 minutes, with IgnoreNew and a 5-minute limit.

Test without sending anything:

```
dot-selfheal.ps1 -DryRun
dot-selfheal.ps1 -DryRun -StateJson '{"agentStatus":"error","patch":1,"binding":{"id":"x","status":"connected","generation":1,"ready":true,"refresh":true}}'
```

Log: `%LOCALAPPDATA%\hermes\pc-control\alerts\dot-selfheal.log`. Runbook: `docs/dot-paperclip-reconnect.md` (PR 401).

Pickup checks use the latest offer only. Missing or malformed evidence is unverified. A successful probe, subscription renewal or unrelated acceptance cannot close a pickup incident. Require a fresh unattended acceptance and matching completion receipt. Expiry warnings remain independent. Run Test-Pickup.ps1 offline to verify classification.

The assignment field describes the latest offer on the current binding generation. Awaiting acceptance, accepted but unfinished, fenced after acceptance and settled are distinct. A settled offer can still have a failed result. Check the matching Paperclip run, author and answer before recording success. Missing evidence stays unverified.
