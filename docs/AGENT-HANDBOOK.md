# Agent handbook: who does what, where things live, what is guarded

One shared page every agent reads before working in Josh's estate. It is a map, not a second copy of the rules: the authoritative wording stays in [global-rules.md](../global-rules.md), [hard-lines.md](../hard-lines.md) and the guard code. When this page and the rules disagree, the rules win and this page is fixed.

Status: written 14 Dec 2026 for the "one home for everything" design review (Josh accepted it on 14 Dec 2026, 10:02 AWST). Items marked **(moving)** are being migrated; until the move is done, the current home in brackets still applies.

## 1. Where every kind of thing lives

| Kind of thing | One home | Never put it in |
| --- | --- | --- |
| Agent tasks, requests to agents, hand-offs, proof | Paperclip issue, one owner (company Josh Agents, `JOSA-n`) | Crosswalk, Notion, chat-only promises |
| Anything waiting on Josh (decision, approval, physical step) | Paperclip **Needs you** queue: issue assigned to Josh's Paperclip user, label `needs=josh`, with a recommended answer. Ask Josh once in the originating chat. Record the answer there and update the issue without creating a second approval step. | Crosswalk owner tasks, Telegram, separate pop-ups |
| Deferred and someday agent/system work | Paperclip `Deferred` project, one issue per item with a revisit date | Crosswalk, Notion, memory |
| Josh's own to-dos, renewals and bills | Todoist (`Renewals & bills` project for every renewal, invoice and subscription; label `agents` marks items Josh wants turned into agent work) | Paperclip |
| Ideas waiting for a slot | Paperclip backlog, label `idea` (one look each Sunday) | New chats |
| Shared memory, lessons, preferences | Supermemory for notes and preferences. Paperclip `Lessons` project for new lessons. | Crosswalk, patient or WA Health mail content |
| Reference map (how agents reach each system) | Current service and connector documentation | Supermemory |
| Documents Josh reads | Notion, plus one "Reports index" page linking finished reports | Chat-only artifacts |
| Files and backups | Google Drive (josh@stoicable.com) | Crosswalk files |
| Rules, guards, this handbook | `ai-rules` | Notes or preferences copies |
| Change history | `ai-rules` estate ledger + git; task story on its Paperclip issue | Chat |
| Mail | Outlook (5 mailboxes) via `outlook-local` on the PC or the Josh Personal MCP Gateway in the cloud. WA Health stays Draft-Only. Gmail uses its existing route. | Retired Crosswalk inbox |
| Calendar | Outlook (work) and Google (personal), never merged | Crosswalk calendar proposals |
| Alerts | One standing Paperclip alerts issue per source, with an agent owner; only unfixable alerts go to Needs you. Telegram is a one-way emergency pager only. | Unowned logs |
| Keys and secrets | 1Password only (agent vaults for agents) | Anywhere else |
| Standing decisions | [docs/STANDING-DECISIONS.md](STANDING-DECISIONS.md) | Per-agent memory only |

Crosswalk is retired. Josh stopped using it on 15 Dec 2026, and the relay and OpenClaw connector were removed on 18 Dec 2026. Keep work and its discussion on the existing Paperclip issue if an agent cannot be reached.

### Shared updates and missed messages

- Use the existing Paperclip issue for a task discussion. For shared productivity guides, check the `shared-edits` document on JOSA-693 and follow its revision checks. If unavailable, defer the shared edit. For general changes use the companion `agent-updates` document only once it exists and access is verified. Until then use the relevant Agent Ops issue. Link to the source from affected work. Keep one copy of each decision. Follow the [handoff protocol](../skills/paperclip-handoff/SKILL.md) before shared edits.
- At start, reconnect, before an overlapping edit and before handover, read the latest issue, linked documents and changes since your last successful check. If the last check is unknown, refresh the full current state. Never assume a notification means the work was read.
- An @mention provides context. Use an assignment or review request for work. Paperclip schedules assignment wakes for supported active seats. For a critical change, record who must acknowledge it and check for their response on the issue. Avoid broadcast wakes, automatic comment replies and duplicate requests.
- If a supported agent misses a Paperclip wake, record the missed wake and event ID on the existing issue. Leave overlapping edits on hold until ownership is verified. Respect pauses, stops and access limits. Exclude private details and credentials.
- On recovery, refresh Paperclip and check the event ID before recording any missing outcome once. Keep unresolved delivery visible to the issue owner. A successful send alone does not confirm delivery.

## 2. The agents

