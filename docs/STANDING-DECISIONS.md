# Standing decisions

Use the [Agent contract](../AGENT-CONTRACT.md) for current authority and shared working rules. [Superseded decisions](../archive/standing-decisions.md) are historical.

## Work and approvals

- Paperclip holds agent assignments, handoffs, follow-ups, proof, deferred work, ideas and lessons. The owner’s own to-dos stay in Todoist. Notion holds documentation. The previous task routes are retired.
- 19 Dec 2026 11:27–11:28 AWST (JOSA-869): Josh reaffirmed Paperclip as the only task ledger and asked for all agents to be told. Record tasks, asks of Josh, agent requests, status, handoffs and task discussion on the relevant Paperclip issue. Use the `Deferred` project for deferred work. Crosswalk remains retired.
- Use the Agent contract for owner approvals. A changed target or revision needs a matching decision.
- An independent agent reviews within the applicable review workflow. A board interaction already assigned to a human needs that assignee to act through the supported route.
- Agent repositories may use unsigned local commits. Keep the setting repository-local.
- 19 Dec 2026 21:55 AWST, Josh ("go ahead and implement all of these now", efficiency item 19): a question that is not a hard line and has no answer from the owner within 24 hours defaults to the option the agent recommended. The agent acts on it, records the choice and its one-step undo on the task, and lists it in the next morning brief. Hard lines always wait for the owner's own words: clinical sign-off, sending workplace mail, patient data, secrets outside 1Password, billing or new spend beyond caps, unrecoverable deletes, and clearing ESTOP.
- 20 Dec 2026 17:05 AWST, Josh ("Please also edit the queue rules to prioritise running things on the cloud when PC is overloaded"): when the PC is full or overloaded (all job slots taken, jobs waiting, or its processor above 90%), any job that does not need the PC goes to a cloud-run agent first: OpenClaw Cloud once healthy, Claude Duet, Dot, Claude cloud threads, then Hermes Cloud. Agents launched by the PC worker count as PC agents. PC limits stay where the PC can cope (4 jobs at once as of 20 Dec) (ledger `2026-12-20-cloud-first-when-pc-busy`).
- 20 Dec 2026 17:41 AWST, coordinator rule, from live job-service finding (not Josh's words): every new Paperclip task gets a project, and Agent Ops is used when no better project fits. A task with no project is never offered to a worker and times out. Grants no new permission (ledger `2026-12-20-paperclip-task-needs-project`).
- 20 Dec 2026 14:36 AWST, Josh ("make this a standing rule. If you require my permission... i can tell you in the chat and you will do it"; 15:05 "You should be able to accept verbal approval"): when a step needs his permission, his typed words in the chat he is using, naming the exact step or PR, are that permission. The agent then does the step itself, including a GitHub merge he would otherwise click, and never asks him to click Approve or repeat it elsewhere. Still required: an independent `REVIEW: APPROVE <sha>` on the exact head, green required checks and his words quoted in the merge message. Blanket, relayed or agent-written approvals do not count. Hard lines still need his own typed words; this only makes chat a valid place for them. It never covers clearing ESTOP or resuming an agent; Josh does those himself. GitHub code-owner rules that require his own account's review are a separate setting (ledger `2026-12-20-approval-by-chat`).
- Routine pre-approvals, the escalation ladder and smart-default limits are summarised in [Routine pre-approvals](routine-approvals.md).

## Repository safeguards

- On 20 Dec 2026, Josh approved a permanent B2 exception for `openclaw-backups-enc` (the repo was renamed `agent-backups` on 20 Dec 2026, and the exception applies under that name). Automated encrypted backups push directly, so requiring a pull request for each update would break the backup workflow. The gate records exceptions for the PR rule, CODEOWNERS and AGENTS.md. The existing scanner exception still applies.

## Privacy and access

- Workplace mail is draft-only for sending. Keep patient information, credentials and work mail within their approved boundaries. A medical record number next to a likely patient name is refused or masked on store and send routes. Keep work mail out of memory.
- The workplace-mail text trim in Paperclip is on hold until the owner reviews it in late February 2027.
- Use agent vaults and agent identities. Keep personal vaults and browser profiles isolated. Keep the screen locked and use the agent’s own keys.
- 19 Dec 2026 13:51 AWST, Josh, on the master fix plan: "Keep mask and mail rule". One shared content filter, the same on every route (shell, MCP tools including new or unknown ones, Paperclip, Colab, notifications, Drive, Supermemory, extracted text, Hermes, cloud workers and the OpenClaw node), flags only: secrets (passwords, private keys, bearer/provider tokens, JWTs, URL passwords); bank account and card numbers; tax file, Medicare and passport numbers; a UMRN/MRN next to a likely patient name (a bare UMRN passes; routes that mask keep masking it). WA Health mail is never saved to Supermemory (a save rule, not content screening). Removed: clinical-word and clinical-description detectors, Colab's own checks (strict patient tier, secret-path ban), notification screens, Drive write checks, extracted-text and attachment checks, WA Health domain mentions and name+DOB heuristics outside the shared filter. `HARDSTOPS_STRICT=1` brings the older screens back. Code: `patient-filter.mjs` / `patient_filter.py`; parity test `tests/regression/core-filter-parity.mjs`.

## Costs and reporting

- Paperclip’s monthly cap is AUD 60. Railway alerts at 50%, 75% and 90%. The owner decides new spend.
- Use the Agent contract for quiet hours. Keep routine owner updates outside clinical shifts.
- One morning brief, a Sunday review with the scorecard and cost tracker, a monthly tidy-up and one Notion documentation page per product. Give every alert an owner.
