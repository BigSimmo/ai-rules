---
name: pr-unblock-swarm
description: Use when authorized to address named PR conflicts, CI failures or human/bot review feedback; local-only work stops before remote changes.
---

# PR Unblock Swarm

Establish the requested PRs, repository, base/head, checkout ownership and authorized stage. Separate diagnosis, local repair, commit, publication, replies, resolution, review-state changes and merge. This skill grants none of those actions. Follow current host hierarchy, project safeguards, spending gates and mandatory review floors. Do not launch provider/API reviews, agents or paid CI merely because this skill is selected.

## Bundled helper

Use this installation's own `scripts/pr-unblock-tool.mjs` (absolute path below) with Node. Each host retains its deliberate user-owned mirror; do not invoke another host's stale helper or edit plugin caches.

`C:/Users/joshs/.claude/skills/pr-unblock-swarm/scripts/pr-unblock-tool.mjs`

| Command | Contract |
| --- | --- |
| `inspect owner/repo pr...` | Read complete paginated review threads, every thread's comments, reviews, checks and REST issue comments. Errors/truncation fail the command; only `complete: true` supports complete-collection claims. |
| `conflict-report worktree [base-ref]` | Local `merge-tree` report using resolved commit IDs; no merge or remote operation. |
| `resolve-threads --spec file.json` | Authorized replies/resolutions for explicit approved thread IDs only, bound to one repository/PR/head. Legacy positional repo/`--sha` arguments are rejected rather than ignored. |

Both inspect and resolution use real `gh` only in normal authorized use. Offline tests inject mocks. Do not run them against real PRs for a local-only task.

## Resolution schema version 2

```json
{
  "schemaVersion": 2,
  "repository": "owner/repo",
  "pr": 123,
  "headSha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "approvedThreadIds": ["THREAD_FIXED", "THREAD_NO_CHANGE"],
  "items": [
    {"threadId":"THREAD_FIXED", "feedbackVersion":"<64-character fingerprint copied from inspect>", "disposition":"fixed", "sha":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "body":"Addressed the concrete defect.", "evidence":"Published fix at this head; scoped check and result identity."},
    {"threadId":"THREAD_NO_CHANGE", "feedbackVersion":"<64-character fingerprint copied from inspect>", "disposition":"no-change", "body":"The existing behavior is intentional for this input.", "evidence":"Approved no-change rationale and supporting source/test."},
    {"threadId":"THREAD_PARKED", "feedbackVersion":"<64-character fingerprint copied from inspect>", "disposition":"park", "body":"Deferred suggestion.", "evidence":"Approved deferral; leave open."}
  ]
}
```

Copy each thread's `feedbackVersion` from a fresh complete `inspect` response; the placeholders above are deliberately not executable approvals. The version binds thread ID, resolved state, ordered comment IDs, update times and full bodies. It detects body changes even if an ID/timestamp stays unchanged. Legacy version 1 specs fail clearly: inspect and obtain approval for the current snapshot; never invent, refresh or strip a version to force a pass. Unknown fields, duplicates, invalid/full-head-mismatched SHA, missing reply/evidence/version and unknown arguments fail before writes. Only `fixed` and explicit `no-change` may appear in `approvedThreadIds`. `park`, `needs-clarification`, `out-of-scope`, omitted and newly arrived threads remain open. If a no-op acknowledgement should close, record an approved `no-change` disposition with its provenance. Triage approval alone does not approve closure; the exact selected IDs and applicable fix/reply evidence must be established.

The helper preflights every selected thread against paginated membership, repository/PR identity and the expected current head before writing. It re-reads complete feedback and checks target/head/version before reply and resolution. Any new or edited feedback invalidates approval; an unresolved prior action marker is ambiguous with a reopened thread and cannot authorize another resolution. Fix evidence must refer to the published current head; `no-change` never follows merely from a missing SHA. Put no credentials or private/clinical data in specs or replies.

A deterministic marker binds reply content to its target/disposition and approved feedback version. An identical completed retry is a read-only `already-resolved` acknowledgement only when the original feedback plus that exact reply still match. An unresolved or reopened marker always stops; GitHub state cannot reliably distinguish partial failure from a bare reopen. After a partial reply, inspect current feedback and obtain a fresh version 2 disposition approval that explicitly allows a new reply before resolution. The old reply remains; there is no automatic adoption, deletion or edit. Do not blindly rerun a stale spec, and do not treat a fresh fingerprint as fresh approval. Concurrent remote writers can still race between the last read and mutation: serialize this workflow per PR and reconcile manually if state disagrees. GitHub offers no atomic feedback/head-conditional resolution transaction. No reply/resolution is rolled back automatically.

## Repair sequence

Collect complete feedback and classify content before filtering. Retain actionable bots, author clarifications and human feedback. Suppress only demonstrated duplicates or status/no-op content, recording why. Track resumable feedback by repository, PR, full head SHA and stable thread/comment IDs, retaining the exact inspected feedbackVersion, disposition, evidence, approval provenance and processing state. On resume, re-inspect complete feedback and compare head, identities, state and versions before continuing. Obtain fresh approval for new or changed feedback or ambiguous partial/reopened actions under the schema version 2 rules above; keep parked, clarification and out-of-scope items open. Queue records grant no reply, resolution, publication or handoff authority.

Use separate owned checkouts for independent PR repair when needed. Delegate only when permitted and useful, reading the current allocation policy first. Compare both sides to the actual merge-base and preserve their unique required behavior. Admit every edited/deleted/renamed path through project ownership checks; a conflict is not a file takeover grant. Format owned paths and run focused checks plus required gates, preserving existing full/project floors and stage-specific exceptions.

Commit/push only with applicable authority. After authorized publication, verify remote head then prepare explicit dispositions with provenance. Do not bulk-close every unresolved thread, issue bot commands, dismiss reviews or re-request reviews without applicable communication/review-state authority. Report local proof, hosted checks, resolved IDs, untouched IDs, failures and remaining blockers distinctly.
