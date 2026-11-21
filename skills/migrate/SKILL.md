---
name: migrate
description: Review and prepare Database schema migrations for safety, reversibility, privileges, RLS, locking, data preservation, and schema
---

# Migrate

1. Inspect migration order, current schema snapshots, generated types, dependent queries, and rollback expectations.
2. Review destructive operations, locks, defaults, nullability, backfills, function security, grants, and RLS.
3. Prefer additive, idempotent, staged changes with explicit validation and rollback.
4. Run static migration, grant, owner-scope, type, and focused unit checks offline.
5. Do not apply, reset, repair, link, or compare against live Supabase without explicit approval.
6. Report forward plan, rollback, data risk, compatibility window, and gated live proof.

## Merged skills (18 Oct 2026)

These former skills were folded into this one. Their full original instructions, scripts and references are kept under `references/merged/<name>/`; open the one that fits the task.

- `codebase-migrate`: Run large codebase migrations and multi-file refactors. Uses the Composio CLI to coordinate issue tracking, batched PRs, and CI verification while the agent executes the transforms locally across hundreds of files. Full original: `references/merged/codebase-migrate/ORIGINAL-SKILL.md`.
