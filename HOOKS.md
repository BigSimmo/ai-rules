# Hooks — current state (8 Nov 2026 overhaul)

What the shared hooks block now, and nothing else (proved by `node test-overhaul-guards.mjs`):
- **Every repo:** a real push command that targets main/master or forces (`--force`, `--force-with-lease`, `+ref`). Feature-branch pushes and `gh pr create` pass.
- **Ward Flow only:** the stricter literal-target publication check and its provider-read gates.
- **Deletion guard:** deleting or moving `ai-rules`, `Backups`, the Claude memory store, BasicMemory, named Ward Flow paths, raw deletion of worktree folders, and forced worktree removal. Plain `git worktree remove`/`prune` pass. Override for an approved deletion: start the command with `CLAUDE_ALLOW_PROTECTED_DELETE=1`.
- **Merged-branch clean-up exception (10 Nov 2026, Josh):** in Claude sessions, a request made only of `git fetch origin …`, `git ls-remote origin refs/heads/<b>` and `git push origin --delete <b>` passes both guards when every origin URL is BigSimmo/Ward-Flow, no branch is main/master/live/HEAD, and each branch's live remote tip is an ancestor of `origin/main` (`ward-merged-branch-cleanup.mjs`; proved by `node test-ward-merged-branch-cleanup.mjs`). Anything else falls through unchanged.
- **Retired:** the Agent "explicit model" hook (Claude and Codex), bare-word "ward"/"care plan" matches, the repo-wide literal-target publication rule.
- These hooks run only in **Claude Code and Codex**. Gemini, Cursor and Grok rely on the written rules.

