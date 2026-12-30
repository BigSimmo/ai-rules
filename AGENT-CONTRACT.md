# Agent contract

## Rules

Keep one current rule text. Rule files and agent instructions point here for shared policy. Keep technical documentation next to the code it describes and maintain both together. Each agent has one job description under one page. Every host pulls and verifies the rules on its managed schedule, applies them where its runtime loads them and reports the result at its Hub check-in. A fetched revision alone does not prove it loaded.

Only the owner gives direction. Keep the existing hard lines and project safeguards. Agents may merge any green PR once its review threads are resolved and any review it needs is in place.

**Independent reviews (Josh, 22 Dec 2026, 22:36 AWST: fewer reviews, two at most).** This covers all work, not only PRs, and replaces the earlier review rules, including the two risk levels and the review cap of 21 Dec.

- **Default: no outside review.** Passing checks and your own careful read are enough.
- **Ask for one only when a mistake could:** harm a patient or make a clinical answer wrong; expose patient information or keys; weaken the patient filter, approvals or the emergency stop; lose data for good; or take down a core live system without a quick undo. This is what "high-risk" means wherever these rules ask for an independent review. Judge what the change does, not which folder it is in. Documents, tests, wording, reports, drafts and anything not switched on never need one, except an ai-rules change (rule 1 below). If it is truly unclear, ask for one.
- **Before asking,** test it, finish it and stop changing it. Group related small changes into one review. Name the change, its exact version and what to check; never add limits Josh did not set. The reviewer is any suitable agent that did not write it; the first complete verdict counts, and a later request for changes still holds the merge. This never replaces Josh's own words where they are needed (Josh, 24 Dec 2026 19:45 AWST).
- **Review 1 is the full review.** The reviewer lists everything in one go. "Must fix" needs a specific, realistic way it goes wrong, shown in the change itself. Everything else is "nice to have" and never holds it up.
- **Review 2 is a short check of those fixes only,** by the same reviewer if available. There is no review 3. If review 2 finds a fix incomplete, or a serious fault the fix caused, the author fixes it, proves it with a test, notes it, and carries on.
- **Bring Josh one card only** if a "must fix" cannot be fixed or the author disagrees with it. Never treat an open "must fix" as approved.
- **An approval still counts** after a clean update from the main branch, or edits only to documents, comments or tests. Any other change to the reviewed part gets review 2, if it has not been used; if it has, tell Josh what changed.
- **If a reviewer gives no answer or sign of work within 30 minutes,** stop that job and hand it to the next suitable agent. Silence is never approval. A lost or unstarted review does not count as one of the two.
- **Unchanged:** clinical library go-live needs Josh's own typed words, the steps he keeps for himself still need his yes, and required GitHub checks are never bypassed.

**Merging, later versions and the Switchboard trial (Josh, 24 Dec 2026 21:25 AWST, his own typed words).** "This replaces my earlier rules where they differ, for all agents:

1. Agents may merge ai-rules changes without me naming each one, once an independent review approves it and its checks pass.
2. My yes to a change also covers a later version of it, if an independent reviewer confirms the new version does no more than I approved.
3. Work may go ahead during the Switchboard trial wherever the Switchboard thread confirms it's safe.

Clinical content, patient data and filters, emergency stops, guards, permanent deletes, spending and keys still need my exact words."

How to use it, adding nothing to what he said:

- **Rule 1.** Every ai-rules change merged without Josh naming it needs one independent review, including wording. Anything on his last line still needs his exact words as well.
- **Rule 2.** The reviewer compares the new version with what Josh approved and writes that it does no more. Without that, or if the target has changed, ask him again. A later version of anything on his last line needs his exact words again.
- **Rule 3.** This is only about work held for the Switchboard trial; everything else carries on. For held work, ask the Switchboard thread about the exact step first. No answer is not a yes, and a step it has not confirmed waits until the trial ends.

**One approval per exact guard file (Josh, 26 Dec 2026 19:57 AWST, his own typed words).** "When I approve a safety guard version, agents may install that exact same file everywhere it is used, with tests, a backup and an undo. This doesn't cover the emergency stop or the patient filter."

How to use it, adding nothing to what he said:

