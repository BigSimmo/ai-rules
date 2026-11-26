# Mail guard consolidation + narrowed Antigravity `ask` matcher (spec, not applied)

## Today
- Claude: `~/.claude/hooks/guard-gmail-send.py` (Python) AND `ai-rules/mail-guard.mjs` (JS, used by `run-ward-shell-hook.mjs` for
  Claude/Codex) both decide "ask / deny" for send, forward, send-draft, delete tools and any WA Health address on a send.
- Antigravity `hooks.json`: `PreToolUse` matcher `(?i).*(?:supermemory|mcp).*` runs `supermemory_hook.py`, which `ask`s for every
  non-Supermemory MCP tool call (so reading mail or listing Notion pages also prompts).

## Proposal
1. **One implementation:** keep `mail-guard.mjs` as the only source of mail decisions. Make `guard-gmail-send.py` a 10-line
   shim that pipes stdin to `node mail-guard.mjs` and prints its answer (so Hermes' Python venv hook keeps working). Acceptance:
   `test_mail_guard_gaps.py` (19 cases x 3 hosts) passes unchanged, run before and after.
2. **Narrow Antigravity `ask`:** replace "ask for all non-Supermemory MCP tools" with "ask only for tools whose name matches
   a send/forward/delete/trash/publish verb": regex
   `(?i)(send|forward|reply|delete|trash|remove|publish|post|share|invite)` applied to the tool-name part after the last `__`.
   Reads, searches, OCR and drafts (`search`, `read`, `list`, `get`, `create_draft`, `update_draft`) pass without a prompt.
3. **WA Health:** zero new restrictions. Review, OCR and drafting stay allowed; only *sending to or from* WA Health stays
   refused (existing hard line). `check-boundaries-offline.mjs` pins this: WA Health search/read/draft ALLOW, send/forward DENY.

## Why not applied
`hooks.json` and `supermemory_hook.py` are live guard surfaces (a bad matcher fails open or locks Antigravity out). Apply through
`pre-edit-snapshot.ps1 -Task agy-mcp-matcher -Paths C:\Users\joshs\.gemini\config\hooks.json -Action {...} -HealthCheck {...}`
with Josh's yes. Rollback is the printed `tar -xf` command.
