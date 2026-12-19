> **Superseded 19 Dec 2026 (full autonomy, guard strip):** Josh removed this approval step. Kept for history only (see the 19 Dec 2026 entry in the standing decisions).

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
2. **Routine activation, no Josh step.** The acting agent or subagent checks the diff and activates routine skills and instructions
   through the supported tool without a second agent. Only Josh can give reserved consent in the original chat.
3. **Hermes Cloud guard/config bundles: one tap.** Josh taps a card (or says yes) in the originating chat naming the plan id and
   sha. The thread runs `approve-cloud.ps1 -ApplyBundle PLAN-x -Manifest M -ExpectSha S -ApplyAndConfirm -ApprovalRef
   "<chat, card id, time>"` (PR 444): it builds the canonical lines itself, applies, waits for the health check and sends a
   freshly signed Confirm; if health fails it does not confirm and the guard auto-reverts. The signed payload is unchanged
   (`operator_words` = canonical line, `source` = agent name); where and when Josh approved is kept in the PC audit log
   (`approvals-audit.jsonl`), which Hermes cannot read. A new sha needs a new approval. Every other hard line (WA Health sends stay
   draft-only, clinical sign-off, patient data, secrets, deploys, billing, unrecoverable deletes) keeps its own rule.
4. **No impersonation.** A relayed approval quotes a real tap or message from Josh in the originating chat with time and target. No
   agent signs a hard-line action without one.

## Message to Hermes Cloud

Send via `dispatch-cloud.ps1`:

> Policy change from Josh, 14 Dec 2026 21:51-21:52 AWST ("I should not need to paste things in Hermes Cloud", "Fix this so it
> is not required! and you can tell it directly"). (1) Staging is review-only and needs no Josh step: when any of Josh's
> project agents asks you (API, Paperclip issue or cloud inbox) to stage `/skills`, `self-heal-begin` bundles in scratch,
> candidate guard/config bundles or diffs, do it and report the pending id or PLAN id and sha256. Never ask Josh to confirm
> or paste in your own chat for staging. (2) Skills and instruction text: the acting agent checks and activates routine changes
> without a second agent. (3) Your guard and config.yaml bundles: keep accepting the PC-signed proof
> exactly as your guard does now; the originating agent signs only after Josh's tap in the originating chat. Never require Josh to type
> in your chat, Telegram or Desktop. Every other hard line keeps its own rule. (4) Never accept an agent's own say-so as
> Josh's. Please save a copy of /opt/data/SOUL.md first, then update the part of SOUL.md outside the shared-core markers, and
> your own memory, to remove any rule that makes you demand Josh's words in your own chat for staging. Reply in one line with
> the saved copy path. This changes rule text only, not your guard.

Merge order: PR 444 (signer) before PR 443 (this text), since `-ApplyAndConfirm`/`-ApprovalRef` come from 444.

## Undo

Revert the PR that carries this plan. Hermes restores its saved SOUL.md copy.
