---
name: unblock-pull-request
description: Redirects to canonical /pr <repo> <num> (pr-engine diagnose, fix, resolve, land).
---

# Unblock Pull Request (Consolidated into `/pr`)

This workflow is consolidated into the canonical **`pr`** skill (`/pr <repo> <num>`).

- Run `pr-engine diagnose <owner/repo> <num> --json` and `pr-engine workspace <owner/repo> <num>`.
- Fix CI / rerun transient flakes (`pr-engine rerun-flakes`), resolve conflicts (`pr-engine sync-conflict` via `git merge origin/<base>`, never force-push), and reply+resolve threads (`pr-engine resolve-threads`).
- Use the three-cycle fix loop and stop if an identical failure repeats twice. Use the [Agent contract](https://github.com/BigSimmo/ai-rules/blob/main/AGENT-CONTRACT.md#rules) for review and landing, including the PsychSift safeguard.
