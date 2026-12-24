---
name: expiry-radar
description: Auto-applied check for expiring holds, timed windows, tokens, and known-faults before acting.
metadata:
  owner: ai-rules
  version: "1.1.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
---

# Expiry Radar (Auto-Applied)

Check for active or soon-expiring holds, timed windows, and fault entries before taking action.

## Steps
1. On the PC, check active ESTOP (`%LOCALAPPDATA%\hermes\ESTOP`), `spend-hold.json` and `known-faults.json`. In the cloud, right before each live change, check the stop page per `global-rules.md` §5a (`node scripts/check-stop-page.mjs` in ai-rules); on the Paperclip VM also read `/var/lib/paperclip-control/ESTOP` (never run `paperclip-estop` to check: it changes the stop). Also read the Paperclip task for a stop or hold. If you cannot read a required stop source or its folder, report ESTOP as unknown, not clear; a task showing no stop does not clear it.
2. Refuse any action blocked by an active ESTOP or hold, and hold any live change while the stop state is unknown or unreadable. Never extend, clear, or bypass a Josh-only hold.
3. Flag any entry missing an owner or expiry date, or expiring within 24 hours, in your status update or daily digest.
4. Keep output short and secret-free.
