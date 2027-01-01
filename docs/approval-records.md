# F210 phase 1: one signed approval record for every agent (JOSA-965)

_Last updated: 2026-12-31 by Claude. Last checked: 2027-01-01 by Claude (partly: the live phone approval service)._

## Using an owner approval in practice

1. Identify the layer that stopped the action. Check the effective session and host settings, the executing tool's policy, the estate guard result and any downstream service or project gate. A denial from one layer remains in force even when another layer accepts the request.
2. Finish routine work under standing authority. For an eligible held action, ask in the originating conversation. State the exact action and target, which layer is holding it, the risk, whether it is reversible and when the decision expires. Use the native approval control when the executor requires it. Offer the narrowest available scope and preserve the pending task if Josh declines, cancels or narrows the request.
3. Use a relayed decision only when the receiving executor supports the source's authenticated record and verifies the exact action, scope, identity, limits, expiry and replay state. Treat a changed command, target, revision or limit as a new request. Follow the [Agent contract](../AGENT-CONTRACT.md#rules) for typed approvals and owner-reserved decisions. Only Josh clears ESTOP. A resume requires Josh's direct instruction to the named agent in its chat.
4. Record the result on the existing Paperclip issue using the request reference, source channel and message reference where available, decision time, exact non-sensitive scope, expiry and execution result. The task entry is an audit trail. The executing verifier or native host decides whether the approval is valid. Keep secrets and identifiable patient information out of the record.

Codex Desktop and an interactive CLI can surface approval requests when the effective session allows them and the reviewer is the user. A saved user setting can be overridden by the session, launcher or managed requirements. An active session with approval policy `never` cannot present a native terminal escalation prompt. Check a fresh interactive session before relying on a settings change. A hosted or noninteractive runner follows its own permission boundary. OpenClaw checks exec approval on the executing gateway or node. Hermes native command review and an estate guard are independent checks. A Paperclip approval card or Telegram callback can apply only where its actor, request and resulting decision are verified by the intended executor. Check live adapter coverage before promising any cross-channel handoff.

When a required control is absent, name the layer, retain the exact pending task and point Josh to the shortest supported route. If the executor rejects the request under mandatory policy, leave it blocked there. An editable note, forwarded message, role label or the agent's account connection never grants owner authority.

## Exact email approval on the Outlook PC

Stage only until the matching Outlook transport, guard versions and authenticated preview adapter pass together.
Keep other send routes disabled. Never send from the WA Health mailbox, whatever a record says: it is draft-only and Josh sends it. Never send WA Health policy or access mail, even on a personal account.

1. The trusted preview adapter must read the saved item, display the sender, resolved To/Cc/Bcc, subject, complete message and attachments privately, and derive `mail_approval.mail_target(entry_id, fingerprint)`. Do not accept a target supplied by an agent as proof of a preview.
2. Bind one pending `send-email` step to that target with hard line `wa-health-send`, question `Send this exact email?` and the target's 64 hex digits as the action digest. Recompute the expected digest from the preview when accepting the authenticated user reply through `channel_approval.take_approval`. Keep the preview out of the receipt and logs.
3. For any WA Health recipient, the trusted adapter must first positively establish an unrelated purpose. Hold uncertain messages. Use the fixed question `Send this exact routine email to WA Health? Policy and access requests are excluded.` and prefix the action and expected digests with `routine-wa-` only after this independent check. Never take that classification from tool arguments. Generic permission cannot authorise this route. The authenticated private host must supply a local file inspector on every route. Return complete readable content for privacy screening, including OCR and nested files where needed, or hold the draft. For WA Health recipients, review each extracted file and the message for a positively unrelated purpose. Show the exact files through an inert local owner-only viewer bound to the authenticated chat before asking. Keep file bytes out of chat and logs. The private preview lists names, sizes and digests. Changing a file invalidates approval even if its name and size stay the same.
   Pass the resulting signed JSON as `approval_record_json` with `id` and `expected_sha256` to the local saved-draft tool. Only the trusted owner intake may issue records. The executor reads a protected map of signer IDs to PEM public keys from `C:\ProgramData\JoshAgents\mail-approval-public.json`. Do not use a caller-supplied key, create a new signing identity, or copy a signing key to Outlook.
