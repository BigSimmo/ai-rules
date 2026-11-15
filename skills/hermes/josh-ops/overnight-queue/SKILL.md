---
name: overnight-queue
description: "Use when Josh asks to queue work overnight. This feature is OFF; it goes live only in the tail, after cloud smart approvals."
version: 1.0.0
metadata:
  hermes:
    tags: [overnight, queue, kanban, off, josh-ops]
    related_skills: [smart-agent-delegation, change-journal, review-preset, evidence-on-request]
---

# Overnight queue (OFF)

**Status: OFF.** This skill is written but nothing is enabled. It goes live only in the tail of the plan, after cloud smart approvals are working, and only when Josh says to. Do not turn on the board, the dispatcher, a schedule or any setting from this skill.

## While it is off
If Josh says "queue this for overnight", reply: "I can draft the task; overnight running is off until the tail. Nothing has been queued." Offer to write the task down in the task ledger. Create no cards, no cron jobs and no workers. Even a draft card on the existing board can start running by itself, so add none.

## When it is switched on (later, Josh's go-ahead)
- Preview first: each task, the folder or branch, the model (included only), the longest run time, what is allowed, and the stop time. Josh approves that batch only. It is not open-ended permission.
- Use the existing board and dispatcher and the existing Notion ledger. No second queue.
- `/pause` is the brake. A pause needs an automatic expiry; check the timed resume exists.
- Order tasks sensibly, use fresh limits, stop at the spend ceiling, and never spend beyond included subscriptions.
- Hold anything touching a hard line for the morning: merging, pushing to `main`, force-pushing, deploying, live databases, deleting, spending. Josh's approval of a task never widens these.
- Edits only on a feature branch or worktree. Never delete unpushed work.
- Stop starting tasks at the stop time. Save progress on anything running. The cancel command releases only this batch.
- Quota used up or PC offline: block and say so. No paid fallback.
- Josh's own chat stays free; limits apply to helpers only.

## Morning report
Short, via the existing morning route: what was done, where the files are, what was tested, what was blocked and what needs Josh. Evidence only if he asks (`evidence-on-request`).

## Before switching on (test, not now)
Three synthetic queued tasks, one needing approval, give a correct morning report; the stop and release commands work; nothing outside the batch is touched.
