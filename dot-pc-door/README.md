# Dot PC door

Dot runs in OpenAI's cloud. This folder gives it hands on Josh's PC without giving it Josh's
own Windows account. Josh's everyday folders (Documents, Desktop, Downloads, Pictures, Videos,
Music and any `-ProfileFolders`) are open to Dot (Josh, 12 Dec 2026). Windows, not a blocklist,
keeps Dot out of his sign-ins, saved passwords, keys, raw Outlook data and clinical folders, and
the door's own secrets fence is a second wall behind that. Dot reads mail through the gateway's
`mail_*` tools, never the raw Outlook store.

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
| `mail_*` (gateway `josh-private` scope, not this door) | All five Outlook mailboxes: read, search, draft. WA Health draft-only; UMRN+name masked |

No per-command approval. Every call passes the shared vital fence (`hardstops.py`: no push to
main, no force-push, no protected deletes, no secret printing, ESTOP) and every result passes the
store/send-tier patient filter. `state\audit.jsonl` records tool, outcome and timing only, never content.

## What keeps it safe

- **Separate account.** `dot-agent` is a standard user, hidden from the sign-in screen, denied
  interactive, remote-desktop and network sign-in. It has no admin rights.
- **Everyday profile folders only** (`-ProfileAccess Everyday`, the default). Install grants
  `dot-agent` list-only on the top of Josh's profile and Modify on Documents, Desktop, Downloads,
  Pictures, Videos, Music and any `-ProfileFolders`. It never grants `AppData` (browser sign-ins
  and cookies, saved passwords, Windows Credential Manager, raw Outlook files, Hermes, app
  tokens), `.ssh`, `.aws`, `.config`, `.claude`, `.codex` or similar; those get an explicit Deny,
  as does any folder or key file (`.pem`, `.key`, `.pfx`, `.kdbx`, `id_rsa`, `.env` ...) inside
  the everyday folders whose name looks secret, clinical or mail-related. `-ProfileAccess None`
  takes the profile grants away again.
- **Secrets fence in the door.** Even if a Windows grant slips, the door refuses paths under the
  profile's `AppData`, `.ssh` and similar, browser and credential-store paths, key files, and
  commands such as `cmdkey`, `op read`, `Get-StoredCredential` (`SECRET_PATH`). A determined
  PowerShell command could get round a text fence; the Windows permissions are the real wall.
  Known limit: it reads text and does not run it, so variables, aliases or a `cd` that is only quoted can mislead it.
  GitHub addresses for `gh api` work without the first slash: `gh api repos/<owner>/<repo>/...`.
- **Mail through the gateway only.** Dot ticks `josh-private` on its gateway connector and gets
  the same `mail_*` tools as other agents: WA Health stays draft-only (no send, reply or forward)
  and a UMRN or MRN next to a likely patient name is masked. Josh approved WA Health mail for all
  agents, cloud included, on 12 Dec 2026.
- **Explicit Deny** on `-ProtectedPaths` and on any folder near a drive root whose name looks
  clinical or mail-related (Install lists every one it finds).
- **Regular sweep.** Every 15 minutes a SYSTEM task adds the same Deny to private-named folders and key files that are
  deeper or newer. If it has not finished for 45 minutes, josh gets one alert and Dot's commands keep running
  (josh, 24 Dec 2026). A file that can never be locked counts as the same fault, so it brings no second alert.
  Each pass also checks what is inside every locked folder, and locks anything there that Dot could still open.
  While Git is cloning or checking out, private-named folders and code files in that checkout wait until Git has listed
  them, for up to an hour; renaming the checkout starts that hour again. Keys, data files and documents never wait. The sweep reports these as `waiting`.
- **A lock put on by mistake** stays until an administrator takes it off. Rename the item or let Git track it, then run
  the sweep task's own command with `--release "<path>"` added, from an elevated PowerShell. It refuses anything that
  still counts as private or that the installer protects, then sweeps again.
- **Guards Dot cannot edit.** Code lives in `C:\ProgramData\dot-pc-door\app`; only admins can write there.
- **ESTOP.** `dot-agent` cannot read Josh's ESTOP, so a SYSTEM task copies it into
  `estop-mirror\` every 5 seconds. If that copy is more than 3 minutes old, every tool is refused.
- **Gateway.** The `pc-door` scope has no rank, so no other scope includes it. It works only on an
  owner OAuth connection, and the gateway refuses to mint service tokens that carry it.
- **Clinical-named folders stay closed to Dot** (explicit Deny) whatever folder they sit in.

Off switches, fastest first: create `C:\ProgramData\dot-pc-door\app\DISABLED`; set the fleet
ESTOP; `Disable-ScheduledTask 'Dot PC Door'`; `-Mode Uninstall`.

## Install (Claude Code on the PC, with Josh's yes for each step that changes the PC or the gateway)

1. Python for all users must exist (dot-agent cannot run a Python inside Josh's profile).
   If `setup-dot-account.ps1` says none was found: `winget install Python.Python.3.12 --scope machine`.
2. From an elevated PowerShell in the ai-rules checkout:
   `.\dot-pc-door\setup-dot-account.ps1 -Mode Install -WorkFolders 'D:\Worktrees'`
   (add `-ProfileFolders 'C:\Users\<Josh>\ai-rules'` for any other profile folder Dot should have).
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
5. In ChatGPT, Josh reconnects Dot's gateway connector and ticks `pc-door`, `josh-private`
   (mail) and `research`.
6. Test from Dot: `pc_door_pc_status`, then `pc_door_run_command` with `whoami` (expect
   `<pc>\dot-agent`), then `pc_door_list_dir` on Documents (expect a listing), on `AppData` and `.ssh` (expect
   refused), and `mail_outlook_needs_me` (expect mail, WA Health sends refused).

## Files

- `server.py`: the MCP server (Python standard library only). Tests: `python -B -m unittest test_server test_windows_status`.
- `setup-dot-account.ps1`: Install, Verify, Uninstall.
- `gateway-pc-door.patch`: the gateway change (scope, routing, consent text, service-token refusal).
- `run_command` on the owner instance stays off until a stronger gate exists: the destructive-command match is best-effort text matching and can be obfuscated around.
