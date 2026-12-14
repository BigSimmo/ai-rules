---
name: expiry-radar
description: Auto-applied check for expiring holds, timed windows, tokens, and known-faults before acting.
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
---

# Expiry Radar (Auto-Applied)

Check for active or soon-expiring holds, timed windows, and fault entries before taking action.

## Steps
1. Check active ESTOP (`%LOCALAPPDATA%\hermes\ESTOP`), `prod open` windows, `spend-hold.json`, and `known-faults.json`.
2. Refuse any action blocked by an active hold or expired window. Never extend, clear, or bypass a Josh-only hold.
3. Flag any entry missing an owner or expiry date, or expiring within 24 hours, in your status update or daily digest.
4. Keep output short and secret-free.