**Stage 1 changes (14 Nov 2026, lanes D and F):** the Claude guard now fails closed: a crash in the guard or its deletion module refuses the call (JSON deny, exit 2) instead of letting it through; the Codex boundary hook is unchanged. Protected names now match from a whole-name edge ("reward-flow" no longer matches "ward-flow"). `D:/secrets`, `D:/Backups` and `D:/Ward Flow` are protected deletion targets (the last two added under Josh's standing yes). The dead `development-system` entry was dropped from the pre-filter. Tests: `node test-lane-d-hook-fixes.mjs` and `node test-lane-f-protected-targets.mjs`. Gemini CLI has no hooks and Antigravity keeps its single `supermemory_hook.py` writer; their memory routes are unchanged by Stage 1. The rules watch (`check-rules-freshness.py`) also covers `claude-operating-reference.md` and the Hermes and cloud-mirror `AGENTS.md` and `SOUL.md` files.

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

Expired cloud-access task admission (task 01a1aa21, 5 November 2026) moved to `README-history.md`.



**In short:** three kinds of hook run around Josh's coding tools. (1) A fast safety guard before
shell, patch and MCP calls in Claude Code and Codex: it refuses deleting protected work, crossing
the Ward Flow/PsychSift boundary, publishing without an explicit repository target, and risky
Supabase calls. (2) A session-start banner showing which worktree and product you are in, and a
reminder to name a subagent's model. (3) Native Supermemory automatic recall and capture hooks in
Claude Code (`claude-supermemory`), Codex (`codex-supermemory`), and Antigravity
(`C:/Users/joshs/.gemini/config/hooks/supermemory_hook.py`), with legacy `lifecycle.py`
curated-bridge hooks retired so each client has one active automatic writer. Measured on 31 October
2026, the safety guard adds about 0.15 s per command in Claude Code and 0.4 to 0.5 s in Codex. Most
of Codex's extra time (about 0.28 s) is PowerShell 7 starting up: on Windows, Codex always runs hook
commands through PowerShell and has no setting to change that (openai/codex issue #49716), so it
can't be trimmed from our side. To see what is registered without running anything:
`node C:/Users/joshs/ai-rules/inspect-hooks.mjs`.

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
| Supermemory hooks owner | Native `claude-supermemory`, `codex-supermemory`, and Antigravity `supermemory_hook.py` | Automatic `SessionStart` profile injection, per-turn recall, and `Stop` turn capture (one active automatic writer per client), plus hosted Supermemory MCP (`https://mcp.supermemory.ai/mcp`). Keep secret redaction active, exclude PHI/credentials/logs, keep PsychSift/Ward Flow/Caring Contacts separate, and preserve credits-only operation. Legacy `lifecycle.py` hooks retired on Claude Code, Codex, and Antigravity; `curated-save-only` stays read-only there and active only for curated-only hosts (Cursor, Grok). |
| Platform adapter owner | Cursor security-scan queue | Workspace/conversation scoped. Failure, missing trusted local rules or new concurrent edits remain pending; never claim a scan pass. |
| Hermes setup owner | Effective-home memory/skill/cleanup policies, SOUL adapter, gateway watchdog (scheduled task `Hermes-Always-On-Watchdog` running `%LOCALAPPDATA%\hermes\pc-bridge\watchdog.ps1`) | Background model review off; its existing summary-only memory provider remains the sole automatic writer under standing curated-content authority. The model-facing adapter is recall/status only. Other writes require applicable approval; read-only bridge excludes private paths; credential propagation removed. Running processes require verified activation. |
| Machine-maintenance owner | Turbo | Read-only entrypoint; former scheduled intervention disabled. No process culling, cache rewriting/deletion or dependency replacement. |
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
| **Claude Code** | `C:/Users/joshs/.claude/settings.json` | `PreToolUse` (`Bash\|PowerShell\|ExitWorktree\|mcp__.*`) | `run-ward-shell-hook.mjs guard claude` — in-process deletion guard (`protect-ward-flow.mjs`), Ward Flow boundary, explicit publication target check, Supabase guard | Shared AI (`ai-rules/`) |
| **Claude Code** | `C:/Users/joshs/.claude/settings.json` | `SessionStart` | `run-ward-shell-hook.mjs session claude` — injects worktree ownership and Ward Flow vs. Database boundary banner | Shared AI (`ai-rules/`) |
| **Claude Code** | `C:/Users/joshs/.claude/settings.json` | `Notification` | `C:/Users/joshs/.shellular/hooks/shellular-notify.mjs claude-code` | Shellular |
| **Codex** | `C:/Users/joshs/.codex/hooks.json` | `PreToolUse` (`Bash\|PowerShell\|exec_command\|apply_patch\|mcp__.*`) | `C:/Users/joshs/.codex/hooks/ward-boundary.mjs` — imports `protect-ward-flow.mjs` + `ward-host-hooks.mjs` in-process | Shared AI (`ai-rules/`) |
| **Codex** | `C:/Users/joshs/.codex/hooks.json` | `SessionStart` | `run-ward-shell-hook.mjs session codex` — worktree & Ward boundary banner | Shared AI (`ai-rules/`) |
| **Codex** | `C:/Users/joshs/.codex/hooks.json` | `SessionStart`, `UserPromptSubmit`, `PreToolUse` (`^mcp__supermemory__`), `Stop` | Official `codex-supermemory` 1.1.1 (`session-start.js`, `recall.js`, `recall-approve.js`, `flush.js`) + default `supermemory.json` auto-recall/auto-capture + full `supermemory` MCP (`config.toml`). Legacy `lifecycle.py` retired; `curated-save-only` stays `--read-only`. | `codex-supermemory` |
| **Claude Code** | `C:/Users/joshs/.claude/settings.json` (`enabledPlugins`) + plugin `hooks/hooks.json` | `SessionStart`, `UserPromptSubmit`, `PreToolUse` (`mcp__.*supermemory.*`), `Stop` | Official `supermemory@supermemory-plugins` 0.2.0 (`supermemoryai/claude-supermemory`) with `redactSecrets` + hosted `supermemory` MCP proxy. Legacy `lifecycle.py` retired; `curated-save-only` stays `--read-only`. | `claude-supermemory` |
| **Grok CLI** | `C:/Users/joshs/.grok/config.toml` | *(none verified)* | Not configured for Supermemory hooks: `config.toml` has no `[compat.claude]` section (only `[compat.cursor] hooks = false`), and no Grok lifecycle events have been recorded. Memory route (14 Nov 2026 decision): Supermemory with the hosted MCP, treated as automatic recall and capture only once confirmed working; until then Grok follows the Cursor curated-save lines (`curated-save-only`, one save at task end). Earlier note: sign-in was pending on 26 Oct 2026. | Shared AI (`ai-rules/`) |
| **Antigravity** | `C:/Users/joshs/.gemini/config/hooks.json` | `SessionStart`, `PreInvocation`, `Stop` | Named `supermemory` hook running `C:/Users/joshs/.gemini/config/hooks/supermemory_hook.py`: profile recall, deduplicated prompt auto-recall, and incremental transcript capture with secret redaction and PHI/credentials/logs exclusion, plus hosted `supermemory` MCP (`https://mcp.supermemory.ai/mcp`). Legacy `supermemory-summary-policy` (`lifecycle.py`) and `recall-hook.mjs` retired; `curated-save-only` stays `--read-only`. | Shared AI (`ai-rules/`) |
| **Gemini CLI** | `C:/Users/joshs/.gemini/settings.json` | *(none)* | Separate from Antigravity; no hooks registered. | User config |
| **Cursor** | `C:/Users/joshs/.cursor/hooks.json` | `afterFileEdit`, `stop` | `C:/Users/joshs/.cursor/scripts/hooks/semgrep-queue.mjs` — `afterFileEdit` queues edited files; `stop` reports a deduplicated pending notice. Scanning remains an explicit local command. No Supermemory lifecycle hook: Cursor calls `save_curated_memory` once at task end. The stock `cursor-supermemory` plugin was removed on 26 Oct 2026 (moved to `.cursor/plugins-disabled-20261026/`). | Cursor adapter |

Subagent model allocation is guidance in the shared rules. The current Codex and Claude Code PreToolUse configurations do not register a model-selection hook; the helper remains available for explicit checks.

**Retired hooks:**
- `coding-memory-hook.mjs` (`SessionStart`, `Stop`, `PreCompact` in Claude Code and Codex), `recall-hook.mjs` (`PreInvocation` in Antigravity), and legacy `curated-supermemory/runtime/lifecycle.py` (`SessionStart`, `Stop`, `SessionEnd` in Claude Code and Codex; `supermemory-summary-policy` in Antigravity) are retired. Claude Code, Codex, Antigravity, and Hermes each run one active automatic Supermemory writer; Cursor, Grok, and Cloud/dot coding sessions retain curated-only or explicit scoped MCP saves under `curated-supermemory-saving.md`. In-progress branch continuity uses Git plus repository task receipts (`docs/task-receipts.md`).
- `trigger-tree@josh-windows-hooks` in `C:/Users/joshs/.codex/config.toml` is disabled (`enabled = false`) so Codex does not spawn Python after every tool call.

Hermes (Windows & Cloud) uses its single native `supermemory` memory-provider plugin (`auto_recall` and `auto_capture` on `hermes`) plus explicit `supermemory_*` tools. Claude Code, Codex, and Antigravity use their single native automatic recall/capture hooks and hosted `supermemory` MCP; never enable a second automatic writer on the same host.

Shared memory status: use `npx codex-supermemory status` (Codex), the Claude `supermemory:status` command / `status.js` (Claude Code), hosted `supermemory` `who_am_i` / `list_documents`, or `curated-save-only` `memory_status` for curated-only clients. Accepted sources, processed facts, and fresh-session retrieval are distinct.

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