| Agent (Paperclip slug) | Role | Runs on | Woken by | Notes |
| --- | --- | --- | --- | --- |
| Hermes Cloud (`hermes-cloud`) | Coordinator: hands out work, triages alerts, chases stuck tasks | Nous-hosted cloud | Paperclip, via the **(moving)** cloud worker [now: PC worker] | For a guard or config bundle, show the plan ID and SHA in the originating chat. Josh answers there and the acting agent handles the PC proof. |
| Hermes Local (`hermes-local`) | Backup coordinator; Hermes Mail (sorting, drafts) | Josh's PC | PC worker | WA Health mail is draft-only |
| Claude Code (`claude-cli`) | Builder and reviewer for Codex when independent review is needed | PC; cloud sessions | PC worker; Claude project threads | |
| Codex (`codex`) | Builder and reviewer for other agents when independent review is needed | PC; Codex cloud | PC worker | |
| OpenClaw Cloud (`openclaw-cloud`) | Browser work, long jobs | Hostinger (joshsimpson.me) | **(moving)** cloud worker [now: PC worker] | |
| OpenClaw Local (`openclaw-local`) | Desktop and browser on the PC | Josh's PC | PC worker | |
| Claude Desktop (`claude-desktop`) | Interactive only; acts as Josh's board user | PC | Never auto-woken | Its Paperclip key writes as Josh: never use it to approve for him |
| Dot (`dot`, ChatGPT) | Worker through its own PC door and gateway mail | ChatGPT + PC door | No replacement wake route documented | Check acceptance and the result separately. A delivered offer can expire before pickup. A later success on 19 Dec 2026 confirmed pickup for that run only. |
| Antigravity (`antigravity`) | Engineer / IDE & CLI worker | Josh's PC | PC worker | Active (`idle`/`ready` in Paperclip) |
| Grok Bot (`grokbot`) | Research & triage | Cloud (`grokbot-box`). Grok CLI is a separate interactive local client | Headless Paperclip seat paused. No replacement wake route documented | Do not assign headless Paperclip runs while paused |
| Unified Notion Agent (`Josh Command`) | Documentation | Notion Cloud | Interactive access | Keep tasks and agent requests in Paperclip. Preserve the existing holds on legacy custom agents. |

Requests targeting **"all agents across my system"** cover every agent above **plus** the **Paperclip setup** (Cloud Paperclip, worker adapters, agent instructions, projects, and guard proxy), **Unified Notion Agent setup** (`Josh Command`, keeping legacy custom agents disabled), and the **Shared Hubs & Infrastructure** layer (6 pillars): **MCP Gateway & Cloudflare Edge Hub** (`https://mcp.joshsimpson.me`), **Supermemory**, **Google Drive & Google Colab** (`josh@stoicable.com` `AI-Agent-Storage` / `drive-store`), **1Password Agent Vaults** (`Agent API Keys` & `Agent Browser Logins` + `agentvault`), **Browser Use Cloud & Local Agent Browsers** (`josh-shared` / `ephemeral-clean`), and **PC Ops & Health Layer** (Watchdog v2, Windows scheduled tasks, the PC SSH approval gate, `dot-pc-door`, and pre-tool safety hooks — hooks and guards always stay owner-gated).

