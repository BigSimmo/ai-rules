# Claude → Codex handover: everything done on Josh's shared AI rules (3–4 Oct 2026)

Supersedes `20261004-claude-rules-cleanup-backup.md` as the complete summary (that file is kept).
Source: one Claude Code desktop session. Verified 4 Oct 2026. All work was local: no push, PR, merge,
deployment, provider call or Ward Flow repository change. This transfers facts only; it grants no
authority. Measured token savings are unknown; no savings are claimed.

## 1. What was done, in order

| # | Work | Result |
|---|---|---|
| 1 | Researched official Anthropic and OpenAI guidance on token efficiency | Rules drafted, approved by Josh |
| 2 | **Token-economy rules** in the master: core rule 6 clause; new on-demand section 7 "Context and token economy"; rule 7 duplicate phrase removed | Synced to all tools; later refined by Codex (your 3 Oct review) |
| 3 | Claude-only: "Context economy" block in `~/.claude/CLAUDE.md`; §10 in `development-system.md`; old history sentence and fold-home paragraph shortened to pointers | Done |
| 4 | Codex-only: prompt-cache paragraph in `codex-subagent-allocation.md` §5; one sentence in `codex-subagent-rule.md`: set model/effort explicitly per spawn rather than inheriting | Scoped sync `same`; offline `codex debug prompt-input` showed the new core clause |
| 5 | `chat-preferences.md`: "don't restate my question or add a closing recap…" | Josh still to paste into chat apps |
| 6 | **Backup script repaired**: missing-folder bug fixed; Ward-Flow repo and ai-rules now bundled | Full run OK (9,132 files, 5.2 GB) |
| 7 | **ai-rules put under local Git** (byte-exact, no remote) | Clean history, 9 commits |
| 8 | **Daily health check** scheduled (Windows Task Scheduler, 08:50, read-only, alerts only on problems) | Tested clean and alert paths |
| 9 | Committed your Codex review edits to ai-rules Git | `bf89095` |
| 10 | Cheat sheet aligned with your refined wording | `283db16` |
| 11 | **Conservative cleanup T1–T3** + README "Start here" map (no rule removed; dated text moved verbatim; script-verified) | `96c65fe` |
| 12 | **Backup speed-up**: batched read replaces per-file loop | 3 min per run (was 30+); 1,590 files byte-identical |

## 2. File locations

**Shared rules (edit only the master)** — folder `C:/Users/joshs/ai-rules/` (local Git, HEAD `1d4fe20`)

| File | Role |
|---|---|
| `global-rules.md` | **Master. The only shared file to edit.** |
| `core.md` | Generated short rules every tool loads at startup |
| `working-rules.md` | Generated detail, opened on demand (section 7 "Context and token economy") |
| `README.md` | Start-here map and how to change/check rules |
| `README-history.md` | Dated installation notes (moved from README, T3) |
| `archive/rules-history-2026-10.md` | Dated ledger/Communication history (moved from master, T1) |
| `chat-preferences.md` | Text Josh pastes into claude.ai / ChatGPT / Gemini |
| `cursor-user-rules.txt` | Generated text Josh pastes into Cursor |
| `codex-subagent-rule.md` | Short Codex helper-agent rule (synced into `~/.codex/AGENTS.md`) |
| `codex-subagent-allocation.md` | Detailed Codex smart-allocation policy (on demand) |
| `adapter-manifest.json` | Recorded hashes, tool routes, proof gaps |
| `rule-crosswalk-2026-10-01.csv` | Disposition of every rule change (TE01–TE11, TC01–TC03 added) |
| `sync.sh` | Regenerates and installs copies; `--check` verifies |
| `check-rules-freshness.py` | Read-only drift checker |
| `daily-rules-check.ps1` / `daily-rules-check.log` | Daily alert-only check and its log |
| `token-habits-cheat-sheet.md` | Josh's own habits (not loaded by any tool) |
| `archive/backup-token-economy-20261003T135509Z/` | Exact-byte pre-edit copies (Claude batches + backup script before/after; see `NOTE.txt`) |
| `archive/backup-token-economy-review-20261003T154754Z/` | Your Codex review evidence and backups |

**Tool files that load the rules**

| File | Loaded by |
|---|---|
| `C:/Users/joshs/.codex/AGENTS.md` | Codex (managed core block + subagent block + Codex notes) |
| `C:/Users/joshs/.claude/CLAUDE.md` | Claude Code (imports `core.md`; Claude notes outside the block) |
| `C:/Users/joshs/.claude/development-system.md` | Claude detailed procedures (on demand; new §10) |
| `~/.gemini/GEMINI.md`, `~/.config/opencode/AGENTS.md`, `~/.copilot/copilot-instructions.md`, `~/.trae/user_rules/josh-shared-core.md`, `~/.commandcode/AGENTS.md`, `~/.gemini/config/skills/collaboration-policy/SKILL.md` | Other tools (managed copies) |

**Backup**

| Item | Location |
|---|---|
| Backup script | `C:/Users/joshs/.claude/scripts/backup-work.sh` |
| Backups | `C:/Users/joshs/Backups/claude-work/<timestamp>/` (latest good: `2026-10-03T161815Z`; keeps newest 20) |

**Handovers**: `C:/Users/joshs/Documents/Codex/handovers/` (your `20261003-token-efficiency-claude.md`,
Claude's `20261004-claude-rules-cleanup-backup.md`, and this file).

## 3. Current state (verified 4 Oct)

- `sync.sh --check`: every target `same`. Freshness: no stale files; exit 1 only for the stale private
  ChatGPT Library mirror (version 7). Daily check: `ok`.
- ai-rules Git clean. Not changed: `config.toml`, `rules/default.rules`, hooks, permissions, skills,
  any repository.
- Sizes (bytes): `core.md` 11,066; `~/.codex/AGENTS.md` 16,091; `~/.claude/CLAUDE.md` 7,034;
  `README.md` 10,956 (was 22,865).

## 4. Still open

1. **Josh:** paste `chat-preferences.md` into claude.ai/ChatGPT/Gemini and `cursor-user-rules.txt` into
   Cursor; `/context` and `/usage` in a fresh Claude chat (baseline); decide on the Library mirror.
2. **Ward Flow `AGENTS.md` slimming** (27.7 KB, always loaded): blocked — signed out by Antigravity
   `ward/ag-policy-softening-20261003` and Codex `codex/workflow-remediation-main-6181`.
3. **Deferred until a one-week baseline:** Codex `config.toml` tweaks (idle MCP servers, output limits).
4. **Not started, need Josh's approval:** off-PC backup of ai-rules (private GitHub), rule copies for
   cloud sessions, Database/PsychSift instruction slimming.

## 5. Rules for Codex going forward

- Shared rule change: edit `global-rules.md` only → `bash sync.sh` → `bash sync.sh --check` (all `same`)
  → refresh `adapter-manifest.json` hashes → commit named files in `C:/Users/joshs/ai-rules` Git.
- Codex-only subagent policy: `codex-subagent-rule.md` / `codex-subagent-allocation.md` with the scoped
  sync in README. Other Codex-only notes: `~/.codex/AGENTS.md` outside managed blocks.
- Verify loading with `codex debug prompt-input "check"` outside a repository (offline inclusion only).
- The daily check flags hash mismatches against the manifest; it does not check Git status.
