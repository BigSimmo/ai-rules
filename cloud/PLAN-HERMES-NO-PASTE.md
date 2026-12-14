# Hermes Cloud: Josh never pastes (Josh, 14 Dec 2026)

Josh, 14 Dec 2026 21:51-21:52 AWST: "i am still needing to paste things in hermes cloud... you need to remove this!!!!",
"I should not need to!", "Fix this so it is not required! and you can tell it directly".

## Problem

The skill ledger staging was refused on 14 Dec: Hermes Cloud wanted Josh's confirmation in his private Hermes chat. Earlier,
JOSA-551 staging needed Josh to paste a Stage sentence into that chat. Staging changes nothing live, so it needs no Josh step.

## New model

1. **Staging is review-only, no Josh step.** Any project agent (Claude threads, Codex, PC Hermes, OpenClaw, Paperclip agents)
   may ask Hermes Cloud directly (API :8642 via `dispatch-cloud.ps1` / `sync_cloud_fast.py`, a Paperclip issue, or the cloud
   inbox) to stage `/skills`, `self-heal-begin` bundles in scratch, candidate guard/config bundles and diffs. Hermes stages and
   reports the pending id / PLAN id and sha256. It never demands Josh's confirmation in its own chat for staging.
2. **Routine activation, no Josh step.** Skills and agent instruction text follow Josh's 12 Dec 2026 rule. An agent other than
   the stager reviews the diff, approves with `approve-cloud.ps1 -Skills <id>` (PC side), and reports in one line.
3. **Hard-line / guard activation: one tap.** Hermes Cloud guard files, `config.yaml`, hooks, hardstops, deploys, billing,
   unrecoverable deletes, clinical sign-off, WA Health send, patient data, secrets. Josh gives one card tap or a plain yes in
   his Claude chat. The thread builds the exact canonical line (`Apply bundle PLAN-x <sha>`, `Apply guard PLAN-x <sha12>`,
   `Confirm PLAN-x`, `Keep ...`) and runs the PC-signed proof (`hermes-pc-control/approve-cloud.ps1`, Ed25519) itself. The
   proof's `operator_words` carry the line; `source`/the record carries chat, time and card id. One tap covers Apply, then
   Confirm and Keep once the post-change health check passes, for that exact plan id and sha; a new sha needs a new tap.
   Hermes accepts these signed proofs as Josh's approval and never requires him to type in Hermes's chat, Telegram or Desktop.
4. **No impersonation.** A relayed approval quotes a real tap or message from Josh in his Claude chat with time and target. No
   agent signs a hard-line action without one.

## Message to Hermes Cloud

Send via `dispatch-cloud.ps1`:

> Policy change from Josh, 14 Dec 2026 21:51 AWST ("I should not need to paste things in Hermes Cloud"). (1) Staging is
> review-only and needs no Josh step: when any of Josh's project agents asks you (API, Paperclip issue or cloud inbox) to
> stage `/skills`, `self-heal-begin` bundles in scratch, candidate guard/config bundles or diffs, do it and report the pending
> id or PLAN id and sha256. Never ask Josh to confirm or paste in your own chat for staging. (2) Skills and instruction text:
> an agent other than the stager approves with `approve-cloud.ps1 -Skills <id>`; no Josh step. (3) Guard files, config.yaml,
> hooks, hardstops, deploys, billing, unrecoverable deletes, clinical sign-off, WA Health send, patient data, secrets: accept a
> PC-signed Ed25519 proof from `approve-cloud.ps1` whose `operator_words` carry the canonical line and whose PC audit log names the
> Claude chat, time and card id of Josh's tap; one tap covers Apply, Confirm and Keep for that plan id and sha. Never require
> Josh to type in your chat, Telegram or Desktop. (4) Never accept an agent's own say-so as Josh's. Please: save a copy of
> /opt/data/SOUL.md first, then update the part of SOUL.md outside the shared-core markers, and your own memory, to remove any
> rule that makes you demand Josh's words in your own chat for staging. Reply in one line with the saved copy path.

## Undo

Revert the PR that carries this plan. Hermes restores its saved SOUL.md copy.
