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
   Claude Code's own auto-mode checker is separate: its `autoMode` block (`docs/claude-code-automode.json`, added by PR 295; until that merges, see that PR)
   lists Josh's own systems so routine admin isn't refused before the hooks see it.
2. **Hermes over Telegram.** Hermes's remote-ask route (`ask-allowlist.json`, Josh's private Telegram chat)
   already turns a guard "ask" into a Telegram yes/no. Production uses its own `/prod` command (HOOKS.md).
3. **Unattended agents (Paperclip runs, cron, Codex).** They cannot ask, so a vital step is parked: the agent
   marks its task blocked and assigned to Josh naming the action only (never secrets or patient details); a
   Claude thread works out the exact command at run time and runs it through route 1 once Josh says yes.

4. **Admin (elevated) PowerShell from any agent.** UAC cannot be safely switched off for agents, so a one-time
   elevated helper does it instead (`scripts/admin-broker/`). The agent files the exact command:
   `node scripts/admin-broker/admin.mjs request "<PowerShell command>" --reason "why" --by "<agent>"`, then shows
   Josh the command in the chat he is using and asks him to reply `/admin yes <id>` in his Hermes Telegram DM
   (`/admin list` shows waiting requests, `/admin no <id>` refuses). The Hermes `admin-approve` plugin signs that one
   command with `admin-approval.key` (agents are refused that file); the elevated task `AgentAdminBroker` runs it once
   within a minute and writes the output to `results/<id>.json` (`admin.mjs status <id>`). Encoded, hidden and
   download-and-run commands are refused, the vital hardstops and ESTOP still apply, approvals expire after 15 minutes,
   and the elevated code and its state live in admin-owned `C:\ProgramData\AgentAdminBroker` (agents may add
   requests, approvals and refusals there, but never delete a refusal or a single-use marker). Install once, elevated:
   `scripts/admin-broker/install-admin-broker.ps1`, then enable the `admin-approve` Hermes plugin.

## Still Josh-only, by design

- Releasing an ESTOP (`node scripts/estop.mjs release`): the stop must be something an agent cannot undo.
- The production and admin signing key files (`prod-approval.key`, `admin-approval.key`): created on the PC, never read by agents.
- Merging Lane-2 guard PRs.
