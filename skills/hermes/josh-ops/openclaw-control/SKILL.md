---
name: openclaw-control
description: Use when handing a task to OpenClaw, the small last-resort tool. One script, one skill.
version: 1.0.0
metadata:
  hermes:
    tags: [openclaw, delegation, fallback, block-list]
    related_skills: [browser-fallback, smart-agent-delegation, vault-rule]
---

# OpenClaw control

OpenClaw is a small extra tool. Hermes stays in charge and hands it a task; it is not a second planner.

## When to use
- Last in the browser order (see `browser-fallback`), after the Hermes browser, Browser Use Cloud and Josh's Chrome or Edge.
- Last fallback for sending work to the PC, only when held-open SSH and a fresh SSH connection both fail.
- Not for anything the main tools can do.

## How to hand it a task
- Use the single script `openclaw-task` (script name to be confirmed by the lane that builds it; do not guess another route).
- Give one clear task, the data it may touch, and what "done" looks like. Synthetic data only; no patient information, no passwords or keys.
- Wait for its answer and check it before reporting.

## What it may do
- It may run tasks unasked (for example from its own Telegram or schedule).
- It has a **block-list**. It must not do these without Josh:
  - merges
  - deploys
  - live databases
  - deletions
  - spending
- If a task needs one of those, stop and ask Josh. Do not route around the block-list.

## When the hosted side restarts
The relay waits and retries instead of failing. If a task seems stuck, wait for the restart to finish, then check once. Do not resend blindly.

## Report
Say what was handed over, what came back, and whether the block-list stopped anything.
