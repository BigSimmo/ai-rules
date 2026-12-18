---
name: notion-task-ledger
description: RETIRED for new tasks — Paperclip holds every task and every request to an agent; use only to pause/close legacy Notion dot Task Ledger rows or inspect read-only mirrors.
version: 1.1.0
author: Josh (BigSimmo), Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [notion, task, ledger, reconciliation, status]
    related_skills: []
---

# notion-task-ledger

> **Status: RETIRED for new tasks (10 Dec 2026).** **Paperclip** holds every task, every request to an agent and its discussion (12 Dec 2026). **Notion** is Docs-only (SOPs, Prompt Vault, and read-only Rules Register mirror). **Crosswalk** (`joshagentshq`) is for Josh's inbox, shared notes (`lessons`, `deferred`, map), keys and alerts; never tasks, not even as a fallback (an agent Paperclip can't wake gets a Crosswalk post naming its JOSA issue). **Todoist** is personal only.

Legacy reference for pausing, closing, or inspecting existing rows in the retired `dot Task Ledger`.

## When to use

- Use **only** when looking up, pausing (`Paused`), or closing (`Completed` / `Cancelled`) an existing legacy row in `dot Task Ledger` (for example, marking a legacy row paused on deferment).
- **Never create new rows or new schemas** in Notion for tasks; create and track all live coding and ops tasks in **Paperclip** (`paperclip-handoff`).
- Do not use for notes, docs, or calendar entries: those are separate Notion Docs surfaces.

## Authority

- **Paperclip** holds every task, every request to an agent and its discussion; **Notion** is Docs-only plus a read-only Rules Register mirror (never a new task ledger; legacy `dot Task Ledger` rows are only paused or closed, never added). **Crosswalk** (`joshagentshq`) is for messages, shared notes, keys and alerts, never a second task list; deferred work stays in the Crosswalk `deferred` table; **Todoist** is personal.
- Keep live task state, blockers, and next actions strictly in **Paperclip** (never Crosswalk, not even when Paperclip is down: keep the work in your session and put it on its issue when Paperclip returns; only pause/close existing legacy Notion rows); **never** mirror task status changes into Supermemory. A task is not a durable fact.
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
- `Source reference` holds one stable key: a Paperclip/Crosswalk task id, `estate:<id>`, or `conv:<conversation id>` for a task born in a chat with no external ticket.
- `Source task link` holds the URL of the originating task or ticket when one exists.
- `Evidence` holds older checkpoint receipts, each with its own timestamp (path, link, or receipt id — never pasted logs).
- `Current verified receipt` holds the latest verified receipt for the task's current state.
- `Last verified` holds the reconciliation time as a date.
- Set `Last verified` through the expanded date columns `date:Last verified:start`, `date:Last verified:end`, `date:Last verified:is_datetime`.
- Leave the managed `Conversation` select (`This dot conversation`) out of every write.
- Leave a text property out of a write rather than sending an empty string.

## Allowed values

- Set `Status` to exactly one of: `In progress`, `Blocked`, `Needs you`, `Paused`, `Completed`, `Cancelled`.
- Set `Project` to exactly one of: `dot`, `Ward Flow`, `PsychSift`, `Caring Contacts`, `Communication`, `Estate`, `Unclassified`.
- Use `dot` only for cross-project assistant and setup work; use `Estate` for agent-estate infrastructure and build work (verify against the fetched schema first).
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
- If rows or view mode returns `has_more: true` without a usable `next_cursor`, restart from the first page in SQL mode. Page large data sources with `ORDER BY url LIMIT ? OFFSET ?`, advancing the offset by the number of rows returned until SQL returns a short or empty page. If SQL cannot preserve the needed filters or fields, report that the result is partial.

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
becomes a markdown link with an http URL. A literal string comparison then
misses the existing row and the task is created a second time.

For display only, normalise titles: strip the link wrapper down to its label, remove
emphasis and backticks, collapse whitespace, compare case-insensitively.
`notion_ledger_sync.py` has `norm_title` for exactly this.

## Estate conventions