4. Use one Outlook executor and preserve its local reservation database across upgrades and rollback. A reservation records an attempt, never proof of delivery. On timeout check Sent Items and Outbox before any further action. Never clear a reservation to retry.
5. Roll back the transport, guards and instructions together from their pre-install backups. Leave sending disabled if any component is missing or mismatched.

## Signed record implementation

This page describes the implementation. Follow the [Agent contract](../AGENT-CONTRACT.md#rules) for current owner approval policy. Phase 1 covers decisions from Claude chat. Phase 2 defines intake that other channels can use after their adapters are wired and verified. JOSA-993 tracks live phase 2 deployment.

The Claude intake can issue one Ed25519-signed record (`approval_record.py`). A recipient with a verified adapter checks the record against its configured public key and acts within scope if its executor admits the action. That recipient can use the existing decision without asking Josh to repeat it. No keys or hosts are stored in this repo.

Record: `v, id, kind (typed|card), words | card{id,question,option}, claude_msg_id, said_at, issued_at, expires_at,
scope{targets,steps}, risk, key_id, sig`. Agents: hermes-local, hermes-cloud, openclaw-local, openclaw-cloud, codex,
claude-cli, dot, grok-bot, antigravity.

How his yes is read (josh, 31 Dec 2026), the same in `approval_record.py`, `scripts/admin-broker/owner-record.mjs` and agent-estate
`owner-approval.mjs` (shared table `fixtures/owner_yes_cases.json`):
- A tap counts by the card's own signed mark, `card.approves` = true, whatever its length (`Pending.approve_options` sets it when the ask is
  made). A label that declines never counts. Without the mark, the label must be a plain yes or "Approve once", which covers one use.
