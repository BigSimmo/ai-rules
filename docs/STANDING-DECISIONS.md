# Josh's standing decisions

Decisions Josh has already made, so no agent asks him again. Each line gives the date, time (AWST) and the gist; the exact wording and scope are in the estate ledger or the rule it changed. Newest first within each group. If a decision here conflicts with [global-rules.md](../global-rules.md), the rules win and this file is fixed.

Add a line when Josh settles something that agents would otherwise re-ask. No secrets, patient details or WA Health mail content.

## Organisation

- 14 Dec 2026 10:02: accepted the "one home for everything" design: Paperclip holds agent tasks, the Needs you queue, deferred work, ideas and alerts; Josh answers only in his Claude project chat; Todoist is his own list (Renewals & bills project, `agents` label for phone capture); one morning brief and a Sunday review; monthly tidy-up; one Notion page per product, kept separate; agent scorecard and cost tracker in the weekly review; every alert has an owner; Paperclip work must not depend on the laptop being awake. See [AGENT-HANDBOOK.md](AGENT-HANDBOOK.md).
- 13 Dec 2026 11:00: Paperclip is the source of truth for task tracking and agent coordination; Crosswalk is for messages only, with no task fallback.
- 13 Dec 2026 09:06: everything in Paperclip is handled by agents.
- 13 Dec 2026 10:33: a 1 to 2 day finish-don't-start pause on new features.
- 12 Dec 2026: Notion is documents only; the dot Task Ledger is archived history.

## Approvals and authority

- 14 Dec 2026 05:38: agents may merge their own non-deploying PRs once required checks pass and a different agent posts `REVIEW: APPROVE <sha>` for the exact head. Still Josh's: guard and hard-line PRs, ai-rules rule-text PRs, anything that deploys or touches production. An independent agent (never the author) may clear Paperclip review gates.
- 14 Dec 2026 14:11: the merge itself now runs in GitHub Actions (`.github/workflows/agent-approved-merge.yml`, `scripts/agent_approved_merge.py`), because cloud sessions cannot make the call. On a `REVIEW: APPROVE <sha>` comment (sha equal to the current head, from a repo collaborator) or a finished check run, it makes a merge commit only if every check on that head is green, the PR is not a draft, has no `josh-merge` label and touches no protected path (rule text, guards, hooks, ESTOP and vital files, `.github/**`, CODEOWNERS, contracts and manifests); otherwise it posts `Needs josh to merge: <paths>` once and stops. All agents post to GitHub as the same account, so GitHub cannot tell the reviewer from the author: "separate reviewer" stays an agent rule (the reviewer is a different agent or subagent that did not write the change), and the gate itself, its tests and classifiers are protected paths that only josh merges. Estate ledger ids are now allocated collision-free (`EE-YYYYMMDD-HHMMSSxx`); old numeric ids stay valid and agents no longer renumber by hand.
- 14 Dec 2026 05:38: agents may commit unsigned in agent repos (local setting only, never global).
- 13 Dec 2026 18:01: Hermes Cloud's own setting changes go through Josh's Apply and Confirm lines in his Claude chat, signed on the PC by Claude.
- 13 Dec 2026 10:33: a relayed approval comes only from Josh's Claude chat.
- 12 Dec 2026: no Telegram approvals for any agent.
- 12 Dec 2026 08:53: questions to Josh go as decision cards, always with the question and options also in plain text; plain-text answers count.

## Privacy and mail

- 12 Dec 2026 09:55: every agent, cloud included, may read WA Health mail as needed. Sending stays draft-only (Josh sends), a UMRN/MRN next to a name stays masked, and WA Health mail never goes into Supermemory. Do not ask Josh to seek permission.
- 10 Dec 2026 19:04: Paperclip patient filter: a bare UMRN/MRN is allowed; one near a likely patient name is refused.
- 10 Dec 2026 00:35: WA Health content may be stored in Paperclip and used by cloud agents.
- 10 Dec 2026 00:38: WA Health text in Paperclip tasks is trimmed after 90 days. 14 Dec 2026 02:04: the trim stays off until late February 2027, when Josh decides.

## Access and keys

- 14 Dec 2026 08:27: no PC steps for agents. Needed logins are copied from the Personal vault into agent vaults (Personal stays excluded); each agent has its own SSH and signing keys; agents fill sign-in codes unseen on ordinary sites, never sensitive ones; screen lock stays on.
- 13 Dec 2026: agents use the 1Password agent vaults only.

## Efficiency, cost and autonomy (14 Dec 2026 10:23 AWST, all agents)

- Be as efficient as you can on every task: the fewest steps, tokens and waits that still reach the required standard.
- Run independent parts in parallel with subagents or helpers; give routine subtasks the lightest capable model and effort, and keep the strongest model for important decisions.
- Make routine, low-risk, reversible choices yourself and say what you chose; don't ask josh.
- Never re-ask a decision recorded here or in an approval that still covers the work; reuse approvals within their scope.
- When josh must decide, batch the questions into one ask, each with a recommended option.
- Finish the task fully; when something fails, diagnose and fix it yourself before escalating, and escalate with the evidence and one recommendation.
- When a step needs josh's own typed words or hands, say so up front, give the exact text and where it goes, and gather all such steps into one sitting.
- Save every decision josh makes to memory in the same turn, with his words and the time.
- Prefer cloud routes that keep working while the PC sleeps.
- One thread or task per topic: send follow-ups to its owner, and close finished work.
- Keep spending within approved caps, and ask before any new cost.
- Never give josh an expired code, approval line or link: check it is still valid and regenerate it first.
- Before any live change, take a backup, note the one-step undo, and verify the result afterwards.
- Quiet hours: nothing non-urgent to josh from 21:00 to 07:00 AWST or during his clinical shifts. Urgent means a safety, privacy or outage problem.
- Privacy first: if probable patient details turn up somewhere they shouldn't be, stop, keep the details out of chat and cloud tools, and tell josh only where they are.
- Keep project memory and the ai-rules docs current as each piece of work finishes.
- Hard lines are unchanged: clinical sign-off, WA Health sends (draft-only), patient data, secrets outside 1Password, pushing main, deploys, billing and unrecoverable deletes still need josh's exact words or a plan approval that names them.

## Money and models

- 12 Dec 2026 04:01: Paperclip cloud cost cap AUD 60 a month.
- 10 Dec 2026: be token-conservative; use cost-optimised models for routine work and keep the strongest model for important decisions.
- 14 Dec 2026 10:21 AWST: use subagents to run independent parts of a task in parallel, with smart model allocation for cost: the lightest capable model and effort for routine subtasks, the strongest only for important decisions. Applies to all threads and agents.
- Railway: alerts at 50%, 75% and 90%, never a hard limit.
