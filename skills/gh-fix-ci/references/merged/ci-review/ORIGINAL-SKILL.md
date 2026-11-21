---
name: ci-review
description: GitHub Actions and CI review for workflow triggers, caching, secrets, matrix coverage, required checks, artifact handling, and flaky gates. Use when reviewing CI config.
---

# CI Review

Inspect workflow triggers, permissions, secret use, dependency install steps, cache keys, matrix coverage, concurrency, artifacts, required checks, and branch protection assumptions.

Prioritize skipped checks, overbroad token permissions, cache poisoning risks, non-reproducible installs, and flaky gates without clear diagnostics.

Recommend the smallest workflow change that improves confidence.
