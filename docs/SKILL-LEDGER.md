# Shared agent skill ledger

_Last updated: 2026-12-29 by an agent. Last checked: 2027-01-01 by Claude (partly: installed copies)._

One source of truth for skills (reusable how-to procedures) across every agent.

- **Source:** `skills/` in this repository. Nothing else is canonical. A skill
  that lives only inside one agent is a candidate, not a shared skill.
- **Ledger:** each skill's own `SKILL.md` `metadata` map, plus
  `skills-contract.json` for where it is delivered. `skills/INDEX.md` is the
  readable register, generated from both. There is no second registry to keep
  in step.
- **Gate:** `python -B scripts/skill_ledger.py check`, run in CI on every PR.

## Format

Every skill is an [Agent Skills](https://agentskills.io/specification) folder:
`<name>/SKILL.md` with YAML frontmatter, plus optional `references/`, `scripts/`
and `assets/`. Every agent josh uses loads this format natively (checked
14 Dec 2026 against vendor docs).

```yaml
---
name: my-skill                 # lowercase-hyphen, 1-64 chars, same as its folder
description: "When to use it."  # 1-1024 chars; quote it if it contains ': '
metadata:
  owner: ai-rules              # who maintains it: ai-rules, josh, or an agent name
  version: "1.0.0"             # bump on every behaviour change
  last-verified: "2026-12-14 claude-code: ran the steps on a test task"
  agents-extra: "claude-ai chatgpt-dot"   # reached by manual upload/copy, not sync.sh
---
```

Rules that keep one file loadable everywhere:

1. Only the spec's top-level keys (`name`, `description`, `license`,
   `compatibility`, `metadata`, `allowed-tools`) for any skill uploaded to
   Claude.ai or ChatGPT. Claude.ai rejects other keys outright. Put tool
   settings inside `metadata` (for example `metadata.hermes.tags`).
2. Names never contain `claude` or `anthropic` if the skill goes to Claude.ai.
3. Set `last-verified` only after a real check (the skill was run, or its steps
   were walked through on a test task). Say who and how. Never back-fill it.
4. Hermes-tree skills (`skills/hermes/...`) may keep Hermes's top-level
   `version`; they are delivered with the Hermes skill tree, not uploaded.

## Which agent reads what

