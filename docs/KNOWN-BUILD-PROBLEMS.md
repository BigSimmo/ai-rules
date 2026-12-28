# Known build problems and what to do

These problems hit the estate repeatedly while it was being built (19 to 20 Dec 2026). Read the matching row before you work around a refusal, and add a row when you find a new recurring problem. The plain-English audit with the evidence is the Claude Doc "Recurring build problems: audit and fixes (20 Dec)".

## Merging and review

| Problem | Why it happens | What to do |
| --- | --- | --- |
| PRs merged with no independent review, or with the verdict posted after the merge (116 of 326 merged PRs on 20 Dec) | Every agent pushes, reviews and merges as the one `BigSimmo` login. A `REVIEW: APPROVE` comment is not a GitHub review, so nothing blocked the merge. | Merge only after `REVIEW: APPROVE <exact head sha>` is on the PR from a different agent. In repos that have the `guard-review` check with `"scope": "all"` (agent-estate PR 290), the check enforces this. |
| Green PRs merged in a sweep without review (20 Dec: one sweep merged about 40 PRs, one every 10 seconds, 10:31-10:40Z, starting with Duet's branches; another ran 09:51-09:57Z) | Older wording still says agents merge green PRs "without mandatory second-agent review" (ledger 2026-12-18-pr-autopilot-reconciled, and the handbook's "merge any green PR"). The 22 Dec 2026 rule in `AGENT-CONTRACT.md` governs: no outside review by default; independent review only for serious-harm high-risk changes, two rounds at most. | Never run a merge-all-green sweep. Merge one PR at a time, using the merge message rule below (with independent approval on the exact head when high-risk). |
| PRs from one thread merged by a different session ("unknown actor") | Any session can merge any PR, and default merge messages don't name the merging session. | Merge only a PR your own task opened, one the owner names, or an ai-rules change once an independent review approves it. Write a merge message that names the reviewer verdict and your session link (see `AGENT-CONTRACT.md`). |
| Dependent PRs merged in the wrong order (gateway 28 before 27) | Batch merges don't read the PR body. | Read each PR body for "merge after #N" before merging. |
| Codex-bot review threads block a merge after the owner's "comments must be resolved" rule | `chatgpt-codex-connector` reviews every new PR and every push within about 2 minutes. | Wait about 3 minutes after your last push. Fix or answer every bot thread, then resolve it with `gh api --method POST repos/{o}/{r}/pulls/{n}/ccr/comments/{id}/resolve`. The owning thread answers its own bot threads. |
| Subagents overwrote each other's work | Several subagents shared one clone and one branch name. | Give each subagent its own worktree (`git worktree add <dir> -b <unique-branch> origin/<base>`) and its own branch name. Never share a checkout. |
| Owner asked to tap Approve | Agents can't post a formal approval as the PR author, and code-owner review needs a formal approval. | Use the owner's typed words in chat as the permission (standing rule 2026-12-20-approval-by-chat). Don't ask him to click Approve. |

## Avoiding review loops (21 Dec 2026 retrospective)

Learned from 7 review rounds on ai-rules PR 750 and agent-estate PR 344. The review cap in `AGENT-CONTRACT.md` stops a loop; these stop one starting.

| Problem | Why it happens | What to do |
| --- | --- | --- |
| Every round finds something new | One PR bundled several concerns (risk sorter + review router + freshness). | One concern per PR. Keep the high-risk part in its own PR so the rest can merge on self-review. |
| Small edge cases block as safety issues | New automation that writes to live systems shipped switched on. | New automation ships in one PR in `report` mode (writes nothing) and switches itself on after a clean 24 hours of report output (Josh, 21 Dec 2026); no second PR. Safety fixes are exempt. |
| Reviewers keep finding missed files | Risk was sorted by a hand list of file names. | Sort by kind (code or docs, anything a registry such as `HOOKS.md` names) and treat unsure as high risk. |
| Codex verdicts describe old code | Fixes were pushed while Codex was still reviewing. | Batch fixes and push once per round. Waiting for every reviewer (or about 15 minutes) is optional (Josh, 21 Dec 2026). |
| Predictable findings on live-write code | The same write-path gaps were found one at a time. | Optional (Josh, 21 Dec 2026): before opening a PR that writes to a live system, a cheap subagent can check: 1 ESTOP re-read right before each write; 2 report/dry mode writes nothing on every branch; 3 fresh re-read before writing; 4 fields a person set are kept; 5 unreadable state fails closed; 6 parked or deferred items are left alone; 7 unavailable agents are skipped. Fix what it finds, then open the PR. |
| Merge bot logs "REVIEW: CHANGES" on an approved PR (PR 753) | Holds fail closed: a reviewer's prose quoted the words `REVIEW: CHANGES`, so the bot read a hold. | Reviewers say "a changes verdict" in prose; real verdict lines go in column 0. Before merging by hand, read the bot's log line for the PR and fix the cause; never merge past a hold you haven't read. |
| Every push, even a clean merge from main, needed a fresh approval (PR 756) | Verdicts were tied to the exact head sha. | Carry-over (Josh, 21 Dec 2026 21:00 AWST): the merge bot and agent-estate `guard-review` count a verdict (approval, self-review, hold) for an earlier head when the PR's diff against the current base is byte-for-byte the same. A conflict fix or any change to the PR's own files still needs a fresh verdict. |
| Local `refresh-manifest.py --check` shows global/working-rules drift | Rule-text PRs changed `global-rules.md`/`working-rules.md` without re-signing `adapter-manifest.json`, and no CI job runs this check. | When a PR edits those files, run `python refresh-manifest.py` and, after the public projection tests pass, record the reviewed hashes in the same PR. |

