# Supermemory space hygiene

The account is at the 50-space cap. Many spaces are ephemeral checkout names
(`repo_josa_722_*__<hash>`, `repo_scratch__*`, `repo_approval_probe__*`,
`josa885_canary`). Seven spaces have documents with 0 extracted memories.

**Do not delete any space or document until Josh approves the exact list.**

## Where tags are generated

This repository does **not** mint `repo_<folder>__<hash>` tags.

| Writer | File |
| --- | --- |
| Codex plugin `codex-supermemory` | [supermemoryai/codex-supermemory `src/services/tags.ts`](https://github.com/supermemoryai/codex-supermemory/blob/main/src/services/tags.ts) (`getGeneratedProjectTag`) |
| Claude Code plugin `claude-supermemory` | [supermemoryai/claude-supermemory `plugin/hooks/lib/container-tag.js`](https://github.com/supermemoryai/claude-supermemory/blob/main/plugin/hooks/lib/container-tag.js) (`getGeneratedContainerTag`) |
| Cursor plugin | [supermemoryai/cursor-supermemory `src/tags.ts`](https://github.com/supermemoryai/cursor-supermemory/blob/main/src/tags.ts) |
| OpenCode plugin | [supermemoryai/opencode-supermemory `src/services/tags.ts`](https://github.com/supermemoryai/opencode-supermemory/blob/main/src/services/tags.ts) |

Those plugins use the checkout folder name. A Codex worktree named after a
Paperclip task (`josa_722_...`) therefore creates `repo_josa_722_*__<hash>`.
Scratch and approval-probe folders do the same.

This repo's Antigravity/Grok hook (`hooks-src/supermemory_hook.py`) already maps
verified remotes onto `psychsift_engineering`, `wardflow_design`,
`caring_contacts_engineering` and `communication_engineering`, and otherwise
uses `codex_continuity` or `grok_bot`. Changing that hook is owner-only.
The dry-run mapper also keeps clinical, WA Health and Communication worktree
tags in those isolated spaces. Unknown or sensitive-looking names stay
isolated rather than collapsing into shared continuity.

## Target map (about six domains)

| Domain | Canonical space | Keep separate? |
| --- | --- | --- |
| Preferences | `josh_preferences` | yes |
| Estate ops | `codex_continuity` | shared continuity |
| Clinical knowledge | `clinical_notes` (plus existing `healthwa_documents` / `wa_health`) | clinical only |
| Per-repo | `repo_ai_rules` and other durable `repo_<name>` spaces | one per real repo |
| Agent episodic | existing client spaces (`hermes`, `grok_bot`, `openclaw_josh`, `repo_antigravity_personal`) | per client |
| Isolated products | `psychsift_engineering`, `wardflow_design`, `caring_contacts_engineering`, `communication_engineering` | **always separate** |
| Isolated clinical | `clinical_notes`, `healthwa_documents`, `wa_health` | **always separate** |

Worktree UUIDs and hashes are stripped before mapping. PsychSift, Ward Flow,
Caring Contacts, Communication and clinical spaces never collapse into estate
ops. Only clearly scratch, probe, canary or temporary names are prune
candidates.

## Dry run

```
python scripts/supermemory_space_hygiene.py --inventory spaces.json
```

`--from-api` is a read-only list and needs `SUPERMEMORY_API_KEY`. The script
refuses `--delete`.

## Migration plan (needs Josh's yes before any delete)

1. Export the live space list (read-only).
2. Run the dry-run script and save the JSON report.
3. Copy memories from each ephemeral space into its canonical space, if any
   durable notes are present. Leave isolated product spaces untouched.
4. Ask Josh to approve the exact prune list.
5. Only after that yes, delete the approved empty or ephemeral spaces.
6. Point Codex/Claude project config (`projectContainerTag` / `repoContainerTag`)
   at the canonical names so new worktrees stop creating spaces.

Until step 6 lands in the third-party plugins or local plugin config, new
worktrees can still mint spaces. This repository cannot change those plugin
sources.
