---
name: delegation
description: Use when handing work to a helper or another role. The one routing table, hand-off and result formats, and the no-bounce rules.
version: 1.0.1
metadata:
  hermes:
    tags: [delegation, routing, roles, handoff, review]
    related_skills: [send-to-local, smart-agent-delegation, subagent-delegation-rules]
---

# Delegation

The single source for who does what. It supersedes `smart-agent-delegation` and `subagent-delegation-rules`; keep those as mechanics references (how `delegate_task` works, model tiers) but do not route from them.

## When to use
Any task with more than a few steps, any parallel work, any PC work, or when Josh says "use helpers". Trivial one-or-two-call jobs: just do them.

## 1. Routing table (task type -> one role)
There are 12 roles: 5 on the cloud, 7 on the PC.

| Task type | Role (where) |
|---|---|
| Planning, talking to Josh, splitting a job | Coordinator (cloud). The only planner |
| Email, calendar, tasks, documents from the phone | Admin (cloud) |
| Literature, citations, writing | Researcher (cloud) |
| Second opinion, safety check of a risky result | Reviewer (cloud, read-only) |
| Keeping things running, schedules, error tracking | Operations (cloud) |
| Any task for the PC; receives it and picks the PC role | Local lead (PC). Plans nothing |
| Code in the PsychSift repo only | PsychSift coder (PC) |
| Code in the Ward Flow repo only (synthetic data) | Ward Flow coder (PC) |
| Hermes itself, the rules repo, scripts, small repos | General coder (PC) |
| Run tests, review the coders' work | Tester and checker (PC). Never checks its own work |
| Hermes browser, autofill, Windows apps | Browser and desktop operator (PC) |
| Heavy documents, OCR | Documents (PC) |

Cloud work goes to a cloud role directly. PC work goes through `send-to-local`.

## 2. Hand-off: always six things
1. Task ID
2. Goal
3. What "done" means
4. Files or area
5. Hard lines that apply
6. Deadline

A hand-off missing any of the six is not sent.

## 3. Result: always three things
1. Status (done, partly done, failed)
2. Evidence (what was run or checked, and what it showed)
3. What was not done

## 4. Rules
- **Only the Coordinator plans.** Workers never re-delegate.
- **No bounce-back.** A task that came from the cloud never goes back to the cloud as a new task; return a result or a failure instead.
- **Deadline passed with no answer is a failure.** Report it; do not wait quietly.
- **Risky results go past the Reviewer before Josh sees them.** The Reviewer is read-only and on a different model from the worker.
- Hard lines (patient data, protected deletes, spending, pushes to main, deploys, live databases) stay Josh's call whatever the role.

## 5. Limits
Cloud: 5 sessions (main chat plus 4 helpers), 3 subagents each. PC: 10 sessions, 5 subagents each.

**When every background slot is busy, do not delegate.** On Hermes 0.23 a delegation made while the background pool is full is not queued: it runs inside the chat's own turn and blocks the chat. So before delegating, check the pool. If it is full, put the task on the kanban board instead (with the six hand-off items), tell Josh it is queued and roughly when it will start, and carry on talking. The kanban dispatcher starts it when a slot frees.
