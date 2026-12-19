# PC monitor connector: health readings and program control (spec, 12 Dec 2026)

Status: built on this branch (`pc-monitor/`), tests passing (`node --test pc-monitor/test-pc-monitor.mjs`, 49 cases,
made-up data). Lane 2 (it adds permissions and an approval gate), so it needed Josh's own merge when written (historical; since 19 Dec 2026 agents merge Lane 2 after independent review).

Josh's ask (Claude chat, 12 Dec 2026): "Add PC monitor connector monitoring health and all useful
outputs that also gives me full control to close or open programs etc. so I see memory and CPU also",
then "make sure you complete all of these tasks and ensure they work end to end in all agents please".

## Check first (do not build a second copy)

Before writing code, look for what already exists on the PC and reuse it:
`%LOCALAPPDATA%\hermes\pc-control` (`gui.ps1`, `pc-desktop-ctl.cmd`), `hermes_tray_supervisor.py`
(it already reaps orphan Chrome processes), the Edge Hub monitor checks, and the approval cards of the
Hermes Cloud shell gate (PR #298, `pc-shell-gate`). Do not add another bot, token or way into the PC.

What was reused: the card design of the shell gate (one-time code, exact words, 5 minutes, decision file consumed
once, Claude and Codex the only relay agents); `estate-ctl.py restart` for connector restarts (its ESTOP and
idle checks stay in force); the Codex hub (`local-mcp-hub.mjs`) as the one local door, reading the DPAPI token the
same way it does for the Outlook connector; `hardstops.mjs` for ESTOP and `patient-filter.mjs` for replies.
`pc-tools.py` stays the CLI for agents that prefer a command; pc-monitor adds no second set of hardware controls.

## What it is

One local MCP server, `pc-monitor`, at `http://127.0.0.1:8752/mcp` (not 8750, which is Dot's PC door,
`dot-pc-door`; not 8742 to 8749; a test checks the two never match). It runs as Josh's own Windows user from a logon scheduled
task, so it can open programs on his desktop. Token: DPAPI file in `%USERPROFILE%\.pc-monitor` (app, cards, log and token live there, not under AppData,
because packaged apps such as the Claude desktop app see a private copy of AppData), like the Outlook
connector; never printed or logged. The server makes the token on first start and holds it only in memory;
local agents reach it through the Codex hub at `http://127.0.0.1:8746/pc-monitor`, which reads the token itself,
so no agent config holds it. `node pc-monitor/server.mjs --stdio` is a token-free fallback for a client that must
start its own copy; a stdio copy makes cards but never carries them out (the logon-task server is the only executor).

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
| `pc_close_program` | Josh approves each one on a card that shows the program name, process ID and memory. It closes gracefully first. If the program is still running after 20 seconds, a force close needs a second card that warns unsaved work will be lost. If several copies run, the caller must give the process ID. |
| `pc_restart_connector` | Josh approves each one on a card. Only connectors marked restartable in `connectors.json` (Codex hub, phone links, desktop Cloudflare). Hermes and OpenClaw gateways keep the 2 to 4 AM idle rule (global-rules 5a); clinical RAG is never restarted from here (5b). |
| `pc_action_status` | None. The state of a card: pending, closing, done, declined, needs_force, refused or failed. |

Approval rules (same as the shell gate; Josh, 12 Dec 2026, chose "Agent card" over a Telegram bot): the card is a
file on the PC. The agent Josh is talking to, Claude or Codex only, lists it (`node pc-monitor/approve.mjs --pending`),
shows him, and passes on his exact words (`--decide <id> --code <code> --by claude|codex --chat <chat> --words
"<his words>"`). His words must be a clear yes or no said while the card was open (a yes must be the whole message, like "yes" or "ok close it"; a question or any word of doubt such as "wait" or "later" is not a yes, and a decline word anywhere is a no); a program whose start time can't be read gets no card; each code works once; a decision
file is consumed when read and re-checked; no answer within 5 minutes counts as no; a process whose start time
changed since the card is not closed. `approve.mjs` is a local command, never an MCP tool, so a caller that reaches
pc-monitor over MCP (Hermes Cloud and OpenClaw through the gateway included) cannot answer its own card. A config
file may only narrow the relay list. The MCP client's own permission prompt is not relied on.

Phone code for closing (Josh, 12 Dec 2026, card "Should closing a program also need a code sent only to your
phone?": "Add the phone code"). A close card, and a force-close card, also need the 6-digit code from the
authenticator app on Josh's phone (`pc-monitor/phone-code.mjs`; standard TOTP, 30 seconds, works in 1Password,
Google Authenticator or Microsoft Authenticator). Josh retired Telegram for approvals the same morning, so nothing
is sent: his phone's app makes the code. He types it with his yes ("yes 482913") or on its own, and the agent passes
his words on (or adds `--phone-code`). Only the pc-monitor server reads the key (a DPAPI file,
`%USERPROFILE%\.pc-monitor\phone-code.dpapi`) and checks the code; `approve.mjs` and the agents never touch it. A code
works once and for about 2 minutes; a used code cannot approve a second card; a wrong, old or reused code declines
the card. Whether a card needs the code follows from its kind, so editing a card file cannot switch it off. Until
Josh sets it up, `pc_close_program` is refused. Setup is his own step, once, in a terminal he is using:
`node pc-monitor/phone-code.mjs --setup` shows the key to add to the app and asks for a code to prove it works; it
refuses to run without a real terminal, so an agent's shell cannot make the key and read it. Restarting a connector
still needs only his yes on a card.

What the card and the phone code do not stop: a program already running as Josh's own Windows user can read the card
files and unlock the DPAPI key exactly as pc-monitor does, so it could forge an approval. They stop agents that reach
pc-monitor only over MCP or the gateway, a decision passed on by any agent but Claude or Codex, a decision passed on
while doing Hermes Cloud's work, and a hand-made decision file without a valid code or dated outside the card's five
minutes. Agents' own shells stay under their guards (the cloud-origin shell guard and the shell gate). Running
pc-monitor under a separate Windows account would close the gap; that is not part of this PR.

Never closed, even with approval: every program name in `pc-monitor/protected.json`, which lists the Windows system
processes, Defender and the firewall, 1Password, Tailscale, cloudflared, OpenSSH, the hosts that run guards and hooks,
ESTOP, the shell gate, `pc-monitor` itself and other agents' clinical RAG processes and eval runs (global-rules 5b).
The check is by exact name, so a system process missing from that list is not refused by name; pc-monitor runs as
Josh without elevation, so Windows itself refuses to close processes that belong to SYSTEM or another account.
Connector servers are restarted with `pc_restart_connector`, not closed.

## Privacy

The connector never returns window titles, process command lines, file paths, open document names,
event log message text, screenshots or clipboard contents, because these can carry patient details.
Program names only. Every reply also passes `patient_filter.py` at the store/send tier before it leaves
the PC. The action log records time, caller, tool, program name, approved or declined, and result;
never output.

## Open before merge (cloud review, 12 Dec 2026)

- Settled for closing (12 Dec 2026): the card's own code sits in a plain file, so any program running as Josh could
  answer a card. Closing now also needs the phone code (above), which is not on the PC. The server keeps the key and
  the last used code in memory, so editing those files while it runs changes nothing. What is left: a program
  running as Josh that deliberately decrypts the key file, or swaps it and restarts pc-monitor, could still make
  codes; that is an attack on Josh's account, not a misread card, and such a program could close programs without
  pc-monitor anyway. A connector
  restart still needs only his yes on a card.
- Settled (12 Dec 2026): over HTTP, readings and open only is now the default. A caller gets close and restart only
  when the route sends `X-PC-Monitor-Scope: full`, so a route that forgets the header can never close anything.
  At the PC update: the Codex hub's `/pc-monitor` route must point at port 8752 and send `X-PC-Monitor-Scope: full`
  for local agents; the gateway sends `full` for Hermes Cloud and OpenClaw and nothing (or `read-open`) for Dot.
  A stdio copy, started by Josh's own client, gets every tool.

## Off switch

ESTOP and an off flag file both stop the controls (readings keep working). Josh turns them off and on with
`/pcmonoff` and `/pcmonon` passed on by Claude or Codex (`approve.mjs --off`, or `--on --by claude|codex`), or runs
those himself. Anyone may switch the controls off; switching them back on needs `--by claude` or `--by codex` and is
refused while doing Hermes Cloud's work, as `/shellon` is for the shell gate.

## Which agents get it

| Agent | Route | Tools |
|---|---|---|
| Claude Code, Codex (via its hub at :8746), Antigravity, Gemini CLI, Grok CLI, Hermes Local, Copilot CLI | local MCP; installed and configured on the PC on 13 Dec (estate ledger EE-20261213-12 and -14) | all |
| Hermes Cloud, OpenClaw (cloud) | the existing Cloudflare MCP gateway, per-agent expiring service token, allow-list of these tools only; deployed 13 Dec (estate ledger EE-20261213-18 and -19), live readings wait on a cloudflared tunnel restart on the PC | all (closing still waits for Josh's answer on a card) |
| Dot | same gateway (deployed 13 Dec; a close from Dot is refused, checked live) | readings and open only, until its guarded PC door (L7.0) is live |

No new tunnel or port is opened to the internet. Adding the gateway route is a deploy of the gateway
worker, which needs Josh's yes at that step.

## Tests (made-up data only, on the PC)

`test-pc-monitor` (pytest or `node --test`): readings return only allowed fields; a program with a
made-up patient name in its window title does not leak the title; `pc_open_program` refuses a name not
on the list, a path and arguments; `pc_close_program` sends a card and does nothing without approval;
approval passed on by any agent other than Claude or Codex (Hermes included) is ignored, also as a forged decision file; a reused approval is ignored; timeout declines; a
protected process is refused even with approval; ESTOP and the off flag stop the controls; the log
holds no output; a config cannot widen the relay list; Dot's read-open scope hides and refuses close and restart;
the HTTP door needs the token, a loopback Host and no browser Origin; closing is refused until the phone code is set
up; a yes without the phone code is not passed on; a wrong, old or reused code declines the card; a code used for
one close cannot approve another; editing a card file cannot switch the code off; setup refuses without a real
terminal and saves the key only after a matching code; the installer copies every module the server loads; editing the used-code file or swapping the key file while the
server runs reopens nothing. Then a live check from each agent: `pc_health` returns figures, `pc_open_program`
opens Notepad, `pc_close_program` on that Notepad sends a card, Josh's yes with his phone code closes it, and a
declined card leaves it open.

## Rollout

1. Build the server, `programs.json`, the approval wiring and the tests. Push to this branch.
2. With Josh's yes in the PC chat: register the logon task and add the connector to each local agent's
   config, following each client's own config method in `mcp/manifest.json`.
3. With Josh's yes at that step: add the gateway allow-list route and service tokens, and deploy.
3a. Josh sets up the phone code himself, once: `node pc-monitor/phone-code.mjs --setup` in his own terminal.
4. Run the live checks above in every agent. Record the result in `mcp/manifest.json` client entries.
5. Merge through the normal PR path after the [Agent contract](../AGENT-CONTRACT.md#rules) checks.
