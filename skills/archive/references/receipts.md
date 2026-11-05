# Archive receipt contract

Keep the existing project receipt route; do not create another ledger. Private receipts contain only curated pending content and minimal metadata. The primary task record provides shared coordination where available.

## Selected-batch identity

Finalize the note first. Normalize strings to Unicode NFC and LF line endings. Form an object containing verified project, explicit namespace, selected facts, canonical task IDs/status/evidence and note={topic_key,content} for the exact final note. Sort facts by stable topic key and tasks by canonical ID; serialize recursively sorted keys with compact separators and UTF-8, then SHA-256 those bytes. The inspector preserves this already-selected array order rather than silently repairing it. Exclude invocation timestamps and volatile processing state. Retain the normalized selected payload alongside its hash.

The fingerprint must cover the final note's topic and content. Otherwise a valid fingerprint for batch B could be paired with previously saved A's body and falsely resolve B. Keep the full batch fingerprint and attempt identity in receipt metadata, outside that note, to avoid a circular hash. Preserve the note's source dates; do not create a new dated version merely because the same selection was inspected again.

Saved batch A remains saved when B is pending. Replayed A is a no-op. Retain legacy successful fingerprints and source IDs without inventing a new operation identity for them. A SHA-256 of this selected payload is different from the commissioned adapter's hash of its final note body; compare each against the appropriate receipt.

Before making a save request, persist the private attempt and confirm any required shared task attempt. Include a unique `attempt_id` (not a conversation ID), namespace, batch fingerprint, `state=attempting`, writer reference and source date. Append a terminal receipt after actual acceptance, with the same attempt/namespace/fingerprint/writer and the accepted source ID plus observed storage state. That matching terminal record resolves the earlier attempt; keep both in history. Unresolved overlapping attempts block automatic resubmission. Source-event chronology stays separate from inspection time.

## Lifecycle timing

A final-response note marker requests the commissioned bridge to act after the response. The current response can report only a prepared handoff; it cannot claim an accepted source ID. Later authorised receipt handling may resolve that same attempt from actual bridge evidence. Missing evidence, a failed canonical writeback or an unknown outcome never authorizes another marker or create.

Local Codex and Claude retain the installed lifecycle writer. Hermes retains its verified summary provider. Other local clients use only their current commissioned route. Cloud uses its exposed official authenticated tool with explicit namespace. Per-note privacy, size, call, duplicate and uncertainty bounds still apply. A receipt protocol grants no access or spending authority.

## Read-only Windows diagnosis

Use the maintained inspector against explicit, trusted paths:

```powershell
python C:/Users/joshs/ai-rules/inspect-archive-receipt.py --receipt <existing-private-selected-batch.json> --adapter-root C:/Users/joshs/LocalNotes/BasicMemory/curated-supermemory
```

The inspector validates the payload fingerprint and bound final note using the installed guard's pure candidate normalization. It reads the existing policy's ledger identity and ledger through a sidecar-free immutable, query-only snapshot. Existing WAL, journal or shared-memory sidecars cause refusal; they must not be ignored or checkpointed by this tool. It rechecks sidecars and database metadata afterwards. This is a stability check, not an atomic transaction with uncooperative writers. It never invokes saving, the provider backend or a credential loader. It neither changes the receipt nor reconciles Notion automatically. Keep note bodies out of its output.

Interpret the returned evidence conservatively:

| Result | Meaning | Next action |
| --- | --- | --- |
| `recorded_acceptance` | An exact namespace/topic/body-hash ledger entry has an accepted source ID | Inspect its recorded state, preserve the existing attempt and verify source evidence through the supported route when needed before canonical writeback |
| `accepted_ingestion_failed` | An exact accepted source is recorded with failed ingestion | Preserve that outcome; it does not establish stored/extracted memory or authorize another create |
| `not_admitted` | No exact reservation was found in the inspected, identity-matched ledger | The bridge may not have admitted the request yet. This is not proof of remote absence and never permission to retry |
| `unresolved` | The exact request is reserved or delivery is uncertain | Keep pending and do not resubmit |
| `conflict` / blocked validation | Identity, topic, source or evidence is inconsistent | Reconcile that evidence; do not select a convenient unrelated source |
| `unbound_receipt` / blocked legacy input | The old fingerprint does not bind the final note | Preserve the original attempt and seek genuine original evidence; never add a binding silently and call it historical proof |

Recorded `verified_source` is the local ledger's historical verification state. It is not a fresh provider read, extraction proof or semantic retrieval. An unrelated historical accepted source does not resolve this batch. Ledger identity mismatch, a missing ledger or malformed receipt fails closed without creating replacement state.
