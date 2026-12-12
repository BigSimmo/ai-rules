---
name: pr-sweep
description: Redirects to canonical /pr sweep (pr-engine sweep across active repos).
---

# Open PR Sweep (Consolidated into `/pr`)

This workflow is consolidated into the canonical **`pr`** skill (`/pr`).

- Run `/pr` (`pr-engine sweep --json`) to scan all active `BigSimmo/*` repos and group Dependabot PRs (`pr-engine dependabot-batch <owner/repo>`).
- Route any failing, conflicting, or thread-blocked PR through `/pr <repo> <num>` (`pr-engine diagnose` -> `workspace` -> fix / `sync-conflict` -> `resolve-threads` -> `land --auto --cleanup`).
- Option 1A applies: auto-land green thread-resolved PRs without 2nd-agent review (except PsychSift: no standing auto-merge; agents never arm, disarm or change it, Josh 12 Dec 2026); pause only for `supabase/migrations/*.sql` or Lane-2 guard/hook/hardstop edits.
