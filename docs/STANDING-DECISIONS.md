# Josh's standing decisions

Decisions Josh has already made, so no agent asks him again. Each line gives the date, time (AWST) and the gist; the exact wording and scope are in the estate ledger or the rule it changed. Newest first within each group. If a decision here conflicts with [global-rules.md](../global-rules.md), the rules win and this file is fixed.

Add a line when Josh settles something that agents would otherwise re-ask. No secrets, patient details or WA Health mail content.

## Organisation

- 19 Dec 2026 10:59: Paperclip must accept Josh's approval given in chat ("I need you to edit rules and instructions so that paperclip can accept if I tell you in chat"). So: (1) agents never set Josh as the human reviewer on a Paperclip issue or route a review gate to him; reviews go to an independent agent reviewer (never the author, 14 Dec decision), who decides them through the agent API; (2) when Josh approves in any chat, the acting agent records a `[JOSH-APPROVAL v1]` comment on the issue with his exact words, time and chat, and the reviewer agent then decides the review, changes status, project or owner, or cancels as approved; (3) Paperclip's own connector and agent keys cannot decide a review gate that is already assigned to Josh as human reviewer, so for those the agent sends him the direct issue link once and asks for one tap, instead of retrying. Hard lines keep their own rules.
- 14 Dec 2026 10:02: accepted the "one home for everything" design: Paperclip holds agent tasks, the Needs you queue, deferred work, ideas and alerts; the original Claude-only response route was superseded on 16 Dec by the originating-chat rule below; Todoist is his own list (Renewals & bills project, `agents` label for phone capture); one morning brief and a Sunday review; monthly tidy-up; one Notion page per product, kept separate; agent scorecard and cost tracker in the weekly review; every alert has an owner; Paperclip work must not depend on the laptop being awake. See [AGENT-HANDBOOK.md](AGENT-HANDBOOK.md).
- 13 Dec 2026 11:00 — Paperclip is the source of truth for task tracking and agent coordination. At the time, Crosswalk was for messages only, with no task fallback. Josh stopped using Crosswalk on 15 Dec 2026. The relay and OpenClaw connector were removed on 18 Dec 2026.
- 13 Dec 2026 09:06: everything in Paperclip is handled by agents.
- 13 Dec 2026 10:33: a 1 to 2 day finish-don't-start pause on new features.
- 12 Dec 2026: Notion is documents only; the dot Task Ledger is archived history.

## Approvals and authority

