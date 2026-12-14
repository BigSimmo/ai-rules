---
name: mcp-oauth-repair
description: Diagnose and repair broken MCP OAuth loops safely without leaking tokens or starting loopback phone OAuth.
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
---

# MCP OAuth Repair

Fix stuck or expiring MCP OAuth connections without breaking shared client configs.

## Steps
1. **Diagnose first:** Check whether the failure is a backend busy/tier refusal (not an auth bug) or an expired/conflicting OAuth cache.
2. **Prefer static/saved keys for headless servers:** Use saved keys from 1Password (`Agent API Keys`) via env vars where supported (e.g. Clinical RAG, headless Notion) instead of interactive OAuth.
3. **Never start loopback phone OAuth** (`127.0.0.1`) for Josh to approve on his phone. If interactive consent is unavoidable, use the official HTTPS dashboard/callback or `phonelink` / `https://browser.joshsimpson.me/cb`.
4. **Single writer:** Apply any client config changes only through the `L1.1` MCP manifest; never print keys, tokens, or callback URLs.
