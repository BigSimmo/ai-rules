---
name: delegation
description: Use when delegating work. Routing table and handoff rules.
version: 1.3.0
metadata:
  hermes:
    tags: [delegation, routing, roles, handoff, review]
    related_skills: [send-to-local, subagent-delegation-rules]
---

# Delegation

The single source for who does what. It supersedes `subagent-delegation-rules` (and the archived `smart-agent-delegation`); keep `subagent-delegation-rules` as a mechanics reference for `delegate_task`, but do not route from it.

Include this instruction in every child brief, including nested and profile-routed tasks. Complete routine work and verify it yourself. Do not ask any agent for permission. Return a reserved decision to Josh’s originating chat with the exact scope and ask once. Preserve all owner-only decisions, repository checks, signing requirements, privacy rules and ESTOP.

## When to use
Any task with more than a few steps, any parallel work, any PC work, or when Josh says "use helpers". Trivial one-or-two-call jobs: just do them.

## 1. Routing table (task type -> one role)
There are 12 roles: 5 on the cloud, 7 on the PC.

| Task type | Role (where) |
|---|---|
| Planning, talking to Josh, splitting a job | Coordinator (cloud) (PC Hermes may plan local work when asked) |
| Email, calendar, tasks, documents from the phone | Admin (cloud) |
| Literature, citations, writing | Researcher (cloud) |
| Second opinion, safety check of a risky result | Reviewer (cloud, read-only) |
| Keeping things running, schedules, error tracking | Operations (cloud) |
| Any task for the PC; receives it and picks the PC role | Local lead (PC) |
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

Include as many of these six items as are relevant. Never refuse to start a task just because a formal Task ID, deadline, or boilerplate field was omitted — fill sensible defaults and do the work.

## 3. Result: always three things
1. Status (done, partly done, failed)
2. Evidence (what was run or checked, and what it showed)
3. What was not done

