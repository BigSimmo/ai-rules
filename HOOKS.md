# Hooks — current state (8 Nov 2026 overhaul)

What the shared hooks block now, and nothing else (proved by `node test-overhaul-guards.mjs`):
- **Every repo:** a real push command that targets main/master or forces (`--force`, `--force-with-lease`, `+ref`). Feature-branch pushes and `gh pr create` pass.
- **Ward Flow only:** the stricter literal-target publication check and its provider-read gates.
- **Deletion guard:** deleting or moving `ai-rules`, `Backups`, the Claude memory store, BasicMemory, named Ward Flow paths, raw deletion of worktree folders, and forced worktree removal. Plain `git worktree remove`/`prune` pass. Override for an approved deletion: start the command with `CLAUDE_ALLOW_PROTECTED_DELETE=1`.
- **Merged-branch clean-up exception (10 Nov 2026, Josh):** in Claude sessions, a request made only of `git fetch origin …`, `git ls-remote origin refs/heads/<b>` and `git push origin --delete <b>` passes both guards when every origin URL is BigSimmo/Ward-Flow, no branch is main/master/live/HEAD, and each branch's live remote tip is an ancestor of `origin/main` (`ward-merged-branch-cleanup.mjs`; proved by `node test-ward-merged-branch-cleanup.mjs`). Anything else falls through unchanged.
- **Retired:** the Agent "explicit model" hook (Claude and Codex), bare-word "ward"/"care plan" matches, the repo-wide literal-target publication rule.
- These hooks run only in **Claude Code and Codex**. Gemini, Cursor, Grok and OpenCode rely on the written rules.

The text below is the earlier design record, kept for history; where it conflicts with this section, this section wins.

# Hooks and background tasks

## Narrow Ward Git-read registration (5 November 2026)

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

### Current cloud-access task admission

Josh separately authorised the Ward Flow access repair in local task
`01a1aa21-0f65-7400-9ebe-e7f225efc1a0`. The `cloud-access-01a1aa21`
receipt kind binds both actor and subject to that primary session and the exact
`D:/Repos/Ward-Flow` checkout. It reuses the same origin, native placement,
four-hour expiry, atomic registration and zero additional-spend checks. It is
operator attestation of the observed approval, not native human-authentication proof.

Its command allowlist contains only the exact version/help, GitHub identity and
Ward Flow repository metadata, origin HEAD read, Railway identity/project-list
and supported Railway login spellings declared in `CURRENT_COMMANDS`.
Appended flags, commands, selector overrides, alternate repositories and token
injection are refused. Login syntax must be checked in the installed CLI help;
the operator verifies the intended account after login before project selection.
No token or credential value belongs in a receipt.

Current-kind receipts also require explicit `allowedMcpOperations`; an empty
list grants no connector calls. Only `railway.whoami` and
`railway.list_projects` are recognised, bound to the existing profile named
Railway and its exact link ID. Listing returns account-level project metadata;
no project-scoped action, variables, secrets, deployment, publication, resource,
billing or scheduled workload is admitted. Subsequent resource reads need their
own exact scope after discovery. The old fetch-only receipt schema is unchanged.

`test_cloud_access.py` and `test_boundary_bridge.mjs` verify the new allow/deny
matrix alongside the unchanged fetch tests. The bridge uses the actual adapter
and decision code with offline native/repository/store/clock fixtures; this does
not prove installed native dispatch. Revoke this task's receipt when finished;
other task receipts remain intact.

