---
name: notion-task-ledger
description: Use when updating tasks. Keep one canonical Notion row.
version: 1.0.0
author: Josh (BigSimmo), Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [notion, task, ledger, reconciliation, status]
    related_skills: []
---

# notion-task-ledger

Maintain the canonical task ledger for Josh's dot conversation and the four project boards.

## When to use

- Use when recording, updating, closing, or reconciling any task in the ledger.
- Use when Josh asks what is blocked, what needs him, or what is in progress for a project.
- Use when a verified task report or a Josh decision arrives and the ledger must reflect it.
- Do not use for notes, docs, or calendar entries: those are separate Notion surfaces.

## Authority

- Treat Notion as authoritative for current task state.
- Keep task state, blockers and next actions only in this ledger (L1); never mirror status changes into Supermemory. A task is not a durable fact.
- Only the parent Coordinator may write built-in memory or Supermemory, following memory-curation-discipline. A notable settled decision may have a separate decision reference, never a task-status mirror.
- Never promote a candidate, a prepared patch, a passing test, or a merge into a "verified" claim without a receipt.

## Canonical data source

- Use the data source `collection://ef3ca511-c488-4aba-ba1f-a5e20767a333` (database "dot Task Ledger").
- Fetch the schema before writing: call `mcp__notion__notion_fetch` with `id: collection://ef3ca511-c488-4aba-ba1f-a5e20767a333`.
- Use the `collection://` form in queries and as `parent.data_source_id` when creating pages, as the current authenticated tool contract specifies.
- Treat the fetched `<sqlite-table>` block as the column contract; never guess property names or property IDs.
- Treat the project boards (Ward Flow Task Ledger, PsychSift Task Ledger, Caring Contacts Task Ledger, Communication Task Ledger) as filtered views of this one data source; never copy a row into a second board.

## Property contract

- `Task` holds the title.
- `Project` holds a single select value and is the exclusive owner of the task.
- `Status` holds a single select value.
- `Blocker` holds the exact unmet gate or permission, or is empty when there is none.
- `Next action` holds the smallest next step.
- `Owner` holds who performs that next step.
- `Source reference` holds where the task came from: objective, checkpoint path, conversation id (old rows); new rows hold one key as set out under Estate conventions.
- `Source task link` holds the URL of the originating task or ticket when one exists.
- `Evidence` holds older checkpoint receipts, each with its own timestamp.
- `Current verified receipt` holds the latest verified receipt for the task's current state.
- `Last verified` holds the reconciliation time as a date.
- Set `Last verified` through the expanded date columns `date:Last verified:start`, `date:Last verified:end`, `date:Last verified:is_datetime`.
- Leave the managed `Conversation` select (`This dot conversation`) out of every write.
- Leave a text property out of a write rather than sending an empty string.

## Allowed values

- Set `Status` to exactly one of: `In progress`, `Blocked`, `Needs you`, `Paused`, `Completed`, `Cancelled`.
- Set `Project` to exactly one of: `dot`, `Ward Flow`, `PsychSift`, `Caring Contacts`, `Communication`, `Unclassified`, and `Estate` (agent-estate build work) once the fetched schema shows it.
- Use `dot` only for cross-project assistant and setup work.
- Give every task exactly one project owner; never split a task across two `Project` values and never leave `Project` blank.
- Never invent a new `Status` or `Project` option.

## Query

- Use `mcp__notion__notion_query_data_sources` in SQL mode with the `data_source_urls` array and `?` placeholders for parameters.
- Call it as `{"data":{"mode":"sql","data_source_urls":["collection://ef3ca511-c488-4aba-ba1f-a5e20767a333"],"query":"SELECT \"Task\", \"Status\", \"Project\", \"date:Last verified:start\" FROM \"collection://ef3ca511-c488-4aba-ba1f-a5e20767a333\" WHERE \"Project\" = ? AND \"Status\" != ?","params":["Ward Flow","Completed"]}}`.
- Put `mode`, `data_source_urls`, `query`, and `params` inside the single `data` object and pass nothing at the top level.
- Bind every value with `?` and `params`; never interpolate user or task text into the SQL string.
- Quote table and column names with double quotes; reserve single quotes for SQL string literals.
- Use `mode: "rows"` when the answer depends on rich text, mentions, or link destinations that SQL strips.
- Repeat every needed filter in `WHERE`; saved-view filters do not apply to SQL.

## The rows-mode response shape (read this before parsing)

`mode: "rows"` returns each row as a **flat dict of property name → plain
value**. There is no nested `properties` object and there is **no `id` field**.

```json
{
  "Task": "Archive-on-demand workflow for any chat",
  "Project": "dot",
  "Status": "Completed",
  "Next action": "Say 'archive' in any chat and the hook injects the skill",
  "date:Last verified:start": "2026-11-04",
  "date:Last verified:is_datetime": 0,
  "url": "https://app.notion.com/p/40e7889e8a228104bdf2f7dec47b214f"
}
```

Consequences that will bite you:

- **The title is under the `Task` property**, not under a `type: "title"` key.
  Code written against the REST API shape reads every title as empty and then
  creates duplicates.
- **The page id is the last segment of `url`.** There is no `id` key to read.
- **Date properties are split** into `date:<name>:start` and
  `date:<name>:is_datetime`.

`/opt/data/scripts/notion_ledger_sync.py` handles all of this. Prefer it over
hand-rolling a parser.

## Writing to the ledger

**`notion-create-pages` takes `parent` at the TOP LEVEL**, not inside a page
object. The page object has `additionalProperties: false`, so a nested parent
fails with `Unrecognized key: "parent"`.

