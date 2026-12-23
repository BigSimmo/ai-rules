# Memory

## Weekly recall test

`scripts/memory_recall_test.py` checks that Supermemory returns Josh's **current** rules ahead of any replaced rule. It asks each question in `memory/recall-questions.json` of the `josh_preferences` space (top 3, memories mode). A question passes when a hit with a current marker ranks above every hit with a stale marker.

Run it weekly (the Sunday review is a good slot):

```
SUPERMEMORY_API_KEY=... python3 scripts/memory_recall_test.py
python3 scripts/memory_recall_test.py --from-file results.json   # score saved MCP/API results, no key
python3 scripts/memory_recall_test.py --dry-run                  # list questions, no API call
```

Options: `--namespace` (default `josh_preferences`), `-k` (default 3), `--questions`, `--from-file`, `--out` (default `./memory-recall-report.json`, gitignored). The key comes only from the `SUPERMEMORY_API_KEY` environment variable (not needed with `--from-file`). Offline tests: `python3 scripts/test_memory_recall.py`.

Each question may carry an optional `lane` (`personal`, `work`, `projects` or `system`); the scorer only validates it. Check a proposed save's lane and source lines offline with `python3 scripts/memory_lane_check.py <file>` (tests: `python3 scripts/test_memory_lane_check.py`).

Exit codes: `0` all pass, `1` any fail, `2` unverified (key missing, API error, bad question file, or invalid/incomplete `--from-file` input). Unverified is not a pass.

### Scoring saved results (`--from-file`)

Cloud sessions (using Supermemory MCP `search_memory` with `searchMode: "memories"`) and PC runs (using the REST API) share one scorer via `--from-file <results.json>`. Save the ranked results for every question in `memory/recall-questions.json` to a local JSON file outside git, then run:

```
python3 scripts/memory_recall_test.py --from-file results.json --namespace josh_preferences
```

Recommended file shape (keyed by question `id`):

```json
{
  "namespace": "josh_preferences",
  "results": {
    "merge-deploy": [
      {"memory": "Agents may merge any green PR once checks pass and a reviewer approves."}
    ],
    "main-push": [
      "Never push directly to main."
    ]
  }
}
```

Also accepted: `"results"` as a list of `{"id": "<question-id>", "hits"|"results"|"memories": [...]}` objects, or a bare mapping/list without the outer envelope. Each question's value may be a list of hit strings, a list of Supermemory result objects (`memory`, `content`, `text`, or `chunk`, skipping `isLatest: false`), or a raw API/MCP response object (`{"results": [...]}` / `{"memories": [...]}` / `{"structuredContent": {"results": [...]}}`).

The scorer applies the same `isLatest: false` filter and top-`k` slice as the live API path and writes the same report JSON. It fails closed with exit `2` (`UNVERIFIED`) if the file cannot be read, names another `--namespace`, omits any question, repeats an `id`, records a per-question `error`, or has an unexpected hit shape. Keep saved result files out of git.

### What FAIL means

A FAIL line names the question and whether a stale hit ranked first or no current hit was in the top 3. It means memory still serves an outdated or superseded rule. Fix it by retiring the stale memory with the retire tool (forget it, or supersede it with the current rule), then re-run. Do not edit the markers to make a FAIL go away unless the rule itself changed.

### Adding or changing questions

Edit `memory/recall-questions.json`. Each entry needs `id`, `question`, `current_markers`, `stale_markers` (may be empty), and `source` (document and date). Markers are case-insensitive substrings. Only Josh's rules: the loader rejects entries that trip the shared patient/secret filter. When Josh replaces a rule, update the question's markers in the same change and move the old wording into `stale_markers`.


## Weekly per-agent save and recall (JOSA-885)

The recall scorer above checks ranking for an existing space. The per-agent check verifies that an agent's own configured v5 writer and reader can round-trip a fresh marker in an isolated namespace. Record those bindings and the outcome on JOSA-885.

1. Confirm the runner's effective writer and reader on the target host. Both must support the same explicitly approved isolated namespace without changing their default scope or selecting another writer. Mark a runner blocked if either binding is unverified, legacy, or cannot be scoped.
2. After approval for the isolated destination, create one unique synthetic marker per agent and weekly run. Include its opaque ID in the marker text. Submit it once through that agent's configured writer and keep the returned receipt for the run. If the write outcome is uncertain, check recall for that marker before any further write.
3. Through that agent's configured v5 reader, search only the approved namespace. Allow up to five attempts with a 15-second delay between attempts for indexing. Require the exact marker ID and text from the same namespace to pass. An accepted write without exact recall is unverified.
4. Report the runner, writer and reader protocols, elapsed time, and pass or blocked with the reason. Keep raw payloads and search hits out of the report. Use synthetic mocks until the destination is approved. Scheduler activation needs separate approval and must use the existing weekly scheduling route.

## Retiring duplicates and replaced notes

Josh approved (19 Dec 2026 14:39 AWST) forgetting only **exact duplicates** and **replaced decisions**. Everything else is kept.

1. **Dry run** (default, no write calls): `python3 scripts/memory_retire.py [--namespace josh_preferences] [--max 50]`. Needs `SUPERMEMORY_API_KEY` (and optional `SUPERMEMORY_API_URL`). It writes a plan to `memory/plans/` and prints a short summary.
   - Exact duplicate = same text after lowercasing, removing punctuation and collapsing spaces; the newest copy is kept.
   - Replaced decision = a memory that matches `stale_markers` in `memory/supersede-map.json` while a *newer* memory in the same namespace matches that entry's `current_markers`. Add entries only with a dated source.
2. **Review** the plan (`selections[]`: id, reason, `kept_id`, text).
3. **Apply**: `python3 scripts/memory_retire.py --apply --plan <plan file>`. It refuses a plan older than 24h, from another namespace, listing more than `--max` ids, or whose memories changed since the dry run. It stops at the first API error. Each forget is appended to `memory/retire-log.jsonl` (id, namespace, reason, kept_id, timestamp, sha256; never the text).

**Undo.** The code base has no list, forget or restore route (the hook and `curated-memory` only use `/ns/<ns>/document` and `/ns/<ns>/search`). The tool lists with `POST /ns/<ns>/list/memories` and forgets with the v5 route `DELETE /ns/<ns>/memories` (JSON body `{"ids": ["<memory id>"]}`, one id per call; the legacy `/v3/documents/<id>` route is no longer used). Both are marked `TODO-verify` in `scripts/memory_retire.py` and `ROUTES_VERIFIED` stays `False`; confirm them live (a throwaway memory, count 1, no `errors`) before the first apply. Restore support is unknown, so treat a forget as permanent. The log keeps hashes only, so re-saving needs the original dry-run plan, which holds the text. Keep plans and the log out of git (both are in `.gitignore`).

### Dry run from an export (when the REST list route doesn't fit)

The live PC run on 20 Dec refused with "unexpected memory shape": the old document list route returned documents, not memory entries; the tool now uses `POST /ns/<ns>/list/memories`. Until that route is confirmed live, save the space's memories with the Supermemory MCP `list_memories` tool (fields `id`, `memory`, `createdAt`) to a local JSON file outside git, then run `python3 scripts/memory_retire.py --from-file <export.json>`. This only writes a plan; `--from-file` never applies. Forgetting stays a separate, approved step using memory-level ids.
