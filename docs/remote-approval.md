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

## Still Josh-only, by design

- Releasing an ESTOP (`node scripts/estop.mjs release`): the stop must be something an agent cannot undo.
- The production signing key file (`prod-approval.key`): created once by Josh, never read by agents.
- Merging Lane-2 guard PRs.
