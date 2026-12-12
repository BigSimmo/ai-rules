# Dot PC door

Dot runs in OpenAI's cloud. This folder gives it hands on Josh's PC without giving it Josh's
own Windows account. Windows, not a blocklist, keeps Dot out of Josh's profile, Outlook data,
the mail archive and clinical folders.

```
ChatGPT (Dot) --OAuth, scope pc-door--> josh-mcp-gateway --Access service token + door token-->
Cloudflare tunnel --> 127.0.0.1:8750 server.py, running as Windows user dot-agent
```

## What Dot can do

| Tool | What it does |
| --- | --- |
| `pc_door_pc_status` | Computer name, account, disk, CPU, memory, uptime |
| `pc_door_run_command` | Any PowerShell command as `dot-agent` (1 to 600 seconds) |
| `pc_door_list_dir`, `pc_door_read_file`, `pc_door_write_file` | Files that `dot-agent` may open (5 MB limit) |

No per-command approval. Every call passes the shared vital fence (`hardstops.py`: no push to
main, no force-push, no protected deletes, no secret printing, ESTOP) and every result passes the
store/send-tier patient filter. `state\audit.jsonl` records tool, outcome and timing only, never content.

## What keeps it safe

- **Separate account.** `dot-agent` is a standard user, hidden from the sign-in screen, denied
  interactive, remote-desktop and network sign-in. A standard user cannot open another user's
  profile, so Outlook data, the Hermes mail tools and archive index, `.ssh`, browser profiles
  and anything else under `C:\Users\<Josh>` are closed to it.
- **Explicit Deny** on `-ProtectedPaths` and on any folder near a drive root whose name looks
  clinical or mail-related (Install lists every one it finds).
- **Guards Dot cannot edit.** Code lives in `C:\ProgramData\dot-pc-door\app`; only admins can write there.
- **ESTOP.** `dot-agent` cannot read Josh's ESTOP, so a SYSTEM task copies it into
  `estop-mirror\` every 5 seconds. If that copy is more than 3 minutes old, every tool is refused.
- **Gateway.** The `pc-door` scope has no rank, so no other scope includes it. It works only on an
  owner OAuth connection, and the gateway refuses to mint service tokens that carry it.
- **Mail and clinical folders stay closed to Dot** until WA Health information governance confirms
  in writing. Dot's ChatGPT connector keeps `josh-private` unticked until then.

Off switches, fastest first: create `C:\ProgramData\dot-pc-door\app\DISABLED`; set the fleet
ESTOP; `Disable-ScheduledTask 'Dot PC Door'`; `-Mode Uninstall`.

## Install (Claude Code on the PC, with Josh's yes for each step that changes the PC or the gateway)

1. Python for all users must exist (dot-agent cannot run a Python inside Josh's profile).
   If `setup-dot-account.ps1` says none was found: `winget install Python.Python.3.12 --scope machine`.
2. From an elevated PowerShell in the ai-rules checkout:
   `.\dot-pc-door\setup-dot-account.ps1 -Mode Install -WorkFolders 'D:\Worktrees'`
   It ends by running Verify. Every line must say PASS.
3. Tunnel: add an ingress rule for a new hostname on the existing tunnel that already carries the
   mail and Codex upstreams, pointing at `http://127.0.0.1:8750`, behind the same Access app and
   service token. Restart cloudflared and confirm an unauthenticated request gets the Access wall.
4. Gateway (`josh-mcp-gateway` source): apply `gateway-pc-door.patch`, then in `src/types.ts` add
   `"pc-door"` to `McpScope`, `"pc_door"` to `AuditTarget`, and to `Env`:
   `PC_DOOR_MCP_URL` and `PC_DOOR_MCP_BEARER_TOKEN`, typed exactly like `MAIL_MCP_URL` and
   `MAIL_MCP_BEARER_TOKEN`. Run its type check and tests, then set the secrets without printing
   the token: `Get-Content C:\ProgramData\dot-pc-door\token -Raw | npx wrangler secret put PC_DOOR_MCP_BEARER_TOKEN`
   and `PC_DOOR_MCP_URL` = `https://<new hostname>/mcp`. Deploy only with Josh's yes.
5. In ChatGPT, Josh reconnects Dot's gateway connector and ticks `pc-door` (and `research`), not
   `josh-private`.
6. Test from Dot: `pc_door_pc_status`, then `pc_door_run_command` with `whoami` (expect
   `<pc>\dot-agent`), then `pc_door_list_dir` on Josh's profile (expect access denied).

## Files

- `server.py`: the MCP server (Python standard library only). Tests: `python -B -m unittest test_server`.
- `setup-dot-account.ps1`: Install, Verify, Uninstall.
- `gateway-pc-door.patch`: the gateway change (scope, routing, consent text, service-token refusal).
