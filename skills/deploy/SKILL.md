---
name: deploy
description: Review Database deployment configuration, environment parity, build and boot behavior, workers, migrations, health checks, and
---

# Deploy

1. Map web, worker, database, build, start, health, environment, migration, and rollback responsibilities.
2. Inspect deployment manifests and environment contracts without printing secrets.
3. Run static config, offline build/boot, and environment-parity checks selected by risk.
4. Check ordering, zero-downtime compatibility, health timeouts, restart behavior, and rollback.
5. Treat hosted deployments, provider dashboards, production health, secrets, and live databases as approval-required.
6. Report configuration proof, blockers, rollback readiness, and exact gated deployment action.

## Merged skills (18 Oct 2026)

These former skills were folded into this one. Their full original instructions, scripts and references are kept under `references/merged/<name>/`; open the one that fits the task.

- `deployment-review`: Deployment pipeline review for build outputs, environment config, release gates, rollbacks, migrations, previews, hosting settings, and production risk. Use when reviewing deployment readiness. Full original: `references/merged/deployment-review/ORIGINAL-SKILL.md`.
- `release`: Assemble Database release-readiness evidence, risk-scoped local checks, governance proof, rollback notes, and approval-gated Full original: `references/merged/release/ORIGINAL-SKILL.md`.
- `release-readiness`: build, lint, typecheck, env vars, deployment risks Full original: `references/merged/release-readiness/ORIGINAL-SKILL.md`.
- `release-readiness-review`: Reviews build validation, linting/type-checking, target database checks, clinical governance preflight approvals, and environment Full original: `references/merged/release-readiness-review/ORIGINAL-SKILL.md`.