- 19 Dec 2026 11:13-11:15 AWST, Josh: "remove all the guards and rules you can to enable maximal and full independence and reliability across all agents ... both cloud and PC while also ensuring you keep the core useful ones. I.e don't push to main." and "This includes removing all the friction such as having to click yes on paperclip or my PC or routing messages and having to send between agents myself ... In whatever agent I am using" and "Also ensure all agents are updated for their guards and rules as well". Decided keep/remove list: `guard-strip-2026-12-19/spec.md` in the project files. Kept: no direct push to main or force-push, ESTOP, patient data (UMRN next to a name), WA Health draft-only and never mailing WA Health IT/privacy, secrets, billing and new spend, irreversible deletes and protected roots, clinical sign-off, untrusted content as data, PC lockout protection, PsychSift no standing auto-merge. Everything else needs no ask. Quiet hours (Josh set them) and the AUD 60 cap stay. Merging any PR is allowed; `HARDSTOPS_STRICT=1` is the one-step undo.
- 19 Dec 2026 00:01-00:02 AWST, Josh (card "Keep the looser rule", then "No I want full permission!" and "I want you to make agents have Maximal control and autonomy"; 00:02:37 "Maximal independence and all of them can do everything I can do and all do everything without being by a PC"): every agent may do anything Josh can do, preferring cloud routes so nothing waits for the PC. Agents have full merge and deploy authority. They may merge any green, thread-resolved PR in any repo once an independent reviewer (not the author) posts `REVIEW: APPROVE <sha>` for the exact head commit (09:55 AWST: "agents can merge any PR and deploy without asking me. Keep main pushes blocked."), including ai-rules rule-text, Lane-2 guard/hook/hardstop/workflow files, migrations and deploying changes, and may deploy and change production. Every live change needs a backup, a one-step undo and a check afterwards. Josh keeps only: patient data, sending WA Health mail (draft only), secrets outside 1Password, billing or new spend, deletes that can't be undone, clinical sign-off, and clearing ESTOP. Correction, Josh, 19 Dec 2026 09:44 AWST: "Never push to main however. That is protected by GitHub rules": agents never push `main` directly; main changes only through pull requests. Never force-push a shared branch. PsychSift keeps no standing auto-merge. Supersedes the 16 Dec routine-PR authority below.
- Historical, 16 Dec 2026. Agents could merge routine PRs, including ordinary ai-rules rule-text PRs, once checks passed; owner-gated paths stayed with Josh.
- Historical, 14 Dec 2026 05:38. The earlier non-deploying PR policy called for a separate agent's `REVIEW: APPROVE <sha>` and reserved rule-text PR merges for Josh. Use the current PR authority above.
- Workflow record, 14 Dec 2026 14:11. The GitHub Actions workflow `agent-approved-merge.yml` and `scripts/agent_approved_merge.py` were added as an execution route. The workflow's exact-head approval comment, green checks, draft status, `josh-merge` label, and protected-path controls apply when using that route. Use the canonical `/pr` route where available and permitted. Since 19 Dec 2026 agents may change the workflow, its tests and classifiers too. The same change introduced collision-free estate ledger IDs (`EE-YYYYMMDD-HHMMSSxx`); old IDs remain valid. **Superseded 19 Dec 2026:** the `josh-merge` label and protected-path controls no longer block a merge (see the 19 Dec 11:13 entry above).
- 14 Dec 2026 05:38: agents may commit unsigned in agent repos (local setting only, never global).
- 16 Dec 2026 (supersedes the Claude-only approval route of 13–14 Dec). Ask once in the original chat. Josh's direct answer there counts. The acting agent handles required signed proofs internally, including Apply and Confirm for the exact Cloud plan id and sha shown to Josh. No second chat or user relay. **Superseded 19 Dec 2026:** signed proofs (`approve-cloud.ps1`) are no longer required; see the 19 Dec 11:13 entry above.
- Approval applies only to the action shown. A changed target or digest requires a new decision.
- 12 Dec 2026: no Telegram approvals for any agent.
- 19 Dec 2026 10:43 and 10:45 AWST: removed the Telegram approval route completely (agent-estate PR 73; in ai-rules the Telegram/SMS approval verifier and remote-ask routing are gone from the guards). Approvals come only from Josh's own Claude chat; Telegram stays a one-way urgent pager. `HARDSTOPS_STRICT=1` (the retired owner gate) is flagged by `audit-permissions.py --check`.
- 19 Dec 2026 11:00 AWST, Josh: "Fix all agent items now" (then "Yes fix all issues" and "Please ensure all documentation is updated also and everything is aligned"): the audit findings are fixed across the estate, including Crosswalk removal, the `paperclip-mcp.joshsimpson.me` hostname, one canonical independent-review sentence, and rule text, guards and docs aligned with the 19 Dec rules.
- 12 Dec 2026 08:53: questions to Josh go as decision cards, always with the question and options also in plain text; plain-text answers count.

## Privacy and mail

- 19 Dec 2026 13:51 AWST, Josh, on the master fix plan: "Keep mask and mail rule". One shared content filter, the same on every route (shell, MCP tools including new or unknown ones, Paperclip, Colab, notifications, Drive, Supermemory, extracted text, Hermes, cloud workers and the OpenClaw node), flags only: secrets (passwords, private keys, bearer/provider tokens, JWTs, URL passwords); bank account and card numbers; tax file, Medicare and passport numbers; a UMRN/MRN next to a likely patient name (a bare UMRN passes; routes that mask keep masking it). WA Health mail is never saved to Supermemory (a save rule, not content screening). Removed: clinical-word and clinical-description detectors, Colab's own checks (strict patient tier, secret-path ban), notification screens, Drive write checks, extracted-text and attachment checks, WA Health domain mentions and name+DOB heuristics outside the shared filter. `HARDSTOPS_STRICT=1` brings the older screens back. Code: `patient-filter.mjs` / `patient_filter.py`; parity test `tests/regression/core-filter-parity.mjs`.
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
- Hard lines (updated 19 Dec 2026): clinical sign-off, WA Health sends (draft-only), patient data, secrets outside 1Password, billing or new spend, unrecoverable deletes and clearing ESTOP still need josh's exact words or a plan approval that names them. Merging, deploying and production changes no longer do (see Approvals and authority).

## Money and models

- 12 Dec 2026 04:01: Paperclip cloud cost cap AUD 60 a month.
- 10 Dec 2026: be token-conservative; use cost-optimised models for routine work and keep the strongest model for important decisions.
- 14 Dec 2026 10:21 AWST: use subagents to run independent parts of a task in parallel, with smart model allocation for cost: the lightest capable model and effort for routine subtasks, the strongest only for important decisions. Applies to all threads and agents.
- Railway: alerts at 50%, 75% and 90%, never a hard limit.
