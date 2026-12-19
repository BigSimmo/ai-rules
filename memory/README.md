# Memory


## Retiring duplicates and replaced notes

Josh approved (19 Dec 2026 14:39 AWST) forgetting only **exact duplicates** and **replaced decisions**. Everything else is kept.

1. **Dry run** (default, no write calls): `python3 scripts/memory_retire.py [--namespace josh_preferences] [--max 50]`. Needs `SUPERMEMORY_API_KEY` (and optional `SUPERMEMORY_API_URL`). It writes a plan to `memory/plans/` and prints a short summary.
   - Exact duplicate = same text after lowercasing, removing punctuation and collapsing spaces; the newest copy is kept.
   - Replaced decision = a memory that matches `stale_markers` in `memory/supersede-map.json` while a *newer* memory in the same namespace matches that entry's `current_markers`. Add entries only with a dated source.
2. **Review** the plan (`selections[]`: id, reason, `kept_id`, text).
3. **Apply**: `python3 scripts/memory_retire.py --apply --plan <plan file>`. It refuses a plan older than 24h, from another namespace, listing more than `--max` ids, or whose memories changed since the dry run. It stops at the first API error. Each forget is appended to `memory/retire-log.jsonl` (id, namespace, reason, kept_id, timestamp, sha256; never the text).

**Undo.** The code base has no list, forget or restore route (the hook and `curated-memory` only use `/ns/<ns>/document` and `/ns/<ns>/search`). The tool uses the documented v3 routes, marked `TODO-verify` in `scripts/memory_retire.py`; verify them on a dry run before the first apply. Restore support is unknown, so treat a forget as permanent. The log keeps hashes only, so re-saving needs the original dry-run plan, which holds the text. Keep plans and the log out of git (both are in `.gitignore`).
