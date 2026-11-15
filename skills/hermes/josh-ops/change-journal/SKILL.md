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
- The first run only builds the index. Later runs list files that differ from the last look (new, modified, deleted), so an outside edit shows on the next run, well inside a minute.
- `--since` also adds checkpoints, snapshots, backups, ledger rows and git commits in the window. `--all` does the same without a window.
- Agent comes from the run ledger lane (a row naming the file, written before the change), commit author, or checkpoint metadata. No record means `unknown/outside edit`.
- Secret files (auth.json, .env, mcp-tokens, vault, keys) are skipped by name and never read.

## Undo
This skill never undoes anything. To undo, use the existing Hermes `/rollback` (checkpoints) or the "Backup / undo step" column in the ledger. Show the journal row first, then ask Josh.
