# Approving PC terminal steps remotely (Josh, 12 Dec 2026)

Josh should never need to type into a terminal on his PC. Steps that used to be "Josh runs this himself"
(git pull + `sync.sh`, `guard-tripwire.ps1 -Accept`, OpenClaw settings, Hermes config) are run by an agent
after Josh approves the exact command where he is. The ai-rules hooks still check every call, so the vital
set (patient UMRN+name, WA Health send, money, secrets, irreversible deletes, ESTOP, push to main) is
unchanged.

## How it works

1. **Claude Code on the PC, driven from the Claude app (Remote Control).** A thread starts a Remote Control
   session on the PC, or Josh runs `/remote-control` in an open session. When a guard returns "ask" (Backups
   overwrite, merges of gated PRs, gcloud/Supabase/Railway writes, config changes), Claude Code shows its
   permission prompt in the Claude app; Josh taps Allow or Deny there. Lane 2 steps (guard-file edits,
   tripwire `-Accept`) still need Josh's exact words in the chat first; the prompt tap then runs that step. With
   `"inputNeededNotifEnabled": true` in `C:\Users\joshs\.claude\settings.json` he gets a push notification.
   Claude Code's own auto-mode checker is separate: its `autoMode` block (`docs/claude-code-automode.json`)
   lists Josh's own systems so routine admin isn't refused before the hooks see it.
2. **No Telegram requirement (Josh, 12 Dec 2026).** Approval comes from whatever agent Josh is talking to at the time; Telegram counts only when he is already talking to Hermes there, and is never a separate required step. Hermes's confirm-code route is
   retired. Hermes's remote ask still works when Josh is chatting with Hermes in Telegram; when he is talking to
   another agent, that agent asks and relays his exact words with `approve-cloud.ps1` or the cloud inbox. The weekly rules batch takes an answer given to any other agent with
   `rules-batch.py collect --relay`.
3. **Unattended agents (Paperclip runs, cron, Codex).** They cannot ask, so a vital step is parked: the agent
   marks its task blocked and assigned to Josh naming the action only (never secrets or patient details); a
   Claude thread works out the exact command at run time and runs it through route 1 once Josh says yes.

4. **Admin (elevated) PowerShell from any agent.** UAC cannot be safely switched off for agents, so a one-time
   elevated helper does it instead (`scripts/admin-broker/`). The agent files the exact command (at most 1,500
   characters): `node scripts/admin-broker/admin.mjs request "<PowerShell command>" --reason "why" --by "<agent>"`,
   and shows Josh the exact command and its id **in the chat he is using with that agent** (No Telegram approvals, Josh,
   12 Dec 2026; the agent never asks him to switch to Telegram). When he says yes, in words that name the id, the agent
   relays his exact words within 15 minutes: `admin.mjs relay-approve <id> --words "<his exact words>" --said-in "<chat>"
   --said-at <time, +08:00> --source "<message reference>" --by "<agent>"`; on a no it runs `admin.mjs deny <id>`. The
   broker refuses relayed words that do not name the id, do not say yes, contain a no/stop/wait, hold a long number, predate
   the request or are over 15 minutes old. **Relayed approvals are off until Josh re-runs the installer with
   `-AllowRelayedApprovals`** (an admin-only marker file). Residual risk he accepts by switching it on: nothing on the PC can
   check the words against the real chat, so an agent that invented them could approve its own request (the same open
   point as the bound signer). If he is already chatting with Hermes in Telegram, `/admin show <id>`
   (full command), then `/admin yes <id>` or `/admin no <id>` there also works, and is never a separate required step. The Hermes
   `admin-approve` plugin signs that one command with `admin-approval.key` (the hardstops refuse it to agents in any
   folder, by split name or wildcard, and refuse the Hermes `secrets` folder); the broker checks the signature against
   its own copy of the key, which only Administrators and SYSTEM can read. The elevated task `AgentAdminBroker` starts
   through `cmd.exe /d` and `run-broker.cmd`, which clears `NODE_OPTIONS` and the other loader variables an agent could
   set in Josh's user environment, and finds its folders from where it is installed, never from environment
   variables. It runs the command once, one command per minute, **only while Josh is logged on**
   (it stores no password), and writes the output to `results\<id>.json` (`admin.mjs status <id>`). The filter is a
   pattern list, not a full parser: it refuses `-EncodedCommand` and its short forms, `FromBase64String`, `iex` /
   `Invoke-Expression`, download-piped-to-a-shell, invisible characters, anything the vital hardstops refuse, and any
   command that names guards, hooks, agent settings, tripwire, ESTOP, ACL or scheduled-task tools or the helper itself
   (those are Lane 2 and need Josh's exact words through the normal route). The real safeguard is that Josh reads
   the exact command before `/admin yes`. Approvals expire after 15 minutes. Code and state live in admin-owned
   `C:\ProgramData\AgentAdminBroker`; agents may add requests, approvals and refusals there, never delete a refusal
   or a single-use marker. Remaining cooperative limit: the plugin's copy of the key is a file of Josh's account, so
   an agent that hid a read from the hardstops' patterns could forge an approval; a separate signer account would
   close that. Install once, elevated: `scripts/admin-broker/install-admin-broker.ps1 -AllowRelayedApprovals` (writes a fresh
   key each run; leave the switch off to keep relayed approvals off). Enabling the `admin-approve` Hermes plugin and
   `JOSH_TELEGRAM_ID` is optional and only adds the in-Telegram route.

## Still Josh-only, by design

- Releasing an ESTOP (`node scripts/estop.mjs release`): the stop must be something an agent cannot undo.
- The production and admin signing key files (`prod-approval.key`, `admin-approval.key`): created on the PC, never read by agents.
- Merging Lane-2 guard PRs.
