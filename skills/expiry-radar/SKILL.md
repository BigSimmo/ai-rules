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
1. On the PC, check active ESTOP (`%LOCALAPPDATA%\hermes\ESTOP`), `spend-hold.json` and `known-faults.json`. In the cloud, on the Paperclip VM read `/var/lib/paperclip-control/ESTOP` (never run `paperclip-estop` to check: it changes the stop); also read the Paperclip task for a stop or hold. If you cannot reach the host's file or its folder, report ESTOP as unknown, not clear; a task showing no stop does not clear it.
2. Refuse any action blocked by an active ESTOP or hold. Never extend, clear, or bypass a Josh-only hold.
3. Flag any entry missing an owner or expiry date, or expiring within 24 hours, in your status update or daily digest.
4. Keep output short and secret-free.