```json
{"pages": [{"properties": {...}}],
 "parent": {"type": "data_source_id", "data_source_id": "<collection:// URL>"}}
```

**`notion-update-page` requires a `command`.** For ledger fields use
`"command": "update_properties"`. Without it the call fails with
`Invalid option: expected one of "update_properties"|...`.

## Titles get mangled

A title ending in a bare filename is stored as a markdown link — `AGENTS.md`
becomes `[AGENTS.md](http://AGENTS.md)`. A literal string comparison then
misses the existing row and the task is created a second time.

Normalise before matching: strip `[label](url)` down to `label`, remove
emphasis and backticks, collapse whitespace, compare case-insensitively.
`notion_ledger_sync.py` has `norm_title` for exactly this.

## Estate conventions (22 Nov 2026, from lane L's design)

These apply to every ledger row from now on: new rows follow them, an old row is corrected when it is next touched. Estate rows are the existing 'Estate: ...' rows and any new estate-plan row; those 22 rows keep their titles.

- **Never create a database, data source, view or property.** The schema is fixed; a missing option or column goes to Claude Code (MASTER) as a question, not a schema change.
- **Owner is one name per row, from this list:** Josh; Hermes Cloud; Hermes local; OpenClaw; Codex; Claude Code (MASTER); Claude Code lane B..M (one name per lane); Claude desktop; Antigravity; Grok Bot; dots; Notion agent. Never "Unassigned", "Suggested: ...", two names in one cell, or a blank on an open row: if nobody has it, the owner is Claude Code (MASTER) until claimed.
- **Status words are exactly the six options.** There is no "not started": use `Paused` (it means it will not move until someone starts it), keep the words "not started" in `Next action`, not in the title, and move to `In progress` when work begins.
- **Row title:** verb plus outcome, under 80 characters, plain English. Estate work uses `Project` = `Estate` (live in the schema since 22 Nov 2026; the 22 existing Estate rows carry it; still fetch the schema first and never assume an option).
- **Source reference is one key, never prose:** a Crosswalk task id, `needs-josh:<date>-<lane>-<n>`, `estate:<lane>-<n>`, `v9:<line>` for a plan line, or `conv:<conversation id>` for a task born in a chat with no Crosswalk task. Match existing rows by that key first, then by normalised title; one row per plan line.
- **Evidence is a path, link or receipt id**, never a pasted log. No secrets, tokens, patient names or mailbox content in any title or body: titles are searched by every agent.
- **Read-back rule:** after every write, re-fetch the row and check Status, Owner, Project and the key fields match what you wrote; report a mismatch instead of writing again. A `needs-josh.md` line is closed in the file first, then the row is updated.
- **Direction is files to Notion:** `lanes\needs-josh.md`, the lane boards and the plan lines are the working record; the ledger follows them, never the reverse. If they disagree, the file wins and the row is corrected.
- **Only the row's owner updates it**, one exact row at a time, then reads it back. Exceptions: the coordinator (Claude Code (MASTER)) updates rows owned by Josh (after his answer in a chat he is typing in, and after the `needs-josh.md` line is closed), and the estate writer updates estate rows (the estate writer is the Claude Code (MASTER) coordinator chat, by hand; no scheduled job until a week of correct hand runs). An unowned row (owner Claude Code (MASTER) 'until claimed') is taken over by whoever claims it: the claimer sets Owner to their own name in the same write as their first update. A multi-day Crosswalk task has one row (Source reference = its id).
- **Do not open Josh's clinical or personal pages, and do not use Notion custom agents** (they use credits).
- **Weekly check (read only; run by Hermes Cloud's Monday clean-up; report counts to the coordinator, change nothing):** open rows whose Owner is empty, starts "Unassigned" or "Suggested", or contains "+", ";" or "/"; open rows with no Source reference older than 7 days.

## Find before you write

- Search by the stable task ID in `Source reference` or `Source task link` before creating anything.
- Constrain that search to the row's exclusive `Project` so a task never matches across boards.
- Run the search for the intended `Project` and for `dot` before creating a row.
- Update the existing row when the task ID matches; never create a duplicate row for the same task.
- Read the returned `Task`, `Status`, `Project`, and `date:Last verified:start` before writing.

## Write

- Create a row with `mcp__notion__notion_create_pages`, `parent.data_source_id` set to the ledger collection:// URL, and `properties` carrying `Task`, `Project`, `Status`, `Owner`, `Next action`, `Source reference`, and `Evidence`.
- Update a row with `mcp__notion__notion_update_page`, `command: "update_properties"`, `page_id` set to the row's page id, and only the properties that changed.
- On a status change, update the same row and write `Current verified receipt` and `Last verified` in the same call.
- Preserve unrelated fields on every write; send only the changed properties.
- Preserve `Last verified` and `Evidence` unless new evidence supports changing them; a reconciliation that found nothing new leaves `Last verified` untouched.
- Keep `Evidence` as the older checkpoint receipts with their original timestamps, and keep `Last verified` as the reconciliation time rather than a re-stated older receipt.
- Record a missing local session receipt as an explicit gap instead of inventing one.
- Never delete or archive a row to express a status change; set `Cancelled` or `Completed` and keep the history.

## Verify

- Re-query the row by its stable task ID and confirm `Status`, `Project`, `Owner`, `Next action`, `Current verified receipt`, and `date:Last verified:start` match what you wrote.
- Confirm exactly one row matches that task ID and that it carries exactly one `Project` value.
- Confirm no property you did not intend to change was altered, by comparing against the pre-write fetch.
- Confirm no task status was copied into Supermemory and no helper wrote built-in or long-term memory. Verify any separately authorized decision save through the parent-only curation procedure.