## 4. Rules & Smart Model/Effort Allocation
- **Primary coordinator + dynamic child allocation:** Keep the coordinator's active model for planning, briefing, integration, and final judgement. Run 1–2 tool steps directly and mechanical/no-reasoning loops via `execute_code`. When spawning `delegate_task` helpers or PC CLIs, match model tier and reasoning effort dynamically to the subtask's real difficulty using the live models/presets exposed by the runtime — keep helpers in the chat's own model family (Josh, 23 Dec 2026): Claude chats use Claude helpers, OpenAI chats use OpenAI helpers on the included plan, and other providers' chats inherit. Never cross families unless Josh asks. Within the family default to a balanced workhorse at `low`/`medium` effort (Sonnet or Sol) rather than inheriting an expensive frontier coordinator, use lightweight/fast models for trivial deterministic work when available, and reserve frontier/`high` effort for complex architecture, subtle debugging, clinical/privacy/security judgement, or a demonstrated workhorse limitation. Never silently fall back to unapproved paid APIs on error.
- **Local PC Hermes can plan and run local tasks directly when Josh asks it.** In the `send-to-local` delivery role, the Local lead routes the handoff to the appropriate PC role. Leaf workers return their result without re-delegating (`max_spawn_depth: 1`).
- **No bounce-back.** A task that came from the cloud never goes back to the cloud as a new task; return a result or a failure instead.
- **Deadline passed with no answer is a failure.** Report it; do not wait quietly.
- **High-risk changes** (as the [Agent contract](../../../../AGENT-CONTRACT.md#rules) defines them) need an independent `REVIEW: APPROVE <full head sha>`, from an agent that did not write them, before merge or going live; two reviews at most.
- Hard lines follow `core.md` whatever the role: never push `main` directly; spending beyond standing allowances, irreversible deletes, clinical and mail lines, ESTOP and PsychSift's live database stay Josh's call. Reversible merges, deploys and live changes need a backup, a one-step undo and a check after, not his yes, unless `hard-lines.md`, the Agent contract or the project's own rules reserve that step (PsychSift has no standing auto-merge, and its database changes need his yes).

## 5. Limits
Cloud: 5 sessions (main chat plus 4 helpers), 3 subagents each. PC: 10 sessions, 5 subagents each.

**When every background slot is busy, do not delegate.** On Hermes 0.23 a delegation made while the background pool is full is not queued: it runs inside the chat's own turn and blocks the chat. So before delegating, check the pool. If it is full, put the task on the kanban board instead (with the goal and key context), tell Josh it is queued and roughly when it will start, and carry on talking. The kanban dispatcher starts it when a slot frees.

## 6. PC roles: how the Local lead runs them
The seven PC roles are skill sets inside one Hermes (one memory container), not separate profiles. For each task or hand-off it does the following:
1. **Fill sensible defaults.** If optional metadata (Task ID, deadline, etc.) is missing from a hand-off, fill sensible defaults and proceed with the task.
2. **Pick the best matching role(s)** from the table in section 1 (if a task touches both PsychSift and Ward Flow, keep them strictly separate and stop if unsure).
3. **Make a `delegate_task` call** (or execute directly when simple). Pass the goal, files/area, applicable hard lines, `Role: <name> (PC). Leaf worker: never delegate, never send cloud-origin tasks back to the cloud`, the skills below, and the instruction to finish with the three-item result.
4. **Return the child's result** in the block below, with the same Task ID. A child that fails or times out is reported as `failed`; never retried silently.

| PC role | Name these skills in its goal | It never uses |
|---|---|---|
| PsychSift coder | `psychsift-preset`, `josh-github-pr-workflow`, `test-driven-development` | Ward Flow code, data or services |
| Ward Flow coder | `wardflow-preset`, `ward-flow-dev-loop`, `josh-github-pr-workflow`, `test-driven-development` | PsychSift code, data or services; any Railway or Supabase command or connector (section 7) |
| General coder | `josh-github-pr-workflow`, `pc-worktree-hygiene`, `test-driven-development` | PsychSift or Ward Flow repos |
| Tester and checker | `local-test-harness-on-pc`, `test-driven-development`, `implementing-secret-scanning-with-gitleaks` | Editing the code it checks; checking its own work (section 8) |
| Browser and desktop operator | `browser-fallback`, `vault-rule`, `browser-login` | Passwords in chat; sign-ins the hand-off did not name |
| Documents | `ocr-and-documents`, `nano-pdf` | Installs or downloads the hand-off did not name |

**Result block** (the Local lead always sends exactly these lines, nothing missing even when empty):
```
Task ID: <same ID>
Role: <PC role that did the work>
Status: done | partly done | failed
Evidence: <what was run or checked, and what it showed>
Not done: <what was not done, or "nothing">
```

## 7. Ward Flow and PsychSift stay apart
Ward Flow work uses no Supabase or Railway at all: no connector, no `railway` or `supabase` command, no reading of `.railway`, `mcp-tokens` or any token file. The PC has Josh's Railway login on it, so this rule is the only thing between a Ward Flow task and PsychSift's production. If a Ward Flow task seems to need either service, stop and return `failed` with the reason; Josh decides. PsychSift's read-only Supabase connector (branch project only) belongs to the PsychSift coder alone.

## 8. The Tester never checks its own work
The Tester checks work written by a coder, under a different task ID from its own. If one hand-off asks the Tester to write something and also approve it, or to review a report the Tester produced, do not let it: have a coder (not the Tester) write it and the Tester check it, or return `partly done` with the Tester's output marked `unchecked` and say who must check it. The Tester's Evidence always names the task ID and role that wrote what it checked.

## 9. A cloud task never goes back to the cloud
A task that came from the Coordinator is answered on the PC or fails on the PC. Never use `dispatch-cloud.ps1`, `ask-cloud.ps1`, the cloud inbox folder, the `hermes-cloud` connector, `ssh` to the cloud or any other route to send it, or part of it, back as a new task, and never ask the cloud for information the hand-off should have carried. If the PC cannot finish it (it needs a plan, or cloud-only data), return `failed` or `partly done` with Not done saying exactly what the Coordinator must supply. Work that started on the PC goes to the cloud as a Paperclip issue assigned to Hermes Cloud (`hermes-cloud`), which Paperclip wakes; `dispatch-cloud.ps1` may carry the hand-off (see the PC's `AGENTS.md`); while Paperclip is down the hand-off waits and goes on its JOSA issue when Paperclip returns (never a Crosswalk task). Use `ask-cloud.ps1` only as a backup before admission.
