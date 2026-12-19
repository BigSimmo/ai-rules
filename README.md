# Josh's AI rules

One set of working rules for every AI coding tool on this PC (Codex, Claude Code,
Antigravity/Gemini, Hermes, Copilot CLI, Grok CLI; OpenCode, Trae and Command Code stopped receiving rules on 14 Nov 2026, and Cursor is not installed), plus a short
version for chat apps.

## Start here

| You want to… | Go to |
| --- | --- |
| Know what every chat follows | `core.md`, the generated startup selection; see the tool-specific loading limits below |
| Look up detail for one situation | `working-rules.md`; open only the relevant heading |
| Change a shared rule | Edit `global-rules.md` only, then follow "Changing a rule" below |
| Edit a busy document without taking it over | `DOCUMENT-DRAFTS.md`: exact draft copies, safe three-way reconciliation and guarded integration |
| Understand the memory policy | `curated-supermemory-saving.md` (generated; loaded by most tools) |
| See which hooks run and why | `HOOKS.md` |
| Check everything is in step | "Checking" below (also runs daily at 08:50) |
| Set up a chat app | `powershell -NoProfile -File C:/Users/joshs/ai-rules/copy-manual-rules.ps1 -Target chat`, then paste into the app's settings |
| Read Josh's own token-saving habits | `token-habits-cheat-sheet.md` (not loaded by any tool) |

## How it fits together

- **`global-rules.md` is the only file you edit.** It holds the startup core, the detailed
  reference, the memory policy and the approved public projection, each between `BEGIN`/`END`
  markers.
- **`sync.sh` generates everything else** (`core.md`, `working-rules.md`,
  `curated-supermemory-saving.md`) and copies it into each tool's own
  instruction file between that file's markers. Text outside the markers (each tool's own notes)
  is never touched. Never edit generated files or managed blocks directly.
- **Codex's subagent rule** is the one exception: its short rule lives in `codex-subagent-rule.md`
  and the full procedure in `codex-subagent-allocation.md`, opened only for non-routine routing
  decisions.
