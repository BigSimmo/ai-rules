> **Superseded 19 Dec 2026 (full autonomy, guard strip):** Josh removed this approval step. Kept for history only (see the 19 Dec 2026 entry in the standing decisions).

# Hermes Cloud: no Telegram approvals, no confirm codes, no automatic rollback

Approved by Josh on 12 Dec 2026 in the Claude app:
- 09:44 AWST, decision card "What should happen with Hermes's confirm codes now?", option "No Telegram, no rollback".
- 09:43 AWST: "No reverse", "I don't want telegram anymore as a backup".
- 09:45 AWST: "Complete this and remove it for me and follow end to end and ensure removed for all agents that no
  more telegram required. And you get rid of this system please and pass the changes along reliably without
  needing to send a message".

This replaces the earlier auto-keep plan (auto-keep is not wanted: no automatic undo).

Delivery: an agent on the PC sends this file's TASK section to Hermes Cloud with
`ask-cloud.ps1 -Task ((Get-Content -Raw cloud/PLAN-HERMES-NO-TELEGRAM.md) -split '(?m)^## TASK\s*$')[1].Trim() -PlanId HERMES-NO-TELEGRAM-<yyyyMMdd-HHmm> -Wait`.
Josh never sends anything himself.

## TASK

Josh approved this change on 12 Dec 2026 in the Claude app (quotes above; relayed from the PC by an agent).
Telegram is no longer an approval route for anything. Do exactly this:

1. Back up `/opt/data/scripts/preflight_rollback.py` and every config, skill or instruction file you change to
   `/opt/data/backups/<name>.before-HERMES-NO-TELEGRAM`, and report each path.
2. Retire the confirm-code and rollback system: config changes apply directly once approved, with the backup
   kept as the manual undo. No rollback timer is armed, `tick()` never restores on its own, and no
   `Confirm PLAN-...` code is ever asked for. Leave the `restore` command working so a person can undo by hand.
3. Where a step still needs Josh (hook scripts, hardstops, guard files, hard-line list), the approval comes
   from whatever agent he is talking to at the time (Josh, 12 Dec 2026: "For approval… it should be whatever
   agent I am talking to!"). If he is talking to you directly, ask him there. Otherwise accept his approval
   relayed from the PC route (`approve-cloud.ps1` / `--operator-proof`, or the cloud inbox): his exact words,
   time, chat, target and scope, bound to the current run ID, request ID and execution generation. Never send
   him a separate Telegram request for work he started elsewhere.
4. Rules syncs to the managed block in `SOUL.md` need no approval and arm nothing.
5. After any applied change, send one short informational line (no question, no code), e.g.
   `Applied PLAN-X; backup at /opt/data/backups/...`.
6. Update your own instructions and skills that tell Josh to send a code, tap Apply or reply in Telegram so
   they say: ask in the Claude app; the PC relays his words.
7. Tests: (i) an applied change arms no rollback and never restores; (ii) a relayed approval with matching
   run/request/generation is accepted; (iii) a relayed approval with a stale generation is refused; (iv) a
   Telegram "Confirm PLAN-..." message no longer changes anything; (v) `restore` still works by hand. Run them
   and the existing tests.
8. Report on their own lines: `NO_TELEGRAM=installed`, the guard path, test counts, and backup paths.
   Do not change ESTOP, money, patient-data or WA Health send rules.
