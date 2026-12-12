---
name: unblock-pull-request
description: Redirects to canonical /pr <repo> <num> (pr-engine diagnose, fix, resolve, land).
---

# Unblock Pull Request (Consolidated into `/pr`)

This workflow is consolidated into the canonical **`pr`** skill (`/pr <repo> <num>`).

- Run `pr-engine diagnose <owner/repo> <num> --json` and `pr-engine workspace <owner/repo> <num>`.
- Fix CI / rerun transient flakes (`pr-engine rerun-flakes`), resolve conflicts (`pr-engine sync-conflict` via `git merge origin/<base>`, never force-push), and reply+resolve threads (`pr-engine resolve-threads`).
- Follow the smart 3-cycle fix loop (stop immediately if identical error repeats twice) and land via `pr-engine land <owner/repo> <num> --auto --cleanup` (except PsychSift: no standing auto-merge; agents never arm, disarm or change it, Josh 12 Dec 2026) (pausing only for Option 1A `supabase/migrations/*.sql` or Lane-2 guard/hook/hardstop edits).
