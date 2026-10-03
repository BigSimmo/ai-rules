# Josh's AI rules

Canonical local home for shared coding rules; coverage and loading gaps are explicit in `adapter-manifest.json`. Set up 2026-09-16.
`global-rules.md` is the single authoritative source for the shared rules. `sync.sh` generates its
short and detailed views before updating installed copies.

## What is here

- `global-rules.md` — the editable, complete shared rule set, with a short core and detailed
  sections. Change shared rules here.
- `core.md` — generated short rules every session loads: how to talk to Josh, how to work with him,
  what needs his say-so, and memory.
- `working-rules.md` — generated situational detail, opened only when a task calls for it.
- `chat-preferences.md` — a short version for chat apps' personal-preference settings.
- `sync.sh` — generates `core.md` and `working-rules.md` from `global-rules.md`, copies them into
  each configured tool's own file, and checks the copies match.
- `codex-subagent-rule.md` — short global Codex subagent rule, synced as its own block.
- [Smart subagent allocation policy](codex-subagent-allocation.md) — authoritative detailed Codex subagent procedure.
- `test-subagent-sync.py` — offline fixtures for the narrowly scoped Codex sync.
- `archive/` — history only, including the dated 126 KB compilation of old instruction copies.

The core is the always-loaded selection rule. Apply its relevant rules automatically, then use
the detailed file's index or headings only when a section could change the task. Do not load or
reassess every detailed rule for routine requests. The Codex subagent plan is opened only before useful,
permitted delegation; its pointer is in core rule 7.

## Where each tool gets them

- **Claude Code** (desktop Code tab and terminal) reads `C:/Users/joshs/.claude/CLAUDE.md`: the core
  expanded through its native `@C:/Users/joshs/ai-rules/core.md` import inside the managed block, then Claude's own notes, model rules and Ward Flow rules below it.
- **Codex** (desktop app and command line) reads `C:/Users/joshs/.codex/AGENTS.md`: the core
  inside the managed block, followed by Codex-specific notes and a dedicated subagent block.
  Its `config.toml` developer instructions route agents to relevant sections of
  `working-rules.md` without a routine full read. Codex's older policy files in `.codex/project-handoffs/operating-preferences/`
  have a current history-only index; genuinely superseded policy bodies are archived outside active native discovery. Required entrypoints and dated review evidence remain.
- **Antigravity Hub / IDE** discovers `C:/Users/joshs/.gemini/GEMINI.md`, which contains the actual generated core. Its native always-on `config/rules/josh-protection-notes.md` includes the preserved Antigravity `config/GEMINI.md` notes using `@[label](path)`; a plain pointer does not import text. Its `collaboration-policy` skill holds on-demand `working-rules.md`. Native fresh-session proof is pending.
- **Chat apps** (Claude, ChatGPT, Gemini on the web, desktop or phone) take `chat-preferences.md`,
  pasted by hand into their settings.
- **Cloud sessions:** Claude Code on the web and Codex Cloud run away from this computer and
  need portable instructions in their selected repository branch. The Database documentation
  route is `AGENTS.md` -> `docs/agents/smart-agent-allocation.md`, also linked from its Cloud
  and reasoning guides. A local draft is not Cloud activation: publish the documentation with
  Josh's approval, then check a fresh Cloud task's loaded instructions and available agent tools.
  Do not assume desktop model choices or routing controls exist in that hosted session.

## Smart agent allocation

This applies in every chat whenever delegation is permitted and useful, without an extra phrase.
The core and detail sections of `global-rules.md` contain the shared principle and the pointer to
the detailed Codex procedure in `codex-subagent-allocation.md`. `codex-subagent-rule.md` is the
short source synced into a dedicated `codex-subagent-allocation` block in global Codex `AGENTS.md`.
The detailed procedure is read when useful delegation first arises, not pasted into every prompt.
It applies only to subagents; main-chat settings and interactive-model recommendations are unchanged.
Claude and Gemini retain their supported model names and tool-specific requirements. The
repository copy provides the Codex procedure to Cloud without local paths or private memory.
Keep these maintained entry points consistent; historical task records remain historical.

