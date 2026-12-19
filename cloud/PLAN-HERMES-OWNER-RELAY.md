> **Superseded 19 Dec 2026 (full autonomy, guard strip):** Josh removed this approval step. Kept for history only (see the 19 Dec 2026 entry in the standing decisions).

> **Superseded 14 Dec 2026** by `cloud/PLAN-HERMES-NO-PASTE.md` (Hermes declined this route on 13 Dec; PC-signed proofs replaced it).

# Hermes Cloud: Josh approves in the chat he is using (no Telegram) — 13 Dec 2026

Josh, 13 Dec 2026 10:23 AWST (Claude app, AI System project): "remove for all agents this cloud message
issue", "You just do it directly", "you just send directly and make it reliable". Earlier (12 Dec 21:55):
"I want to be able to approve simply with any agent", "I don't want signed PC approval".

This replaces the abandoned AUTOKEEP / bound-signer routes (PR 309 left draft; JOSA-420/441).

## Why Hermes refused the last attempt, and what changes

Hermes Cloud blocked JOSA-441 on 12 Dec 22:15 AWST: the change "would remove authenticated owner approval
and automatic rollback for guard edits.” Historical proposal. Use the [Agent contract](../AGENT-CONTRACT.md#rules) for current PR and guard authority. This plan proposed moving approval collection
from Telegram to Paperclip:

| | Telegram today | This plan |
|---|---|---|
| Who can approve | Josh's Telegram chat id | Josh's Paperclip user (`Bz13YzVIwy32v5jwK1R7dI8jqDj3b06q`), i.e. the Claude chat he is talking to, which writes to Paperclip signed in as him |
| Who can forge it | anyone holding his Telegram session | anything signed in to Paperclip as Josh (his Claude chats, Claude Desktop, the PC board key). Agent keys cannot: Paperclip stamps their comments `authorAgentId` |
| Where Hermes reads it | its own `state.db` | Paperclip's API, fetched by Hermes itself. Text pasted into Hermes's inbox never counts |
| Bound to | the confirm code | plan id + bundle sha256 + issue + one comment id, 2-hour limit, single use |
| Undo | automatic rollback | backup of every file saved first (manual undo), Josh told in one line. No automatic rollback (Josh, 12 Dec: "No reverse") |

"Any agent" relays (comments written by agent keys) are OFF by default and stay off until Josh decides
(coordinator, 13 Dec 02:28 UTC: the five-day review recommends Claude-chat-only). The policy file can switch
them on per agent id later without a new guard change.

## The approval comment (written by the Claude chat Josh is using)

```
[JOSH-APPROVAL v1]
plan: PLAN-…
bundle_sha256: <64 hex>
scope: <one line: what changes>
words: "<Josh's exact words>"
said_in: <app, project, thread>
said_at: 2026-12-13T10:23:21+08:00
```

Posted with the Paperclip MCP (`paperclip_add_comment`) on the issue that carries the change.

## What Hermes Cloud installs (one time)

1. `hermes-pc-control/owner_approval.py` (stdlib only, 16 tests) copied to Hermes Cloud, plus a read-only
   Paperclip token in `PAPERCLIP_READ_TOKEN` (the hermes-cloud agent key is enough; it can read comments).
2. In `preflight_rollback.py`: wherever `confirm()` accepts a Telegram message from Josh's chat, also accept
   `owner_approval.py verify --issue … --comment … --plan … --bundle-sha … --consume` exiting 0. Telegram stays
   as an optional second route (when Josh happens to be chatting with Hermes there); it is never required.
3. Remove the confirm-code window and automatic rollback; keep "back up every file first" and a one-line
   report to the Paperclip issue (not Telegram).
4. Vital set unchanged: patient UMRN+name masking, WA Health draft-only, money, irreversible deletes,
   secrets, ESTOP (a release is Josh-only and `owner_approval.py` refuses any scope that releases it), push
   to main.

## Bootstrap (the only step that needs the old route)

The current guard only lets Josh change it. Two ways, Hermes chooses which it will accept:

- A. The PC signed operator proof Hermes's helper already accepts (`approve-cloud.ps1 -ApplyGuard <PLAN>
  -BundleSha <sha>`), carrying Josh's words above. Nothing for Josh to do.
- B. If Hermes will only accept its native route: ONE Telegram message from Josh, text prepared for him to
  paste: `Apply <PLAN-id> <first 12 of sha>`. This is the last time.

## Mail prompts (separate, no guard change)

Hermes Cloud also stopped on read-only mail/document calls (JOSA-425): `trust: untrusted` MCP servers ask
before any tool that lacks `readOnlyHint: true`. Fix at the source: the Josh Personal MCP gateway marks
every tool on its read-only list `readOnlyHint: true`; write tools still ask, and those asks are relayed by
`approve-cloud.ps1` (API run approvals) like any other.