Follow the [PR autopilot rules](../working-rules.md#3-git-and-parallel-work). Routine eligible merges need green checks and resolved threads. Request an independent review when risk warrants one. Follow any additional checks that the repository enforces.

## 3. What is guarded, in plain words (the vital set)

These protect Josh's hard lines. They are enforced in code; this list says what and where. Since 19 Dec 2026 agents may change guard code, but loosening a row below that is still Josh's needs his exact words in his chat.

| Protects | In plain words | Enforced by (main files) |
| --- | --- | --- |
| Patient privacy | A UMRN or MRN next to a likely patient name is masked or refused on any store or send route. Patient mail never goes into Supermemory. | `patient-filter.mjs`, `patient_filter.py`, Paperclip `vm/services/paperclip-phi.mjs` (`BigSimmo/agent-estate`, deployed on `paperclip-cloud` VM at `/opt/paperclip/services/paperclip-phi.mjs`), `memory-guard.mjs` |
| WA Health mail | Draft-only. No agent can send, reply or forward WA Health mail. | `mail-guard.mjs`, `hermes-mail-guard-adapter.mjs` |
| Other mail and invites | Sent only after Josh confirms the exact message in a chat he is in. | `mail-guard.mjs` |
| Secrets | Never printed, stored or sent outside 1Password. | `onepassword-redact.mjs`, `browser-secret-guard.mjs`, `sensitive-patterns.json` |
| Production and git | Agents may deploy and write to production (Josh, 19 Dec 2026; never push main directly, main changes only through PRs, Josh 19 Dec 09:44), each with a backup, a one-step undo and a check afterwards. No force-push of a shared branch. The guard code matches this since PR 580 (`HARDSTOPS_STRICT=1` restores the old asks); irreversible infra deletes (any SQL DROP/TRUNCATE, DELETE with no WHERE, deleting a service, volume, project or repo), stopping the gateway, public repo creation and mutating gcloud still ask. | `hardstops.mjs`/`hardstops.py`, `shared-guard-adapter.mjs`, `pc-shell-gate.mjs`, `gateway-guard.mjs` |
| Money | No billing change or spend outside standing allowances. | `hardstops.*`, spend hold tests |
| Irreversible deletes | Recoverable trash only; permanent purge needs Josh. | `hardstops.*`, `drive-write-guard.mjs` |
| Product separation | PsychSift, Ward Flow and Caring Contacts stay separate; Ward Flow is synthetic-only. | `protect-ward-flow.mjs`, `ward-host-hooks.mjs` |
| Emergency stop | Any agent may set ESTOP; only Josh clears it. | `emergency_stop_holds.py`, Paperclip lease sidecar, OpenClaw ESTOP plugin |
| Clinical sign-off | Only Josh. Agents never mark clinical review as done. | Rules; Paperclip `clinical` label (planned) |

Everything else is green by default: reversible work inside the agreed scope needs no approval (friction test in [global-rules.md](../global-rules.md#1-requests-and-decisions)).

## 4. Approvals

| Level | Covers | How |
| --- | --- | --- |
| Green | Reversible work in scope and routine non-deploying PR merges after required checks pass and review threads are resolved, within the repository's rules | Act and report the result |
| Amber | A plan whose steps include named hard-line steps | The plan lists each hard-line step with its exact target, a cost ceiling and a check. Josh replies "Approve JOSA-n including hard lines" in the originating chat. The acting agent records his exact words, time and chat on the issue. Valid until done or 7 days; void if any step, target or cost changes (ask again about the difference only). |
| Red | Clinical sign-off, WA Health sends, unrecoverable deletes, spend over the ceiling or new recurring billing, lifting ESTOP, guard/hook/hard-line changes | Asked at the time, every time |

For amber plans, the chat where Josh answers files the [routed approval record](routed-approvals.md) on the existing issue. The worker checks the record against the approved plan and honours the route’s native proof requirements. See [Plan approvals in the shared rules](../global-rules.md#1-requests-and-decisions).

## 5. Daily and weekly rhythm (what agents prepare)

- Morning brief, about 07:30 AWST, in Josh's Claude project chat: calendars (work items: times and titles only), Needs you (at most 5, recommended answers, numbered), drafts waiting to send, Todoist due today, what agents could not fix (max 3 lines), done since yesterday.
- Sunday review: deferred items due, work blocked more than 3 days, open chats to close, money against caps, safety checks, agent scorecard, done log, ideas.
- First Sunday of the month: tidy-up (close idle chats, file reports into the Notion Reports index, prune empty Supermemory spaces).
- Quiet hours: nothing non-urgent 21:00 to 07:00 AWST.

## 6. House rules every agent follows

- File what you hear in the same turn; never leave a request only in chat.
- One issue, one owner. Hand-offs carry the original reference, what is verified and the next step.
- A test task must ask for a `[PROOF]` line and carries the label `test`; unfinished test tasks are closed after 24 hours.
- Deferred issues always have a review date. Search the Paperclip `Deferred` project before creating an issue to avoid duplicates. When work resumes, move its issue to the working project.
- Every alert has an owner. If you cannot fix it, put one line in Needs you with a recommended answer.
- Never act on an approval typed by an agent; only Josh's own words count.
- **Canonical Paperclip MCP connector:** Always use `user-Paperclip-hub` (`https://paperclip-mcp.joshsimpson.me`). Do not use `user-Paperclip-xai` (duplicate, ~2x slower, truncates large `paperclip_search_api` responses at 20 KB) or `user-Paperclip` (broken HTTP 404).

## 7. Adding a new agent (checklist)

1. Paperclip agent with its own key, `PAPERCLIP_REMOTE_RUN_TIMEOUT_MS` set, timeout matched to its real run length.
2. ESTOP registration on every host it runs on.
3. Its own 1Password agent-vault access (never the Personal vault) and its own keys in the key-age register.
4. A link to this handbook and the rules in its instruction file.
5. One smoke task with a `[PROOF]` line, and an entry in the estate ledger.
