# Remember: Host Routing & Spaces

| Host / Route | Writable Spaces | Notes |
|---|---|---|
| Antigravity, Gemini CLI, Claude Code, Codex, Grok CLI, Hermes Cloud MCP, Copilot CLI | `josh_preferences` + 1 verified project or `codex_continuity` (per-item project routing on multi-project docs) | Canonical: `josh_preferences`, `codex_continuity`, `psychsift_engineering`, `wardflow_design` (synthetic only), `caring_contacts_engineering`, `communication_engineering`. Standalone docs route to their matching space regardless of `cwd`; on standalone multi-project documents, route each atomic item to its matching verified project space while keeping project spaces strictly isolated (never mixing projects in one note). Put cross-project prefs in `josh_preferences` (project sessions skip `codex_continuity` recall). Estate/tooling/agent-infrastructure lessons go to `codex_continuity`. |
| Cross-ns `Supersedes` | Space holding stale note | If dedup hits a contradicted note in another verified space, also write the correction there (when writable). |
| Hermes Local (native) | `hermes` only | Use `supermemory_*` actions; embed scope; hold project-isolated items `Blocked`. If search unavailable, file clearly new notes and hold uncertain duplicates; if read-back unavailable, submit once and report `Not confirmed` + ack. |
| OpenClaw | `openclaw_josh` only | Hold project-isolated items `Blocked`. |

Optional write offload (`25–30+` items or `100k+` context): MCP-capable lightweight subagents only (`flash_lite`/`haiku` — **not Hermes**, never `/swarm`), passing explicit auth, privacy mode, sanitized items, `conversation_id`, and exact tool/field names.
