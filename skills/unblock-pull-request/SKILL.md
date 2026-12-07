---
name: unblock-pull-request
description: Diagnose and unblock failing PR checks, review comments, conflicts, and approval gates (aligned with gh-fix-ci).
---

# Unblock Pull Request (Aligned with `gh-fix-ci`)

Single workflow for getting an open PR from failing or blocked to merge-ready.

## Steps
1. **Inspect PR state:** Run `gh pr view` and `gh pr checks` to classify blockers: failing CI, unresolved review threads, merge conflicts, draft status, or missing signed approval tag (`rules-approval`).
2. **Fix CI failures (`gh-fix-ci` alignment):** Read failing job logs (`gh run view --log-failed`), reproduce locally in an isolated worktree, fix the root cause, run local verification gates, and push to the PR branch.
3. **Resolve review comments:** Address confirmed issues, reply with commit SHA + verification evidence, and resolve threads once verified.
4. **Respect hard lines:** Never force-push `main`, never self-sign `rules-decision/*` tags, and never auto-merge gated or deploying repos. If only Josh's signed tag or S2/S3 decision remains, report the exact one-line next action.
