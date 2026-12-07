---
name: reconcile-before-retry
description: Verify whether a send, post, dispatch, or create already succeeded before retrying, reusing idempotency keys.
---

# Reconcile Before Retry (L4-10 / L7.13)

Never blindly retry a mutating call (email/draft, message post, PR/comment create, Notion/Supermemory write, or Cloud Hermes dispatch) after a timeout or uncertain error.

## Steps
1. **Check prior outcome first:** Query the target system by returned ID, scoped listing, git/PR state, or `dispatch-cloud.ps1 -Status <run_id>` to confirm whether the first attempt landed.
2. **Reuse idempotency keys:** When retrying an unconfirmed Cloud Hermes dispatch or API write, pass the same `-IdempotencyKey` (or request key / `topic_key`) so the receiver deduplicates instead of double-executing.
3. **Stop on duplicate or partial state:** If the write already succeeded (fully or partially), reconcile the state rather than creating a second copy, and record the verified ID in your receipt.
