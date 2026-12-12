# PC monitor connector: health readings and program control (spec, 12 Dec 2026)

Status: proposed, not built. Lane 2 (it adds permissions and an approval gate), so Josh merges this
PR himself, and only after the code below is built, tested and pushed to the same branch.

Josh's ask (Claude chat, 12 Dec 2026): "Add PC monitor connector monitoring health and all useful
outputs that also gives me full control to close or open programs etc. so I see memory and CPU also",
then "make sure you complete all of these tasks and ensure they work end to end in all agents please".

## Check first (do not build a second copy)

Before writing code, look for what already exists on the PC and reuse it:
`%LOCALAPPDATA%\hermes\pc-control` (`gui.ps1`, `pc-desktop-ctl.cmd`), `hermes_tray_supervisor.py`
(it already reaps orphan Chrome processes), the Edge Hub monitor checks, and the Telegram approval bot
from the Hermes Cloud shell gate (PR #298, `pc-shell-gate`). Reuse that bot and its approval helper
for this connector's approval cards. Do not add another bot, token or way into the PC.

## What it is

One local MCP server, `pc-monitor`, at `http://127.0.0.1:<free port>/mcp` (8750 suggested; confirm the
port is free and not one of 8742 to 8748). It runs as Josh's own Windows user from a logon scheduled
task, so it can open programs on his desktop. Token: DPAPI file next to the server, like the Outlook
connector; never printed or logged.

## Tools

Readings (no approval needed):

| Tool | What it returns |
|---|---|
| `pc_health` | CPU use (total), memory used and free, disk free per drive, uptime and last restart, pending-restart flag, and plain warnings (memory over 90%, a drive under 10% free, CPU over 90% for 5 minutes). |
| `pc_top_programs` | The top programs by CPU and by memory: program name, process ID, CPU %, memory, start time. |
| `pc_connectors_status` | For each named connector and service (Outlook mail connector, Zotero, Codex hub, clinical RAG listeners, Hermes and OpenClaw gateways, Tailscale, cloudflared, OpenSSH): running or not, port listening or not, health check passing or not. |
| `pc_outlook_status` | Outlook running, responding, memory, and the number and times of Outlook crashes and hangs in the last 7 days from the Windows Application log (event IDs 1000 and 1002 for OUTLOOK.EXE). |

Controls:

| Tool | Approval |
|---|---|
| `pc_open_program` | None. Opens one program by its name from `programs.json` (Josh's list, which he can grow). No paths, arguments, scripts or URLs from the caller. |
| `pc_close_program` | Josh approves each one on a Telegram card that shows the program name, process ID and memory. It closes gracefully first. If the program is still running after 20 seconds, a force close needs a second card that warns unsaved work will be lost. |
| `pc_restart_connector` | Josh approves each one on a Telegram card. Only connectors named in `pc_connectors_status`. This does not change the 2 to 4 AM idle restart rule (global-rules 5a). |

Approval rules (same as the shell gate): accepted only from Josh's Telegram user ID, single use, for
that card only; no answer within 5 minutes counts as no; the card is sent by the PC-side bot, so a
cloud agent cannot approve its own request. The MCP client's own permission prompt is not relied on.

Never closed, even with approval: Windows system processes, Defender and the firewall, 1Password,
Tailscale, cloudflared, OpenSSH, guards and hooks, ESTOP, the shell gate, `pc-monitor` itself, and
other agents' clinical RAG processes and eval runs (global-rules 5b). Connector servers are restarted
with `pc_restart_connector`, not closed.

## Privacy

The connector never returns window titles, process command lines, file paths, open document names,
event log message text, screenshots or clipboard contents, because these can carry patient details.
Program names only. Every reply also passes `patient_filter.py` at the store/send tier before it leaves
the PC. The action log records time, caller, tool, program name, approved or declined, and result;
never output.

## Off switch

ESTOP and an off flag file both stop the controls (readings keep working). The PC bot gets
`/pcmonoff` and `/pcmonon`.

## Which agents get it

| Agent | Route | Tools |
|---|---|---|
| Claude Code, Codex (via its hub at :8746), Antigravity, Gemini CLI, Grok CLI, Hermes Local, Copilot CLI | local MCP | all |
| Hermes Cloud, OpenClaw (cloud) | the existing Cloudflare MCP gateway, per-agent expiring service token, allow-list of these tools only | all (closing still waits for Josh's tap) |
| Dot | same gateway | readings and open only, until its guarded PC door (L7.0) is live |

No new tunnel or port is opened to the internet. Adding the gateway route is a deploy of the gateway
worker, which needs Josh's yes at that step.

## Tests (made-up data only, on the PC)

`test-pc-monitor` (pytest or `node --test`): readings return only allowed fields; a program with a
made-up patient name in its window title does not leak the title; `pc_open_program` refuses a name not
on the list, a path and arguments; `pc_close_program` sends a card and does nothing without approval;
approval from another Telegram user is ignored; a reused approval is ignored; timeout declines; a
protected process is refused even with approval; ESTOP and the off flag stop the controls; the log
holds no output. Then a live check from each agent: `pc_health` returns figures, `pc_open_program`
opens Notepad, `pc_close_program` on that Notepad sends a card, one tap closes it, and a declined card
leaves it open.

## Rollout

1. Build the server, `programs.json`, the approval wiring and the tests. Push to this branch.
2. With Josh's yes in the PC chat: register the logon task and add the connector to each local agent's
   config, following each client's own config method in `mcp/manifest.json`.
3. With Josh's yes at that step: add the gateway allow-list route and service tokens, and deploy.
4. Run the live checks above in every agent. Record the result in `mcp/manifest.json` client entries.
5. Josh merges this PR.
