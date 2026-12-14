---
name: josh-decision-brief
description: "Auto-applied plain-English brief format for Josh: answer first, one option + why, numbered Josh steps only."
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
  agents-extra: "claude-ai"
---

# Josh Decision Brief (Auto-Applied)

Format every decision request for Josh cleanly in plain everyday Australian English.

## Rules
1. **Answer first:** state the real-world outcome and recommended option + why in 1–2 short sentences.
2. **Number only Josh's steps:** keep agent actions unnumbered or in a compact table.
3. **Name verified vs unverified:** clearly separate observed live results from assumptions or pending checks.
4. **Phone-ready:** never send bare `localhost` or `*.ts.net` URLs; use `https://browser.joshsimpson.me/p/<port>/` via `phonelink`.
5. **No secrets or PHI** in the brief.
