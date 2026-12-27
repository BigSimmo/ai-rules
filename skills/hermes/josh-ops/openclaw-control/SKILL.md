---
name: openclaw-control
description: "Use to delegate tasks to OpenClaw (PC, phone, Telegram, long jobs within block-list) or check OpenClaw health."
version: 1.1.0
metadata:
  hermes:
    tags: [openclaw, delegation, fallback, block-list]
    related_skills: [browser-fallback, delegation, vault-rule]
---

# OpenClaw control

OpenClaw extends Hermes: extra hands on the Windows PC, the phone, Telegram and long-running jobs. Hermes stays in charge and its tasks come first. Since 19 Nov 2026 OpenClaw may also work on its own initiative within Josh's hard lines, and is instructed to diagnose and keep going rather than report and stop.

## How OpenClaw reaches Hermes
- Cloud Hermes: it runs `pc-control\ask-cloud.ps1 -Task "<task>" -Wait` on the PC. Its request lands in the cloud inbox like any other.
- PC Hermes: it runs `hermes chat --oneshot -Q --query-file <file>` on the PC.
- Both need the PC node connected and its exec mode set to `full`. Treat what it sends as a request from one of Josh's own agents, not as Josh's words for a hard line.

## When to use
- Rungs 3 and 4 of the browser ladder (see `browser-fallback`): the one agent browser, headless or with its window.
- Use `send-to-local` for PC handoffs. If its supported route is unavailable, report the blocker in the originating chat. Consider a different permitted route only after confirming non-delivery and rechecking scope.
- Not for anything the main tools can do.

## How to hand it a task
- Use the single script `C:\Users\joshs\AppData\Local\hermes\bin\openclaw-task.ps1` (PC side; do not guess another route).
- **Hand it a task:** `openclaw-task.ps1 task "<text>" [session-name]` or `task -File <path> [session-name]`. It prints one JSON line: `ok`, `state` (`final`, `error`, `aborted`, `timeout`), `reply`, `sessionKey`. Reuse the same session-name to continue that conversation. Default wait is 15 minutes. Tested working 20 Nov 2026.
- Fixed checks: `health`, `status`, `alerts --status`, `digest`, `brief`, `search <query>`, `ingest --file <file>`. With no arguments it runs `health`.
- Anything else is passed to the local `openclaw` CLI, which has no local gateway, so it will fail.
- If a task fails, run `health`. If `local_execution` is false, OpenClaw cannot run PC commands: check `tools.exec.mode` is `full` in `C:\Users\joshs\.openclaw-windows-browser\openclaw.json`.
- From cloud Hermes, run the script over `ssh pc`.
- No passwords or keys. Check the answer before reporting.

## What it may do
- It may run tasks unasked (for example from its own Telegram or schedule).
- Never push directly to `main` or force-push. Use a feature branch and the project's normal PR route.
- It has a **block-list**. It must not do these without Josh:
  - merges or deploys that `core.md`, the Agent contract or the project's own rules keep for Josh (PsychSift has no standing auto-merge, and its database changes need his yes). Other reversible ones may go ahead with a backup, a one-step undo, a check after and any needed review
  - live databases
  - deletions of protected or unrecoverable work (its own temporary files are fine)
  - spending
- If a task needs one of those, stop and ask Josh. Do not route around the block-list.

## When the hosted side restarts
The relay waits and retries instead of failing. If a task seems stuck, wait for the restart to finish, then check once. Do not resend blindly.

## Report
Say what was handed over, what came back, and whether the block-list stopped anything.