| Agent | Delivered by | Where it lands |
|---|---|---|
| Claude Code | sync.sh | `~/.claude/skills/` |
| Codex, Gemini CLI, Copilot | sync.sh | `~/.agents/skills/` (shared path all three read); Codex also `~/.codex/skills/` (legacy) |
| Antigravity | sync.sh | `~/.gemini/config/skills/` |
| Grok CLI | sync.sh | `~/.grok/skills/` (it also reads Claude Code's skills) |
| Hermes Local | sync.sh or the Hermes skill tree | `%LOCALAPPDATA%\hermes\skills\` |
| Hermes Cloud | sync.sh mirror | `hermes-cloud-mirror/skills/` |
| OpenClaw PC | sync.sh | `~/.openclaw-windows-browser/skills/` |
| OpenClaw Cloud | manual copy, fetched from the PC node and hash-checked (`agents-extra: openclaw-cloud`); first set 14 Dec 2026: remember, google-drive-stoicable, pr | `/data/.openclaw/skills/` (managed) and `/data/.openclaw/workspace/skills/remember` on the Hostinger box |
| Claude.ai / Desktop | upload a zip (`agents-extra: claude-ai`) | Customize > Skills; Claude Code then syncs it down to `~/.claude/skills/synced/` |
| Dot (ChatGPT) | upload (`agents-extra: chatgpt-dot`) | ChatGPT Skills |

Codex reads both `~/.agents/skills` and `~/.codex/skills`, so it can see the
shared `remember`, a single source for every host. Disable one copy
in `~/.codex/config.toml` (`[[skills.config]]` with `enabled = false`, which
`check-skill-budget.py` already honours) after checking the live config.

Claude.ai copies (saved 14 Dec 2026 from review cards): josh-decision-brief,
untrusted-content-quarantine and adversarial-review. Their frontmatter adds a
`metadata.source` pointer back here; the Claude.ai adversarial-review is a
condensed wording of the canonical one. Claude.ai copies are not drift-checked:
after changing one of these skills, propose it to Claude.ai again.

Delivery to a new agent or path is a change to `skills-contract.json`, reviewed
like any other PR.

## Drift detection

Three layers, all existing or added here, no new watcher:

1. **Source vs installed copies:** `sync.sh --check` (run by the daily rules
   check) compares every delivered `SKILL.md` with the repository. A copy an
   agent edited in place is reported as a CONFLICT and never overwritten. A skill
   renamed in `skills-contract.json` lists its old names under `legacy_names`,
   so a copy left by the old name is upgraded instead of reported as a conflict
   (for example `remember` replaces `remember-codex` and `remember-openclaw`).
2. **Ledger health:** `scripts/skill_ledger.py check` fails CI on invalid
   frontmatter, bad names, unknown agents, missing sources, upload-unsafe keys,
   and any secret or patient-data match. It warns on missing owner/version,
   never-verified or stale (over 120 days) skills, folder/name mismatches and
   possible clashes.
3. **Register:** `scripts/generate-skills-index.py --check` fails when
   `skills/INDEX.md` is out of date.

## Verifying and stamping

`python -B scripts/skill_ledger.py stamp --name <skill or skills/.../SKILL.md> --verified "<who>: <how>" [--bump patch|minor|major] [--owner <owner>]`
sets the fields without hand-editing YAML. Say how it was checked, honestly:

- `static walk-through and reference check (not run end-to-end)`: the steps were
  read on a test task and every repo file, script and rule ID it names exists.
  Paths on the PC or cloud hosts are not checked.
- `ran on a test task in <agent>`: the skill was actually invoked and worked.

38 entries (34 skills plus 4 companion files) are currently tracked in `skills-contract.json` (23 were originally stamped at the first level on 14 Dec 2026).

## Daily scan

The daily rules check runs `skill_ledger.py scan --days 7`, which looks in each
agent's own skill folders for skills written or changed in the last week and
reports a housekeeping line when there is anything to harvest. It is read-only.

## Promoting a skill an agent wrote itself

Hermes (`skill_manage`, `/learn`) and OpenClaw (Skill Workshop) write their own
skills, and Claude Code can edit skill files. Those stay local until promoted:

1. **Harvest (read-only first):**
   `python -B scripts/skill_ledger.py harvest --agent hermes-local --from <agent skills folder> --since <date>`
   lists new and changed skills. Anything with a secret or patient-data match,
   or a binary file, is **held back** and reported by file and pattern class
   only. Add `--apply` to stage the screened files with a `HARVEST.json` receipt.
   The command reports the candidate directory under
   `%LOCALAPPDATA%/skill-ledger/candidates` on Windows or
   `${XDG_DATA_HOME:-$HOME/.local/share}/skill-ledger/candidates` elsewhere.
   Existing files in the legacy `skills/_candidates/` directory stay in place.
   Reharvest from the original source to stage a fresh copy for review.
2. **Review on a branch:** a reviewer that is not the authoring agent reads the
   candidate, removes anything personal or machine-specific, merges it with any
   existing canonical skill, bumps `version`, sets `owner`, and moves it into
   `skills/<name>/` (deleting the candidate folder).
3. **Deliver:** add its targets to `skills-contract.json`, run
   `scripts/generate-skills-index.py`, and open a PR. CI runs the gate.
4. **Merge:** keep the independent skill review in step 2. Once required checks
   pass and all review threads are resolved, follow the repository's merge rules.
   A skill that could harm a patient, expose patient data/keys, or weaken a safeguard needs independent review under the [Agent contract](../AGENT-CONTRACT.md#rules) (two rounds max; weakening a hard line is not allowed).
   Hermes Cloud skill activation needs no Josh step.
5. **Verify:** after `sync.sh` delivers it, run it once on a test task in at
   least one agent and set `last-verified`.

If an agent edited a delivered copy in place, `sync.sh --check` shows the
conflict; harvest that agent's folder to bring the edit back through review
rather than overwriting it.

## Screening

`check` and `harvest` scan every text file in a skill with the shared
`sensitive-patterns.json` secret patterns (plus private-key blocks) and the
shared `patient_filter.py` (store/send tier). Findings never print the matched
text. Reviewed false positives (vendored documentation examples, synthetic test
cases) go in `skills/screen-allow.json` with a reason; each entry is bound to
the file's exact SHA-256, so any edit voids it. Real secrets or patient details
are removed, never allow-listed.

## Uploading to Claude.ai or ChatGPT

`python -B scripts/skill_ledger.py package --name <skill> --out <folder>` builds
`<skill>.zip` with the folder as the zip root, after refusing non-spec keys and
screening hits. Upload it at Customize > Skills (Claude.ai) or the ChatGPT
Skills page, then add the agent to `agents-extra`.
