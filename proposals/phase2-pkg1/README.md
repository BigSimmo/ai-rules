# Phase 2 / Pkg 1 staged items (lane A1) - nothing here is installed live

Branch `phase2/pkg1-rules-hooks`. Files below are patches and specs for review; live files were not changed except where the
final report says so (`status.ps1` "Rules versions" check, plus two new scripts in `pc-control`).

| Item | Staged file | To install (after review) |
|---|---|---|
| Hook pre-filter `/push\|/` bug + log rotation | `hooks-src/shared-guard-adapter.mjs` | copy over `C:\Users\joshs\.gemini\config\hooks\shared-guard-adapter.mjs` AND `C:\Users\joshs\AppData\Local\hermes\agent-hooks\shared-guard-adapter.mjs` (two vendored copies exist). It is on or near the guard list: needs Josh's yes + claim + snapshot. |
| Codex `recall-approve` 5 s timeout | `hooks-src/codex-recall-approve.js` | copy over `~\.codex\supermemory\recall-approve.js`; set that hook's `timeout` 5 -> 15 in `~\.codex\hooks.json` (the `PreToolUse` entry with `statusMessage: Checking Supermemory recall...`) |
| Stale model names in `choose-model` | `proposals/phase2-pkg1/choose-model-ORIGINAL-SKILL.md` | copy to the three installed `smart-agent-allocation\references\merged\choose-model\ORIGINAL-SKILL.md` (.claude, .codex, .gemini\config). The file is not in this repo; names changed to unversioned Opus/Sonnet/Haiku to match `core.md`/`CLAUDE.md`. |
| Missing 4th memory-skill copy (the 2 `[memory]` failures) | none (diagnosis) | `~\.agents\skills\supermemory-context\SKILL.md` does not exist; the other three copies are byte-identical (hash 40D53CD6...). Install: `New-Item -ItemType Directory -Force ~\.agents\skills\supermemory-context; Copy-Item ~\.claude\skills\supermemory-context\SKILL.md ~\.agents\skills\supermemory-context\` (other lane owns `.agents`? check first). Both failing checks are the same root cause. |
| `grounded-citations` drift | none (diagnosis) | Installed copies (.claude, .codex, .gemini\config) are identical (81F35D75...). Repo `skills/grounded-citations/SKILL.md` differs by one line (the merged-skills sentence). `.gemini\config\skills\research\grounded-citations\SKILL.md` is an OLDER copy with no "Merged skills" section: it is the stale one. Canonical = the repo copy (it is the install source); re-run the normal skill install to refresh installed ones, retire the `research\` nested copy. |
| Mail guard consolidation + Antigravity `ask` matcher | `proposals/phase2-pkg1/mail-guard-consolidation-spec.md` | spec only |
| 3 guard ALLOW regressions + 5 ms speed flake | `proposals/phase2-pkg1/guard-regressions-diagnosis.md` | needs Josh's yes: guard files |

External (outside this repo, not touched): `C:\Users\joshs\Tools\OpenClaw\docs\RUNBOOK.md:166` points at
`C:\Users\joshs\.local\bin\markitdown.exe`, which does not exist. Fix there (install markitdown or change the line).
