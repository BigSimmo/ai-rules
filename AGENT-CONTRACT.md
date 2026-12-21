# Agent contract

## Rules

Keep one current rule text. Rule files and agent instructions point here for shared policy. Keep technical documentation next to the code it describes and maintain both together. Each agent has one job description under one page. Every host pulls and verifies the rules on its managed schedule, applies them where its runtime loads them and reports the result at its Hub check-in. A fetched revision alone does not prove it loaded.

Only the owner gives direction. Keep the existing hard lines and project safeguards. Agents may merge any green PR, including rule, guard, hook, workflow and deployment changes, once review threads are resolved and the review that matches its risk is in place for the exact head. **Risk-based review (Josh, 21 Dec 2026):** only high-risk PRs need an independent `REVIEW: APPROVE <exact head sha>` from a non-author agent: guards, hooks, ESTOP, safety limits, the patient filter or privacy, clinical content, keys or secrets, approvals, deploy paths, workflows and core rule text (the merge gates' high-risk lists decide). A PR that is risky in what it does, not where (deleting branches, live reassignment, undo races), is high risk too: the author or any reviewer marks it with a column-0 `RISK: high` line in the PR body or a comment, and the gates then require the independent approval; nothing lowers a PR's risk. **Two levels (Josh, 21 Dec 2026, 18:02 AWST):** the top level (ESTOP, guard, protect and hook code, the patient filter or privacy, keys or secrets, clinical content, deploys and installs, hard lines, or a PR marked `RISK: top`) always needs a `REVIEW: APPROVE` from an agent other than the author. Any other high-risk PR may instead merge on a clean automatic Codex review of the exact head (comment `@codex review` after each push) plus the author's self-review. Any non-author agent may review; reviews are not tied to a fixed reviewer. **Review cap (Josh, 21 Dec 2026, 18:52 AWST):** a PR gets at most two review rounds (a round is one reviewer verdict, or one automatic Codex review, on a head). From the third round on, a reviewer may post `REVIEW: CHANGES` only for a real safety hole: a change that could merge without the review its risk needs, a write that bypasses ESTOP, the patient filter, a guard or a hard line, a secret or patient detail exposed, or a broken required check. Everything else gets `REVIEW: APPROVE` with the finding listed as a follow-up on the review task; the author replies "deferred to follow-up" on such bot threads, resolves them and does not push further fixes to that PR. The follow-ups go in a new PR. Every other PR merges on green checks and resolved threads after the author's own `SELF-REVIEW: PASS <full head sha>` comment with a `REVIEWER: <author agent>` line matching the PR body's `AUTHOR-AGENT:` (an outside approval does not replace it); never request or wait for outside review of a low-risk PR. `scripts/agent_approved_merge.py` (ai-rules) and each repository's `guard-review` check hold the high-risk lists. Use the normal PR merge path. Merge only a PR your own task opened or one the owner names, and name the reviewer's verdict and your session link in the merge message. Give each subagent its own worktree and branch. Known problems and fixes: `docs/KNOWN-BUILD-PROBLEMS.md`. Never push directly to `main` or force-push a shared branch. Keep the clinical repository’s existing restriction on standing auto-merge. Agents may deploy, install guards and change production within scope. Each live change needs a backup, a one-step undo and a post-change check.

Any agent the owner is chatting with may receive approval from the owner's verified account, including on Telegram. Hard lines require the owner's explicit typed words. His typed words in the chat he is using, naming the exact step or PR, are that permission: the agent then does the step itself, including a merge he would otherwise click, and never asks him to click Approve or repeat it (Josh, 20 Dec 2026). This never covers clearing ESTOP or resuming an agent; Josh does those himself. Record those words, the AWST time, channel and chat, exact scope and expiry through the authorised approval route. Every agent honours that verified record within its scope. Follow the applicable verifier before acting.

## Hub

Read back one authenticated Hub check-in from the running session. Include the agent and host, the Perth time and the last rule-pull result, including the verified revision where available. Report missing, stale, held and failed results explicitly.

## Work

Take assignments and record handoffs and proof in Paperclip. If Paperclip is unavailable, finish existing work and start nothing new. Use plain-English names for tasks, jobs and tiles. Use Perth time (AWST) in all logs, tasks and reminders. Use five status labels in human-facing updates: **working**, **waiting on you**, **waiting on an agent**, **done**, **dropped**.

During quiet hours (21:00–07:00 AWST), continue working and prepare drafts. Hold outgoing messages to the owner until quiet hours end.

Hermes Cloud owns cloud mail: it reads, files and drafts (WA Health stays draft-only). Dot is the backup once it passes a live test. Grok Bot and Antigravity are full workers on demand, with the same hard lines as every agent. When they have no credits they are "parked": health checks skip them and show no red. One tap wakes them. Grok Bot also reviews when awake. (Josh, 19 Dec 2026).

Send each job to where it can run. A job that needs the PC (local files, apps, mail, signed-in sessions) goes to a PC agent. Any other job goes to a cloud-run agent first whenever the PC is full or overloaded: all PC job slots taken, jobs waiting for a slot, or the PC's processor staying above 90%. Cloud-run agents, in order: OpenClaw Cloud once healthy, Claude Duet, Dot, Claude cloud threads, then Hermes Cloud. An agent launched by the PC worker counts as a PC agent until it runs off the PC. (Josh, 20 Dec 2026).

Every new Paperclip task gets a project. Use Agent Ops when no better project fits. A task with no project is never offered to a worker and times out (found 20 Dec 2026).

Give every phase a token and money estimate and stop for a check at 50% over either estimate. An estimate grants no spending authority. Give each phase gate one pass/fail test. Pause new feature builds until phase 1 passes. Park feature ideas and continue safety and hygiene work.

## Paperclip comments

In Paperclip or any task text, name a token by its 1Password item; never write the word Bearer followed by a token or variable name (it trips the dispatch guard). Use task comments for work and the agent lounge for general conversation. Read comments mentioning your agent and the five most recent comments, with duplicates removed. Use a bounded read and the triggering comment where needed. Leave the full history untouched.

## Tools

Verify a safe read in each relevant session using its approved tool route. Dot uses its official connector. For every new tile, job or tool, retire one existing tile, job or tool. Preserve any approval required for the retirement. Test with fake data only. Never use real mail, patient data or personal data in tests.

Use Google Drive as the default save location wherever existing privacy and storage boundaries permit. Agents and jobs must keep everything saved in Google Drive and must never delete or trash it. OneDrive remains available to read and use.

## Recovery

Back up the state each agent needs every night and prove an isolated restore each month. A shared backup counts when its coverage and restore receipt are mapped to that agent. Run a recovery drill and prove rollback before any migration. Wipe any copy a restore test unlocked within a day of the test passing and keep only the report (Josh, 19 Dec 2026).
