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
Use the supported direct bridge for authorised file work and the task API for work that needs a local agent. If unavailable, report the blocker in the original chat. Do not ask the user to forward messages. Reroute only after confirmed non-delivery and a fresh scope check.

## 2. What to send
The six-item hand-off from `delegation`: task ID, goal, what "done" means, files or area, hard lines, deadline. Give every task a fresh ID and keep it in the Coordinator's plan file so a reset does not lose it.

## 3. What comes back
The three-item result: status, evidence, what was not done. It carries the same task ID and is posted in the chat that asked.

- The Local lead plans nothing. It gives the task to the right PC role and returns the result.
- **No bounce.** The PC never sends a cloud-origin task back to the cloud as a new task. It answers or fails.
- At the deadline report an unknown outcome, not a failed operation. Check the original run before taking further action.

## 4. Retries
The PC `pc '<cmd>'` command retries only commands that are safe to repeat (reads, checks, status). Anything that changes things (edits, installs, restarts, deletes, pushes) is sent once; if it fails, check the state first, then decide. Simple commands skip the model.

## 5. Link health
Use one task record and one execution route. Bind each request to its origin, target, unique ID, revision and expiry. Check scope and freshness before starting or resuming. Distinguish acceptance, start and verified effect. A refusal, blank reply or stale result is not success. After 30 seconds without progress, check the matching run and report the delay. Reconcile before rerouting; never replay an uncertain write or override a refusal. Do not restart the gateway from the requesting job.
