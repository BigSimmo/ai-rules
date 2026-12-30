---
name: change-journal
description: "Use for 'what changed', 'who changed X' or an 'undo last' preview."
version: 0.1.0
author: Hermes Agent
license: MIT
platforms: [windows]
metadata:
  hermes:
    tags: [changes, journal, audit, undo]
    related_skills: [automation-blueprint, incident-response-runbook]
created_by: agent
---

# Change journal (DRAFT, read-only)

One time-sorted view of what changed in Hermes: when (Perth time), source, and which agent.

## When to use
- Josh asks "what changed?", "what changed since yesterday?", "who changed X?"
- Before an undo: "undo last" shows the most recent change and its agent so Josh can confirm.

## How
`python journal.py --config <config.json> [--since 2h] [--json] [--watch-once] [--all]`

- Config (JSON): `hermes_home`, `watch` (default config.yaml, SOUL.md, AGENTS.md, skills, scripts, hooks, plugins), `repos` (git repos for `git log --since`), `state_dir` (hash index; keep it OUTSIDE the live hermes tree).
- The first default scan builds the index. Later default scans list new, modified and deleted files when they complete.
- `--since` also adds checkpoints, snapshots, backups, ledger rows and git commits in the window. `--all` does the same without a window.
- Match a file change to a run-ledger entry naming the exact relative path. The entry must be less than 24 hours before the recorded file change or no more than 60 seconds after it. For commits, report the recorded author. For snapshots, report the recorded snapshot creator. A snapshot alone does not identify the file editor. Use `unknown/outside edit` where edit ownership is unclear.
- Secret files (auth.json, .env, mcp-tokens, vault, keys) are skipped by name and never read.

## Undo
This skill is read-only and never undoes anything itself. For a reversible undo, use the existing Hermes `/rollback` (checkpoints) or the "Backup / undo step" column in the ledger, report the journal row, and verify afterwards. Ask Josh first if the undo would discard unpushed work, delete data permanently, or alter a guard, ESTOP, or patient-filter file.
