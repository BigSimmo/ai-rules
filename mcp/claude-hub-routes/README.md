# Claude Code: stop starting a copy of every MCP server per session

Every Claude Code session starts its own copy of each stdio MCP server, and each one gets a `conhost.exe`. Defender then scans every one of those new processes. On 14 Dec 2026 that came to 22–47 helpers per session and about 1,000 processes, with CPU pinned at 100% (`Backups/claude-work/pc-cpu-cleanup-20261214/SUMMARY.md`).

`apply-claude-hub-routes.mjs` turns every entry that can be shared into a native `type: "http"` entry, so a session starts **no** child process for it.

## Coverage

| Claude server | After | Why |
|---|---|---|
| outlook-local | hub `/outlook-local` | Hub proxies to the Draft-Only :8742 daemon and injects the DPAPI token |
| pc-monitor | **unchanged** | The hub route adds `X-PC-Monitor-Scope: full`, which would raise every session above today's read-open scope. Needs josh's explicit OK first |
| clinical-rag (RAG shim) | hub `/clinical-rag` | Hub proxies to the shared :8748 server; only the hub reads the token file. Also drops the venv launcher process |
| hermes (`hermes-mcp-serve`) | hub `/hermes` | One lazy stdio worker shared by all clients |
| paperclip | **unchanged** | The launcher uses `PAPERCLIP_RUN_ID` / `PAPERCLIP_API_KEY` for Paperclip-launched runs. The hub worker always uses the static CLAUDE_CLI key, so per-run identity would be lost |
| crosswalk (static launcher) | direct `https://mcp.crosswalk.to` | Already remote HTTP. The header is the literal `${CROSSWALK_AUTHORIZATION}`, which Claude Code expands from its own env at connect time, so no secret is written. Switched only if the variable is set as `Bearer ...` in the environment that runs the script, otherwise skipped |
| openclaw-tray | **unchanged** (stdio bridge) | The tray rejects Node's `fetch` (it sends `Sec-Fetch-*` headers, answered 403). Claude Code's HTTP client would hit the same refusal |
| browser-use | **unchanged** | Stateful: one browser per server. A shared copy would make sessions fight over one browser |
| agentvault | **unchanged** | Injects 1Password secrets. A shared loopback copy would open the vault to any local process |
| notion | **unchanged** | No hub route. Proposal: add a hub stdio worker, or drop it where the claude.ai Notion connector is enough |
| supermemory `mcp-proxy`, `1password-mcp` | **unchanged** | Owned by plugins, not by `~/.claude.json` |

That is 4 fewer stdio servers per session: about 9 fewer processes counting their conhosts and the RAG venv launcher. The other browser-use and launcher copies seen on 14 Dec belong to Codex, Hermes and Gemini, not to Claude.

**Why not turn servers off per project:** Claude Code keys project settings by folder path. Every worktree is a new path (73 project entries on 14 Dec), so a per-project off switch would not stick. Sharing fixes the cost in every folder.

## Proposals (not applied; need josh)

- **Defender:** every new helper costs a process-creation scan. This change removes the largest source, the per-session spawns. A Defender process or folder exclusion (for example for the hub's node.exe or the MCP runtime folders) would cut more, but it weakens a security control. Leave it to josh, and consider it only for exact signed binaries, never all of `node.exe` or `python.exe`.
- **1password-mcp:** about 64% of one core of 1Password app CPU was spent serving 8 copies. If the Environments tools aren't used day to day, turn the plugin's MCP server off.
- **supermemory plugin `mcp-proxy`:** duplicates the claude.ai Supermemory connector. Turn it off if the plugin allows it while keeping its capture hooks.

## Use

```powershell
node mcp\claude-hub-routes\apply-claude-hub-routes.mjs            # dry run
node mcp\claude-hub-routes\apply-claude-hub-routes.mjs --apply    # backup + switch (hub must be healthy)
node mcp\claude-hub-routes\apply-claude-hub-routes.mjs --undo "<backup printed by --apply>"
```

`--apply` backs up to `~/Backups/claude-work/claude-hub-routes/`. It re-reads `~/.claude.json` just before writing, writes atomically (temp file + rename, and the temp file is always removed), then re-reads to confirm the switch stuck. If a running session overwrote it, the script exits 3. `--undo` saves a pre-undo copy first. Sessions that are already running keep the helpers they started with. New sessions use the shared servers.