- Hesitation, a request for more, a question or "I saw this" is never a yes, on a button or in typed words ("Okay, let me think about it", "Yes but I
  need more info"). A button without the mark must be a plain yes, or a yes followed by what to do. Typed words that hesitate, ask or refuse
  give `words-not-affirmative`, and so do typed words that grant nothing: a bare yes, an approval or an instruction counts, anything else after a
  yes does not ("Ok, give it a day").
- A tap also reads the task it would cover. Pass `request["issue"] = {title, description}` whenever the yes is for a task. If either says to
  delete or discard, buy, charge, pay, send, post or publish, name a medicine, lift a stop, or anything else in the never-by-tap list, he must type it. Look-alike letters refuse the tap. Text that was not loaded refuses
  the tap (`description` must be a string or null), and the step `openclaw-run` always needs it. Comments are not read for this.
- A yes with a condition is held as `condition-not-met-yet` until the caller passes `condition_met` = `{condition, met: true, how, at, ref?}`: his
  exact condition, `how` from the fixed list (`checks-passed`, `review-approved`, `time-reached`, `step-done`, `owner-confirmed`) and a time
  after his yes. This is the caller's recorded statement, so record only what you checked.
- For merges, `scripts/agent_approved_merge.py` takes "yes, merge PR 9 when green" in an `OWNER-OVERRIDE` note once it sees the checks pass itself
  and the author has posted `CONDITION-MET: <his exact condition> | <how> | <full head sha>` for the current head.
- A yes passed on by an agent needs a signed `relay` = `{message_id, place, account, words, kind}` naming his original message and his own
  account, which the caller lists in `owner_accounts`. The record's own words must equal `relay.words`. Otherwise `relay-not-traced`. The PC admin
  helper reads his accounts from `owner-accounts.json` beside its installed keys (`OWNER_ACCOUNTS_PATH` elsewhere).
- A hard line still needs his typed words. A tap, or a relay of a tap, never satisfies one. The button, question, step and
  target are all read for this.

Refused: bad or unknown signature, scope or step mismatch, expired (24 h maximum), a card whose question differs, a
hard line (clinical sign-off, WA Health send, patient data, secrets, new spend, unrecoverable delete) approved by tap
only, or by a record signed as low risk (the agent's own classifier decides; a record cannot downgrade itself), clearing an emergency stop (Josh-only),
replay of the same record id for the same target and step.

Hub: `hub_scan` re-verifies every refusal an agent logged, as of the refusal time. If the record was valid, the agent
is marked red and one Paperclip fix task opens per agent and refusal code. Fix the agent's guard; do not re-ask Josh.

Test: `python -m unittest test_approval_record` (four checks on all nine agents, one `[PROOF]` line each).
Not built (phase 2): the signing key on the PC, relay of records to each agent's inbox, per-agent adapter wiring,
the live run.

## Phase 2 (JOSA-993): any chat he is using, Telegram included

`channel_approval.py` is the one intake for every agent and channel; there are no per-bot paths. An agent calls
`take_approval(event, pending, ...)` when he replies. It writes ONE signed record (one per channel message; a repeat
returns the same record) to the store and each sink (Paperclip, hub), with `words`, `said_at` plus `said_at_awst`, `channel`,
`chat`, `msg_ref`, `scope`, `expires_at` plus `expires_at_awst`, `request_id`, `taken_by`, `asked_by`.

**24 hours, any of his chats** (Josh, 31 Dec 2026, 20:23 AWST). A typed yes lasts 24 hours from when he sent it, once it is
recorded with a link to his message: `ChannelEvent.source_url`, kept as `msg_url`. In a claude.ai project that
must be the message's own link, with the same message id as the record. Other claude.ai and chatgpt.com chats give a message no address, so there it is the chat's. A private Telegram chat has no links, so there the message number stands in, kept in `msg_ref` beside the
agent that took it (`taken_by`). It may come in a different private chat of his from the one the question was asked in, but
then it must also name the step and the whole target exactly as written: `demo-api` is not `demo_api`; a PR needs its repo,
and its owner unless that is BigSimmo. If the ask is tied to one exact version (`action_digest`), it must be the only ask
waiting. The signed record keeps that digest, so the agent that acts can check the version.

**The earlier limits stay** (answered in the chat where it was asked; 1 hour, or 30 minutes for a hard line) for: a yes with
no usable link, taps, emoji, emails, commands other than the PC admin one below, and anything about the emergency stop or the patient filter.
An agent asking about either of those two must set `Pending.protected` to `emergency-stop` or `patient-filter`. The word
check is only a second line: it can't recognise every name for them.

**A PC admin command** (Josh, 31 Dec 2026, 21:41 AWST): his typed yes, in the chat where he was asked, lasts 24 hours for the exact
command he was shown. For now that covers starting, restarting or looking at one plainly named service; every other command keeps the earlier limits.

The link is what the host passed in. The intake checks its shape and doesn't open it, so
it only shows where to look: it doesn't prove he said it, or that the message is there. His words, account and time come from the host. Telegram gives every bot's chat with him the same
chat number, so the intake can't tell two bots' chats apart; the notary can, because it knows each bot. Hermes keeps its own same-chat check
in its own repository, so there a yes from another chat still isn't accepted.

The intake verifies the original signature before returning or redelivering a stored approval. A retry keeps the original
scope and expiry. The action verifier still checks scope, expiry and prior use before applying it.

A Paperclip connected-user identity identifies the account used for the API call. Automated activity can also use that
account. To relay an approval outside the originating conversation, use a signed record from a verified channel adapter.
A task label, account name, comment or copied chat text is evidence for review. It cannot authenticate a human decision.

Accepted only when: the sender is verified (Telegram: numeric user id on the allowlist file, read at run time and never in
the repo; other channels: the host's verified-owner flag); the message is inbound, his own, not forwarded, not from a bot,
not edited, in his private chat; it was sent after the request, and answers it in the chat where it was asked or, as above, in another of his private chats; it is a clear yes:
nothing in it is a negation ("don't", "not", "other than", "only"), and every word is a yes, a politeness, or the ask's step or target, never
the ask's free text, which the agent wrote ("yes please", "go ahead", "yes, restart it", "I give explicit permission to merge PR 12",
"you have my explicit permission"). So any other word, a condition, a question or a quote is not an approval and he is asked again.
In the chat where an ordinary ask was made, everyday wording also counts, such as "yes merge it when green" or "yes to all recommendations"
(Josh, 31 Dec 2026, 21:41 AWST): every word must still fit a fixed list, only a fixed set of steps is read this way, and "when green" or "once checks pass" is the only condition accepted, on a PR merge only.
A condition or "your recommendation" counts only when the whole question is plain, such as "Merge PR 12? I recommend merging it."
Asks that mention a hard line, money, sign-in, approvals, removing something, the emergency stop or the patient filter, and replies in another chat, keep the stricter wording; the shared cases are in `fixtures/everyday_yes_cases.json`.
Relayed wording such as "Josh said: approve PR 12" still fails. Naming only part of the ask ("yes, just PR 13" for two),
one half of a two-part step ("yes, restart it" for restart-and-clear-cache) or target ("yes, restart web" for web-and-worker), or its opposite ("yes, turn it on" for turn-off), is asked again too. The word lists are in `fixtures/approval_wording_cases.json`; each reader's
tests compare its own copy with them. A thumbs-up counts only as a direct reply to an ordinary ask. On Telegram a yes
counts without pressing Reply when only one ask is waiting (Josh, 31 Dec 2026, 22:11 AWST). That covers only merge, land, ship, deploy, release, install and restart, in a question that names nothing but the step and its target. On Telegram it is switched off (Josh, 1 Jan 2027, 01:43 AWST: "Leave yes without Reply switched off"): apart from the typed words of an ordinary hard line, he presses Reply. For anything else he presses Reply on Telegram, or types what it is in another chat ("yes, update it"). With more waiting, on a hard line, or when
the ask touches deletes, spending, keys, clinical or patient matters, guards, stops or messages, he replies to the ask or names it. On Telegram an ask that names a medicine, the clinical library or a safety system always needs Reply, hard line or not. Hard lines (agent classifier or keyword hints, either is enough) need typed words that name the step and the target
("yes, delete backup-bucket"): taps and a bare yes are refused. The admin helper itself no longer accepts disk or boot commands (see below), but this
shared wording check still knows them: such a request has a hash for a target, so his
direct reply uses the fixed words for that kind of command: "yes, wipe the disk", or "yes, change boot settings" (or encryption, or recovery)
when the whole command is that one kind of tool. A Hermes Cloud command has a hash for a step: "yes, run the command for JOSA-12".
`ask_scope(...)["say"]` gives the words to show him.
`fixtures/approval_wording_cases.json` lists replies and the expected answer; edge-platform's notary tests hold the same file. An agent never supplies words, so it cannot approve its own request; mail, web,
forwards and other bots are never his words. Clearing an emergency stop or resuming a paused agent is refused, in any field, after Unicode and punctuation normalisation.

`apply_with_undo` is the Hermes Cloud plain-yes path: apply, health check, auto-undo on failure, one automatic retry, no new ask.

Test: `python -m unittest test_channel_approval -v`.
Not built here (other repos, live): the Telegram, Hermes, OpenClaw and Codex adapters that call `take_approval`, the hub signing key and
sinks, the Hermes Cloud apply hook, the live allowlist file. Each needs its own PR, backup, undo and ledger line.

## Admin broker (JOSA-1142)

The admin broker no longer takes an unsigned chat quote as owner approval for a command that is not routine (the broker's hold list: Defender, firewall, accounts, disks and boot, remote access, Tailscale, system-folder permissions). Such a command needs a signed v2 record: `node scripts/admin-broker/admin.mjs approve-by-record <id> --sha256 <hash> --by <agent> --record <path|json>`. The record's scope target is `admin-request:<id>:<the full 64-character request hash>`, its step is `admin-run` (with the phrase added for a risky command), and a card must carry the question `Run admin request <id> (hash <12>)?`. A held command needs typed words, not a card. Keys come only from the file named by `OWNER_APPROVAL_PUBKEYS_PATH` (installed copy: admin-only `owner-approval-pubkeys.json` beside the install). The quote path stays for routine commands (see [routine approvals](routine-approvals.md)). Verifier: `scripts/admin-broker/owner-record.mjs`; Python-made test vectors: `scripts/admin-broker/fixtures/`.

Held commands accept either a signed v2 record (`approve-by-record`) or `approve-by-agent` from an agent different from the requester, except the disk line (disks, partitions, boot or recovery settings, BitLocker, restore points, shadow copies; Josh, 22 Dec 2026): those are never approved here, by a phone, a record or another agent (Josh, 31 Dec 2026: "without disk and boot commands"); he runs them himself in an Administrator window. The disk line also covers deleting everything on a drive (its root, not a folder on it) and raw writes to a disk device. A plain read-only check on its own (`manage-bde -status`, `vssadmin list ...`, `bcdedit /enum`, `reagentc /info`, `wbadmin get ...`) is routine. The same different-agent rule is re-checked when the broker runs a record approval. The admin broker key file holds raw base64 Ed25519 public keys (32 bytes each), while the Python `load_public_keys` reads PEM, so the two cannot share one key file as is.

## Telegram approvals for every agent: the notary (B4, edge-hub PR 99)

The signing key lives only in the `josh-approval-notary` Worker (edge-platform `src/notaryWorker.ts`, config
`notary/wrangler.jsonc`), never on the PC or in an agent. Every agent with a Telegram bot can take and route Josh's
approvals through it:

1. Point the bot at the notary instead of `api.telegram.org` (Hermes: `platforms.telegram.extra.base_url`). The bot
   must poll (`getUpdates`); webhook bots are not seen. The bot id must be listed in the notary's `NOTARY_BOTS`.
2. Ask in his private chat, in plain text (no spoilers, quotes, previews, text links or pre blocks), with
   `force_reply`, at most 40 lines, and make the last line exactly `Approval ref: target=<target> step=<step>`
   (add ` hard=<class>` for a hard line). Name the action in the question.
3. He answers from his own allowlisted Telegram account. With one ask waiting, a typed yes counts without Reply when it comes straight after that ask (the next message
   number, at least five seconds later, nothing edited since). Only the few plain steps listed above count that way, and only once the notary's setting is on; anything else needs a Reply. Before signing, the notary answers the ask itself, which shows him what his yes was taken for, and signs only if Telegram's copy of the ask is unchanged. Otherwise only a reply to the ask counts. A hard line needs
   typed words that name the action. Editing the yes, replying "no", or a plain "don't do it", "stop please" or "hang on"
   without a reply withdraws it (with several live approvals he is asked which one). A forwarded, edited,
   bot-sent or agent-written message never counts.
4. Fetch the record from the hub: `GET /api/approvals?target=<target>&step=<step>`, then verify it with your own
   verifier (`approval_record.verify` or `owner-record.mjs`) and your own hard-line classifier before acting. A
   missing record means no approval: ask again or wait; never act on the chat text itself.

Approvals in Claude or Codex chats are not stamped by the notary; they keep the existing route. Button taps are not
signed yet. Live switch-on (Worker deploy, key placement, `APPROVAL_PUBLIC_KEYS`, bot list) needs Josh's yes and is
tracked in JOSA-993.

### From any agent to Josh's phone

Any agent files the command with `admin.mjs request ... --by <agent>`. Routine commands run at once. For a held one,
Hermes Local runs `python scripts/admin-broker/phone_admin.py <request id>`. It sends the whole command to Josh's private
Telegram chat through the notary, with the reply it needs, waits for the signed reply and passes the record to `approve-by-record`. It issues no
approval itself, and the broker still makes every check. `phone_queue.py`, a Hermes Local job that uses no
model, does this by itself every minute: one question at a time, oldest first, none sent from 9 pm to 7 am, and a late yes is
still used. If the PC is not ready, the same yes is tried again until it runs out, 24 hours at most. A command too long, or with anything but plain ASCII, is refused.

The broker takes a typed record only when its signed question shows exactly the command that will run, so a yes to a
different question never counts. Every held command is risky, so a plain yes is not enough (Josh, 31 Dec 2026: "for risky
i have to state exactlyw hat i want", "you tell me the phrase to say"): the question shows a phrase naming everything
protected that the command changes, such as "yes, change the firewall on my PC", and only that phrase approves it. The
phrase is also in the signed step. A bare yes runs nothing and he is asked again. The phrases cover Microsoft Defender,
the firewall, Windows accounts, remote access, system folder permissions and Tailscale. A command that starts or ends with blank space is refused, because a phone hides it.

Every approval on a signed record is a 15 second lease, checked by the elevated runner. It counts from just before the
yes was last looked up on the hub (`--seen-at`), and the runner looks at the time again just before it launches the
command. The helper repeats it every few seconds, only while the hub still holds the yes. If Josh takes the yes back, or
the helper or hub stops, it lapses and the request reads as waiting again. `status` keeps approved, claimed (the runner
has it; it may be running), ran, not launched and outcome unknown apart.

Known limits:

- A command can still start in the seconds before a lapse, and one that has started is not stopped.
- The runner trusts the helper's word for when it looked, and this PC's clock. Every agent here runs under Josh's Windows
  account, so a faulty or hostile one could keep a yes alive after Josh takes it back, for the exact command he signed,
  until the signed yes itself expires. It could not run anything else. Closing this needs a hub key for the elevated task, which is a new key and Josh's decision.
- Any program under Josh's account can write a denial, which blocks a request for good and reads as "denied by Josh".
  That is older than this change; it can only stop a command, and the request can be filed again.

Agent names (`--by`) are declared, not proven, here as in the rest of the broker. The broker refuses an approval carried
under the requester's own name, so the helper stops before asking about a request filed as Hermes Local. That is a
convenience, not a safeguard: the safeguard is Josh's signed yes to a question that shows the exact command.

## Private approval decision log (Item 25)

`approval_record.DecisionLog` writes an append-only JSONL record of every approval decision (both Josh's channel approvals via `channel_approval.take_approval(..., decision_log=...)` and agent PR approvals/holds via `scripts/agent_approved_merge.py` `record_pr_decision`).

- **Location:** private host path outside public repositories — `APPROVAL_DECISION_LOG_PATH` if set, otherwise `%LOCALAPPDATA%\ai-rules\approval-decisions.jsonl` on Windows or `$XDG_STATE_HOME/ai-rules/approval-decisions.jsonl` (`~/.local/state/ai-rules/approval-decisions.jsonl`) on Unix. Any path inside the repo checkout is refused (`decision-log-inside-repo`).
- **Schema (exactly 7 fields per line):** `at_awst` (AWST ISO `+08:00`), `request_id`, `action` (strict structured identifier only: `repo#pr@sha` or `target:step`, rejecting spaces, free text, PHI hints, `@`, and embedded numeric IDs), `decision` (`yes` or `no`), `decider` (`josh`, agent slug, or `system`), `channel` (`telegram`, `claude-chat`, `github-pr`, etc.), and `recorded_by`.
- **Privacy:** zero message text, zero questions, zero PHI, zero keys/signatures, and zero raw numeric Telegram IDs (rejected with `ValueError` if supplied).
- **Default wiring:** `channel_approval.take_approval()` logs owner approvals and refusals to the default private `DecisionLog` automatically when no explicit `decision_log` is injected. `scripts/agent_approved_merge.py` records observed explicit approvals/CHANGES even on held or checks-pending PRs (never bypassing `HOLD_LABEL` for merges).
- **Atomicity, idempotency & durable retries:** repeats of the same `(request_id, action, decision, decider, channel)` append zero new lines, serialized across concurrent writers by an exclusive sidecar `.lock` file (`msvcrt` on Windows / `fcntl` on Unix). On write failure (`OSError`), one warning is logged (without content/IDs), the row is persisted to a sibling `.pending.jsonl` retry spool (surviving process restarts), and `flush_retries()` / the next `record()` recovers it atomically without losing or inventing an approval. Validation errors (`before-request`, `request-expired`, `reply-to-mismatch`, missing explicit words) log `decider="system"`, not `"josh"`.
- **Never blocks an approval:** the log is a side record. The approval is stored and delivered first and logged after, also when delivery fails. Writes run in order on a background thread; an approval waits at most 2 seconds in all for its row and any warning, then returns; its warnings are also shown from a background thread, so a stalled logging handler cannot hold it. The lock wait is capped (5 seconds). Retry rows are re-checked like new ones; a bad one stays in the spool, is skipped with a warning, and does not stop later rows. Any log fault (lock, disk, permission, corrupt file) leaves the approval or refusal unchanged and warns with the error type only. The signed record store still fails closed.
- **Rows lost at exit:** if a process exits while a write is stalled, that row is not in the log or the retry spool. The next process to log a decision with the same signed store and log checks the store once and adds each missing approval, with its original time and no duplicates. Limits: this happens at that next decision, not on a timer; only records signed with the current key are added (others missing are counted in a warning); a refusal is never in the signed store, so a refusal lost this way cannot be rebuilt; and a full backlog drops a row until such a later run. A new or emptied log is filled with the store's earlier approvals.
- **Durable PR records (scheduled private PC writer):** the merge workflow runs on ephemeral `ubuntu-latest` in a public repo, so nothing it writes locally is kept. GitHub PR comments are the durable source, and owner direction (`2026-12-22 19:12 AWST`: "Run the scheduled approval decision log writer on my PC.") assigns durable PR recording to the scheduled private PC task `ApprovalDecisionLogSync` writing to `%LOCALAPPDATA%\ai-rules\approval-decisions.jsonl` (outside this public repo; both runner and `DecisionLog` refuse repo-internal paths). `scripts/run-approval-log-sync.ps1` runs `python -B scripts/agent_approved_merge.py --record-decisions --since-days 14` read-only against GitHub (using `GITHUB_TOKEN` when set, otherwise `gh api` via `--use-gh-cli`; never invokes `gh auth token` or prints tokens), appends zero lines on repeat, preserves each verdict comment's own `created_at` timestamp across later non-verdict comments, and exits non-zero if any row could not be stored. `scripts/install-approval-log-task.ps1` defaults to `-DryRun` and requires explicit `-Apply` to register the hourly signed-in task (`StartWhenAvailable`, `IgnoreNew`); **live task registration waits until this PR merges**.
  - **Backup:** before replacing or removing an existing task, the installer exports its XML definition to `%LOCALAPPDATA%\ai-rules\task-backups\`.
  - **Check:** `Get-ScheduledTask -TaskName ApprovalDecisionLogSync`, `Get-ScheduledTaskInfo -TaskName ApprovalDecisionLogSync`, and `scripts/run-approval-log-sync.ps1 -DryRun` (plus verifying acceptance and refusal rows in `%LOCALAPPDATA%\ai-rules\approval-decisions.jsonl`).
  - **Undo:** `scripts/install-approval-log-task.ps1 -Remove` (exports XML backup, unregisters the task, and leaves the append-only decision log intact).
  - **Boundary:** runs while the PC is awake and the signed-in session has `GITHUB_TOKEN` or an authenticated `gh api` session; edits or deletions before the next run are recorded as then observed. Decision-time chat approvals and refusals are written immediately by `channel_approval.take_approval()`. Never commit decision logs to this public repo.
- **Test:** `python -m unittest test_approval_decision_log -v`.