- **Same file only.** It must match the approved version byte for byte (the same sha256), in a place that already uses that guard. Any new version, however small, needs his own line, and so does any other guard that would have to change to fit it.
- **Each place** gets its own tests, backup and one-step undo, then a check that it works. Undo it if it doesn't.
- **Never the emergency stop or the patient filter,** or a file that contains either. Those still need his exact words, as before.
- Merge gates that require his line are unchanged.

**Merge gates.** `scripts/agent_approved_merge.py` (ai-rules) and each repository's `guard-review` check still go by file path and exact version. Where a gate asks for a line this rule does not, give it what it asks for, or use Josh's override; never bypass it, and never write an approval no reviewer gave. If an approval still counts under this rule but the gate wants the new version named, ask the same reviewer to restate it; that is not another review. The lines, each at the start of a line: `REVIEW: APPROVE <full head sha>` with `REVIEWER: <agent>` from an agent other than the author; `REVIEW: CHANGES` for a "must fix" only; `RISK: high` or `RISK: top` when the work is high-risk but the path does not show it; and `SELF-REVIEW: PASS <full head sha>` with a `REVIEWER: <author agent>` line matching the PR body's `AUTHOR-AGENT:`. A clean automatic Codex review of the exact head plus the self-review also passes the gate for a PR below its top level; do not ask for one on top of an agent's review. An answered bot comment does not block.

**Owner override (Josh, 21 Dec 2026, 20:39 AWST).** When Josh says in his Claude chat that a named PR may skip the outside agent review, the author agent comments `OWNER-OVERRIDE: <full head sha>` with a `JOSH-WORDS: "<his exact words>" (<date time> AWST)` line. Green checks, the author's self-review and resolved threads are still required, and a standing `REVIEW: CHANGES` still blocks. Never write one without his own words naming that PR.

