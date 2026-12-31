# Skill name clashes and renames (Lane F, batch A)

## Rename
| Old path (live Hermes) | New name (this branch) |
|---|---|
| `skills/josh-ops/github-pr-workflow` (v2.0.0, 18 lines) | `skills/hermes/josh-ops/josh-github-pr-workflow` (frontmatter name `josh-github-pr-workflow`, v2.1.0) |
| `skills/github/github-pr-workflow` (381 lines, upstream) | unchanged; keeps the name `github-pr-workflow` |

The old file had no self-references. The new copy only changes the name, title and version, and adds `related_skills` (including the upstream `github-pr-workflow`).

## Delete at delivery (do NOT do it now)
After `josh-github-pr-workflow` is installed in live Hermes, delete the old `skills\josh-ops\github-pr-workflow` folder (copy it to `C:\Users\joshs\Backups\claude-work\<task>` first). Until then both exist and the clash remains.

Callers to update when the old copy goes: `josh-ops/ward-flow-dev-loop/SKILL.md` (its `related_skills` and the "see `github-pr-workflow`" line) should point to `josh-github-pr-workflow`. `unblock-pull-request` and `pr-sweep` were retired on 31 Dec 2026 (kept in `archive/retired-skills-20261231/`); use `pr`. The upstream `github/*` skills keep pointing at the upstream `github-pr-workflow`; that is correct.

## Dead link
`skills\research` is a symlink to `/c/Users/joshs/.agents/skills/research`, which does not exist. Not touched. At delivery, remove the link or restore its target (lead decides).

## Other clashes found (scan of `^name:` lines in live skills)
- Exact duplicate names: only `github-pr-workflow`.
- Extra names inside one skill file, not real clashes: `design-md` and `Heritage` (both in `creative/design-md`); `my-skill-name` (an example inside `hermes-agent-skill-authoring`); `security-reviewer` (a sample inside `claude-code`). Low risk; tidy later.
- Overlapping purpose, different names (not clashes): `github-pr-workflow` / `pr-review` / `github-code-review`; `github` (software-development) vs the `github/` category; `conversation-archive` vs `chat-threads`; `incident-response-runbook` vs `self-healing-and-watchdogs`; the top-level `pr` and `repos` stubs vs the GitHub skills. Descriptions were not compared line by line; review before merging any.