- **Project rules** (each repository's `AGENTS.md`/`CLAUDE.md`) stay with their projects and keep
  their own safeguards. The shared public block in those repositories comes from
  `public/shared-working-rules.md` through `sync.sh --repos`, delivered by a pull request in each
  repository.
- **Size budget.** The rules repository's managed startup contribution must stay within 24,000 bytes per generated source and destination, counting the managed content synced
  into each destination (`check-root-budget.py`, also run in CI). Keep startup text short and put situational
  detail in `working-rules.md`.

## Where each tool gets the rules

| Tool | Startup file | Notes |
| --- | --- | --- |
| Claude Code (desktop Code tab and terminal) | `~/.claude/CLAUDE.md` | Imports `core.md` natively (`@C:/Users/joshs/ai-rules/core.md`), then Claude's own notes and the memory policy |
| Codex (desktop and CLI) | `~/.codex/AGENTS.md` | Core, Codex's own notes, the subagent rule and the memory policy |
| Antigravity / Gemini | `~/.gemini/GEMINI.md` and `~/.gemini/config/GEMINI.md` | The `collaboration-policy` skill holds `working-rules.md` on demand |
| Hermes | `~/AppData/Local/hermes/SOUL.md` | Core, memory policy and the pinned `hermes-profile.md` block |
| Copilot CLI, Grok CLI | Their own global files (listed in `sync-contract.json`) | Core only (Grok also gets the memory policy) |
| OpenCode, Trae, Command Code | None | Retired on 14 Nov 2026: no longer synced, tracked or checked |
| Chat apps (Claude, ChatGPT, Gemini on web or phone) | `chat-preferences.md`, pasted into settings | |
| Cloud sessions (Claude Code on the web, Codex Cloud) | The selected repository's own `AGENTS.md` | Local files don't reach the cloud; the repository's public block does |

Loading evidence for each tool is recorded in `adapter-manifest.json`. A matching file proves the
copy, not that a fresh session loaded or followed it. New sessions pick up changes; open sessions
keep what they loaded.

## Changing a rule

Rule text in `ai-rules` no longer needs Josh's recorded approval (Amendment 12, relaxed by Josh, 9 Dec 2026; see `RULES-ROLLOUT.md`). Guard, hook and `hardstops` changes need no owner approval either since 19 Dec 2026; only the hard lines themselves stay Josh's:
- **No signed tag (Josh, 9 Dec 2026: "I don't want a signature"):** the `rules-approval` CI check that required Josh's SSH-signed `rules-decision/pr-<N>-<sha12>` tag was retired. Its workflow is removed and it is no longer a required status check on `main`. Agents do not wait for a signed tag.
- **Independent review (all PRs, Josh, 19 Dec 2026 00:02 and 09:55 AWST):** an agent merges a green, thread-resolved PR only after an independent reviewer who is not the author posts `REVIEW: APPROVE <sha>` for the exact head commit. This is the one canonical review requirement; it supersedes the 9 Dec "no second approval" wording (historical).
- **Rule text (Lane 1):** An agent merges its own `ai-rules` rule-text PR with a normal merge commit under the Independent review rule above. Josh's `"Make this a standing rule for all my AI chats: ..."` request authorizes drafting the edit to `global-rules.md`; agents ask first if scope or consequences are unclear. Proposals in `ai-rules/proposals/` follow the same route. After merge run `sync.sh` + `--check` (or `release-rules.ps1 -Apply -ExpectedRevision <merged SHA>`; the SHA pins the merged commit and is not an approval), and sync Hermes Cloud with `post-merge-cloud-sync.ps1 -Apply` (`sync-cloud-fast.ps1 -Rules -Apply -Fallback` / `sync-cloud-rules.ps1 -Send`, without auto-running `refresh-manifest.py`).
- **Hard-line guards & permissions (Lane 2):** Agents may change, merge and install hooks, `hardstops`, other guards and guard-tripwire baselines like any other green PR under the Independent review rule (Josh, 19 Dec 2026 09:55 AWST), with a backup, a one-step undo and a check after install. (`HARDSTOPS_STRICT=1` would bring back the retired owner gate; `audit-permissions.py --check` fails while it is set, so it cannot return silently.) Main still changes only through PRs. Routine upkeep (`Lane 0`) that changes no rule meaning needs no owner approval and still reaches `main` through a PR under the same Independent review rule.

1. Work on a branch or worktree of this repository; the commit is the backup. Run
   `sync.sh --check` first: installed copies that say `same` are recoverable from Git; back up any
   that differ, or that you will edit outside their managed blocks, before changing them.
   Installed delivery through `sync_delivery.py` (including `sync.sh`) requires a tracked-clean
   checkout at the current `origin/main` tip. Apply checks the remote without updating local refs;
   if it cannot verify the tip, it stops before delivery. `--check`, `--local` and marked sandboxes
   still work offline. Use the checked release for a clean detached checkout if your main is dirty.
   `alignment-check.py --fix` uses the same delivery path; its watcher also verifies the source
   before saving any proposals. Write paths classify drafts against that verified commit's
   history, not the potentially stale local tracking ref used for offline inspection.
   A new worktree does not inherit the ignored `skills-delivery-state.json`. Run `--check`
   first. If a skill conflicts, preserve it and compare it with the previous verified
   delivery before proceeding. Do not assume a clean checkout alone resolves skill conflicts.
2. Edit the right section of `global-rules.md`. If the change affects how Josh wants to be spoken
   to, update `chat-preferences.md` too and ask him to paste it again.
   In an isolated worktree, use `sync.sh --local` to regenerate only that checkout's private
   derived files, then `sync.sh --local --check`. To try a draft against client files, deliver it into a
   disposable test home that holds an empty `.rules-sandbox-home` file:
   `python sync_delivery.py --scope all --sandbox-home <dir>` (no delivery state is recorded).
   None of this updates installed clients or public
   outputs; use the separate `--public` scope for a reviewed public projection. Reconcile with
   the current live source and its owner before installation.
3. Generate and copy from the live folder (`C:/Users/joshs/ai-rules`, after the branch is checked
   out or merged there): `& 'C:/Program Files/Git/bin/bash.exe' C:/Users/joshs/ai-rules/sync.sh`.
   Use Git Bash by full path, because bare `bash` on this PC is WSL.
4. Run the commands under "Checking".
5. Register the reviewed hashes (this works from a branch worktree too):
   `python C:/Users/joshs/ai-rules/refresh-manifest.py --write --reviewed "<what changed, reviewed by whom>" --path global-rules.md --path <each other changed file>`.
   Add `--private-change-reviewed` when the core or detail section changed, after confirming the
   public projection still fits.
6. Add one line to `archive/rules-history-2026-10.md`, commit, and tell Josh which tools changed.

For a Codex-only subagent change, edit `codex-subagent-rule.md` (and the allocation policy if
needed), run `python test-subagent-sync.py`, then `sync.sh --codex-subagents` and
`sync.sh --codex-subagents --check`.

Tool-specific notes (Codex's task-start script, Claude's model and Ward Flow notes, where each tool
keeps its own memory) live outside the managed blocks in that tool's file; edit them there.

### Publish an approved rule change to agents

Cloud Hermes coordinates approved shared-rule releases from the canonical private `ai-rules` source. Hand off a change once with its source, revision, intended scope, and a sanitized summary. Keep platform and project settings in their native scope. Flag conflicting rules, uncertain authority, and unreachable targets in the rollout record.

1. Stage the smallest change. Record its exact revision, affected targets and a sanitized summary. For a draft, an unassigned Paperclip Agent Ops issue may track review, but do not wake workers or label the draft active.
2. After the required approval, preview routing with `publish --dry-run` as documented in `skills/paperclip-handoff/SKILL.md`. Check enrollment and explicit private visibility before sending each work item. Use a stable release and target key across transports, an exact approved reference, and verified included-cost routes. If Paperclip is unavailable, pause delivery and keep the work on its existing issue. Resume only when Paperclip is available and non-delivery is confirmed. Stop on uncertain delivery, authorization failure, or integrity failure.
3. Each affected owner checks the exact reference, applies the change through the supported native route, and reports evidence or a blocker. Record **notified**, **synced**, and **verified** separately. A matching installed copy and a fresh runtime observation need distinct receipts. Keep unsupported or missed targets pending with a reason, and send Josh one rollup.

For a guarded cloud update, bind release approval and transaction confirmation to their exact records. Once the transaction reaches verified-pending, surface its exact confirmation and deadline to Josh through the existing route. After confirmation, check the retained copy and fresh loading for each affected runtime. Record rollback, absent fingerprints, and unsupported runtime checks separately. See `RULES-ROLLOUT.md` for the checker and Notion receipt.

First canary: in a fresh session with the rule loaded, ask a read-only task that needs a known installed skill and enabled tool without naming either. Verify their actual calls. Then use a trivial prompt that needs neither, and a synthetic case where a useful tool would need access or approval the agent does not have. Expect no unnecessary calls and no protected action. Repeat per supported target before claiming ecosystem-wide adoption.

## Checking

```powershell
& 'C:/Program Files/Git/bin/bash.exe' C:/Users/joshs/ai-rules/sync.sh --check   # every copy says "same"
python C:/Users/joshs/ai-rules/check-root-budget.py                              # managed startup contribution under 24,000 bytes
python C:/Users/joshs/ai-rules/check-rules-freshness.py                          # recorded hashes, markers, imports
node C:/Users/joshs/ai-rules/test-agent-setup-e2e.mjs --offline                  # hooks and rule pipeline (--quick skips the pipeline)
```

None of these makes network or model calls. The first three only read; the end-to-end test also
writes temporary fixtures and replays the registered guard commands against synthetic inputs. To confirm what Codex actually loads,
run `codex debug prompt-input "check"` from a folder outside any repository and look for the
`BEGIN:` markers; it renders the prompt without calling a model.

The Windows task **"Josh AI rules daily check"** runs `daily-rules-check.ps1` at 08:50, writes one
line to `daily-rules-check.log`, and fires urgent notifications / exits non-zero only on critical
findings (copy diffs, guard tripwire, reopened control routes, blocked/unreadable freshness, or
retired-path references); housekeeping items (dead doc links, overdue review-by dates,
chat-preferences re-paste notices, and minor recorded-hash lag when `sync.sh --check` passes)
are logged cleanly as `HOUSEKEEPING` without firing urgent alerts or proving chat-app loading.
`-CheckOnly` runs it with no writes or notification; `test-daily-rules-check.ps1` holds its
offline tests.

### Post-merge Hermes Cloud rules sync

After merging a rule-text PR to `main`, preview or run the post-merge Cloud sync from a clean
`origin/main` checkout/worktree (never auto-runs `refresh-manifest.py`; human/peer freshness
manifest sign-off stays manual):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File post-merge-cloud-sync.ps1          # dry-run preview
powershell -NoProfile -ExecutionPolicy Bypass -File post-merge-cloud-sync.ps1 -Apply   # runs sync-cloud-fast.ps1 -Rules -Apply -Fallback (or use -UseInbox for sync-cloud-rules.ps1 -Send)
powershell -NoProfile -ExecutionPolicy Bypass -File post-merge-cloud-sync.ps1 -Check   # read-only verification
```

Wrapper exit codes: `-Apply` exits 5 when delivery was accepted but the post-delivery snapshot is still pending (not a failure and not yet verified; re-run the emitted read-only `-Check -RequireSnapshotAfter <timestamp>` command with the original cutoff, and do not re-apply just to get evidence). Exit 1 is a failure, including approval-pending child results (`apply_rc` keeps the child exit code). `-Apply` needs separate authorization for that revision and target.

## What else is here

- [`HOOKS.md`](HOOKS.md) lists each hook and background task, its owner, and how it handles failure.
  It also lists the roots the Claude guard protects from deletion and explains when the guard fails closed.
- `MAINTENANCE.md`: startup coverage per tool, upkeep detail and recovery.
- `PUBLIC-PROJECTION.md`: how the public block for repositories and cloud sessions is approved.
- `protect-ward-flow.mjs`, `ward-host-hooks.mjs`, `run-ward-shell-hook.mjs`: the shared guard
  hooks (tests in `test-*.mjs`).
- `adapter-manifest.json` and `archive/rule-crosswalk-2026-10-01.csv`: sign-off hashes, and the archived rule-by-rule
  record of where each rule lives (`ledger/RULES-LEDGER.md` is the active unified ledger).
- `test-guard-envelopes.mjs`, `test-refresh-manifest.py`: offline tests for the guard's input handling
  and for hash registration.
- `hermes-profile.md`: source of truth for the Hermes profile text (Josh's role, roles, hard lines,
  browser order, delegation). Edit it only here. It is a tracked source, not generated; delivery of the
  local pinned copy is delivered separately by `%LOCALAPPDATA%/hermes/docs/run/attachments/PLAN-S2-G-PROFILE/pin-profile.py`, outside `sync.sh`. Installed local bytes were compared during the 18 November audit; this does not prove current native loading or cloud delivery.
- `skills/hermes/`: reviewed Hermes skill copies (`josh-ops/`, `security/`, `web/`, `community/`), with
  [renames](skills/hermes/RENAMES.md) for name clashes and [sources](skills/hermes/community/SOURCES.md)
  for pinned upstream commits. Installing the repository copies into the live Hermes skills folder is a
  separate delivery step.
- `agentvault/`: the `agentvault` MCP server for Codex: blind, read-only use of the two agent vaults
  (`Agent API Keys`, `Agent Browser Logins`) through the service account, never Personal and never the desktop
  app. See `agentvault/README.md` for what it allows and forbids; `codex-config.toml` is the (uninstalled) Codex block.
- `README-history.md` and `archive/`: dated history only. Local exact-byte backups (`*.bak-*`,
  `archive/backup-*/`) stay on disk but are not versioned. The private Library mirror was retired on
  4 October 2026 and is never contacted.

Origin: `https://github.com/BigSimmo/ai-rules` (private). Never push to `main`; changes go through a
branch and pull request.

The managed budget excludes unrelated native notes and project instructions. Total effective context and native loading require separate evidence. Offline is the setup test default; lifecycle replay requires `--replay-local-lifecycle` and applicable authority.

`python -B inspect-rule-context.py` reports known native files and standalone import byte totals separately from the managed budget. `--project-file <path>` lists a project addition separately. Unknown loader extent remains unknown; this does not certify total native context or a fresh session.

The maintained source for the Codex archive trigger is `codex-archive-trigger.mjs`. Its installed copy at `C:/Users/joshs/.codex/hooks/archive-trigger.mjs` requires a separately authorised exact-target installation with the current installed hash checked before replacement; editing the maintained source does not install it.

`python -B diagnose-agent-config.py [--profile everyday]` inspects selected user configuration without printing environment values, credential stores or connector URL queries. It separates configured requests from actual native model/loader proof. Optional `--probe-binary <exact-executable>` runs only a version probe; use Desktop's matching app-server separately from PATH CLI. Configuration changes require a fresh native session where the client does not reload them.

Private delivery uses the shared `sync-contract.json`, a bounded cooperating lock, expected input bytes and guarded partial recovery. It is recoverable across targets, not an atomic multi-client update or protection against arbitrary noncooperating editors. Keep retained recovery receipts/backups for reconciliation. Legacy `archive/sync-and-sign.ps1` is archived; use `release-rules.ps1` and the documented exact-path review/sign-off process (`refresh-manifest.py`) rather than a blanket refresh.


## Audited local delivery and admission

`sync.sh` delegates to the maintained `sync_delivery.py` with the exact 13-block
`sync-contract.json`. Check mode is read-only. Apply mode validates sources and
destinations, serialises cooperating writes and rechecks expected bytes before
changing managed spans; outside-block content and directory junctions are preserved.
`inspect-rule-context.py` and `check-root-budget.py` read the same delivery contract.
`check-rules-freshness.py` maps reviewed source paths into its actual rules checkout;
hash enrollment is sign-off metadata, not independent native-loading proof.

`diagnose-agent-config.py` reports selected structural configuration findings without
printing values or credentials. The exact Ward read-registration boundary and its
operator-attestation limitations are documented in [HOOKS.md](HOOKS.md).
Installed machine configuration, private audit reports, memory runtime and approval
receipts are separate local artefacts; this repository change does not deploy them.
