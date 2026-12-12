---
name: send-to-local
description: Use when the cloud Coordinator must hand a task to the PC's Local lead over the always-on link, with its fallbacks.
version: 1.0.0
metadata:
  hermes:
    tags: [pc, handoff, ssh, tailscale, link, coordinator]
    related_skills: [delegation]
---

# Send to local

How the cloud Coordinator gives a task to the PC's Local lead. Roles, hand-off and result formats live in `delegation`; this skill is only the delivery route.

## When to use
Any task that needs the PC's files, code, browser profile, Windows apps or heavy documents.

## 1. Routes, in order
Try the next only when the one before fails.
1. **Held-open SSH over Tailscale.** The cloud keeps one connection open, so the command starts at once. Main route.
2. **A fresh SSH connection** over Tailscale.
3. **Queue it** as a Paperclip task for the PC worker (or the cloud inbox); it runs when the PC is back. Never ask Josh to forward or paste anything (Josh, 12 Dec 2026).
4. **OpenClaw gateway.** Last resort only.

If the PC is simply off or signed out (after a restart the gateway starts when Josh signs in), say so to Josh rather than cycling through routes.

## 2. What to send
The six-item hand-off from `delegation`: task ID, goal, what "done" means, files or area, hard lines, deadline. Give every task a fresh ID and keep it in the Coordinator's plan file so a reset does not lose it.

## 3. What comes back
The three-item result: status, evidence, what was not done. It carries the same task ID and is posted in the chat that asked.

- The Local lead plans nothing. It gives the task to the right PC role and returns the result.
- **No bounce.** The PC never sends a cloud-origin task back to the cloud as a new task. It answers or fails.
- No result by the deadline counts as a failure: report it to Josh and say which route was tried.

## 4. Retries
The PC `pc '<cmd>'` command retries only commands that are safe to repeat (reads, checks, status). Anything that changes things (edits, installs, restarts, deletes, pushes) is sent once; if it fails, check the state first, then decide. Simple commands skip the model.

## 5. Link health
A heartbeat every 30 seconds; silence for 2 minutes raises an alert. After a drop the cloud reconnects with a growing pause and nothing queued is lost. Do not restart the PC gateway from inside the job that asked for it.
