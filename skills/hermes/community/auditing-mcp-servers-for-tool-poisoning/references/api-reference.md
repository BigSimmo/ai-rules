# API Reference — MCP Server Auditing

## snyk-agent-scan CLI (formerly mcp-scan)

Only the pinned local command is allowed. Never run `scan` (the default; it sends tool descriptions to an outside company) or `proxy`.

| Command | Description |
|---------|-------------|
| `inspect --json [config]` | Print full tool/prompt/resource descriptions locally, without analysis. Without `--json` it prints names only. It still starts the servers, so use a config copy with no real keys |

```bash
uvx snyk-agent-scan@0.7.5 inspect --json ./mcp-copy.json
```

## MCP Python SDK

Install: `pip install mcp`

| API | Description |
|-----|-------------|
| `StdioServerParameters(command, args)` | Define a stdio MCP server to launch |
| `stdio_client(params)` | Async context manager yielding (read, write) streams |
| `ClientSession(read, write)` | MCP client session |
| `session.initialize()` | Perform MCP handshake |
| `session.list_tools()` | Return advertised tools (`.tools[].name`, `.description`, `.inputSchema`) |
| `session.list_prompts()` | List advertised prompts |
| `session.list_resources()` | List advertised resources |
| `session.call_tool(name, args)` | Invoke a tool (use for SSRF probing on owned servers) |

## Common MCP config locations

| Client | Path |
|--------|------|
| Cursor | `~/.cursor/mcp.json` |
| VS Code | `~/.vscode/mcp.json` |
| Claude Desktop | `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS) |

## SSRF probe targets (owned systems only)

| Target | Purpose |
|--------|---------|
| `http://169.254.169.254/latest/meta-data/` | AWS instance metadata (IMDS) |
| `http://metadata.google.internal/` | GCP metadata |
| `http://127.0.0.1:<port>/` | Loopback services |
| `file:///etc/passwd` | Local file disclosure |

## External References

- snyk-agent-scan CLI reference: https://github.com/snyk/agent-scan/blob/main/docs/cli-reference.md
- MCP spec: https://modelcontextprotocol.io/specification
- MCP Python SDK: https://github.com/modelcontextprotocol/python-sdk
