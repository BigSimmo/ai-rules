# Josh's AI rules

One home for the rules every AI assistant on this computer follows. Set up 2026-09-16.

## What is here

- `core.md` — the short rules every session loads: how to talk to Josh, how to work with him, what
  needs his say-so, and memory.
- `working-rules.md` — the full reference, opened when a situation calls for it.
- `chat-preferences.md` — a short version for chat apps' personal-preference settings.
- `sync.sh` — copies the shared text into each tool's own file and checks the copies match.
- `archive/` — history only: Josh's original wording, and every file as it was before this folder
  existed.

## Where each tool gets them

- **Claude Code** (desktop Code tab and terminal) reads `C:/Users/joshs/.claude/CLAUDE.md`: the core
  inside the managed block, then Claude's own notes, model rules and Ward Flow rules below it.
- **Codex** (ChatGPT desktop app and command line) reads `C:/Users/joshs/.codex/AGENTS.md`: Codex's
  notes, then the core inside the managed block. Its `config.toml` developer instructions point at
  `working-rules.md`. Codex's older policy files in `.codex/project-handoffs/operating-preferences/`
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

This is the default whenever agents are used, without an extra command phrase. `core.md`
contains the always-loaded principle; `working-rules.md` section 2 holds the shared procedure.
Codex's model/effort details live outside the managed block in its global `AGENTS.md`.
Claude and Gemini retain their supported model names and tool-specific requirements. The
repository copy provides the Codex procedure to Cloud without local paths or private memory.
Keep these maintained entry points consistent; historical task records remain historical.

## Changing a rule

1. Edit `core.md` for rules every session needs, or `working-rules.md` for detail. Change one place;
   never edit the copies inside the tools' files, because the next sync overwrites them.
2. If the change affects how Josh wants to be spoken to, update `chat-preferences.md` too and ask
   him to paste it again.
3. Run `bash C:/Users/joshs/ai-rules/sync.sh`, then `bash C:/Users/joshs/ai-rules/sync.sh --check`.
   Every line of the check must say `same`.
4. Tool-specific notes (Codex's task start script, where each tool saves memory, Claude's model and
   Ward Flow rules) live outside the managed block in that tool's own file; edit them there.
5. Tell Josh which tools changed. New sessions pick up the change; sessions already open keep what
   they loaded.

## Checking a tool really loads them

- **Codex:** from any folder outside a repository, run `codex debug prompt-input "check"` and search
  the output for `BEGIN:josh-rules-core`. It shows what Codex would send without asking the model
  anything. Verified 2026-09-16: the block, Codex's notes and the `working-rules.md` path were all
  present.
- **Claude Code:** the text of `CLAUDE.md` appears in every new session's starting context.
- **Antigravity:** not verified. `.gemini/config/GEMINI.md` is where Antigravity placed its own
  rules on 2026-09-16, next to its settings; no local way to confirm it reads that file was found.
- **A test of `sync.sh --check` counts only if the copy really changed:** confirm the edited copy
  differs from the original before trusting a result (a phrase split across two lines will not
  match a one-line search).
