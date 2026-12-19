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
