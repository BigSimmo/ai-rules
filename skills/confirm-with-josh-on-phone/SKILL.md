---
name: confirm-with-josh-on-phone
description: Send Josh a phone-safe confirmation or takeover link via Cloudflare Access (never bare localhost or *.ts.net).
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
---

# Confirm with Josh on Phone

Prepare phone-friendly links and confirmations for Josh's iPhone.

## Steps
1. Never send `http://localhost:PORT/...`, `http://127.0.0.1:PORT/...`, or Tailscale `*.ts.net` links.
2. For any PC-local page or login, run `phonelink "http://localhost:PORT/"` on the PC and send `https://browser.joshsimpson.me/p/PORT/` (owner-only Cloudflare Access).
3. For OAuth flows that redirect to localhost, send the sign-in link and instruct Josh to paste any final cannot-connect localhost URL into `https://browser.joshsimpson.me/cb`.
4. Ask in the main chat (a card with the question in plain text beside it, or plain text alone where there are no cards; one option + why, numbered Josh steps only); never print secrets, tokens, or callback codes.
