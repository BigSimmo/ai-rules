---
name: pr-sweep
description: Sweep open PRs across repos using triage buckets, flag armed auto-merge, and route fixes to unblock-pull-request.
---

# Open PR Sweep (C33 / L7.13)

Single-owner open-PR sweep workflow across Josh's repositories.

## Steps
1. **Collect open PRs & triage buckets:** Accept L6-08 triage buckets (or run `gh pr list` + `scripts/audit-armed-prs.py`) to classify every open PR by repo, draft/ready state, CI status, auto-merge state, and gated-file status.
2. **Audit safety first:** Flag any armed auto-merge on gated or deploying repos (never disarm or close PRs without explicit authorisation).
3. **Route fixes (L6-20 2-attempt cap):** Hand failing non-gated PRs to `unblock-pull-request` (one writer per branch/worktree). Never edit gated files, guards, or workflow permissions during automated repair; stop and flag Josh after at most 2 failed fix attempts. Keep gated PRs staged for Josh's single signed batch tag.
4. **Report concisely:** Output a compact table of ready-to-merge, auto-fixed, blocked-on-CI, and awaiting-Josh PRs with exact PR numbers and next actions.
