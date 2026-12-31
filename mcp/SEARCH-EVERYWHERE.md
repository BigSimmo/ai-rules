# Search everywhere: one search connector for all agents

- **Status:** 12 Dec 2026. The local door is built and live on Josh's PC (PR 315). The cloud door is built in `cloudflare-edge-hub` PR 10 and stays off until the PR is merged through normal review and the deployment is verified. The design below is the full plan; "Build notes" says what each door reaches today.
- **Asked for by:** Josh, 12 Dec 2026 ("a search connector also that pulls across everywhere"; then "add Google Drive ... as well as OneDrive").
- **Owner lane:** L1 (Access & Shared Tools). Recorded in `mcp/manifest.json` as T34, with `mcp/fn-ledger.json` regenerated.

## Goal

One tool, `search_everywhere`, that any agent can call with a plain query. It asks every source in parallel and returns a single ranked list of short results (source, title, snippet, date, link). Agents then open a result with that source's own tool. It is read-only: it never writes, moves, sends or deletes anything.

## Two doors, one design

| Door | Who uses it | Where it runs | What it can search |
|---|---|---|---|
| **Local** | PC agents: Claude Code, Codex, Antigravity, Grok CLI and Hermes Local and Copilot CLI (Gemini CLI left out by Josh, 12 Dec 2026) | Josh's PC, mounted on the existing Codex hub (`127.0.0.1:8746/search`); no extra server copies | Every source below, under the rules that already apply on the PC |
| **Cloud** | Cloud agents: Hermes Cloud, OpenClaw, Dot (and Grok Bot) | The existing cloud MCP gateway (`mcp.joshsimpson.me`), per-client allow-list and own expiring token, like the current edge hub clients | Planned: every source **except** the cloud exclusions below, with every result filtered. Today (PR 10): personal mail, WA Health mail, Paperclip and the public Clinical RAG library; the rest report `unavailable` |

Both doors read one shared exclusion list from this repo, so the two can't drift apart.

## Source map (how each is reached today, and what the search uses)

Facts below come from `mcp/manifest.json`, the working rules and skills as of 8 to 11 Dec 2026. The "Cloud door" column is the planned coverage; what the cloud door reaches today is in "Build notes".

