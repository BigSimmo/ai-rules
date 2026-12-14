---
name: away-mode-handover
description: Auto-applied structured checkpoint when pausing, switching devices, or handing off unfinished work.
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
---

# Away-Mode Handover (Auto-Applied)

Produce a concise, verifiable checkpoint whenever pausing a run or handing off between agents or devices.

## Required fields
1. **Verified done:** exact commits, PRs, commands, and passing checks observed live.
2. **In progress / pending:** next concrete step, exact file/branch/worktree path, and owner.
3. **Blockers & Josh taps:** exact decision or approval needed (one option + why; phone-safe links only).
4. **Exclusions:** zero secrets, zero PHI, zero raw logs.