For a Codex-only subagent-policy update, edit `codex-subagent-rule.md` and
`codex-subagent-allocation.md` and use the scoped sync below; do not sync Claude or Gemini for a
Codex-only change. If the shared principle or pointer changes too, edit the relevant section of
`global-rules.md`, keep `chat-preferences.md` consistent, and use the all-tool sync in "Changing a
rule" instead. For a Codex-only update, run:

```powershell
python C:/Users/joshs/ai-rules/test-subagent-sync.py
& 'C:/Program Files/Git/bin/bash.exe' C:/Users/joshs/ai-rules/sync.sh --codex-subagents
& 'C:/Program Files/Git/bin/bash.exe' C:/Users/joshs/ai-rules/sync.sh --codex-subagents --check
```

The fixture check must pass; the scoped sync check must report `same`. When the source changes,
first observe `DIFFERS` with `--check` so a no-op is not mistaken for installation evidence.
Missing, duplicate or reversed markers, or an unavailable/blank source, fail without replacing
the user's surrounding instructions.
For an existing installation, never edit the generated block directly. A first installation can
replace only the old subagent section with the dedicated markers after a versioned backup and
review of the exact section; it must preserve all unrelated instructions.
The unscoped command targets all configured local tools. Its checks must confirm every managed copy.

## Project ledgers and documentation

Core rule16 points to the on-demand section7 project-ledger procedure in `working-rules.md`. It names the confirmed canonical task source and schema; project entry points resolve the local receipt route and owning project. Use one stable task record, link dependencies, retain Completed/Cancelled history, and distinguish verified evidence from attempts. When supported Notion access is unavailable, use the existing authorized local receipt and report unsynced/stale status. Keep project documentation in its owning project and account confirmation/permission rules separate. This shared procedure does not install a receipt collector, enable credentials or prove live synchronization/future client loading.

## Changing a rule

Josh can say "Make this a standing rule for all my AI chats: ..." in a local chat. For a
project-only or tool-only rule, name that scope instead. Treat the request as authorisation to make
the relevant local instruction edits and sync them; ask only if scope or consequences are materially
unclear. Web, phone and Cloud activation need their own supported settings or publication path.

1. Edit the matching core or detail section in `global-rules.md`. Do not edit generated `core.md`,
   `working-rules.md`, or the copies inside the tools' files; the next sync overwrites them.
2. If the change affects how Josh wants to be spoken to, update `chat-preferences.md` too and ask
   him to paste it again.
3. For an authorised all-tool shared update, run `bash C:/Users/joshs/ai-rules/sync.sh`, then
   `bash C:/Users/joshs/ai-rules/sync.sh --check`. The generated views and every applicable target
   must say `same`; report missing markers rather than replacing text speculatively. The maintained sync also regenerates `cursor-user-rules.txt` as a delivery snapshot; it does not paste Cursor GUI settings. After checking local equality, update recorded local hashes/proof scope in the manifest, preserve historical receipts and unchanged remote delivery evidence, and report any pending mirror/native activation. For a
   Codex-only subagent update, use the scoped procedure above instead.
4. Tool-specific notes (Codex's task start script, where each tool saves memory, Claude's model and
   Ward Flow rules) live outside the managed block in that tool's own file; edit them there.
5. Tell Josh which tools changed. New sessions pick up the change; sessions already open keep what
   they loaded.

## Checking a tool really loads them

- **Codex:** from a folder outside a repository, run `codex debug prompt-input "check"` and check
  for `BEGIN:codex-subagent-allocation`, the exact short rule and its detailed-procedure pointer.
  This renders a fresh model-visible prompt without asking a model to run. Inspect only the
  needed matches; do not publish the full prompt. It proves loading, not model compliance or
  backend routing. New chats pick up the file; existing chats are not guaranteed to hot-reload.
- **Claude Code:** the text of `CLAUDE.md` appears in every new session's starting context.
- **Antigravity:** `.gemini/config/GEMINI.md` is the local instruction location. Matching file
  content does not prove that a fresh session loaded or followed it; verify that separately.
- **A test of `sync.sh --check` counts only if the copy really changed:** confirm the edited copy
  differs from the original before trusting a result (a phrase split across two lines will not
  match a one-line search).


## Coverage verified 1 October 2026

