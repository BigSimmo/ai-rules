# Claude Code → shared MCP hub routes

Every Claude Code session starts its own copy of each stdio MCP server, plus a `conhost.exe` for each one. On 14 Dec 2026 that came to 22–47 helpers per session and about 1,000 processes, with CPU pinned at 100% (see `Backups/claude-work/pc-cpu-cleanup-20261214/SUMMARY.md`).

The loopback hub at `127.0.0.1:8746` (`~/.codex/scripts/local-mcp-hub.mjs`) already runs each of these as **one shared instance**. Claude Code can reach it through native `type: "http"` entries, so a session starts **no** child process for them.

| Claude server | Hub route | How the hub runs it |
|---|---|---|
| outlook-local | `/outlook-local` | HTTP proxy to the Draft-Only :8742 daemon; DPAPI token injected by the hub |
| pc-monitor | `/pc-monitor` | HTTP proxy to :8752; DPAPI token injected by the hub |
| clinical-rag | `/clinical-rag` | HTTP proxy to the shared :8748 server; token file read only by the hub |
| hermes | `/hermes` | one lazy stdio worker for all clients |
| paperclip | `/paperclip/claude` | one lazy stdio worker, same `PAPERCLIP_AGENT_KEY_CLAUDE_CLI` identity |

The saving is about 10–12 processes per session: 5 servers × (server + conhost), and clinical-rag also runs a venv launcher.

## Use

```powershell
node mcp\claude-hub-routes\apply-claude-hub-routes.mjs            # dry run
node mcp\claude-hub-routes\apply-claude-hub-routes.mjs --apply    # backup + switch (hub must be healthy)
node mcp\claude-hub-routes\apply-claude-hub-routes.mjs --undo <backup file printed by --apply>
```

`--apply` writes a backup to `~/Backups/claude-work/claude-hub-routes/`. It re-reads `~/.claude.json` just before writing, and writes atomically (temp file + rename). Running sessions keep their old helpers until they are restarted.

## Not covered (follow-ups)

- **crosswalk, notion**: no hub route yet. Adding an HTTP proxy route to the hub would bring them in the same way.
- **browser-use**: stateful, with one browser per server. Sharing it would make sessions fight over one browser. Keep it per session, or load it only in projects that need it.
- **agentvault**: injects 1Password secrets. A shared loopback copy would open the vault to any local process, so it stays per session.
- **openclaw-tray**: per-session bridge to the tray app. It could become a hub stdio worker after a check that it is safe to multiplex.
- **supermemory `mcp-proxy`, `1password-mcp`**: owned by plugins, not by `~/.claude.json`. They need a plugin setting, or the plugin turned off where a claude.ai connector already covers it.