| # | Source | Reached today by | Local door | Cloud door |
|---|---|---|---|---|
| 1 | Notion (pages; the old task ledger is archived) | Notion MCP (`mcp.notion.com`), per-client token | Yes | Yes, filtered |
| 2 | Google Drive (`josh@stoicable.com`) | `drive-store scan` (PC; Cloud Hermes via Composio), Composio `googledrive`, claude.ai Drive connector | Yes, via `drive-store scan` (already redacts and blocks clinical folders) | Yes, via `drive-store scan` only; `Health WA\Patient documents` and `Clinical-OCR-*` never searched |
| 3 | OneDrive (personal) | Synced on the PC; Composio `one_drive_*` (read-only recall only) | Yes, read-only, via the Windows Search index of the synced folder | Yes, read-only, filtered, only if the Composio OneDrive link is confirmed to be the personal account |
| 4 | OneDrive (Department of Health) | Synced on the PC only | Yes, read-only, titles and snippets only | **Never** |
| 5 | Zotero library | Local MCP `127.0.0.1:8744`; cloud gateway `zotero_search` | Yes | Yes |
| 6 | ~~Crosswalk notes~~ retired 15 Dec 2026 (notes are Supermemory, row 12) | none | No | No |
| 7 | ~~Crosswalk posts, tables~~ retired 15 Dec 2026 (tasks are in Paperclip, row 8) | none | No | No |
| 8 | Paperclip tasks and documents | Cloud Paperclip since 11 Dec (`paperclip-mcp.joshsimpson.me`); Codex hub route | Yes | Yes |
| 9 | Clinical RAG library (guidelines, SOPs) | PC hub `127.0.0.1:8746/clinical-rag` (online library); cloud `mcp.joshsimpson.me/rag-private/mcp` | Yes | Yes |
| 10 | Personal mailboxes (`personal`, `examined_learning`, `stoicable`, `psychexplained`; Curtin is not in the mail archive index, so it isn't searched) | `outlook-local` `127.0.0.1:8742`; cloud gateway `mail_*` tools | Yes | Yes, snippets only, filtered |
| 11 | WA Health mailbox (`wa_health`) and mail archive index | `outlook-local` on the PC; cloud gateway `mail_*` tools | Yes | Yes, snippets only, patient details dropped (Josh, 12 Dec 2026) |
| 12 | Supermemory memories | Supermemory search API with the key Josh enters in `set-supermemory-key.ps1` | Yes, once the key is set | Yes since 14 Dec 2026, through the PC door; each hit is labelled with its space and spaces are never merged |
| 13 | GitHub (all `BigSimmo` repositories, private included): issues, pull requests, code | `gh` CLI sign-in on the PC | Yes, read-only (`gh search` only) | Yes, through the PC door |

## Cloud exclusions (firm)

These never reach a cloud agent through this tool, whatever the query or client (Supermemory left this list on 14 Dec 2026: Josh asked for Supermemory and GitHub to be searchable by every agent, read-only):

1. Drive `Health WA\Patient documents` and any `Clinical-OCR-*` folder.
2. The Department of Health OneDrive.
3. Any result the patient filter blocks (below).

Change, 12 Dec 2026: Josh chose (decision card in the search-connector build session) to let cloud agents search the WA Health mailbox and the Outlook archive index, matching his 12 Dec 09:55 AWST approval of WA Health mail access (draft PR 306). WA Health results are snippets only, every result passes the patient filter and blocked results are dropped, and WA Health mail stays draft-only for sending. The Isolation rule in `skills/wa-health-mail-draft/SKILL.md` must be updated to match (PR 306).

## Filtering on the cloud door

- Every title and snippet passes the same store/send patient filter the edge hub already uses (`checkStoreSendPatientData`, mirroring `patient_filter.py`), plus `redactSecrets`. A blocked result is dropped, not masked, and the response says how many were dropped.
- Snippets are capped (about 300 characters); no full documents, no attachments.
- Excluded sources are skipped before any request is made, so nothing from them leaves the PC.
- A content-free audit line per call: client, time, sources asked, result counts. Never the query text or results.

## Behaviour

- Filters (14 Dec 2026): `sources`, `since` and `until` (a date range); results come back as one merged list with dates, plus a status for each source.
- New sources (14 Dec 2026): `pc_files` lists files in Documents, Desktop, Downloads and D:\Repos only. Secrets (D:\secrets, `.ssh`, `.env`, key files), clinical folders (HealthWA-Attachments, Therapy) and PsychSift copies (D:\Repos\*psychsift*, D:\Repos\Database, D:\Repos\_backups) never come back. `calendar_personal` and `calendar_wa_health` read Outlook calendars, split by mailbox domain like mail, and return subject, time and place only (never body, attendees or organiser). The default window is 30 days back to 90 days ahead, or `since`..`until`.
- Cloud agents (Josh, 14 Dec 2026): `pc_files` and both calendars now reach the cloud door too, with no WA Health-specific filter. The general cloud rules still apply to them as to every source: any result the patient filter flags is dropped, secrets are removed, and excluded folders never come back. The patient check stays on for the WA Health calendar and mail; only Josh can turn it off. Only `onedrive_doh` stays cloud-excluded. The edge hub must list these sources in `PC_DOOR_SOURCES` (and mirror `exclusions.json`) before cloud agents see them.
- Names-only index (Josh, 14 Dec 2026): `onedrive_personal` and `pc_files` answer from a list of file names and paths (never contents) that the PC rebuilds every 10 minutes (`name-index.mjs`, `name_index_*` in `exclusions.json`), stored at `%LOCALAPPDATA%\search-everywhere\name-index-<source>.json`. A search reads it from memory in milliseconds. Excluded paths are never written to it; build folders (`node_modules`, `.git`, `venv` and similar) and hidden folders are skipped; one pass runs for at most 2 minutes, and an unfinished walk is saved (`name-index-<source>.partial.json`) and carried on 30 seconds later until every folder is read (a single pass covered only about a third of OneDrive on the busy PC, 14 Dec 2026); a walk stops for good at 400,000 entries. The file stores each folder once, so it stays small in the hub's 96 MB heap. Several processes share one walk: a pass is skipped when the file on disk is already fresh, a lock file stops two at once, and each folder gets an equal share of the budget. Windows Search (names and contents, 11 to 20 s on a busy PC) answers instead before the first index exists, when it is over 3 hours old, or when a local-door caller named the source and no file name matched (so the key-leak saved search still looks inside files). That content search keeps the file source's own 20 s limit instead of the 12 s search deadline, which it could never meet on the busy PC (14 Dec 2026). The cloud door never asks for that content search, and `cloud_titles_only_sources` (`pc_files`, `onedrive_personal`) strips any snippet there, so cloud agents get file names and paths only.

- Paperclip (14 Dec 2026): the local door asks Paperclip's issues API for only `limit` issues (GET, read-only), like the cloud door (edge hub PR 27), instead of the list tool that returned every match (~110 KB, ~12 s). The list tool stays as a fallback.
- Each source gets its own time limit (about 8 seconds). A slow or failed source doesn't hold up the rest; the response lists which sources answered.
- The whole search answers within 12 seconds (`search_deadline_ms`) on both doors; a source still running then is marked timed out and the rest are returned. On the cloud door no source may run past 15 seconds (`cloud_source_timeout_ms`).
- Each source's raw answer is kept for 90 seconds (up to 200 entries), keyed by source, query, limit and dates, so a repeated search doesn't start the same slow programs again. Door filters run on every call, cached or not. Mail and calendar answers are never cached, and failed answers aren't kept. The Outlook store list used by the calendar search is kept for 10 minutes.
- Optional arguments: `sources` (pick some), `since` (date), `limit` (default 20).
- Respects the emergency stop (ESTOP): when it is on, the tool returns nothing.
- No new credentials are printed, logged or stored in config files; it uses the credential references already listed in the manifest.

## Tests before switch-on

1. A synthetic record with a fake UMRN and name, placed in a test note, is dropped from cloud results and counted as dropped.
2. A cloud query naming an excluded source (DoH OneDrive) never calls it; WA Health mail results that carry patient details are dropped and counted.
3. A cloud query never returns a path under the excluded Drive or OneDrive folders.
4. With one source made to time out, the others still return.
5. ESTOP on returns nothing.
6. Existing suites still pass: `test-patient-filter.py`, `test-patient-filter.mjs`, `mcp/test-manifest.py`.

## Rollout

1. Build the shared core and the local door on the PC; run the tests.
2. Add the cloud door to the gateway on a branch with a draft PR; deploy only with Josh's yes.
3. Switch it on client by client; record each in `mcp/manifest.json` (`keep_list_coverage` style notes) and regenerate `mcp/fn-ledger.json`.
4. Coordinate with the open task that gives OpenClaw and Dot their own RAG keys: the cloud door calls RAG through the gateway route, so it doesn't need a second key.

## Build notes (12 Dec 2026)

- **Local door** uses the configured endpoint (verify with a read-only MCP `tools/list` and confirm `search_everywhere` before use) at `http://127.0.0.1:8746/search` on the Codex hub. The core is `mcp/search-everywhere/` (`core.mjs`, `local-adapters.mjs`, `mcp-handler.mjs`, `exclusions.json`); the hub imports it and reuses its existing routes, so no second copy of any server starts.
- **Mail** on the local door goes through the Outlook archive index by mailbox key (`mail_personal`, `mail_wa_health`), because a live Outlook search needs a 30-second session start. A personal-mail search never asks the `wa_health` key. Curtin is not in the index.
- **Drive** searches the `ai`, `library` and `root` scopes in parallel; the slow `emails` scope is skipped.
- **DoH OneDrive** is not in Windows Search, so it is matched by file name only, with an empty snippet.
- **Crosswalk** (`notes`, `crosswalk`) is retired; both sources answer `unavailable` and nothing calls `mcp.crosswalk.to`.
- **Supermemory** is its own source, `supermemory`. Agents keep their own Supermemory keys; search uses a separate key Josh enters with `set-supermemory-key.ps1` (Windows Credential Manager, never shown or logged). Until it is set, the source reports "key not set". It searches each memory space Josh named (josh_preferences, codex_continuity, psychsift_engineering, wardflow_design, caring_contacts_engineering, communication_engineering, hermes) side by side, because a search that names no space found nothing on 12 Dec 2026.
- **Results** take turns between sources so one busy source cannot fill the list. Each client's config URL carries `?client=<name>` so the audit line can say who searched (never what).
- **Cloud door** lives in the cloud gateway repo (`edge-platform` PR 10, not deployed until Josh says yes); it mirrors `exclusions.json`. It reaches personal mail, WA Health mail, Paperclip and the public Clinical RAG library today. Notion, Drive, personal OneDrive, Zotero, Crosswalk and the mail archive index report `unavailable` because the gateway has no search route for them yet; adding one is a separate change.

## Saved-search alerts (14 Dec 2026)

Josh picked three saved searches. They run daily at 7:30 AM AWST (scheduled task `SearchEverywhere_SavedAlerts`, installed by `search-everywhere/install-saved-alerts.ps1`) through the local door:

- **Renewals and expiry:** personal mail and the personal calendar only (never WA Health), for renewal, expiry, invoice and due.
- **Key leaks:** GitHub and PC files, for common key prefixes. This is a backup to the daily leak alarm and reports the pattern and the file or repo path only, never a value.
- **Agent errors:** Paperclip tasks and notes, for failed, timeout and blocked.

When anything is new since the last run, it creates ONE unassigned Paperclip task in Agent Ops titled "Saved-search alerts, <date>". The task lists titles only; patient details are already masked by core. It never writes to Crosswalk. The first run only records a baseline. State (hashes only) is kept in `%LOCALAPPDATA%\search-everywhere\saved-alerts-state.json`. `node mcp/search-everywhere/saved-search-alerts.mjs --dry-run` prints counts and writes nothing.


## Local hub Supermemory v5 cutover

The Search Everywhere adapter supplies one namespace per search. The installed Codex hub in `%USERPROFILE%\.codex\scripts\local-mcp-hub.mjs` already sends `POST /ns/{namespace}/search`. The 21 December cutover is recorded in [PR #739](https://github.com/BigSimmo/ai-rules/pull/739).

The [draft hub patch](search-everywhere/local-hub-supermemory-v5.patch) targets that v5 installation. It preserves the previous memories mode (used when the adapter names no search mode) and ranking defaults, leaves `threshold` unset so Supermemory v5 keeps its current default (0.3, avoiding a `0.6` override that would drop 0.3–0.6 hits), validates the namespace supplied by the adapter, and passes caller cancellation to the HTTP request.

For an approved install, back up the installed script and record its SHA-256. From a staging directory containing a copy at `scripts/local-mcp-hub.mjs`, run `git apply --check <absolute-patch-path>`, `git apply <absolute-patch-path>`, and `node --check scripts/local-mcp-hub.mjs`. Confirm that the loaded adapter passes `namespace` to `memorySearch`. Install the checked copy and restart only the hub using the existing `Codex_Local_MCP_Hub` scheduled task. Confirm that `/search` advertises `search_everywhere` and run the focused adapter and mocked transport checks. Authenticated recall requires the approved synthetic destination. To undo the draft's changes, restore the backed-up v5 copy and restart the same hub.