The shared core is now in `~/.gemini/GEMINI.md` for both Gemini CLI and Antigravity;
`~/.gemini/config/GEMINI.md` keeps Antigravity's own protection rules without a duplicate core.
OpenCode uses `~/.config/opencode/AGENTS.md`, preventing the Claude-global fallback from
loading Claude-specific models/hooks. GitHub Copilot CLI uses `~/.copilot/copilot-instructions.md`.
The unscoped sync checks these six hosts plus the Antigravity reference and Codex subagent block.
Codex's `config.toml` custom instruction string is a short routing note, not a repeated rule list.

See [review and decisions](review-2026-10-01.md) and [complete source crosswalk](rule-crosswalk-2026-10-01.csv).
[Cursor paste text](cursor-user-rules.txt) is a generated delivery snapshot, not a live synced Cursor
setting. In Cursor use Customize → Rules → User Rules and verify a fresh Agent chat. Refresh that
snapshot from `core.md` before a future paste. VS Code's installed Codex extension uses Codex rules;
there is no universal VS Code loader independent of its selected assistant. TraeCode now uses `~/.trae/user_rules/josh-shared-core.md`; the installed IntelliJ
2022.2.2 has no supported AI Assistant loader and remains unchanged. No web/phone/cloud activation is claimed.

Current Codex prompt and installed Gemini CLI discovery were checked offline. Claude,
Antigravity, OpenCode and Copilot have file/sync verification; their fresh GUI/session context remains
unverified. Use the current host diagnostics (`/context`, `/memory show`, `/instructions`) where
supported. Beware oversized existing project AGENTS files and Codex's default 32 KiB project limit;
the review records observed truncation and the verified correction: `project_doc_max_bytes = 71680`, calculated from the inspected global/project chains plus modest headroom. Global preferences never waive
project clinical/privacy/provider/release gates. The explicitly authorized preview wording preserves security checks by default and requires review before access expands; actual security settings were not changed.


Trae's documented international global Markdown path is `~/.trae/user_rules`. The maintained
`josh-shared-core.md` adapter is synced there; its supported `alwaysApply` metadata marks it
always active. The installed rule-service source and file equality were checked, but a fresh
Rules UI/model session was not. Confirm it in Settings → Rules and start a new chat.
IntelliJ IDEA Educational Edition 2022.2.2 has no AI coding plugin in the inspected standard
locations and predates the current AI Assistant minimum IDE version (2023.3); no dummy adapter
or new installation was made. Cursor's supported User Rules UI remains the manual final step.


## Efficiency amendment installed 1 October 2026

The shared core now includes original-objective effort, mandatory model/review floors, exact evidence validity and canonical continuation. Open only the relevant `Focused tasks, continuation and private measurement` subsection in `working-rules.md` for substantial work or measurement. Project commands, clinical/security gates and CI contracts remain scoped. No model, provider, trust, permission or context-budget settings changed. Cursor remains a paste snapshot; unsupported/new adapters and cloud activation remain outside this installation.


## Approved final qualification and optional context — 1 October 2026

Required task preflight is reusable on continuation only while relevant inputs/authority remain unchanged and no project rule requires a fresh run. This closes AR-01 without weakening any repository gate. See the relevant section3 in `working-rules.md`.

Command Code CLI uses `C:/Users/joshs/.commandcode/AGENTS.md`; its new managed core is included in maintained sync. Official memory documentation and installed CLI1.28.1 source both verify the user route; enterprise/project/subdirectory instructions retain scope. CLI loader-function verification is offline; desktop0.1.44 fresh loading remains unverified. Other named unverified platforms remain gaps, not enforcement claims.

