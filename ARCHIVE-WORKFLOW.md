# Maintained archive workflow

The archive shortcut preserves useful settled context and unfinished work from the accessible thread. Paperclip (the one task board) retains current task status; Supermemory receives a curated, repository-scoped mirror through the host's existing sole writer.

The maintained payload is [skills/archive/SKILL.md](skills/archive/SKILL.md), with its [receipt contract](skills/archive/references/receipts.md). `codex-archive-trigger.mjs` is the matching maintained reminder source for a native UserPromptSubmit registration. It recognizes explicit shortcuts and emits context only; it does not save, alter a task or grant permission.

Both `archive` and `/archive` are supported, ignoring surrounding whitespace and case. The hook directs the agent to read the full installed skill before ledger or memory actions. A reminder alone is not the receipt procedure. Keep independently installed Cursor and Antigravity archive skills aligned with the same receipt and sole-writer contract; discoverable older copies can otherwise select conflicting rules. Quoted commands and ordinary mentions remain inert.

## Existing delivery and ownership

Use the current native client and the repository's existing reviewed delivery/maintenance route. Read [MAINTENANCE.md](MAINTENANCE.md) and the host's current memory policy before changing any installed copy. Reconcile original/current/proposed versions, back up affected installed files and preserve unrelated notes, hooks and active owners.

This source addition does not install or replace an existing native skill. A newer local Archive Thread / Sync Project Ledger package keeps its own planner and reconciliation contract. Differing same-name skills need source reconciliation, not a second shadowing copy. Cursor GUI and ordinary web/phone chat settings remain distinct from filesystem-based client configuration. A cloud environment needs its own supported persistent setup.

The general installer in draft PR #9 remains separately owned; use its current reviewed delivery contract and explicit operating limits. This change adds archive-specific source and diagnostics; it does not supply another installer or commission that proposal. Shared every-chat memory policy and cloud reminders already delivered by earlier PRs remain unchanged.

## Diagnose a pending receipt without replay

`inspect-archive-receipt.py` correlates a selected Windows archive batch with the exact native adapter note hash in its existing local ledger. It requires a fingerprint-bound final note, explicit paths, the installed guard's validation and an identity-checked immutable snapshot. WAL/journal/shared-memory sidecars cause refusal and database stability is rechecked. No credential, network, save, new ledger or receipt mutation is involved. The receipt contract documents its outcomes and their limits. A zero-match result is not permission to retry; an old receipt without a bound note cannot establish batch acceptance.

Keep one task identity. Preserve the private attempt and canonical source evidence. Resolve only from the matching batch, namespace, writer and genuine source receipt. A current inspection timestamp must not promote older events into a newer task status. The existing memory_status tool remains the first metadata check for overall adapter health; this inspector adds exact selected-note correlation.

## Verification

Run `node --test test-codex-archive-trigger.mjs`, `python test-inspect-archive-receipt.py`, the root-budget check and `git diff --check`. These are offline checks. For actual inclusion use a bounded native prompt render in the intended client/home; instruction discovery, native callback dispatch, accepted saving, source processing, extraction and later retrieval are separate evidence states.

Use a legitimate eligible task fact for any separately authorised live acceptance check. Never create synthetic memories merely to prove activity. No source/configuration assertion proves universal operation across every chat or client. A missing provider setting or optional destination does not block independent authorised work.
