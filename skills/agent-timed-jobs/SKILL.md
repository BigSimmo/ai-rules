---
name: agent-timed-jobs
description: Policy and template guide for agent-created timed jobs (L5-06 / T12 / Q168).
---

# Agent-Created Timed Jobs (`L5-06`)

## Hard Limits
- **Register:** `%LOCALAPPDATA%\hermes\pc-control\jobs.yaml` via `agent-jobs-manager.py`.
- **Template-only:** Only `read_only_digest`, `receipt_sweep_dry`, `health_probe_readonly`, `stale_check_readonly`, `expiry_radar_readonly`.
- **No-send payload:** Any job mentioning send/email/invite/post/spend/delete/deploy is hard-refused.
- **Max 3 active jobs per agent:** 4th job is refused.
- **14-day auto-expiry:** Every job requires an expiry `<= 14 days` from creation; expired jobs stop automatically.
- **Offline pause (`Q167`):** Pause mutating/external actions after 5 minutes offline.
- **Token cap (`Q184`):** Default `50,000` tokens (max `200,000`).
- **ESTOP & Kill-All:** `%LOCALAPPDATA%\hermes\ESTOP` is enforced today by Claude Code, Codex and local Hermes. It is not yet enforced by Antigravity, Grok, OpenClaw or Paperclip's server-side expiry (see the ESTOP table in `HOOKS.md`), so jobs on those hosts may continue through a stop. The kill-all script below stops local jobs on this PC only; hosted OpenClaw and Paperclip jobs require their own server-side stop path. One-line emergency stop:
  ```powershell
  powershell -NoProfile -File "$env:LOCALAPPDATA\hermes\pc-control\kill-all-agent-jobs.ps1"
  ```