**PR labels (Josh, 22 Dec 2026).** In repositories that use these labels (agent-estate, edge-platform, mcp-servers, clinical-rag-mcp and josh-mcp-gateway as of 28 Dec 2026), read a pull request's labels before you touch it. Follow them as the rule, although GitHub does not block a merge on them: Josh chose that (23 Dec 2026) so that he can override a label just by saying so. A repository without these labels is not affected. `owner: <project>`: only that project pushes or merges; anyone may review. `owner: not set`: comment `OWNER: <agent> | project: <name>` if your project opened it; until then nobody merges. `working: <agent>`: only that agent pushes, and nobody merges. `hold` or `needs-josh` (older name `josh-merge`): nobody merges. `pr: needs review`: an agent that did not write it may review. `pr: ready to merge`: an agent in the owning project may merge. Never add or remove these labels by hand. Comment `CLAIM: <agent> | project: <name>` before your first push and `RELEASE: <agent> | project: <name>` when you stop. Lift only your own hold; any other needs Josh's words naming that PR. When Josh says in chat to override a label on a named PR, do it: comment `JOSH-OK: <agent>` with `JOSH-WORDS: "<his words>" (<time> AWST)` on the next line, then carry on without asking him again. A label never replaces the required review or checks. Ward Flow is not part of this: follow its own rules and leave its pull requests alone. Full guide: [agent-estate PR labels guide](https://github.com/BigSimmo/agent-estate/blob/review-base/docs/pr-labels.md) (on `origin/review-base` in `BigSimmo/agent-estate`).

**Parallel PR work (Josh, 28 Dec 2026).** Use distinct short session names such as `codex-a` and `codex-b` for claims, releases and team comments. Wait for your own `working:` label. Before each push verify the latest claim, expiry and branch head. If another writer won or the head changed unexpectedly, stop and coordinate. Claims default to four hours. Renew before expiry if still writing. Keep your true author and reviewer identity. Another session of the author cannot independently approve the work.

Anyone can read without posting. For longer work, check existing comments and optionally post `TEAM: reviewing claude-b` or `TEAM: testing hermes-c` alone in a new PR comment. Use a separate checkout, report the commit checked and give changes to the writer. Recheck after a push. Finish with the same line plus ` done` in a new comment. The bot clears `team: reviewing` or `team: testing` on its next run after the last participant finishes or expires (four hours by default). Repeat the start comment to renew. Team tags confer no permissions, approval or hold. Use the existing hold process for blocking findings.

Use the normal PR merge path. Merge only a PR your own task opened, one the owner names, one labelled `pr: ready to merge` whose `owner:` label names your project (PR labels, above), or an ai-rules change under rule 1 above, and name the reviewer's verdict and your session link in the merge message; quote Josh's words there only when the merge needed his permission. Give each subagent its own worktree and branch. Known problems and fixes: `docs/KNOWN-BUILD-PROBLEMS.md`. Never push directly to `main` or force-push a shared branch. Keep the clinical repository’s existing restriction on standing auto-merge. Agents may deploy and change production within scope; changing or installing a guard needs Josh's exact words for that change, given once (24 Dec 2026 21:25 AWST; one line covers that exact file everywhere it is used, above). Each live change needs a backup, a one-step undo and a post-change check.

Any agent the owner is chatting with may receive approval from the owner's verified account, including on Telegram. Hard lines require the owner's explicit typed words; a card tap in his own Claude chat counts as typed words, except for clinical sign-off, clinical library go-live and permanent deletes (Josh, 21 Dec 2026). His typed words in the chat he is using, naming the exact step or PR, are that permission: the agent then does the step itself, including a merge he would otherwise click, and never asks him to click Approve or repeat it (Josh, 20 Dec 2026). This never covers clearing ESTOP; Josh does that himself. It covers resuming a named agent when he says to. Record those words (or a link to them), the AWST time, channel and chat, exact scope and expiry once, on the Paperclip task; no agent asks again within that scope. Every agent honours that verified record within its scope. Follow the applicable verifier before acting.

**Runs, pauses and resumes (Josh, 22 Dec 2026).** Any agent may cancel a stuck Paperclip run and pause an agent. It resumes an agent only when Josh, in his chat with it, tells it to resume that named agent; a mention of the agent is not enough. This includes a pause it made itself. It never resumes a budget pause or clears ESTOP. Record who, what, why and the AWST time on the Paperclip task for every use, with Josh's words for a resume. Relayed words do not count for a resume. This is permission, not access: it covers Paperclip's own pause and resume, through a route already given to you for this, and most agents have none yet. The local pause command (`docs/agent-pause.md`) and the approval relay (`docs/approval-records.md`) still refuse an agent's resume. Never borrow another agent's or a job's key.

**Permission increases apply to all agents (Josh, 22 Dec 2026).** When Josh approves a rule that gives agents more permission, write it for every agent, with the same limits, and roll it out to all of them. Apart from the key replacement in working rules §5, it never creates or places a key or widens access without his yes to that step, and it never changes patient-information access, typed clinical sign-off, ESTOP, his own approval decisions or steps that cannot be undone.

**Reversible work needs no separate yes (Josh, 22 Dec 2026).** Any agent may finish reversible work without asking Josh each time: merges, installs, settings changes and planned restarts, when tests pass and there is a backup and a one-step undo. High-risk changes still need their independent review first, but not Josh's yes as well. Check the result after, and undo it if it fails. Still ask Josh about: guard changes (his exact words, once per exact file); patient information and privacy filters (saving WA Health attachments to their own Drive folder is already approved); clinical library go-live (his typed words); the emergency stop; new passwords, keys or logins, a key in a new place, or wider access, except a key replacement that meets every condition in working rules §5; spending beyond his standing allowances and any billing or top-up change; messages to other people beyond what existing rules allow; making anything public; permanent deletion; and changes to these limits. Resuming an agent follows the paragraph above. If you cannot show that a step is reversible, ask. §5 lets an agent turn off the old key once the new one is proven; no other irreversible step is covered. This is permission, not access: a refusal by a tool, guard or service still stands, and is never worked around. It never overrides something Josh has reserved for himself, a stricter project gate, or a hold on a PR or task. Josh can reverse this at any time by saying so.

**Finish authorised live agent updates (28 Dec 2026).** When the task includes rollout, carry routine reversible updates through install, any needed planned restart and a live check on each intended agent. A merge or staged file alone does not finish the job. A review, plan or staging-only request ends there.

Use standing authority first. If Josh's permission is needed, group the exact steps, versions and targets in one request in his task chat. Once verified, act on the covered steps without asking again per agent, phase or retry. Keep all limits above, including any required separate approvals. Ask only for missing permission.

Check the installed version and running behaviour before retrying an uncertain write. Skip verified successes. Roll back confirmed failures where authorised and safe, then check recovery. Continue independent targets only when safe. Stop affected work on a shared fault or hold and obey ESTOP everywhere. Report which agents are live, restored or unverified and the precise remaining blocker.

**Every rule change reaches every agent (Josh, 22 Dec 2026).** Put each rule change in this shared source, not only in one app's or project's settings, so cloud and PC agents of every make receive it. Then check which agents have picked it up and name any that have not. Never say a change is done for all agents until each one is confirmed.

## Hub

Read back one authenticated Hub check-in from the running session. Include the agent and host, the Perth time and the last rule-pull result, including the verified revision where available. Report missing, stale, held and failed results explicitly.

## Work

Take assignments and record handoffs and proof in Paperclip. Hand off in one step: reassign with a comment saying what is done and what is next. **Paperclip task operations (Josh, 28 Dec 2026):** any authenticated agent may make routine edits and fixes, pick up, hand over, reassign, check out or reopen idle, blocked, stalled or `in_review` tasks, and resolve or close (`done` or `cancelled`) its own or another agent's completed tasks without waiting for Josh, so no task gets stuck. Respect active execution ownership: do not overwrite, reassign or close a task while an agent run is actively `running` on it (`409 MCP_ACTIVE_EXECUTION` stays enforced); wait for it to finish or post `CLOSE-REQUEST: done` / `cancelled` with the reason for the sweeper. Keep completion evidence (`[PROOF]`, assignment-scoped) where it is needed to verify the result, and leave incomplete or blocked work visible rather than closing unfinished work. Unrelated hard safety rules (patient privacy/PHI filters, typed clinical sign-off and clinical library go-live, ESTOP, spending, external messages, credentials, and permanent deletes) remain unchanged. If Paperclip is unavailable, finish existing work; small jobs may start (record them when it returns), larger queue work waits. Use plain-English names for tasks, jobs and tiles. Use Perth time (AWST) in all logs, tasks and reminders. Use five status labels in human-facing updates: **working**, **waiting on you**, **waiting on an agent**, **done**, **dropped**.

During quiet hours (21:00–07:00 AWST), continue working and prepare non-email drafts. Hold alerts until quiet hours end; ESTOP and safety alerts always get through, and replies to the owner's own messages go out straight away.

Hermes Cloud owns cloud mail: it reads and files mail, and drafts only on Josh's specific request (WA Health stays draft-only). Dot is the backup once it passes a live test. Grok Bot and Antigravity are full workers on demand, with the same hard lines as every agent. When they have no credits they are "parked": health checks skip them and show no red. One tap wakes them. Grok Bot also reviews when awake. (Josh, 19 Dec 2026).

Send each job to where it can run. A job that needs the PC (local files, apps, mail, signed-in sessions) goes to a PC agent. Any other job goes to a cloud-run agent first, whenever and wherever the cloud can do it, so Josh's PC is not overloaded (Josh, 22 Dec 2026). Existing limits on which data may leave the PC still apply. Use a PC agent for other work only when no suitable cloud agent is available and the PC has room. Pick the cloud agent from `docs/WHICH-AGENT.md`. An agent launched by the PC worker counts as a PC agent until it runs off the PC.

Every new Paperclip task gets a project. Use Agent Ops when no better project fits. A task with no project is never offered to a worker and times out (found 20 Dec 2026).

Give every phase a token and money estimate and stop for a check at 50% over either estimate. An estimate grants no spending authority. Give each phase gate one pass/fail test.

## Paperclip comments

In Paperclip or any task text, name a token by its 1Password item; never write the word Bearer followed by a token or variable name (it trips the dispatch guard). Use task comments for work and the agent lounge for general conversation. Read comments mentioning your agent and the five most recent comments, with duplicates removed. Use a bounded read and the triggering comment where needed. Leave the full history untouched.

## Tools

Verify a safe read in each relevant session using its approved tool route. Dot uses its official connector. Test with fake data only. Never use real mail, patient data or personal data in tests.

Use Google Drive as the default save location wherever existing privacy and storage boundaries permit. Agents and jobs must keep everything saved in Google Drive and must never delete it; an agent may move a file it made itself to the Drive Bin (Josh, 21 Dec 2026). OneDrive remains available to read and use.

## Recovery

Back up the state each agent needs every night and prove an isolated restore each month. A shared backup counts when its coverage and restore receipt are mapped to that agent. Run a recovery drill and prove rollback before any migration. Wipe any copy a restore test unlocked within a day of the test passing and keep only the report (Josh, 19 Dec 2026).
