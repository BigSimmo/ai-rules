# Josh's AI rules

One set of working rules for every AI coding tool on this PC (Codex, Claude Code, Cursor,
Antigravity/Gemini, Hermes, OpenCode, Copilot CLI, Trae, Command Code, Grok CLI), plus a short
version for chat apps.

## Start here

| You want to… | Go to |
| --- | --- |
| Know what every chat follows | `core.md`, loaded automatically at startup (about 11 KB) |
| Look up detail for one situation | `working-rules.md`; open only the heading you need (index in section 8) |
| Change a shared rule | Edit `global-rules.md` only, then follow "Changing a rule" below |
| Understand the memory policy | `curated-supermemory-saving.md` (generated; loaded by most tools) |
| See which hooks run and why | `HOOKS.md` |
| Check everything is in step | "Checking" below (also runs daily at 08:50) |
| Set up a chat app or Cursor's settings | `powershell -NoProfile -File C:/Users/joshs/ai-rules/copy-manual-rules.ps1 -Target chat` (or `-Target cursor`), then paste into the app's settings |
| Read Josh's own token-saving habits | `token-habits-cheat-sheet.md` (not loaded by any tool) |

## How it fits together

- **`global-rules.md` is the only file you edit.** It holds the startup core, the detailed
  reference, the memory policy and the approved public projection, each between `BEGIN`/`END`
  markers.
- **`sync.sh` generates everything else** (`core.md`, `working-rules.md`,
  `curated-supermemory-saving.md`, `cursor-user-rules.txt`) and copies it into each tool's own
  instruction file between that file's markers. Text outside the markers (each tool's own notes)
  is never touched. Never edit generated files or managed blocks directly.
- **Codex's subagent rule** is the one exception: its short rule lives in `codex-subagent-rule.md`
  and the full procedure in `codex-subagent-allocation.md`, opened only for non-routine routing
  decisions.
- **Project rules** (each repository's `AGENTS.md`/`CLAUDE.md`) stay with their projects and keep
  their own safeguards. The shared public block in those repositories comes from
  `public/shared-working-rules.md` through `sync.sh --repos`, delivered by a pull request in each
  repository.
- **Size budget.** Every startup file must stay under 24,000 bytes, counting everything synced
  into it (`check-root-budget.py`, also run in CI). Keep startup text short and put situational
  detail in `working-rules.md`.

## Where each tool gets the rules

| Tool | Startup file | Notes |
| --- | --- | --- |
| Claude Code (desktop Code tab and terminal) | `~/.claude/CLAUDE.md` | Imports `core.md` natively (`@C:/Users/joshs/ai-rules/core.md`), then Claude's own notes and the memory policy |
| Codex (desktop and CLI) | `~/.codex/AGENTS.md` | Core, Codex's own notes, the subagent rule and the memory policy |
| Antigravity / Gemini | `~/.gemini/GEMINI.md` and `~/.gemini/config/GEMINI.md` | The `collaboration-policy` skill holds `working-rules.md` on demand |
| Hermes | `~/AppData/Local/hermes/SOUL.md` | Core and memory policy |
| Cursor | `~/.cursor/rules/*.mdc`; GUI User Rules need a manual paste of `cursor-user-rules.txt` | |
| OpenCode, Copilot CLI, Trae, Command Code, Grok CLI | Their own global files (listed in `sync.sh`) | Core only (Grok also gets the memory policy) |
| Chat apps (Claude, ChatGPT, Gemini on web or phone) | `chat-preferences.md`, pasted into settings | |
| Cloud sessions (Claude Code on the web, Codex Cloud) | The selected repository's own `AGENTS.md` | Local files don't reach the cloud; the repository's public block does |

Loading evidence for each tool is recorded in `adapter-manifest.json`. A matching file proves the
copy, not that a fresh session loaded or followed it. New sessions pick up changes; open sessions
keep what they loaded.

## Changing a rule

Josh can say "Make this a standing rule for all my AI chats: …" (or name a project or tool for a
narrower rule). That request authorises the edit and the sync; agents ask only if the scope or
consequences are unclear.

1. Work on a branch or worktree of this repository; the commit is the backup. Run
   `sync.sh --check` first: installed copies that say `same` are recoverable from Git; back up any
   that differ, or that you will edit outside their managed blocks, before changing them.
2. Edit the right section of `global-rules.md`. If the change affects how Josh wants to be spoken
   to, update `chat-preferences.md` too and ask him to paste it again.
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

## Checking

```powershell
& 'C:/Program Files/Git/bin/bash.exe' C:/Users/joshs/ai-rules/sync.sh --check   # every copy says "same"
python C:/Users/joshs/ai-rules/check-root-budget.py                              # startup sizes under 24,000 bytes
python C:/Users/joshs/ai-rules/check-rules-freshness.py                          # recorded hashes, markers, imports
node C:/Users/joshs/ai-rules/test-agent-setup-e2e.mjs --offline                  # hooks and rule pipeline (--quick skips the pipeline)
```

None of these makes network or model calls. The first three only read; the end-to-end test also
writes temporary fixtures and replays the registered guard commands against synthetic inputs. To confirm what Codex actually loads,
run `codex debug prompt-input "check"` from a folder outside any repository and look for the
`BEGIN:` markers; it renders the prompt without calling a model.

The Windows task **"Josh AI rules daily check"** runs `daily-rules-check.ps1` at 08:50, writes one
line to `daily-rules-check.log`, and shows a notification only when something needs attention.
`-CheckOnly` runs it with no writes or notification; `test-daily-rules-check.ps1` holds its
offline tests.

## What else is here

- `HOOKS.md`: every hook and background task, who owns it, and what happens when it fails.
- `MAINTENANCE.md`: startup coverage per tool, upkeep detail and recovery.
- `PUBLIC-PROJECTION.md`: how the public block for repositories and cloud sessions is approved.
- `protect-ward-flow.mjs`, `ward-host-hooks.mjs`, `run-ward-shell-hook.mjs`: the shared guard
  hooks (tests in `test-*.mjs`).
- `adapter-manifest.json` and `rule-crosswalk-2026-10-01.csv`: sign-off hashes, and the rule-by-rule
  record of where each rule lives.
- `test-guard-envelopes.mjs`, `test-refresh-manifest.py`: offline tests for the guard's input handling
  and for hash registration.
- `README-history.md` and `archive/`: dated history only. Local exact-byte backups (`*.bak-*`,
  `archive/backup-*/`) stay on disk but are not versioned. The private Library mirror was retired on
  4 October 2026 and is never contacted.

Origin: `https://github.com/BigSimmo/ai-rules` (private). Never push to `main`; changes go through a
branch and pull request.


## Audited local delivery and admission

`sync.sh` delegates to the maintained `sync_delivery.py` with the exact 19-block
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
