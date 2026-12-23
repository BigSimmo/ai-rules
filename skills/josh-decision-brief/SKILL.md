---
name: josh-decision-brief
description: "Auto-applied format for decision requests to Josh: headline with a light, one option + why, numbered Josh steps only."
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
  agents-extra: "claude-ai"
---

# Josh Decision Brief (Auto-Applied)

Format every decision request for Josh cleanly in plain everyday Australian English.

## Rules
1. **Reply style:** follow "Replying to Josh" in working rules §1: one bold headline with a light (🟡 when he must decide), then what it means and what he needs to do. Put each main part on its own new line (with a blank line between parts) and never put two emojis on the same line.
2. **One recommendation:** the option + why in 1–2 short sentences, on a card he can tap where the app has one. Number only Josh's steps, three at most.
3. **Name verified vs unverified:** clearly separate observed live results from assumptions or pending checks.
4. **Phone-ready:** never send bare `localhost` or `*.ts.net` URLs; use `https://browser.joshsimpson.me/p/<port>/` via `phonelink`.
5. **No secrets or PHI** in the brief.