- **Never create a database, data source, view, or property.** The schema is fixed; escalate missing options or columns to Josh or Hermes Cloud (coordinator) instead of altering schema.
- **Owner is one name per row** from the active roster: `Josh`, `Hermes Cloud`, `Hermes local`, `OpenClaw`, `Codex`, `Claude Code`, `Antigravity`, `Grok`, `Paperclip`, `dots`, `Notion agent`. Never write `"Unassigned"`, `"Suggested: ..."`, two names in one cell, or leave `Owner` blank on an open row (default unclaimed coordinator ownership to `Hermes Cloud` until claimed).
- **Status words are strictly the six options.** There is no `"not started"`: use `Paused`, keep `"not started"` in `Next action` (not the title), and move to `In progress` when work begins.
- **Row title:** verb plus outcome, under 80 characters, plain English. Estate work uses `Project` = `Estate` (verify against the fetched schema first).
- **Source reference is one key, never prose.** Never select a row by title or use it to break a tie. A conversation key can cover several tasks.
- **Evidence is a path, link, or receipt id**, never a pasted log. No secrets, tokens, patient names, or mailbox content in any title or body.
- **Read-back rule:** after every write, re-fetch the row and confirm `Status`, `Owner`, `Project`, and key fields match what you wrote; report a mismatch instead of blindly retrying.
- **Only the row's owner (or Hermes Cloud coordinator for Josh-owned/unclaimed rows after Josh's explicit answer) updates it**, one exact row at a time, then reads it back.
- **Do not open Josh's clinical or personal pages, and do not use Notion custom agents** (they consume credits).
- **Weekly check (read-only; Hermes Cloud Monday clean-up):** report open rows with empty/invalid `Owner` (`Unassigned`, `Suggested`, `+`, `;`, `/`) or missing `Source reference` older than 7 days; change nothing automatically.

## Find before updating legacy rows

- Search by the stable task ID in `Source reference` or `Source task link` before updating an existing legacy row.
- Constrain that search to the row's exclusive `Project` so a task never matches across boards.
- Run the search for the intended `Project` and for `dot` to locate the exact legacy row.
- Before any write, collect all exact key hits from both searches across every page. If either search is partial, a field is missing, a link disagrees with the key or the project is ambiguous, stop without writing.
- Count distinct page IDs. Repeated hits for the same page must agree on its single project and key. With zero hits, stop. With multiple pages, stop and list only safe candidate references privately for the owner. Never choose the first hit. For a conversation key, also confirm the requested task against independent task evidence or an owner-specified page ID.
- The offline preflight in `scripts/legacy_match.py` takes only `page_id`, `project` (one exact value) and `key` for each candidate. Pass `complete=True` only after both searches finish. Treat `None` as a stop. A unique ID identifies a candidate only. Re-fetch that page and repeat the uniqueness check immediately before updating. Stop if the ID or task identity changed. Keep owner and write restrictions in force.
- Never create a new or duplicate Notion row for any task; update/pause/close only existing legacy rows (create live tasks in Paperclip instead).
- Read the returned `Task`, `Status`, `Project`, and `date:Last verified:start` before writing.

## Write

- **Do not create new rows** in `dot Task Ledger` (retired for new tasks; route new tasks to Paperclip).
- Update an existing legacy row (only to pause or close it) with `mcp__notion__notion_update_page`, `command: "update_properties"`, `page_id` set to the row's page id, and only the properties that changed.
- For a deferred legacy row, set `Status` to `Paused` and `Next action` to `Deferred: <reason>`.
- On a status change, update the same row and write `Current verified receipt` and `Last verified` in the same call.
- Preserve unrelated fields on every write; send only the changed properties.
- Preserve `Last verified` and `Evidence` unless new evidence supports changing them; a reconciliation that found nothing new leaves `Last verified` untouched.
- Keep `Evidence` as the older checkpoint receipts with their original timestamps, and keep `Last verified` as the reconciliation time rather than a re-stated older receipt.
- Record a missing local session receipt as an explicit gap instead of inventing one.
- Never delete or archive a row to express a status change; set `Cancelled` or `Completed` and keep the history.

## Verify

- Re-fetch the same page ID, re-query by its stable task ID and confirm `Status`, `Project`, `Owner`, `Next action`, `Current verified receipt`, and `date:Last verified:start` match what you wrote.
- Confirm exactly one row matches that task ID and that it carries exactly one `Project` value.
- Confirm no property you did not intend to change was altered, by comparing against the pre-write fetch.
- Confirm **no** task status was copied into Supermemory and no helper wrote built-in or long-term memory. Verify any separately authorized decision save through the parent-only curation procedure.