## Paperclip

| Problem | Why it happens | What to do |
| --- | --- | --- |
| `409 MCP_ACTIVE_EXECUTION` when reassigning, unassigning or closing | Previously triggered by stale queued/retry runs (`agent_at_capacity`). Since 28 Dec 2026 (`ensure-mcp-task-ops-patch.mjs`), `paperclip_update_task` and `paperclip_finish_task` automatically cancel stale `queued` and `scheduled_retry` runs, so `409` now only fires when a run is actively `running`. This is deliberate: active execution ownership is preserved so MCP writes never conflict with an agent that is actively working the task. | Retry directly if the run was queued; if an agent run is actively `running`, wait for it to finish, cancel the stuck run, or post `CLOSE-REQUEST: done` / `cancelled` for the sweeper. |
| `403 MCP_REVIEW_REQUIRED` on in_review tasks | Previously blocked MCP updates on `in_review` tasks and pending review stages. Removed on 28 Dec 2026 per Josh's rule (`ensure-mcp-task-ops-patch.mjs` + `PAPERCLIP_GUARD_ALLOW_AGENT_TASK_OPS`). | Any agent or MCP connector can now edit, resolve, and close `in_review` tasks directly via `paperclip_update_task` / `paperclip_finish_task` (which resolves/clears any pending review stage automatically). If `403 MCP_REVIEW_REQUIRED` ever reappears after a Paperclip server upgrade, re-run `/opt/paperclip/patches/ensure-mcp-task-ops-patch.mjs --apply`. |
| `400` on `update_task status=done` (comments work) | Seen only from sessions whose connector sign-in had gone stale. A fresh session closed tasks without error. | Start the Paperclip writes in a fresh thread. If a fresh thread also gets 400, read the full error body with `paperclip_call_api` and record it here. |
| Connector says "needs auth" even after the owner reconnects | The sign-in is fixed per session when the session starts. | Hand Paperclip writes to a new thread. Don't ask the owner to reconnect again. |
| A task with no project is never claimed by the PC | The sidecar skips tasks without a `projectId`. Agent-estate PR 253 fixes this once installed. | Always set a project. Agent Ops is the default (rule 2026-12-20-paperclip-task-needs-project). |
| `@mentions` don't wake agents | Only hermes-cloud answers mentions. | Chase by assignment, not by mention. |
| Agent auto mode refuses Paperclip writes from the PC seat | Auto mode blocks board writes through the `claude-desktop` seat. | Use the claude.ai Paperclip connector from a cloud thread. |

## PC, sidecar and VM

| Problem | Why it happens | What to do |
| --- | --- | --- |
| Many PC runs fail with exit 75 `queue_unclaimed` | Low sidecar caps (PC 2, project 2), a 2-minute queue wait, and agents in `error` state being skipped. Fixed and live on 20 Dec: caps are PC 4 and project 6, with a 5-minute wait. | Keep PC queued plus running at 4 to 6. Wake stalled jobs a few at a time. When the PC is busy, send non-PC jobs to the cloud (rule 2026-12-20-cloud-first-when-pc-busy). |
| PC CPU at 95 to 100% with 4 jobs | Long Codex jobs, plus helper processes started for each session. | Stay at a PC cap of 4. Don't step up to 6 until a CPU check passes. |
| Restarting the sidecar or guard proxy kills running PC jobs | The live run record was held only in memory. Agent-estate PR 288 re-adopts live leases after a restart. | Until PR 288 is installed, every restart needs a 40-minute drain hold with 0 running jobs. Do the first install of PR 288 under a full hold too. |
| Outage couldn't be traced afterwards | The PC worker logged only to stdout. Agent-estate PR 289 adds a rotating log file. | After installing it, read `%USERPROFILE%\.paperclip\logs\pc-worker.log`. |
| Hermes Cloud dispatches refused with `spend_guard_state_stale` | The PC file `codex-api-spend.json` is more than 3 hours old because its refresh job stopped. | Restart the refresh job. Don't change the cap or the guard. |

## Owner approvals and remote sessions

| Problem | Why it happens | What to do |
| --- | --- | --- |
| A card tap or another thread's message doesn't reach a PC Remote Control session | The RC session acts only on the owner's own words typed in the thread that started it. | Start the RC session from the owner's typed message in that thread (`start_remote_control` with `message_id`). If his answer came by card, ask him to type the step in the owning thread. |
| Cloud container gets 403 on GitHub settings writes (rulesets, secret scanning) | The cloud proxy refuses settings writes. | Use the PC Remote Control session with the owner's `gh` login and his typed yes. Reads work from the cloud. |
| `gh pr`, `gh issue` or GraphQL refused in cloud threads | Only the REST `gh api` is allowed through the proxy. | Use `gh api` REST, including the `pulls/{n}/ccr/` endpoints for review threads and ready-for-review. |
| A repo can't be reached from a cloud thread | The repo isn't attached to the project (for example Medications or caring-contacts). | Ask the coordinator to attach it, or use the PC session. |
