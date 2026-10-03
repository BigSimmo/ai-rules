# Josh's AI rules

One home for the rules every AI assistant on this computer follows. Set up 2026-09-16.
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
  each tool's own file, and checks the copies match.
- `codex-subagent-rule.md` — short global Codex subagent rule, synced as its own block.
- `codex-subagent-allocation.md` — authoritative detailed Codex subagent allocation procedure.
- `test-subagent-sync.py` — offline fixtures for the narrowly scoped Codex sync.
- `archive/` — history only, including the dated 126 KB compilation of old instruction copies.

The core is the always-loaded selection rule. Apply its relevant rules automatically, then use
the detailed file's index or headings only when a section could change the task. Do not load or
reassess every detailed rule for routine requests. The Codex subagent plan is opened only before useful,
permitted delegation; its pointer is in core rule 7.

## Where each tool gets them

- **Claude Code** (desktop Code tab and terminal) reads `C:/Users/joshs/.claude/CLAUDE.md`: the core
  inside the managed block, then Claude's own notes, model rules and Ward Flow rules below it.
- **Codex** (desktop app and command line) reads `C:/Users/joshs/.codex/AGENTS.md`: the core
  inside the managed block, followed by Codex-specific notes and a dedicated subagent block.
  Its `config.toml` developer instructions route agents to relevant sections of
  `working-rules.md` without a routine full read. Codex's older policy files in `.codex/project-handoffs/operating-preferences/`
  are marked superseded and kept as history.
- **Antigravity** (Gemini) reads `C:/Users/joshs/.gemini/config/GEMINI.md`: Antigravity's notes,
  then the core inside the managed block. Its `collaboration-policy` skill holds `working-rules.md`.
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
The unscoped command targets all three local tools. Its checks must confirm every managed copy.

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
   must say `same`; report missing markers rather than replacing text speculatively. For a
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