Optional [Supermemory console](https://console.supermemory.ai) and [official MCP setup](https://supermemory.ai/docs/supermemory-mcp/setup) are linked in the on-demand context section. Stored context is not authority. No automatic secrets/patient/mail/private-chat capture is permitted; these references do not authenticate or activate anything. The separate pilot remains prepared only; no agents were enabled by this rules update.

Six obsolete global documents retain dated replacement notices and original archived bytes; all active loader adapters and project safeguards remain in place. See `archive/superseded-20261001T090659Z/supersession-manifest.json` for exact recoverable retirement scope.


## Design modes installed 1 October 2026

Fast Preview is the default for design exploration and visual tweaks; Release Validation applies to integration or release. Core rule19 selects the mode; open only the Design workflow subsection of section5 in `working-rules.md` for the procedure. Confirm the actual served checkout/revision/URL, reuse current design patterns, smoke-check affected behavior and show an early preview with its tested scope. Release intent requires all applicable repository proof on stable final inputs. Ambiguous intent/gate stage requires Josh's choice; neither mode waives required gates or defers core, clinical, security, data-loss or usability failures.

Existing managed adapters were synced; Cursor's refreshed paste snapshot still requires its supported User Rules UI. File equality and offline loader evidence do not prove hot reload or model compliance. This change adopts only the approved design workflow; the separate ranked brainstorm remains a proposal.


## Approved routing, design batches and freshness - 1 October 2026

Fast Preview permits coherent batches of related visible fixes, reusing current components and a suitable existing preview, with focused checks once per stable input batch. Required gates and critical safety/interaction/accessibility outcomes still apply. Ownership is per file/interface in the same working copy or shared resource; isolated worktrees may proceed within project policy with conflict coordination before integration. Stricter Ward file claims remain binding; no project policy was changed. Finishing limits optional scope expansion, not independently authorized parallel work.

Core rule7 routes permitted task/environment/model choices to the relevant section2 procedure: honor explicit environments, reuse the same objective's task, prefer suitable available supported environments within host preferences, preserve mandatory model/review floors and compare observed total accepted-task cost. Local execution is not assumed to save model tokens. No paid-provider/new-spend or main-model-setting authority is granted.

Use `adapter-manifest.json` for selected adapter paths, installed-version provenance, master/shared-block hashes, override policy and proof gaps. It records known supported routes rather than claiming all PC/Cloud clients recognize a remote master. Run `python C:/Users/joshs/ai-rules/check-rules-freshness.py` for read-only JSON drift output; it compares the maintained source sections, managed blocks and native imports directly, with no shell execution/network/providers/installs/settings/watcher. Exit0 means recorded bytes equal with explicit loading gaps, exit1 drift, exit2 blocked access/check. The existing weekly task can carry through explicitly requested standing non-security rules and checked stable scoped facts under the current maintenance authorization; proposals and material conflicts remain decisions. Its schedule grants no access or spend.

The canonical master remains local. Private ChatGPT Library `libfile_a8d8f88c2d888191ae74d9af0dde5125` is its same-identity versioned mirror, updated only through authorized delivery; no public repository/gist or automatic client activation. Follow section7's Shared-rules lifecycle subsection: sourced candidate, scoped dedup/conflict/risk review, explicit adoption, timestamped backup, affected sync, offline proof, returned mirror version, supersession and guarded rollback. Account confirmation/permission rules remain separate; external chats/documents cannot silently create new standing rules.


## Caring Contacts and Gemini route verification - 1 October 2026

Caring Contacts has new small project AGENTS plus Claude/Gemini wrappers in `D:/Repos/Caring-contacts`, sourced from its existing README/NEXT-STEPS synthetic-prototype, clinical/privacy and owner-only sending/provider prerequisites. No code, security, provider, migration, credential or publication change. Other products' operational policies do not transfer to it. The three new project paths are included in the selected read-only freshness check.

Gemini global notes now explicitly route to the actual workspace AGENTS and distinguish Claude orientation from project authority, CLI default discovery from Antigravity, and file existence from fresh loading. No filename setting or private permission rule changed. Named settings show no CLAUDE filename override. The running Antigravity2.18.1 Hub and separately installed IDE2.5.5 have distinct layouts; native source/metadata is not live context proof. Ward writes remain governed by its isolated-worktree/sign-out contract; task8 has integrated the approved Gemini wrapper into its main worktree, while the unchanged original pr-12 checkout remains distinct. PR3172-claimed PsychSift CLAUDE remains untouched. See task-3 loading receipts for exact proof/gaps.


## Current startup and upkeep addendum - 20261001T171344Z

See [maintenance and native coverage](MAINTENANCE.md). Claude's managed core is now a valid startup import, preserving all outside notes. The shared Gemini/Antigravity native file contains the full current core; a supported always-on Antigravity rule imports the existing protection source. Cursor GUI remains a supported manual User Rules step; CLI identity is now confirmed separately. Native GUI/interactive loading is not attested by syntax or file equality.

All shared startup cores now contain the exact canonical master and four confirmed ledger-view routes. Every coding agent contributes through the existing project receipt/exporter contract or configured authorized Notion tools. Task8's approved project-instruction activation receipt supersedes the earlier Ward readiness and Communication feature-activation blockers: PsychSift and Caring Contacts docs remain integrated into their selected local mains; Communication's five instruction/ledger files are now uncommitted additions in `D:/Repos/Communication` on its preserved feature branch. Ward's clean main worktree `D:/Repos/Ward-Flow/.worktrees/ag-hud-fold` is updated at `981a4a8a52e0c235b888e4c9470c94c34808cf33` after current-base gates; the original `D:/Repos/Ward-Flow` pr-12 checkout remains unchanged. Current owner evidence and the actual checkout still govern availability; project entrypoints and integration remain the project coordinator's ownership.

`D:/Repos/Shared-AI` is the approved reusable non-secret documentation/workflow/template index. The canonical master remains here, with no divergent second source, symlink, real `.env`, credentials, permissions or product code changes. Timestamped before-bytes, recoverable retirement mapping, exact changed paths and guarded rollback are recorded in task3's startup-maintenance receipt. Older installation sections are dated evidence; this current addendum and manifest define the latest supported coverage.


Verified Communication relocation addendum: canonical `D:/Repos/Communication`; updated main instruction worktree `D:/Temp/docs-main-current-20261001/communication`; recovery-only `C:/Dev/Apps/Communication.pre-relocation-20261001`. The feature checkout retains its branch and HEAD, now with the five approved instruction/ledger files applied uncommitted; this is file activation, not a commit or merge. Task8 attests fresh offline Codex loading there and in Ward's updated main worktree; fresh native GUI/session loading remains unverified. Source: `task-8/APPROVED-PROJECT-INSTRUCTION-ACTIVATION.md`. Read the dated [shared repository index](D:/Repos/Shared-AI/docs/repositories.md) and current owner evidence before writes. Task8 retains project/workflow-alias ownership; no project file was changed by this reference update.


## Context and token economy - 3 October 2026

Core rule6 gains one context-economy clause; the detail is the on-demand section7 subsection `Context and token economy`. Claude's `CLAUDE.md` has a short Context economy block; Codex's allocation §5 has a prompt-cache paragraph; `chat-preferences.md` adds a no-recap sentence (paste it again into chat apps). Backup: `archive/backup-token-economy-20261003T135509Z`. No hooks, settings, permissions, `config.toml` or repositories changed. Not activated: the private Library mirror, Cursor GUI paste, web/phone/cloud chats.


## Upkeep added - 3 October 2026

This folder now has local Git history (byte-exact; no remote). `daily-rules-check.ps1` runs daily at 08:50 via Task Scheduler ("Josh AI rules daily check"): read-only, no model or network, appends to `daily-rules-check.log` and shows a Windows notification only when copies drift or `chat-preferences.md` changed. Codex helpers now set model and effort explicitly per spawn.


## Token-economy review follow-up - 3 October 2026

Josh approved the Codex review corrections: task-based model/effort adjustment, permitted useful delegation, compaction when needed with continuity preserved, diagnosis before context resets, supported completion waits and concise verification output. Shared core now uses absolute source-map/detail paths. Claude's outside-block notes retain its native import and current project authority while removing the contradictory Database fold-home grant. Codex allocation section5 adds bounded function output and honest total-task measurement. Backup/evidence: `archive/backup-token-economy-review-20261003T154754Z`. No configuration, permission, hook, scheduler, implementation skill or product-repository edits are authorised by this amendment. The existing generated Gemini rules-reference block is updated through the maintained sync.

For local Claude Code, `.claude/CLAUDE.md` imports `core.md`; the long master and detailed reference are not automatically imported in full. Verify the actual session home/environment and loaded memory files in a fresh session before diagnosing a missing rule. Ordinary Chat, Cowork, WSL and remote/cloud environments have distinct access/loading routes. File equality and offline prompt rendering do not prove compliance, desktop hot reload, cache savings or remote activation. The private Library mirror and manual GUI/chat deliveries remain pending.
