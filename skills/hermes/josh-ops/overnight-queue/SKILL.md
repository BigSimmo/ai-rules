---
name: overnight-queue
description: "Use when Josh asks to queue work overnight."
version: 1.0.0
metadata:
  hermes:
    tags: [overnight, queue, kanban, josh-ops]
    related_skills: [smart-agent-delegation, change-journal, review-preset, evidence-on-request]
---

# Overnight queue

Use when Josh asks to queue work overnight. Check if `kanban.dispatch_in_gateway` is enabled before running; if Josh asks to run overnight, preview the batch and proceed within agreed limits.

## When it is switched on (later, Josh's go-ahead)
- Preview first: each task, the folder or branch, the model (included only), the longest run time, what is allowed, and the stop time. Josh approves that batch only. It is not open-ended permission.
- Use the existing Paperclip board and dispatcher (Notion is docs-only). No second queue, and no Crosswalk or Notion task list.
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
