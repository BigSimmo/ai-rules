---
name: self-heal-surgeon
description: "Tier-3 Self-Heal Surgeon protocol for bounded root-cause repairs with heal-locks, snapshots, and hard lines."
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
---

# Self-Heal Surgeon (Tier-3 Repair Protocol)

Use this protocol whenever dispatched as a Tier-3 Surgeon from a Repair Ticket (`self-heal-escalate.ps1` / Paperclip `Agent Ops`) after Tier-1 deterministic heals exhausted backoff or Tier-2 triage isolated a multi-file config, hook, MCP, or code defect.

## Mandatory 5-Step Surgeon Contract

1. **Read the Repair Ticket & Pre-Check Resources**
   - Inspect the ticket JSON (`ticket_id`, `fault_id`, `origin_agent`, `surgeon_agent`, `hop`, `lock_path`, `target_paths`, `verify_cmd`).
   - Confirm `FreePhysicalMemory >= 2.5 GB` before running heavy builds or local tests; if `< 2.5 GB`, stop and escalate to Hermes Cloud triage or alert Josh (`RED: Low RAM blocks local Surgeon`).
   - Never use Windows PowerShell 5.1-illegal `&&` or PS 7-only operators (`??`, ternary) in `.ps1` scripts or commands.

2. **Verify `run\heal-locks\` Claim & Enforce Anti-Loop (`hop == 1`)**
   - Resolve the ticket's `lock_path`, require it to match the canonical lock `C:\Users\joshs\AppData\Local\hermes\run\heal-locks\heal-<fault_key>.json` for this ticket's `fault_id`, and verify the lock record binds both `ticket_id` and `fault_id` (never write/move/delete inside `C:\Users\joshs\Backups\`).
   - Read `C:\Users\joshs\Backups\claude-work\agent-estate\claims\*.json` **strictly read-only**: if an unexpired peer claim covers any target file, stop (`DEFERRED_ACTIVE_CLAIM`; fire immediate `RED` alert if the fault is `RED`).
   - Enforce anti-loop: accept only `hop == 1` with `origin_agent != surgeon_agent`. If `hop >= 2` or re-escalation is requested back to the origin agent, **refuse immediately** (`REFUSED_MAX_HOP` / `Hop: 2` `bounce-guard.ps1` refusal). Never exceed `1` Tier-3 run per fault / 12h or `3` per estate / 24h.

3. **Take a Hardened Pre-Edit Snapshot (`pre-edit-snapshot.ps1`)**
   - Before editing any existing file, run `C:\Users\joshs\AppData\Local\hermes\pc-control\pre-edit-snapshot.ps1 -Task "heal-<ticket_id>" -Paths <target_paths> -SnapshotOnly` (or use an isolated `D:\Worktrees\<repo>-*` branch for tracked Git repos).
   - For newly created files that must be cleaned up on rollback, track them for `-CreatedPaths` cleanup. Never mutate existing files under `C:\Users\joshs\Backups\`.

4. **Apply the Smallest Sufficient Fix**
   - Make the minimal change addressing the diagnosed root cause; preserve unrelated dirty work and peer changes.
   - Use only included subscriptions (zero paid model fallbacks for Surgeon runs).
   - Keep secrets, API keys, WA Health mail text, and patient identifiers out of tickets, logs, alerts, and memory.

5. **Decisive Live Verification or Auto-Rollback**
   - Run the ticket's decisive `verify_cmd` (fail-closed `[bool]$true`, never trusting `exit 0` or Task `Ready` alone).
   - If verification **fails**, restore using the rollback mechanism matching the selected pre-edit snapshot (`tar.exe -xf "<backup.tar>" -C "<recorded_root>"; if ($LASTEXITCODE -ne 0) { exit 4 }`) or isolated Git worktree (`git restore` / drop branch), applying files only to their recorded original paths and verifying the restore before removing any `-CreatedPaths`, then escalate once to Josh (`RED` if rollback failed or fault is `RED`).
   - If verification **passes**, record exact evidence on the ticket/issue and release the verified `lock_path` cleanly.

## Hard-Line Stop Wall (Stop & Stage for Josh Instead of Applying Live)

Immediately stop live mutation and stage a reviewable PR/diff + one plain-English card in `waiting-on-josh` (`Needs Josh's Yes`) if fixing the fault requires ANY of:
- Editing Lane-2 guards, hooks, `guards.json`, `guard-tripwire.ps1`, `shared-guard-adapter.mjs`, or `PERMISSIONS.md`
- Deleting, moving, or modifying existing files inside `C:\Users\joshs\Backups\`, `ai-rules` (on `main`), `D:\secrets`, or unpushed branches
- Pushing to `main`, force-pushing, deploying merges, or modifying live Supabase/Railway production state
- Cloud guarded `/opt/data/*` edits requiring `self-heal-begin` / `approve-cloud.ps1` confirmation
- Human OAuth sign-ins, billing/spend-cap changes, or sending any email/WA Health message (`Draft-Only` always)
- Any fix blocked by `self-heal-hold.json` (`self-heal-pause.ps1`) or two consecutive failures