**In short:** three kinds of hook run around Josh's coding tools. (1) A fast safety guard before
shell, patch and MCP calls in Claude Code and Codex: it refuses deleting protected work, crossing
the Ward Flow/PsychSift boundary, publishing without an explicit repository target, and risky
Supabase calls. (2) A session-start banner showing which worktree and product you are in, and a
reminder to name a subagent's model. (3) The Supermemory bridge, which recalls once at session
start and saves one eligible curated note at the end, or up to five separate notes for the
approved long-conversation digest. Measured on 31 October 2026, the guard adds
about 0.15 s per command in Claude Code and 0.4 to 0.5 s in Codex. Most of Codex's extra time (about
0.28 s) is PowerShell 7 starting up: on Windows, Codex always runs hook commands through PowerShell and
has no setting to change that (openai/codex issue #49716), so it can't be trimmed from our side. Nothing here reads transcripts. To see
what is registered without running anything: `node C:/Users/joshs/ai-rules/inspect-hooks.mjs`.

Details for maintainers follow. Everything that runs around Josh's coding tools on this machine. The rule they follow is in
`global-rules.md` section 4 ("Design and maintain hooks"): keep each purpose narrow, test allowed,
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
| Curated Supermemory owner | Commissioned Windows adapter locally; actually exposed official authenticated MCP in dot/cloud | One bounded scoped session recall and one eligible durable task-end fact, or the approved digest of up to five separate facts after a long conversation. Follow the single existing automatic writer; no transcript capture, alternate writer or unverified cloud route. Preserve privacy, combined retention, ledger, size, duplicate and no-uncertain-retry bounds under the canonical policy; credits are the only spending limit. |
| Platform adapter owner | Cursor security-scan queue | Workspace/conversation scoped. Failure, missing trusted local rules or new concurrent edits remain pending; never claim a scan pass. |
| Hermes setup owner | Effective-home memory/skill/cleanup policies, SOUL adapter, watchdog, PC bridge | Background model review off; its existing summary-only memory provider remains the sole automatic writer under standing curated-content authority. The model-facing adapter is recall/status only. Other writes require applicable approval; read-only bridge excludes private paths; credential propagation removed. Running processes require verified activation. |
| Machine-maintenance owner | Turbo | Read-only entrypoint; former scheduled intervention disabled. No process culling, cache rewriting/deletion or dependency replacement. |
| Each project | Git and project hooks | Preserve product gates, actual checkout identity and destination. Essential checks unavailable means block; advisory information can fail open visibly. |

The separately commissioned Supermemory lifecycle bridge uses the existing Python adapter,
with bounded network operations under the shared ledger. It runs only at summary lifecycle
events; guard timing targets do not describe its cloud round trip. It never reads transcripts.

Read-only inventory command (never runs a hook or reads a transcript):

```powershell
node C:/Users/joshs/ai-rules/inspect-hooks.mjs
```

---

## Global agent hooks

| Host | Config file | Event | What runs | Owner |
| --- | --- | --- | --- | --- |
| **Claude Code** | `C:/Users/joshs/.claude/settings.json` | `PreToolUse` (`Bash\|PowerShell\|ExitWorktree\|mcp__.*`) | `run-ward-shell-hook.mjs guard claude` — in-process deletion guard (`protect-ward-flow.mjs`), Ward Flow boundary, explicit publication target check, Supabase guard | Shared AI (`ai-rules/`) |
| **Claude Code** | `C:/Users/joshs/.claude/settings.json` | `PreToolUse` (`Agent`) | `run-ward-shell-hook.mjs require-subagent-model claude` — requires a nonempty explicit `model`, unless the existing permitted-inheritance assertion is used; suitability, cost and review floors remain governing-policy decisions | Shared AI (`ai-rules/`) |
| **Claude Code** | `C:/Users/joshs/.claude/settings.json` | `SessionStart` | `run-ward-shell-hook.mjs session claude` — injects worktree ownership and Ward Flow vs. Database boundary banner | Shared AI (`ai-rules/`) |
| **Claude Code** | `C:/Users/joshs/.claude/settings.json` | `Notification` | `C:/Users/joshs/.shellular/hooks/shellular-notify.mjs claude-code` | Shellular |
| **Codex** | `C:/Users/joshs/.codex/hooks.json` | `PreToolUse` (`Bash\|PowerShell\|exec_command\|apply_patch\|mcp__.*`) | `C:/Users/joshs/.codex/hooks/ward-boundary.mjs` — imports `protect-ward-flow.mjs` + `ward-host-hooks.mjs` in-process | Shared AI (`ai-rules/`) |
| **Codex** | `C:/Users/joshs/.codex/hooks.json` | `PreToolUse` (`Agent\|spawn_agent`) | `run-ward-shell-hook.mjs require-subagent-model` — subagent model routing reminder (`gpt-6.1-sol` default, `gpt-6-astra` narrow exception) | Shared AI (`ai-rules/`) |
| **Codex** | `C:/Users/joshs/.codex/hooks.json` | `SessionStart` | `run-ward-shell-hook.mjs session codex` — worktree & Ward boundary banner | Shared AI (`ai-rules/`) |
| **Codex / Claude Code** | `C:/Users/joshs/.codex/hooks.json`; `C:/Users/joshs/.claude/settings.json` | `SessionStart`, `Stop`, `SessionEnd` | Existing adapter `runtime/lifecycle.py`: injects summary policy; submits only a curated `<supermemory-note>`; missing curation does not force an extra model turn. Explicit skip supported. Exact duplicate and shared budget checks precede upload. | Shared AI memory adapter |
| **Grok CLI** | `C:/Users/joshs/.grok/config.toml` | *(none verified)* | Not configured for Supermemory hooks: `config.toml` has no `[compat.claude]` section (only `[compat.cursor] hooks = false`), and no Grok lifecycle events have been recorded. Grok uses the `curated-save-only` MCP tool once at task end. Sign-in still pending (26 Oct 2026). | Shared AI (`ai-rules/`) |
| **Antigravity** | `C:/Users/joshs/.gemini/config/hooks.json` | Startup policy injection | Named `supermemory-summary-policy` hook. Documented Stop payload has no final response; proactive summary-tool use remains best-effort. Retired `recall-hook.mjs` is not restored. | Shared AI (`ai-rules/`) |
| **Gemini CLI** | `C:/Users/joshs/.gemini/settings.json` | *(none)* | Separate from Antigravity; no hooks registered. The direct `supermemory` MCP (`mcp.supermemory.ai`) and its Antigravity permission grants were removed on 26 Oct 2026; only `curated-save-only` remains | User config |
| **Cursor** | `C:/Users/joshs/.cursor/hooks.json` | `afterFileEdit`, `stop` | `C:/Users/joshs/.cursor/scripts/hooks/semgrep-queue.mjs` — `afterFileEdit` queues edited files; `stop` reports a deduplicated pending notice. Scanning remains an explicit local command. No Supermemory lifecycle hook: Cursor calls `save_curated_memory` once at task end. The stock `cursor-supermemory` plugin was removed on 26 Oct 2026 (moved to `.cursor/plugins-disabled-20261026/`). | Cursor adapter |

**Retired hooks (26 Oct 2026):**
- `coding-memory-hook.mjs` (`SessionStart`, `Stop`, `PreCompact` in Claude Code and Codex) and `recall-hook.mjs` (`PreInvocation` in Antigravity) are retired; Windows continuity uses the commissioned `curated-save-only` adapter through its approved lifecycle bridge or existing summary-only provider, with no stock transcript-capture plugin or alternate local save route. Dot/cloud uses the actually exposed official authenticated Supermemory MCP under the canonical policy. In-progress branch continuity uses Git plus repository task receipts (`docs/task-receipts.md`).
- `trigger-tree@josh-windows-hooks` in `C:/Users/joshs/.codex/config.toml` is disabled (`enabled = false`) so Codex does not spawn Python after every tool call.

Hermes uses one existing memory-provider plugin rather than these shell hooks. Its summary-only
provider handles `prefetch`, `sync_turn`, `on_session_end` and `shutdown`; it discards raw user
text/messages and queues only an agent-curated note. Native CLI reports this provider available.
Live model/save/recall acceptance remains separate from provider registration and callback tests. Hermes's selected automatic writer is its existing summary-only memory provider; its model-facing adapter exposes recall/status only, with no second automatic writer. Codex and Claude Code use their installed lifecycle bridge and never also save the same fact manually. Other clients follow the canonical host-specific route.

Shared memory status: use the adapter's `memory_status` tool. It reports metadata-only last
successful save/recall, blocked reasons and the shared reservations. Accepted sources, processed
facts and fresh-session retrieval are distinct. As checked 26 Oct 2026, native Codex and Claude
Code passed automatic Stop capture and fresh recall; GUI clients and remote hosts were not proved.

---

## Core hook modules (`C:/Users/joshs/ai-rules/`)

- `run-ward-shell-hook.mjs`: CLI entry point for the configured Claude Code/Codex registrations. Its accepted host arguments are `claude` and `codex`; compatible camelCase parsing does not prove a Grok registration. Uses relative imports of the adjacent maintained modules.
- `ward-host-hooks.mjs`: Shared boundary, model/fork-shape and ownership/Ward-context decisions. The CLI exposes `guard`, `protect-ward-flow`, `require-subagent-model`, `session`, `session-start-ownership` and `ward-fold-debt`; there is no `compact` target. Model reminders do not prove actual model execution or spending approval.
- `protect-ward-flow.mjs`: Pure-JS lexical deletion/worktree guard (`protectDecision()`). Protects the names/paths listed in its maintained patterns, including worktrees, Ward names, Care Plan/history names, outstanding issues, the master, selected memory and backup paths. It does not protect every Dev Drive/Temp path or inspect every script/interpreter body. Historical micro-timings are not current whole-event measurements.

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
| `Josh AI rules daily check` | Windows Task Scheduler → `C:/Users/joshs/ai-rules/daily-rules-check.ps1` | Runs `check-rules-freshness.py` once daily (read-only) and appends one summary line to `daily-rules-check.log`. |
| `turbo_coding_boost.ps1` | `C:/Users/joshs/turbo_coding_boost.ps1` | Manual read-only health report (former scheduled task disabled). |
| Repository `.githooks/` | `D:/Repos/PsychSift/.githooks`, `D:/Repos/Ward-Flow/.githooks` | `pre-commit` (staged safety/docs checks) and `pre-push` (`scripts/guard-push.mjs`: destination, auto-merge ownership, format, and static gate). |
