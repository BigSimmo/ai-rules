---
name: snapshot-then-act
description: Take a recoverable backup snapshot under Backups\claude-work or git branch before risky config or repo edits.
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
---

# Snapshot Then Act

Always preserve a clean restore point before mutating configs, scripts, scheduled tasks, or branches.

## Steps
1. **Git repos:** Create an isolated worktree off `origin/main` or a dated backup branch (`backup/<lane>-<slug>-YYYYMMDD`) before editing; never force-push or touch `main`.
2. **Configs & local scripts:** Copy the original file(s) to `C:\Users\joshs\Backups\claude-work\<task>\` (or the task's backup folder) before making any change. Never delete or move anything already inside `C:\Users\joshs\Backups`.
3. **Verify & record:** Record the snapshot path/SHA and exact one-line rollback command before applying the edit.
