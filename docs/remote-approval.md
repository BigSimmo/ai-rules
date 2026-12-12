# Approving PC terminal steps remotely (Josh, 12 Dec 2026)

Josh should never need to type into a terminal on his PC. Steps that used to be "Josh runs this himself"
(git pull + `sync.sh`, `guard-tripwire.ps1 -Accept`, OpenClaw settings, Hermes config) are run by an agent
after Josh approves the exact command where he is. The ai-rules hooks still check every call, so the vital
set (patient UMRN+name, WA Health send, money, secrets, irreversible deletes, ESTOP, push to main) is
unchanged.

## How it works

1. **Claude Code on the PC, driven from the Claude app (Remote Control).** A thread starts a Remote Control
   session on the PC, or Josh runs `/remote-control` in an open session. When a guard returns "ask" (guard
   files, tripwire `-Accept`, Backups overwrite, merges of gated PRs, gcloud/Supabase/Railway writes), Claude
   Code shows its permission prompt in the Claude app; Josh taps Allow or Deny there. With
   `"inputNeededNotifEnabled": true` in `C:\Users\joshs\.claude\settings.json` he gets a push notification.
   Claude Code's own auto-mode checker is separate: its `autoMode` block (`docs/claude-code-automode.json`)
   lists Josh's own systems so routine admin isn't refused before the hooks see it.
2. **Hermes over Telegram.** Hermes's remote-ask route (`ask-allowlist.json`, Josh's private Telegram chat)
   already turns a guard "ask" into a Telegram yes/no. Production uses its own `/prod` command (HOOKS.md).
3. **Unattended agents (Paperclip runs, cron, Codex).** They cannot ask, so a vital step is parked: the agent
   marks its task blocked and assigned to Josh with the exact command; a Claude thread then runs it through
   route 1 once Josh says yes.

## Still Josh-only, by design

- Releasing an ESTOP (`node scripts/estop.mjs release`): the stop must be something an agent cannot undo.
- The production signing key file (`prod-approval.key`): created once by Josh, never read by agents.
- Merging Lane-2 guard PRs.
