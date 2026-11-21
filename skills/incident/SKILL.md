---
name: incident
description: Triage recurring Database canary, CI, runtime, scheduled-task, and provider failures into reproducible causes, impact,
---

# Incident

1. Build a timeline from local logs, saved artifacts, workflow definitions, and known-good comparisons.
2. Classify the failure as deterministic code, fixture/data drift, schedule, concurrency, environment, quota, provider, or observability.
3. Reproduce offline with the smallest fixture, parser test, or triage artifact before editing.
4. Implement only safe local containment or correction and verify the exact failure path.
5. Do not query GitHub, hosted CI, Supabase, OpenAI, production logs, or providers without approval.
6. Report impact, cause confidence, fix, proof, remaining uncertainty, and gated live confirmation.

## Merged skills (18 Oct 2026)

These former skills were folded into this one. Their full original instructions, scripts and references are kept under `references/merged/<name>/`; open the one that fits the task.

- `postmortem`: Runs this framework's blameless postmortem workflow — reconstruct the incident timeline from evidence, drive five-whys to a mechanism-level root cause, and produce owner-and-due-date action items with a regression guard.... Full original: `references/merged/postmortem/ORIGINAL-SKILL.md`.
- `sentry-triage`: Diagnose Sentry issues without copy-pasting stack traces. Uses the Composio CLI to pull issue details, events, breadcrumbs, and suspect commits, then maps the frames to local source so the agent can propose a fix directl... Full original: `references/merged/sentry-triage/ORIGINAL-SKILL.md`.
