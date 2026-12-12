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

## What the PC signs (v2, `approve-change`)

`approve-cloud.ps1 -ApproveChange <PLAN-id> -RunId <run> -RequestId <req> -Generation <n>
 -Manifest files.json | -BundleDir <dir> -Words "<Josh's exact words>" -SaidIn "<chat/agent>"
 -SaidAt 2026-12-12T10:03:57+08:00 -From <relaying agent> [-TtlMin 120] -Json`

The Ed25519 signature covers the canonical JSON (`sort_keys`, separators `,` and `:`, UTF-8) of:

| field | meaning |
|---|---|
| `v` = 2, `action` = `approve-change` | proof type |
| `plan_id`, `run_id`, `request_id`, `generation` | the exact pending change |
| `files` | sorted list of `{path, sha256}` for every bundle file |
| `bundle_sha256` | SHA-256 of the canonical JSON of `files` |
| `operator_words`, `said_in`, `said_at` | Josh's exact words, where he said them, when (Perth time) |
| `relayed_by` | the PC agent passing his words on |
| `issued_at`, `expires_at` | signing time; at most 2 hours later |
| `nonce` | random, single use |

The PC refuses to sign when any of these hold:
- A field is empty.
- `said_at` has no +08:00 offset, is in the future, or is more than 2 hours old.
- The expiry is over 2 hours.
- A path is malformed or contains `..`, or appears twice.
- The words contain a secret or patient identifier (`check_sensitive`).
- It is running inside an incoming SSH session, so Hermes Cloud cannot sign for itself.

The mode only prints the proof (token only). Delivering it to Hermes Cloud is a separate step.

## What Hermes Cloud must verify

`bound_signer.verify_bound()` is the reference. Hermes Cloud runs these checks in order before acting:
1. The proof has exactly the fields above and a valid signature from `pc-control\hermes-cloud-approver.pub`
   (the same public key as today).
2. `v` is 2 and `action` is `approve-change`.
3. `files` is sorted and well formed, and `bundle_sha256` matches it.
4. `plan_id`, `run_id`, `request_id` and `generation` equal the pending request. A different generation is
   refused as stale.
5. `files` equals the exact bundle it is about to write.
6. The proof is not expired, `issued_at` is not in the future, the window is at most 2 hours, and `said_at` is
   within that window.
7. The nonce has never been used. The nonce store must persist across restarts. The nonce is consumed
   only after every other check passes, so a refused proof can't burn a good one.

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

### Changes Hermes asks for in v2 (not yet in this PR)

- **Paths.** Use POSIX paths relative to `/opt/data`. Sign an `intent_sha256` over the ordered
  `{path,before,after}` intent as well as the final-bytes list.
- **IDs.** `request_id` is the current approval prompt. The verifier takes `generation` from its own run
  record, never from the proof. Add an audience field (this cloud instance/profile).
- **Owner decision.** Bind a stable source message reference. `said_in` and `relayed_by` are provenance,
  not authority. Reusing the key is acceptable only if agents can't mint proofs from arbitrary words.
- **Commit lock.** Under the commit lock, recheck the request, target hashes and replay state. Persist the
  nonce atomically.
- **Confirmation.** `approve-change` is not a confirmation. Confirmation would be a separate action bound to
  the applied digest and a fresh challenge.


## Tests

- `python -B test_bound_signer.py`: 15 tests, throwaway keys, no SSH or network. They cover:
  - a full proof verifies;
  - every signed field, if changed, fails;
  - a mismatched run, request, generation, plan or files fails;
  - a proof from another key fails;
  - a replayed nonce fails, including after a restart;
  - a failed check does not burn the nonce;
  - an expired proof fails, and an expiry over 2 hours is refused;
  - partial or empty fields are refused;
  - words with secrets or patient identifiers are refused;
  - the CLI mode mints a verifiable proof and refuses an incoming SSH session.
- `powershell -NoProfile -File test-approve-cloud-bound.ps1`: wrapper routing and refusals. No key is read.
