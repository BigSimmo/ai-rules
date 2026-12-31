---
name: pr-sweep
description: Redirects to canonical /pr sweep (pr-engine sweep across active repos).
---

# Open PR Sweep (Consolidated into `/pr`)

This workflow is consolidated into the canonical **`pr`** skill (`/pr`).

- Run `/pr` (`pr-engine sweep --json`) to scan all active `BigSimmo/*` repos and group Dependabot PRs (`pr-engine dependabot-batch <owner/repo>`).
- Route any failing, conflicting, or thread-blocked PR through `/pr <repo> <num>` (`pr-engine diagnose` -> `workspace` -> fix / `sync-conflict` -> `resolve-threads` -> `land --auto --cleanup`).
- Use the [Agent contract](https://github.com/BigSimmo/ai-rules/blob/main/AGENT-CONTRACT.md#rules) for review, merges and deployment. Keep PsychSift’s standing auto-merge restriction.
