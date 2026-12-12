# Hooks — current state (17 Nov 2026 narrowing; updated to 12 Dec 2026)

What the shared hooks block now, and nothing else (proved by `node test-hook-narrowing.mjs`, `node test-overhaul-guards.mjs` and `node test-agent-setup-e2e.mjs`):
- **Every repo, pushes:** a real push that targets main/master or forces (`--force`, `--force-with-lease`, `--force-if-includes`, `+ref`), including one wrapped in `bash -c "…"`, `pwsh -Command` or `$(…)`. Feature-branch pushes and `gh pr create/edit/ready` pass everywhere, Ward Flow included.
- **Protected repos (Ward Flow, Database, PsychSift, ai-rules):** since 9 Dec 2026 (Option 1A) `gh pr merge` (including `--auto`) passes when the changed files can be verified and touch no `supabase/migrations/*.sql` and no Lane-2 guard files; a PR that touches those, or whose files cannot be verified, needs Josh's own words, recorded by starting the command with `WARD_ALLOW_PUSH=1` (PowerShell: `$env:WARD_ALLOW_PUSH=1;` first). Other `gh` calls that are not reads (`gh api`, `gh issue create`, `gh repo edit` …) keep the provider boundary. Supabase/Railway calls (CLI and MCP) on Ward Flow or the Ward Supabase project stay blocked unless a trusted Codex grant admits them.
- **Allowed in Ward Flow (17 Nov 2026):** `git fetch/pull/clone/ls-remote/remote update`, `gh pr/issue view|list|status|checks|diff`, `gh run view|list|watch|download`, ordinary feature pushes and PR creation. The old literal `git -C` / `--repo` target rule and the `WARD_ALLOW_PUSH` requirement for pushes are gone; Ward Flow's own pre-push hook still checks the destination and auto-merge ownership.
- **Deletion guard** (`protect-ward-flow.mjs`) blocks only:
  1. anything that deletes or moves a protected root, wherever the command (or the tool's own working folder) names it: `C:/Users/joshs/Backups`, `D:/secrets`, `D:/Backups`, `D:/Archive`, every `~/.claude/projects/<p>/memory`, BasicMemory, `global-rules.md`, the whole `ai-rules`, `LocalNotes`, `~/.claude`, `~/.codex` or a whole Claude project folder, and the local-only non-git folders `D:/Ward Flow`, `D:/Ward-Flow-Mockups`, `D:/CarePlanHandoff`;
  2. deleting or moving a whole checkout: a folder holding `.git`, a folder of checkouts, `D:/Worktrees`, `D:/Repos` or a folder directly inside them, `~/.claude/worktrees/<x>`, `~/.codex/worktrees/<id>[/<repo>]` (relative paths, `cd`, pipelines, globs like `*` and loops are resolved), plus `git worktree move` and forced `git worktree remove`;
  3. deleting a branch whose commits are on no other branch or remote (`git branch -D/-d`, `git push --delete`, `git push origin :b`, `git update-ref -d refs/heads/b`); remote deletes check the live tip with one `git ls-remote`. A missing branch, or one already merged/pushed elsewhere, passes;
  4. discarding uncommitted work: `git clean -f…` when its dry run (`git clean -n`) lists files, `git reset --hard` with tracked changes, `git checkout -- <folder|.>` / `git restore <folder|.|glob>` over modified files;
  5. `ExitWorktree` with `discard_changes`, `clean_up_worktrees` with `include_uncommitted`, `discard_kept_worktree`.

  Everything else passes: ordinary file deletes and moves anywhere in a worktree or Ward Flow checkout, `git restore <file>`, `git worktree remove <path>`/`prune`, and deletes in temp folders. A standalone literal PowerShell `Move-Item -LiteralPath <absolute-source> -Destination <absolute-new-backup-path>` checks its source, not its new destination under `C:/Users/joshs/Backups` or `D:/Backups`; existing destinations, extra flags (including `-Force`), variables, globs and wrappers retain conservative inspection. Protected sources and whole checkouts remain blocked. The session folder is used only to resolve relative paths, never as a reason to block on its own. Override for a deletion Josh approved: start the command with `CLAUDE_ALLOW_PROTECTED_DELETE=1`. When git cannot answer (not a repo, timeout) a branch-delete or discard check refuses rather than guesses.
- **Kept unchanged:** fail-closed behaviour (a crashing guard refuses the call), the execution-envelope and 64,000-character payload checks, and the Supabase/Railway separation.
- **Emergency stop (ESTOP) always ends (4 Dec 2026, red-team M1), on the hosts listed in the table below:** `protect-ward-flow.mjs` refuses every agent tool call (on those hosts) while `%LOCALAPPDATA%\hermes\ESTOP` (or `HERMES_ESTOP_PATH`) holds an active, unexpired stop, and also lapses it. Set one with `node scripts/estop.mjs set --for 2h --reason "why"` (or `--until "2026-12-05 18:00 AWST"`; default 2 h, longest 7 days). Release it with the one-liner `node scripts/estop.mjs release`, which removes the ESTOP file and any `stop-all-agents.json`; `node scripts/estop.mjs status` shows the state. Agents cannot run `release` (the guard denies it, like `stop-all-agents.ps1 -Release`); Josh runs it in his own terminal. Rules: a stop with no usable expiry holds until released, up to a 7-day hard maximum (`ESTOP_DEFAULT_HOLD_MS`), with a reminder every 12 h; no stop outlives 7 days from the file's write time; `active:false` (also `"false"`) is a released stop; `active:"true"` counts as true; an empty ESTOP file is a stop with no expiry; a corrupt or tampered (v2 digest mismatch) ESTOP file, or a corrupt or empty `stop-all-agents.json`, fails closed and blocks with no automatic lapse until Josh releases it. Expiry accepts ISO-8601 and common AWST forms (`2026-12-03 18:00 AWST`, `03/12/2026 6:00pm`, `3 Dec 2026 18:00`); a time with no zone is AWST, a date alone is midnight AWST. A valid, unexpired stop still blocks. A lapsed or released ESTOP file does not hide an independent `stop-all-agents.json` stop: if that state file is still active and unexpired, the guard still blocks. If the ESTOP path itself cannot be inspected (permissions), the guard still fails closed. Tests: `node --test test-estop-expiry.mjs`.
- **Where ESTOP is enforced today (11 Dec 2026):** the paragraph above describes what the guard does once it runs; it does not run on every host yet. Honest state:

  | Host | ESTOP enforced? | Notes |
  |---|---|---|
  | Claude Code | Yes | `run-ward-shell-hook.mjs` (`protect-ward-flow.mjs`) and the hardstops |
  | Codex | Yes | same hook entry point |
  | Hermes (local, on Josh's PC) | Yes | `shared-guard-adapter.mjs` in `hermes` mode |
  | Antigravity | Pending | adapter registration on every tool (matcher `.*`) is in a separate hooks PR in flight |
  | Grok CLI | Pending | same hooks PR in flight |
  | OpenClaw (`openclaw_local`, `openclaw_hosted`) | Pending | same hooks PR in flight; check by hand, the coverage script cannot read it |
  | Paperclip server (work hand-out, expiry) | Pending | the server must honour `expires_at` itself, or call `node scripts/estop.mjs check`; needs a change in its own repo |

  Until a "Pending" row is closed, an ESTOP does not stop that host, so do not rely on it alone for those hosts.
- **Phase B `L7.0` vital hardstops & `L1.15` `prod open` (`hardstops.mjs` / `hardstops.py`, Draft S3):** Zero-dependency fail-closed vital fence (`R57`/`R98`) enforcing ESTOP (on the hosts in the ESTOP table above) (with `estop.v2` schema and SHA-256 integrity digest verification before honoring release or expiry fields), no push to `main`/`master` (including bulk `--all`, `--branches`, `--mirror`, and `refs/heads/*`), no force-push, no protected deletions, no secret printing (including Bash `$NAME`/`${NAME}` and PowerShell `$env:`/`${env:}` secret vars and `Get-ChildItem`/`ls Env:`), and no WA Health send without valid R52 receipt (`outlook_send_draft` only with matching `draft_id` + `expected_sha256` even when draft mailbox/recipients are hidden, refusing direct sends that cannot enforce draft hashes, `outlook_send` omitting `store`, and `outlook_local` `/o=` Exchange DNs); HMAC-SHA256 signed approvals (`R38`/`R41`, payload `v3`) bound to Josh's Telegram channel/ID or verified relay, with expiry, the approved R52 draft ID and content hash, the approved prod-open targets and maximum duration, and per-migration `migration_id` / `sql_sha256` / `db_target` all inside the signed payload and checked against the actual request; (retired 10 Dec 2026: the Godmode session lock `R104`/`R10` is no longer enforced; godmode stays inside the vital fence like any other caller); untrusted-content taint rule (`R102`/`Q182`); and signed time-boxed `PROD_OPEN.json` write window (`L1.15`, default 2h, max 24h, auto-expiring, single-use `prod_open` approval nonces persisted in `PROD_OPEN.json.nonces.json` fail-closed against replay after close or expiry, DB migrations still require explicit per-migration signed Josh OK). Antigravity `shared-guard-adapter.mjs` receipts also emit `reason_code=<category>` (`ad05`). Tests: `node --test test-hardstops.mjs`, `python -B -m unittest -v test-hardstops.py test-supermemory-provenance.py`.
- **One switch for all production (10 Dec 2026):** Josh switches production on in his own terminal with `node scripts/prod.mjs on` (all production, 2 h) or `node scripts/prod.mjs on --for 24h` (all production, 24 h, the maximum), switches it off with `node scripts/prod.mjs off`, and checks it with `node scripts/prod.mjs status` ("Production is ON (all systems) until ...", "Production is ON for: ... until ..." or "Production is OFF"). `open` and `close` are exact aliases of `on` and `off`; `--scope supabase,railway,cloudflare` is an optional advanced flag to turn on only some services. It needs `HERMES_APPROVAL_HMAC_KEY` and `JOSH_TELEGRAM_ID` in that terminal and refuses without them. While it is on, agents can write to any production service until it expires, but database migrations still need their own signed per-migration approval, and a switch limited to named services still refuses every other service. Agents cannot run `on`, `off`, `open` or `close` (the script and the guard both refuse); `status` is allowed. Tests: `node --test test-prod-cli.mjs`.
- **Autonomy loosening (12 Dec 2026, Josh chose "All six" from the guard audit):**
  - *Unattended asks are parked, not lost.* When no one can see a prompt (Paperclip runs, cron, Codex, Gemini, the Hermes gateway), non-vital asks keep their allow-and-log path and vital asks are still refused, but the refusal now tells the agent to mark its task blocked and assigned to Josh in Paperclip, and the action is appended to `%LOCALAPPDATA%\hermes\run\needs-josh.jsonl` (no tool arguments). Both guards (`shared-guard-adapter.mjs`, `supermemory_hook.py`).
  - *Production from Telegram.* Josh sends `/prod on`, `/prod on 24h`, `/prod off` or `/prod status` to Hermes in his own Telegram DM. The `prod-switch` Hermes plugin (`plugins/hermes/prod-switch`) runs before any agent turn, checks the message is a Telegram DM from `JOSH_TELEGRAM_ID`, and runs `scripts/prod.mjs` with the signing key read from `%LOCALAPPDATA%\hermes\secrets\prod-approval.key` (`HERMES_PROD_KEY_FILE`). The guards verify the window with the same file, so no agent shell needs the key. Hardstops refuse any tool call that names `prod-approval.key` (`PROD_KEY_BLOCKED`). This is a cooperative barrier: the key is a file of Josh's Windows account. The terminal route (`node scripts/prod.mjs on`) still works.
  - *Paperclip server.* gcloud `compute instances start|stop|reset|describe|get-serial-port-output`, `compute ssh` and `logging read` on an instance named in `PAPERCLIP_GCP_INSTANCES` (or with "paperclip" as a word part) no longer ask. IAM, billing, secrets and credential flags still ask.
  - *Merges.* A BigSimmo PR whose changed files (checked with `gh pr view`, fail closed) include no owner-gated path (hooks, hardstops, guard files, workflows, `hard-lines.md`, `sensitive-patterns.json`, `permissions-matrix.json`, CODEOWNERS, migrations) merges without a prompt, ai-rules included. Both guards use the same gated list.
  - *False alarms.* On a memory server, a delete still asks unless its object is a benign one (`delete_comment`, `clear_cache`, `remove_tag` pass); deletes on servers that are not memory servers no longer trip the memory check. Calendar RSVPs pass unless they name a WA Health or Exchange address (then the WA hard deny runs). Teams/chat sends still ask and are labelled as chat messages; forwarding an invite now asks.
  - *Approving PC terminal steps remotely.* See `docs/remote-approval.md`.
- **Patient filter: one rule, masked not refused (11 Dec 2026, Josh: "block out the patient details only, with minimal restriction"):** every write an agent makes through any tool (Paperclip, memory, Notion, Crosswalk, GitHub, mail drafts and sends, any other MCP tool, the curated-memory writer) uses one shared rule: a UMRN/MRN number next to a likely patient name. A bare number, or a name on its own, passes unchanged. Claude Code replaces just the name and number with `[patient details removed]` and lets the rest of the call through (`updatedInput`); Codex, Antigravity, Gemini CLI, Grok CLI, Hermes and OpenClaw can only allow or deny, so they refuse with a "mask it and send again" message. If masking cannot clear a call it is refused everywhere. Paperclip is recognised anywhere in the tool name (remote-devices, claude_ai_Paperclip, UUID connectors). Exceptions: drafts kept in the WA Health Outlook mailbox are left alone (that is where clinical drafts belong), Colab keeps its stricter no-patient-data boundary, and nothing is ever sent to WA Health. Shared code: `redactObjectPatientData` (patient-filter.mjs) and `redact_object_patient_data` (patient_filter.py). Tests: `node --test test-patient-filter.mjs test-estate-hardening.mjs test-mail-guard.mjs`, `python -B test-patient-filter.py test-supermemory-hook-mcp.py`.
- **Automatic memory saves go through the patient filter too (12 Dec 2026, Josh: "1"; hardened after the PR 326 review):** the Claude Code Supermemory plugin saves each turn from its own `Stop` hook, which no tool hook sees. `node scripts/supermemory-patient-filter.mjs --apply` adds a marked block to two files of each installed copy, both loading `scripts/supermemory-capture-filter.mjs`: `hooks/lib/redact.js` (every string the plugin redacts, which on the default v5 path is one JSON field at a time) and `hooks/lib/api.js` (the whole payload of `addSession`/`addMemory`, all records checked together; any other exported write function is refused). Because the plugin splits records into fields, this route fails closed: every identifier the shared filter knows (UMRN-shaped and labelled UMRN/MRN/URN numbers, Medicare, IHI, NDIS, DVA, MHA refs, labelled DOB, any value under an identifier key such as `mrn`, nested objects and lists included, any six-plus-digit number or date within about 40 characters after an identifier label whatever the separator, an identifier column in a table, and the value of a FHIR-style `type`/`value` pair) is masked with or without a name nearby, a name next to a number is masked too, anything still left is withheld, and if the filter cannot load the capture text is withheld. A plugin update replaces the files, so `--ensure` (re-apply when missing, outdated or stale; repairs logged to `supermemory-patient-filter.log`) runs from the Claude Code `SessionStart` hook (`run-ward-shell-hook.mjs session claude`, which warns in the session if it cannot restore the patch), from the 15-minute tripwire run and from the daily check, which raises a critical alert when a copy stays unpatched; `--check` exits 1 when a copy is unpatched, half-patched, outdated, points at a moved filter, or fails a masking probe; `--remove` takes the blocks out and keeps the plugin's current code. Needs Node 22.12+ (or 20.19+) for `require()` of the ES module. Hermes masks provider hand-offs when `HERMES_PATIENT_FILTER` points at `patient_filter.py` (BigSimmo/hermes-agent PR #2); Antigravity's `supermemory_hook.py` already checks its captures; Codex `codex-supermemory` is a bundled build and is not yet covered. Tests: `node --test scripts/test-supermemory-patient-filter.mjs`.
- **Retired:** the Agent "explicit model" hook (Claude and Codex); bare-word "ward"/"care plan" matches; the repo-wide literal-target publication rule; (17 Nov 2026) the Ward-name deletion matches (`ward-flow`, `wardquestions`, `ward-design`, `nostalgic-vaughan`, `pr-2390-fix`, `outstanding-issues`, session-folder scope) — those paths and branches still exist but are now protected structurally (checkout root, unpushed branch) instead of by name; and the merged-branch clean-up exception (`ward-merged-branch-cleanup.mjs`), which the general rules now cover.
- These hooks run in **Claude Code, Codex, Antigravity, Gemini CLI, Grok CLI, Copilot CLI (the adapter reads shell commands and, since #314, MCP calls too; the installed registration below still matches `bash` + `powershell` only), and Local Hermes** (via each client's native hook adapter, including `shared-guard-adapter.mjs` for Antigravity, Gemini CLI, and Grok CLI, plus `supermemory_hook.py` for MCP privacy gating). Cursor is not installed on this PC.

**Stage 1 changes (14 Nov 2026, lanes D and F):** the Claude guard now fails closed: a crash in the guard or its deletion module refuses the call (JSON deny, exit 2) instead of letting it through; the Codex boundary hook is unchanged. Protected names now match from a whole-name edge ("reward-flow" no longer matches "ward-flow"). `D:/secrets`, `D:/Backups` and `D:/Ward Flow` are protected deletion targets (the last two added under Josh's standing yes). The dead `development-system` entry was dropped from the pre-filter. Tests: `node test-lane-d-hook-fixes.mjs` and `node test-lane-f-protected-targets.mjs`. (Historical 14 Nov 2026 note: Gemini CLI had no hooks during Stage 1, before its `BeforeTool` hooks below were added; Antigravity keeps its single `supermemory_hook.py` writer.) The rules watch (`check-rules-freshness.py`) also covers `claude-operating-reference.md` and the Hermes and cloud-mirror `AGENTS.md` and `SOUL.md` files.

The text below is the earlier design record, kept for history; where it conflicts with this section, this section wins.

# Hooks and background tasks

## Narrow Ward Git-read registration (5 November 2026)

*Superseded 17 Nov 2026:* Ward `git fetch`/`ls-remote` and feature pushes no longer need a
registration or `WARD_ALLOW_PUSH=1`; the registration below now matters only for non-read
`gh` calls on Ward Flow, and the assertion grammar only for `gh pr merge`.

Codex's native Windows hook currently reports shell execution as `Bash` with only
`tool_input.command`, even when the execution tool requests PowerShell. A metadata-only
inert probe confirmed this on the installed route. For authorised publication, align the
actual interpreter with that reported grammar: use the installed Git Bash explicitly
(not WSL), `login: false`, and the existing first-token `WARD_ALLOW_PUSH=1` assertion.
The PowerShell assertion remains valid for genuinely identified PowerShell envelopes.
Neither spelling creates authority or waives destination, ownership or repository guards.

Separate remote Git reads default to refusal. `ward_provider_reads.py register --receipt
<private-json>` registers a reviewed **operator attestation**, not authenticated native
human approval. It verifies the primary native session, native cwd, exact canonical
checkout/common Git directory, unanimous Ward origin URLs, safe fetch refspec/config,
zero additional spending and a UTC lifetime of at most four hours. Only one or two exact
quoted `git -C "<checkout>" fetch origin` / `fetch --dry-run origin` spellings may be
registered. Tool arguments, an environment assertion and historical provider grants
cannot create this registration. The native compatibility envelope is supported through
verified primary placement and exact `-C` binding; its omitted workdir grants no scope.

The fixed store is `C:/Users/joshs/.codex/hooks/ward-provider-read-approvals.json`.
The receipt's exact schema is the helper's `KEYS`; its `approvalReference` must cite
human authority actually observed by the operator. The CLI cannot authenticate that
prose. This is a cooperative guard: software with this Windows account's full access
can change its configuration. Re-registering replaces only the named subject, and
expiry/revocation returns that subject to default refusal. Read registration never
authorises pull, push, alternate remotes/refspecs, chaining, provider mutation or paid
runs. Both installed Codex routes call the same maintained adapter; Claude retains its
existing boundary. No hook registration/trust settings change is required.

Expired cloud-access task admission (task 01a1aa21, 5 November 2026) moved to `README-history.md`.



**In short:** three kinds of hook run around Josh's coding tools. (1) A fast safety guard before
shell, patch and MCP calls in Claude Code and Codex: it refuses deleting protected or unrecoverable
work, pushing to main/master or force-pushing, merging a Ward Flow PR without Josh's words, and
Supabase/Railway calls that cross the Ward Flow/PsychSift boundary (see the top section). (2) A
session-start banner showing which worktree and product you are in. (3) Native Supermemory automatic recall and capture hooks in
Claude Code (`claude-supermemory`), Codex (`codex-supermemory`), and Antigravity
(`C:/Users/joshs/.gemini/config/hooks/supermemory_hook.py`), with legacy `lifecycle.py`
curated-bridge hooks retired so each client has one active automatic writer. Measured on 31 October
2026, the safety guard adds about 0.15 s per command in Claude Code and 0.4 to 0.5 s in Codex. Most
of Codex's extra time (about 0.28 s) is PowerShell 7 starting up: on Windows, Codex always runs hook
commands through PowerShell and has no setting to change that (openai/codex issue #49716), so it
can't be trimmed from our side. To see what is registered without running anything:
`node C:/Users/joshs/ai-rules/inspect-hooks.mjs`.

Details for maintainers follow. Everything that runs around Josh's coding tools on this machine. The rule they follow is in
`global-rules.md` core heading "Keep the system healthy" and detail heading "4. Building and checking": keep each purpose narrow, test allowed,
blocked, malformed and unexpected inputs, and decide failure handling explicitly. Shared guard
adapters use one Node process per event; the under-50-ms target is not measured whole-event
evidence. Identity/banner checks can spawn bounded Git subprocesses (up to 2.5 s each), and the
separate memory bridge below uses Python/network. Call interpreters by absolute path because bare
`bash` on this PC is WSL's.

The deletion guard refuses malformed envelopes that identify a supported execution tool and
unsupported, conflicting or oversized executable source on recognized shell routes. Other malformed
text receives best-effort lexical checking; empty/unclassified benign inputs and ordinary unknown
tools are not blanket-denied. The shared shell wrapper no longer skips guard inspection solely
because the whole payload exceeds 32 MiB. Executable source is bounded at 64,000 characters after
established literal patch bodies are distinguished. Ordinary large file/patch content remains
usable. These are lexical safeguards, not a full shell/code interpreter or proof of human approval.
The compatible executable fields `command`, `script`, `cmd`, `code` and `powershell` use one
selector across deletion and boundary inspection; `shell` is interpreter metadata, not executable
source. Existing nullish snake_case-before-camelCase envelope selection remains unchanged.

| Owner | Scope | Failure contract |
|---|---|---|
| Shared AI guard owner | Protected deletion and recognized Ward provider/publication calls | Explicit violation denies; no assertion or saved grant creates human authority. Unsupported wrappers require native evidence. |
| Supermemory hooks owner | Native `claude-supermemory`, `codex-supermemory`, and Antigravity `supermemory_hook.py` | Automatic `SessionStart` profile injection, per-turn recall, and `Stop` turn capture (one active automatic writer per client), plus hosted Supermemory MCP (`https://mcp.supermemory.ai/mcp`). Keep secret redaction active, exclude credentials/logs, keep PsychSift/Ward Flow/Caring Contacts separate, and preserve credits-only operation. Legacy `lifecycle.py` hooks retired on Claude Code, Codex, and Antigravity; `curated-save-only` stays read-only there and is retired on Grok (hosted Supermemory MCP, 14 Nov 2026). Cursor, the last curated-only client, is not installed on this PC. |
| Hermes setup owner | Effective-home memory/skill/cleanup policies, SOUL adapter, gateway watchdog (scheduled task `Hermes-Always-On-Watchdog` running `C:/Users/joshs/AppData/Local/hermes/pc-control/watchdog/watchdog.ps1`) | Background model review off; the commissioned native `supermemory` provider is the sole automatic writer (`auto_recall` and `auto_capture` on `hermes`), with explicit `supermemory_*` tools under the current memory policy. Other writes retain applicable authority; read-only bridge excludes private paths; credential propagation removed. Running processes require verified activation. |
| Machine-maintenance owner | Turbo | Scheduled task `\TurboCodingAutoBoost` (`Ready`/active, running `C:/Users/joshs/turbo_coding_boost.ps1 -InstantBoost -NonInteractive`). Read-only health/boost report; no process culling, cache rewriting/deletion or dependency replacement. |
| Each project | Git and project hooks | Preserve product gates, actual checkout identity and destination. Essential checks unavailable means block; advisory information can fail open visibly. |

Native Supermemory hooks in Claude Code (`supermemory@supermemory-plugins`), Codex
(`codex-supermemory`), and Antigravity (`C:/Users/joshs/.gemini/config/hooks/supermemory_hook.py`)
handle automatic startup profile recall, prompt recall, and turn-stop capture directly against
Supermemory; guard timing targets do not describe cloud round trips. Legacy `lifecycle.py` hooks are
retired from Claude Code, Codex, and Antigravity so each client has one automatic writer.

Read-only inventory command (never runs a hook or reads a transcript):

```powershell
node C:/Users/joshs/ai-rules/inspect-hooks.mjs
```

---

## Global agent hooks

| Host | Config file | Event | What runs | Owner |
| --- | --- | --- | --- | --- |
| **Claude Code** | `C:/Users/joshs/.claude/settings.json` | `PreToolUse` (`Bash\|PowerShell\|ExitWorktree\|Edit\|Write\|MultiEdit\|NotebookEdit\|Agent\|mcp__.*`) | `run-ward-shell-hook.mjs guard claude` — in-process deletion guard (`protect-ward-flow.mjs`), main/force-push block, Ward Flow merge and Supabase/Railway boundary (`ward-host-hooks.mjs`), plus `mail-guard.mjs`, `memory-guard.mjs`, `browser-secret-guard.mjs`, and `gateway-guard.mjs` | Shared AI (`ai-rules/`) |
| **Claude Code** | `C:/Users/joshs/.claude/settings.json` | `SessionStart`, `UserPromptSubmit`, `PreCompact` | `run-ward-shell-hook.mjs session claude`, `hooks-src/prompt-perfector.mjs claude`, `hooks-src/paperclip-router.mjs claude`, `precompact-capsule.mjs` (dead `shellular-notify.mjs` `Notification` hook removed) | Shared AI (`ai-rules/`) |
| **Codex** | `C:/Users/joshs/.codex/hooks.json` | `PreToolUse` (`Bash\|PowerShell\|exec_command\|apply_patch\|mcp__.*`) | `C:/Users/joshs/.codex/hooks/ward-boundary.mjs` — imports `protect-ward-flow.mjs` + `ward-host-hooks.mjs` (including `Desktop_Commander__interact_with_process` and `Windows-MCP__Shell`) in-process | Shared AI (`ai-rules/`) |
| **Codex** | `C:/Users/joshs/.codex/hooks.json` | `SessionStart`, `UserPromptSubmit` | `run-ward-shell-hook.mjs session codex` — worktree & Ward boundary banner; `hooks-src/paperclip-router.mjs codex` on `UserPromptSubmit` | Shared AI (`ai-rules/`) |
| **Codex** | `C:/Users/joshs/.codex/hooks.json` | `SessionStart`, `UserPromptSubmit`, `PreToolUse` (`^mcp__supermemory__`), `Stop` | Official `codex-supermemory` 1.1.1 (`session-start.js`, `recall.js`, `recall-approve.js`, `flush.js`) + default `supermemory.json` auto-recall/auto-capture + full `supermemory` MCP (`config.toml`). Legacy `lifecycle.py` retired; `curated-save-only` stays `--read-only`. | `codex-supermemory` |
| **Claude Code** | `C:/Users/joshs/.claude/settings.json` (`enabledPlugins`) + plugin `hooks/hooks.json` | `SessionStart`, `UserPromptSubmit`, `PreToolUse` (`mcp__.*supermemory.*`), `Stop` | Official `supermemory@supermemory-plugins` 0.2.0 (`supermemoryai/claude-supermemory`) with `redactSecrets` + hosted `supermemory` MCP proxy. Legacy `lifecycle.py` retired; `curated-save-only` stays `--read-only`. | `claude-supermemory` |
| **Grok CLI** | `C:/Users/joshs/.grok/hooks/supermemory.json` | `SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `Stop` | `C:/Users/joshs/.grok/hooks/supermemory_hook.py` + `shared-guard-adapter.mjs grok` (shell, file writes/edits, MCP); `trusted_folders.toml` excludes `System32` | Shared AI (`ai-rules/`) |
| **Antigravity** | `C:/Users/joshs/.gemini/config/hooks.json` | `SessionStart`, `PreInvocation`, `PreToolUse`, `Stop` | `supermemory_hook.py` (profile/prompt recall, MCP gating with `wispr-flow` read-only `additionalContext` secret caution, fail-open `{}` on `PreToolUse` contention, stop capture) + `shared-guard-adapter.mjs antigravity` (protected deletes, file edits on `guards.json`/`D:/secrets`/`PERMISSIONS.md`, non-Supermemory MCPs, CLI mail/calendar, main/force pushes) + `hooks-src/prompt-perfector.mjs antigravity` + `hooks-src/paperclip-router.mjs antigravity` | Shared AI (`ai-rules/`) |
| **Gemini CLI** | `C:/Users/joshs/.gemini/settings.json` | `BeforeTool` | `shared-guard-adapter.mjs gemini` (`^(?:run_shell_command\|ShellTool\|Bash\|PowerShell\|write_file\|edit_file\|replace\|mcp_.*\|mcp__.*)$`) + `supermemory_hook.py PreToolUse` (`^(?:mcp_.*supermemory.*\|mcp__.*supermemory.*)$`) | Shared AI (`ai-rules/`) |
| **Copilot CLI** | `C:/Users/joshs/.copilot/hooks/safety-guard.json` | `PreToolUse` | `shared-guard-adapter.mjs copilot` (`bash` + `powershell`) | Shared AI (`ai-rules/`) |
| **Cursor** | — | — | Not installed on this PC (no `C:/Users/joshs/.cursor`, checked 17 Nov 2026); its former semgrep-queue hook no longer exists. | — |

| **Codex / Claude Code (not installed)** | — | `PostToolUse` (`mcp__.*1password.*`, `mcp__.*onepassword.*`, `mcp__agentvault__.*`) | `onepassword-redact-hook.mjs` (this repo). Redacts TOTP/OTP, card, bank and passkey fields from 1Password and agentvault results. **Not registered** in `~/.codex/hooks.json` or Claude settings; do not install without Josh's yes. Sample snippet: `hooks-samples/onepassword-redact.hooks.json`. | Shared AI (`ai-rules/`) |

**ESTOP reach (10 Dec 2026 PC audit):** `shared-guard-adapter.mjs` checks ESTOP (`estopDecision`) before anything else in every host mode (`antigravity`, `grok`, `openclaw`, `gemini`, `copilot`, `hermes`), so a host only misses the stop when its own hook registration does not call the adapter for a tool. Register the adapter on `PreToolUse` with matcher `.*` (or no matcher) in Antigravity `hooks.json`, Grok `hooks/supermemory.json` and OpenClaw (`openclaw_local` for the Windows node, `openclaw_hosted` for the Hostinger box); `hooks-samples/shared-guard-all-tools.hooks.json` is the sample. `node scripts/hooks-estop-coverage.mjs` (also run by `scripts/hooks_alignment.py`) checks Antigravity and Grok CLI only, and reports any matcher that is not `.*`; OpenClaw keeps its hook outside a JSON file this script can read, so check it by hand. Callers that are not hooked agents (Paperclip's work hand-out, OpenClaw jobs, schedulers) call `node scripts/estop.mjs check [--json]` (exit 0 clear, 10 stopped, 3 corrupt) so they use the same expiry rules; a Paperclip server that reads the ESTOP file itself and ignores `expires_at` must be changed in its own repo. Tests: `node --test test-estop-expiry.mjs`. Installed `supermemory_hook.py` copies for Antigravity/Gemini CLI (`.gemini/config/hooks`) and Grok CLI (`.grok/hooks`) are covered by `features/supermemory-hook/feature.json`: `sync.sh --check` reports drift and a full `sync.sh` copies the canonical `hooks-src/supermemory_hook.py`.

Subagent model allocation is documented in shared rules; the old `assessModel` hook check was retired on 8 Dec 2026 (RG58) and is now a no-op.

**Retired hooks:**
- `coding-memory-hook.mjs` (`SessionStart`, `Stop`, `PreCompact` in Claude Code and Codex), `recall-hook.mjs` (`PreInvocation` in Antigravity), and legacy `curated-supermemory/runtime/lifecycle.py` (`SessionStart`, `Stop`, `SessionEnd` in Claude Code and Codex; `supermemory-summary-policy` in Antigravity) are retired. Claude Code, Codex, Antigravity, and Hermes each run one active automatic Supermemory writer; Grok (hosted MCP, until its automatic route is confirmed) and Cloud/dot coding sessions make explicit scoped MCP saves under `curated-supermemory-saving.md`.
- `ward-merged-branch-cleanup.mjs` and its test (17 Nov 2026): the merged Ward branch clean-up exception is covered by the narrowed deletion guard (remote deletes pass when the live tip is held elsewhere) and by git reads being allowed. In-progress branch continuity uses Git plus repository task receipts (`docs/task-receipts.md`).
- `trigger-tree@josh-windows-hooks` in `C:/Users/joshs/.codex/config.toml` is disabled (`enabled = false`) so Codex does not spawn Python after every tool call.

Hermes (Windows & Cloud) uses its single native `supermemory` memory-provider plugin (`auto_recall` and `auto_capture` on `hermes`) plus explicit `supermemory_*` tools. Claude Code, Codex, and Antigravity use their single native automatic recall/capture hooks and hosted `supermemory` MCP; never enable a second automatic writer on the same host.

Shared memory status: use `npx codex-supermemory status` (Codex), the Claude `supermemory:status` command / `status.js` (Claude Code), or hosted `supermemory` `who_am_i` / `list_documents`. Accepted sources, processed facts, and fresh-session retrieval are distinct.

---

## Core hook modules (`C:/Users/joshs/ai-rules/`)

- `run-ward-shell-hook.mjs`: CLI entry point for the configured Claude Code/Codex registrations. Its accepted host arguments are `claude` and `codex`; compatible camelCase parsing does not prove a Grok registration. Uses relative imports of the adjacent maintained modules.
- `ward-host-hooks.mjs`: Shared boundary, model/fork-shape and ownership/Ward-context decisions. The CLI exposes `guard`, `protect-ward-flow`, `require-subagent-model`, `session`, `session-start-ownership` and `ward-fold-debt`; there is no `compact` target. Model reminders do not prove actual model execution or spending approval.
- `protect-ward-flow.mjs`: Pure-JS lexical deletion/worktree guard (`protectDecision()`). Since 17 Nov 2026 it protects the named protected roots plus three structural cases (whole checkout, branch with unique commits, discard of uncommitted work); see the top section. For the structural cases it reads the disk (`.git` present?) and runs bounded read-only git queries (`status`, `rev-list`, `clean -n`, one `ls-remote` for remote branch deletes, 5–20 s timeouts) but never runs the payload. Temp folders are exempt from the checkout-root check. It does not inspect every script/interpreter body. Historical micro-timings are not current whole-event measurements.
- `patient_filter.py` / `patient-filter.mjs` (mirrors): the `read` and `store_send` patient filter tiers are driven by the spec in `sensitive-patterns.json`. Since 11 Dec 2026 the `paperclip_write` tier is the one shared write tier (`PATIENT_WRITE_TIER`) for every guarded write, not only Paperclip: Paperclip, memory, Notion, Crosswalk, GitHub, mail and any other MCP write. Reads are not filtered when the tool name starts with a read verb (`get`, `list`, `read`, `search`, `fetch`, `query`, `show`, `inspect`, `status`, `describe`, `view`; the Claude Code/Codex hook also accepts `find` and `health`, the other hosts' adapter also accepts `check`, `whoami` and `resolve`) or the call is a plain HTTP `GET` (Paperclip `call_api`, a Composio proxy) with no code in it. A read whose tool name does not start with one of those verbs, such as the camelCase Paperclip tools (`paperclipGetIssue`, `paperclipListComments`), is treated as a write and filtered like one, so a masked result is possible there. `store_send` is kept only for Colab's stricter boundary. The extra `paperclip_write` name patterns, word stoplist and 200-character distance are defined in code in both `patient-filter.mjs` and `patient_filter.py`, not in the spec, so keep the two in step. A UMRN or MRN number on its own may be written, but one near a likely patient name is masked or refused (reason `paperclip_umrn_and_name`). A name the `read` tier already recognises (a labelled name) is checked at the spec's own distance of 240 characters; the wider name patterns, which are deliberately broad because the tier only guards writes, are checked at 200 characters. Those patterns are: a title or role word such as `Mrs` or `Patient` before a capitalised word, `SURNAME, Given` or `Surname, Given`, a `Surname:`/`Given:`/`Name:` label with a value, a name directly before a DOB, two or more ALL-CAPS words, and two or more capitalised words that are not all hospital, date, document or tool words. Lowercase or single-word names with no title or label can still pass, so this tier narrows the risk and is not a guarantee. Shared synthetic cases live in `fixtures/patient-filter-paperclip-write.json`.
- `cloud_dispatch_labels.py` / `cloud-dispatch-labels.mjs` (mirrors, 12 Dec 2026): the cloud dispatch filters block any plain mention of the `wa_health_label`, `patient_umrn` and `patient_medicare` tripwires. A mention is let through only when it is a rule keeping that material out: an exclusion word (no, never, not, without, exclude, except, avoid, do not) comes at most 8 words before it in the same clause, and the clause carries no data (a run of 4+ digits, an email address, a link, a quote, a sender or subject word, a title and name, or two capitalised words in a row). So "No patient content, WA Health mail or secrets in any report" dispatches, while "WA Health mail is draft-only" and "Summarise WA Health mail" still block. Domain, secret, IHI and patient-filter checks are unchanged, and any error falls back to the strict check. Spec: `sensitive-patterns.json` `cloud_dispatch_labels`; cases: `fixtures/cloud-dispatch-labels-cases.json`. `sync_cloud_fast.py` uses it; `_dispatch-cloud-api.py` and the PC Paperclip dispatch guard live outside this repo and need the same change on the PC (see PR #312's "After merge" steps). `python -B scripts/check-guard-parity.py` (read-only) shows whether the PC checkout is behind `origin/main` and whether installed guard copies differ from it; it also prints the hash of the out-of-repo `_dispatch-cloud-api.py` and Codex `ward-boundary.mjs` so they can be compared by hand.

PowerShell here-string bodies retain conservative lexical inspection. A seemingly harmless output
cmdlet can capture content or feed execution later through variables, script blocks or continued
pipelines; this guard does not infer that dataflow. A here-string piped to Node/Python is executable
source even when it contains inert shell examples, and literal examples can therefore be refused.
Use the established task-owned file/patch workflow: maintain synthetic tests as ordinary reviewed
test files and run their explicit test command. Do not encode, disable or override the guard to retry
rejected inline source. Changing this conservative boundary is an owner policy decision, not a
claimed false-positive fix in this implementation.

Codex's outer `functions.exec` is not parsed or matched as a shell command. On 27 October 2026,
this audit observed a protected-deletion refusal for an authorized inert test submitted through
`functions.exec` -> nested `tools.exec_command`, confirming that route dispatch on this host.
That observation does not prove every nested tool/host. Keep interpreter indirection, other
nested transports, native trust and fresh loading as separate acceptance boundaries. Approval
environment flags remain caller assertions and create no authority.

---

## Scheduled tasks and background services

| Name | Where | What it does |
| --- | --- | --- |
| `Josh AI rules daily check` | Windows Task Scheduler → `C:/Users/joshs/ai-rules/daily-rules-check.ps1` | Runs the daily checks listed in [MAINTENANCE.md](MAINTENANCE.md#checks-upkeep-and-recovery) and appends a summary to `daily-rules-check.log`. |
| `\TurboCodingAutoBoost` | `C:/Users/joshs/turbo_coding_boost.ps1` | Scheduled task (`Ready`/active): runs `C:/Users/joshs/turbo_coding_boost.ps1 -InstantBoost -NonInteractive` as a read-only health/boost report. |
| Repository `.githooks/` | `D:/Repos/PsychSift/.githooks`, `D:/Repos/Ward-Flow/.githooks` | `pre-commit` (staged safety/docs checks) and `pre-push` (`scripts/guard-push.mjs`: destination, auto-merge ownership, format, and static gate). |
