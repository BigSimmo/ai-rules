# Memory

## Weekly recall test

`scripts/memory_recall_test.py` checks that Supermemory returns Josh's **current** rules ahead of any replaced rule. It asks each question in `memory/recall-questions.json` of the `josh_preferences` space (top 3, memories mode). A question passes when a hit with a current marker ranks above every hit with a stale marker.

Run it weekly (the Sunday review is a good slot):

```
SUPERMEMORY_API_KEY=... python3 scripts/memory_recall_test.py
python3 scripts/memory_recall_test.py --dry-run     # list questions, no API call
```

Options: `--namespace` (default `josh_preferences`), `-k` (default 3), `--questions`, `--out` (default `./memory-recall-report.json`, gitignored). The key comes only from the `SUPERMEMORY_API_KEY` environment variable. Offline tests: `python3 scripts/test_memory_recall.py`.

Exit codes: `0` all pass, `1` any fail, `2` unverified (key missing, API error or bad question file). Unverified is not a pass.

### What FAIL means

A FAIL line names the question and whether a stale hit ranked first or no current hit was in the top 3. It means memory still serves an outdated or superseded rule. Fix it by retiring the stale memory with the retire tool (forget it, or supersede it with the current rule), then re-run. Do not edit the markers to make a FAIL go away unless the rule itself changed.

### Adding or changing questions

Edit `memory/recall-questions.json`. Each entry needs `id`, `question`, `current_markers`, `stale_markers` (may be empty), and `source` (document and date). Markers are case-insensitive substrings. Only Josh's rules: the loader rejects entries that trip the shared patient/secret filter. When Josh replaces a rule, update the question's markers in the same change and move the old wording into `stale_markers`.


## Retiring duplicates and replaced notes

Josh approved (19 Dec 2026 14:39 AWST) forgetting only **exact duplicates** and **replaced decisions**. Everything else is kept.

1. **Dry run** (default, no write calls): `python3 scripts/memory_retire.py [--namespace josh_preferences] [--max 50]`. Needs `SUPERMEMORY_API_KEY` (and optional `SUPERMEMORY_API_URL`). It writes a plan to `memory/plans/` and prints a short summary.
   - Exact duplicate = same text after lowercasing, removing punctuation and collapsing spaces; the newest copy is kept.
   - Replaced decision = a memory that matches `stale_markers` in `memory/supersede-map.json` while a *newer* memory in the same namespace matches that entry's `current_markers`. Add entries only with a dated source.
2. **Review** the plan (`selections[]`: id, reason, `kept_id`, text).
3. **Apply**: `python3 scripts/memory_retire.py --apply --plan <plan file>`. It refuses a plan older than 24h, from another namespace, listing more than `--max` ids, or whose memories changed since the dry run. It stops at the first API error. Each forget is appended to `memory/retire-log.jsonl` (id, namespace, reason, kept_id, timestamp, sha256; never the text).

**Undo.** The code base has no list, forget or restore route (the hook and `curated-memory` only use `/ns/<ns>/document` and `/ns/<ns>/search`). The tool uses the documented v3 routes, marked `TODO-verify` in `scripts/memory_retire.py`; verify them on a dry run before the first apply. Restore support is unknown, so treat a forget as permanent. The log keeps hashes only, so re-saving needs the original dry-run plan, which holds the text. Keep plans and the log out of git (both are in `.gitignore`).

### Dry run from an export (when the REST list route doesn't fit)

The live PC run on 20 Dec refused with "unexpected memory shape": `/v3/documents/list` returns documents, not memory entries. Until a memory-level REST list route is confirmed, save the space's memories with the Supermemory MCP `list_memories` tool (fields `id`, `memory`, `createdAt`) to a local JSON file outside git, then run `python3 scripts/memory_retire.py --from-file <export.json>`. This only writes a plan; `--from-file` never applies. Forgetting stays a separate, approved step using memory-level ids.
