# Bound PC signer for Hermes Cloud approvals (no Telegram)

Status: draft. This is a guard change, so Josh must approve it before anything is installed on
the PC or on Hermes Cloud. Nothing here has been run against the live cloud.

## Why

Josh, 12 Dec 2026: no Telegram approvals, no confirm codes, no automatic rollback; "For approval… it
should be whatever agent I am talking to!". Hermes Cloud must still never approve its own requests
(Josh's "Keep it blocked" card, 02:00 UTC 12 Dec).

Hermes Cloud reported (PLAN-HERMES-NO-TELEGRAM-20261212-1003) that today's PC proof (v1) cannot carry
that approval safely. It records only the action, task ID, a 12-character hash and the signing time.
It does not record the chat, when Josh spoke, or the run, request and generation of the change, and
it is not bound to the full file list.

## What the PC signs (v2): two separate actions

Approve, before the change is applied:

`approve-cloud.ps1 -ApproveChange <PLAN-id> -RunId <run> -RequestId <prompt> -Generation <n> -Intent intent.json
 -Words "<Josh's exact words>" -SaidIn "<chat>" -SaidAt 2026-12-12T10:03:57+08:00 -SourceMessage <message ref>
 -From <relaying agent> [-Audience hermes-cloud:/opt/data] [-TtlMin 120] -Json`

Confirm, after the cloud has read the result back and issued a fresh challenge:

`approve-cloud.ps1 -ConfirmChange <PLAN-id> -TransactionId <txn> -AppliedSha <64 hex> -Challenge <from cloud>
 -Words ... -SaidIn ... -SaidAt ... -SourceMessage ... -From ... -Json`

The Ed25519 signature covers `b"hermes-pc-approval-v2\x00"` followed by the canonical JSON of the payload:
`sort_keys`, separators `,` and `:`, UTF-8, `ensure_ascii=False`. The prefix separates these signatures from
v1 and from any other use of the key. The same public key as today is used.

| field | in | meaning |
|---|---|---|
| `v` = 2, `action` | both | `approve-change` or `confirm-change`. One action never counts as the other |
| `audience` | both | the cloud instance, default `hermes-cloud:/opt/data` |
| `plan_id` | both | the release |
| `operator_words`, `said_in`, `said_at`, `source_message` | both | Josh's exact words, the chat, when (+08:00), a stable message reference |
| `relayed_by` | both | the PC agent passing his words on (provenance, not authority) |
| `issued_at`, `expires_at`, `nonce` | both | at most 2 hours; single use |
| `run_id`, `request_id`, `generation` | approve | the cloud run, the current approval prompt, the execution generation |
| `intent`, `intent_sha256` | approve | ordered `{path, before, after}` (`before` null for a new file); paths POSIX, relative to `/opt/data` |
| `files`, `bundle_sha256` | approve | final bytes: sorted `{path, sha256=after}` and its hash |
| `transaction_id`, `applied_sha256`, `challenge` | confirm | the applied transaction, its read-back digest, the cloud's fresh challenge |

The PC refuses to sign when any of these hold:
- A field is empty.
- `said_at` has no +08:00 offset, is in the future, or is more than 2 hours old.
- The expiry is over 2 hours.
- A path is absolute or Windows-style, or contains `.`, `..` or an empty segment.
- A path appears twice, or there are more than 64 entries.
- A hash is not 64 lowercase hex characters.
- The JSON contains a duplicate key.
- The words contain a secret or patient identifier.
- It is running inside an incoming SSH session, so Hermes Cloud cannot sign for itself.

Both modes only print the proof. Delivering it to Hermes Cloud is a separate step.

`test_vectors.json` is a set of fixed-key vectors, made with a test-only key, never the real one. The cloud
verifier must reproduce its bytes and digests exactly, which checks that Windows and the cloud
canonicalise JSON the same way.

## What Hermes Cloud must verify (reference: `bound_signer.py`)

`verify_approve()` checks a proof against the **authoritative pending record the cloud reads itself**.
Generation and request come from that record, never from the proof. It checks, in order:
1. The fields are exact for the action.
2. The signature is valid, with the domain prefix.
3. `v` is 2 and the audience matches.
4. The time window holds.
5. The intent is well formed and its hashes match.
6. `plan_id`, `run_id`, `request_id`, `generation` and `intent` equal the pending record.
7. The pending request has not expired, and Josh's words do not predate the prompt.

`authorize_under_lock()` is the apply gate. Inside the same lock the writer holds, it re-reads the pending
record, runs `verify_approve()`, and checks every target's current hash against `before`. A new file must
not exist yet; any difference is drift. Only after all of that does it consume the nonce, which is persisted
atomically, and run the caller's `apply(intent)` (the backup and write). The lock is held until the write
finishes. A refused proof never burns a good nonce, and simultaneous submissions authorise and write exactly once.

`verify_confirm()` / `confirm_under_lock()` form the keep gate. They bind the proof to `transaction_id`, to
`applied_sha256` from the read-back, and to a challenge issued after the read-back. **Josh's decision
(`said_at`) must itself come after the challenge.** Signing after it is not enough. Both the challenge and the
nonce are single use, and `keep(txn)` runs inside the same hold of the lock.

## One-time bootstrap (old guard to new guard)

1. Hermes stages its final no-Telegram bundle and reports the exact file list and SHA-256s.
2. Josh approves that exact bundle in whichever chat he is using; the PC agent relays his words.
3. A PC agent installs it through the current guard's normal apply path with the existing v1 proof.
   The old guard arms its rollback timer as usual.
4. Before the timer fires, a PC agent keeps it with the existing `-ConfirmTask` v1 proof. No Telegram.
5. From then on the new guard accepts only v2 proofs, and a hand-run `restore` remains.

Hermes Cloud's answer on whether this works with its current guard is recorded below.

### Hermes Cloud's answer

Job PLAN-HERMES-BOUND-BOOTSTRAP-Q-20261212-1014 (12 Dec 2026, source inspection only, nothing run):
**No. The bootstrap above does not work with the current guard, and no supported no-Telegram route exists today.**

- **Step 3 is the first hard failure.**
  - `-ApplyGuard` only returns a proof and starts no writer.
  - `-ApplyBundle` signs `apply-bundle`, but the cloud CLI wants `apply-guard` for guarded targets such as
    `preflight_rollback.py`. It also uses a different manifest format: `{path,before,after,source}`, with
    2-16 targets.
  - The inbox route requires a native Telegram approval message ID.
  - Even a correctly authorised legacy apply arms a 15-minute rollback and calls the Telegram notifier.
- **Step 4 may work for a legacy transaction.** `-ConfirmTask` v1 can confirm a pending legacy transaction
  with the same PLAN ID. But the confirmation runs the newly installed file, so a v2-only replacement may
  reject it or be unable to read the old journal.
- **Smallest workable route, in Hermes's view.** A separately authorised, independently reviewed,
  owner-operated bootstrap for one exact release. It would need:
  - authenticated owner approval of the full ordered intent;
  - the same locked writer and pre-armed rollback;
  - an independent owner confirmation after readback;
  - a confirm/recovery path pinned outside the files being replaced.
  Test it in scratch first, covering expiry, restart, drift and failed confirmation. Josh must approve the
  bootstrap route itself; an agent relay does not authorise it.

### Changes Hermes asked for in v2: now in this PR

All of these are built and tested above:
- paths relative to `/opt/data`;
- a signed ordered intent hash;
- generation and request taken from the cloud record;
- an audience field and a source-message reference;
- rechecks and the nonce under the commit lock;
- confirmation as a separate signed action with a fresh challenge;
- strict JSON and shared vectors.

Still open: Hermes noted that reusing the key is acceptable only if agents can't mint proofs from arbitrary
words. Today any local PC agent with Josh's words can run the signer. The words, chat and message reference
are recorded, but nothing on the PC checks them against the real chat. Closing this would mean the signer
reads the source message from the chat service itself, which no current route supports. Josh should
accept or reject this residual risk explicitly.

### Scratch bootstrap built by Hermes Cloud

Job PLAN-HERMES-BOUND-BOOTSTRAP-BUILD-20261212-1028 (12 Dec 2026). Scratch only: nothing live, no Telegram,
no approval asked.

- **Release and digests.** RELEASE_ID `PLAN-HERMES-BOUND-BOOTSTRAP-BUILD-20261212-1028`. These are scratch
  rehearsal values, never to be signed for live use:
  - BUNDLE_SHA256 `627ce7f8…5dda55`;
  - INTENT_SHA256 `1ba06b13…bb71ab`.
- **What it built.** A one-release supervised bootstrap:
  - It installs a replacement entry point and leaves the legacy helper untouched.
  - Backup, read-back, confirm and manual restore live in a separate pinned runner (`pinned_guard.py`),
    outside the files being replaced.
  - Unconfirmed bytes stay with a backup and no timer, and the new entry point refuses use until confirmed.
  - Pending legacy work blocks the bootstrap; it is never cleared or migrated.
- **Bindings exercised.** `plan_id` = the release ID. `run_id` and `request_id` come from the runner's
  pending record. `generation` comes from that record (a new request bumps it), never from the proof.
  Audience is `hermes-cloud:/opt/data`. The intent is one ordered entry for `scripts/bound_change_guard.py`.
- **Tests: 23/23 passed.** 20 cover the bootstrap and guard:
  - proof and request expiry, and a stale generation;
  - drift before and after the read-back;
  - replay and concurrent submissions;
  - the process killed just before and just after the file swap;
  - an absent, wrong or expired confirmation;
  - manual restore after expiry and after keep, including restoring a new file;
  - legacy journal bytes and deadlines kept.
  The other 3 check the PC vectors from this PR at `6e5a645`. Both envelopes verify, and the
  signing-bytes digest matches.
- **Findings, both now fixed in this PR:**
  1. The confirm vector had Josh's words (10:25) before the challenge (10:29). The verifier now requires
     `said_at` at or after the challenge. That case is kept as a negative test, and the vectors are regenerated.
  2. `authorize_under_lock()` released the lock before the caller wrote. It now takes `apply(intent)` (and
     `confirm_under_lock()` takes `keep(txn)`), which run inside the same hold. The tests assert the lock is held.
- **Still needed before any live proposal.** The production install and recovery path must be:
  - separately authorised;
  - independently reviewed;
  - run by Josh.
  It must also protect the runner, key and journal from the agent, use the exact production paths and
  baseline hashes, and keep the native approval wherever current policy still requires it. The open question
  of who can make the PC sign (above) also has to be settled.

## Tests

- `python -B test_bound_signer.py`: 31 tests using throwaway keys plus the fixed test-vector key, with no SSH
  or network. They cover:
  - every signed field;
  - matching the authoritative pending record;
  - generation taken from the cloud record;
  - audience and the signing-domain prefix;
  - the time window, an expired request, and a decision that predates the prompt;
  - path rules and bad intents;
  - empty fields, sensitive words and duplicate JSON keys;
  - the apply gate: replay, drift (including a new file that already exists), generation moving inside the
    lock, 8 concurrent submissions authorising once, and the nonce store across a restart;
  - the confirm gate: once only, bound to the transaction, approve and confirm not interchangeable, and a
    confirmation that predates its challenge;
  - the shared vectors;
  - the CLI minting both proof types and refusing an incoming SSH session or partial fields.
- `powershell -NoProfile -File test-approve-cloud-bound.ps1`: wrapper routing and refusals, with no key read.
