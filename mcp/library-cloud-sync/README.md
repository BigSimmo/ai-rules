# Cloud library copy (always-on library search)

- **Status:** 13 Dec 2026. Built, not yet switched on. Josh chose "Documents only" (13 Dec 09:03 AWST) and "use the most effective system" (09:05) so library search keeps working when the PC is asleep.
- **Pieces:** this PC sync (ai-rules) + the gateway tool `library_search` in `BigSimmo/josh-mcp-gateway` + one private Cloudflare AI Search instance, `josh-private-library`.

## How it works

1. On the PC, `library_cloud_sync.py` reads the library folders in `sources.json`, pulls the text out of each document (Markdown, text, HTML, Word, PowerPoint, PDF with a text layer), and checks it.
2. A document goes to the cloud copy only if **all** of these hold. Otherwise it stays on the PC, whole:
   - For folder sources, it is not in a hard-excluded folder (`Patient documents`, `Clinical-OCR-*`, `Outlook-Legacy`, DoH OneDrive, mail stores, backups); those folders are never opened, and links (symlinks, junctions) are never followed. The one exception is the clinical-library router: it reads only the curated `BUCKET_1` Markdown its own catalogue lists, inside its library folder.
   - The shared patient filter (`patient_filter.py`) passes its text, its title and its path, at both the store/send tier (the cloud-payload tier in working-rules.md) and the stricter write tier. A blocked document is skipped, never redacted and sent.
   - Exception, Josh's rule (14 Dec 2026): the clinical catalogue may use `"patient_match": "off"` with `"require_source_under": ["<Drive folder>"]`. Then there is no patient filter and no masking for that source; Josh decides what goes up by what he keeps in that folder. Each document goes only if its file or document folder exists inside the allowed folder. Paths come from `"source_path_map": {"file": "drive_catalog_cache.json"}` (doc_id to rel_path; list, keyed or wrapped JSON) or else a catalogue column (`source_path_column`). A path is checked, measured by real path after links and junctions. A document whose file leaves the folder is deleted from the cloud copy on the next run. An unreachable folder, or no path column, stops the run. BUCKET_3 labels and secrets are still refused.
   - It carries no secrets (keys, tokens, private keys).
   - The `Health WA\Library` folder (non-patient WA Health documents filed from mail) and the full clinical library are **on**: Josh chose this on 14 Dec 2026 (02:01 AWST).
   - Clinical library: read from the clinical RAG's own catalogue (`guidelines_catalog.sqlite`, the store `127.0.0.1:8748` searches), each document rebuilt whole from its sections. Privacy labels are read from every place the RAG keeps them (the catalogue, `guidelines_router.json`, the pipeline's scan manifests `http_manifest_cache.json` and `diffs/manifest_prev.json`, which are what the RAG's own HTTP guard checks, and every chunk in `guidelines_chunks.parquet`, which needs `pyarrow`). A document goes only if every label is `BUCKET_1` and every `phi_flags` is 0 (a record marked bad, with phi hits, or not cloud-eligible counts as non-zero); one BUCKET_3 chunk or a missing `phi_flags` keeps it PC-only. The run stops if no labels or no `phi_flags` are found anywhere, if the parquet can't be read, or if the layout isn't recognised. Documents over the upload size are split into parts after screening.
   - Saved attachments: **switched off for now** (`enabled: false` in `sources.json`). The review on 13 Dec found the text-marker check alone could miss a WA Health attachment; it stays off until a sender check exists. If switched on, any WA Health address, service or hospital name keeps a file on the PC.
   - It has real text (scans with no text layer are skipped; nothing is OCR'd here).
3. Passing documents are uploaded as Markdown to the AI Search instance's own built-in storage (no R2 bucket, no extra token) with labels: title, source (`library`, `attachments`, `clinical_library`), original path, sync time and, for clinical and folder items, one `screening` label that carries the admission data (see below; clinical `c:<tier>:<phi_flags>`, `:owner` suffix for an exception, folder `f:pf`).
4. The gateway tool `library_search` searches it (hybrid keyword + meaning, reranked, query rewritten). When `mail_documents_search` or `clinical_rag_search_clinical_library` can't reach the PC, the gateway answers from the copy and says so. A second patient check on the gateway drops any result with a hospital number next to a name.

The instance has **no public endpoint**. Only the gateway reads it, and only for callers who can already read the PC library (josh-private, mail-read, private RAG keys, Josh's own OAuth with research).

## Admission gate, grants and exceptions (Decision 2A, 19 Dec 2026)

- **One gate:** `may_publish(record, route, grant, approvals)` decides every upload, and again at the upload step.
- **Route (explicit, A6):** `sources.json` must say which route the instance serves: a top-level `"route": "private"` (or `"instances": {"josh-private-library": {"route": "private"}}`). Only `public` or `private` count. With no key, or a key that contradicts the instance name, the route is unknown: nothing is uploaded and nothing is deleted (except content the patient filter or secret check refuses, and B3/bad-label items, see below). The instance name is only a cross-check and prints a warning.
- **Grant josh must add (A5, not yet in `sources.json`):** before the first run under these rules add both of these at the top level of `sources.json`:
  ```json
  "route": "private",
  "cloud_grants": { "private": { "granted_on": "2026-12-19", "granted_by": "josh", "expires_on": null } }
  ```
  `granted_on` must be today or earlier; `expires_on` is optional (a past date ends the grant). Without the grant, uploads are held and no deletes happen.
- **Public route:** only a clinical document with exactly one `BUCKET_1` label and every `phi_flags` an integer 0. Never folder documents, never an exception.
- **Private route (clinical):** `BUCKET_1` or `BUCKET_2`, every `phi_flags` an integer 0, and the current grant. `BUCKET_3`, missing, null, text ("0") or non-zero `phi_flags` are refused.
- **Folder sources (library, attachments), josh's rule via the lead, 19 Dec 2026:** Decision 2A tiers apply to Clinical only. Folder documents carry no tier. They go to the private route only, with a current grant, after the patient filter and secret check pass, never public. They are uploaded with metadata `screening=f:pf` and `source` set; the gateway delivers them only to private callers with a grant.
- **Owner-approved exceptions (josh, 19 Dec 2026 11:21 AWST):** ten clinical documents with non-zero `phi_flags` (all B1) were already in the private copy and josh approved keeping them. The ids are in a PC-only file, never in this repo: `%LOCALAPPDATA%\library-cloud-sync\owner-approved-doc-ids.txt` (or `owner_approved_doc_ids_file` on the clinical source). One line each: `<doc_id>` TAB `<approved_by>` TAB `<ISO date>` TAB `private`. `#` lines are notes. Every line that is not blank or a `#` note must parse: four TAB-separated fields (spaces do not count), an ISO date not in the future, route exactly `private`. **Any line that does not parse, a file with no valid entry, and a missing or unreadable file all STOP the run (FailClosed: nothing uploaded or deleted), because treating them as "no exceptions" would delete the ten at once. Only `"owner_approvals_optional": true` on the clinical source allows a missing or empty file (then those ten are refused like any other non-zero item); it never excuses a malformed line.** An exception admits a B1/B2 document with integer, non-zero `phi_flags` on the private route only; it never admits B3, missing/non-integer `phi_flags`, or anything on the public route. An owner-approved item is never deleted on label grounds.
- **Metadata for the gateway (`screening` field):** Cloudflare AI Search allows at most 5 custom metadata fields per instance and `josh-private-library` already declares 4 (`title`, `source`, `origin`, `synced_at`), so ALL admission data travels in ONE 5th field, `screening`, colon-separated text: clinical `c:<B1|B2>:<phi_flags>` (e.g. `c:B1:0`), owner-approved `c:<B1|B2>:<phi_flags>:owner` (e.g. `c:B1:3:owner`), folder source `f:pf` (patient filter passed; no tier). Anything else or empty = unlabelled. The gateway reads this field (and, for tests/back-compat, the older separate `bucket`/`phi_flags`/`owner_approved`/`screened` fields). `setup-instance.ps1` now declares `screening` for a NEW instance (not run by this change). **Before using it live:** (1) read the live instance schema read-only first (`cf ai-search get josh-private-library`) and confirm it has 4 custom fields and room for a 5th; (2) adding a custom field to an existing instance may trigger a re-index of every item, which can spend ingestion tokens beyond the free 5M a month: josh must do a cost check and approve before the schema is changed. Until the field exists and items carry it, the gateway treats items as legacy (see its `LEGACY_UNLABELLED_UNTIL` warning). A missing field on an item already in the cloud is **not** a change: default runs re-send nothing (the gateway treats unlabelled items as legacy, private only, until `LEGACY_UNLABELLED_UNTIL`). To add the metadata gradually use `--refresh-metadata N`: at most N unchanged items per run are re-sent, the new copy is uploaded first and the old copy deleted afterwards, always within `--max-tokens`. **The refresh path is unproven:** whether the CLI replaces an item in place on a same-key upload, and whether deleting the old id could remove the new object, has not been tested on a real instance; prove it with N=1 on a test instance first. The default is 0 (off). Spend beyond the free allowance is josh's decision.
- **Monthly token cap:** the state file records tokens uploaded per calendar month (Australia/Perth, key `tokens_by_month`). A run refuses to start uploading if the month's total plus the planned upload is over `--monthly-token-cap` (default 5,000,000, the free allowance). `--max-tokens` still caps a single run. Raise the cap only with josh's spend approval.
- **Deletes already in the cloud:**
  - What gets removed, and how (details in the two bullets below): content the patient filter or secret check refuses, `BUCKET_3` and josh's exclusions go at once; missing or non-integer `phi_flags`, non-zero `phi_flags` that is not owner-approved, documents outside the required Drive folder and buckets outside `allowed_buckets` go only under the 20% guard. An item uploaded under an owner approval (stored `screening` ends `:owner`) that drops off the list is held, not deleted, unless `--allow-label-deletes`.
  - Unbounded (explicit, run first, never held back by a guard): content the patient filter or secret check refuses, `BUCKET_3`, and josh's exclusions. Guarded: every other hard label refusal (missing/non-integer or non-zero unlisted `phi_flags`, `allowed_buckets`, outside the Drive folder) is deleted only after the endpoint and token checks and only if it stays within the 20% per-root guard; above 20% the run stops (FailClosed) unless `--allow-mass-delete`, so a partial label loss cannot mass-delete. The dry run prints `hard_label_deletes_guarded`. Make a dry run on the live catalogue a gate before installing.
  - `allowed_buckets` applies in this hard check as well, with or without a route: e.g. a `BUCKET_2` item is refused (and, if already in the cloud, removed under the guard) whenever the source's `allowed_buckets` lists only `BUCKET_1_*`. Main's `patient_match: off` mode ignored `allowed_buckets`, so this is a new delete class: keep `allowed_buckets` aligned with the tiers intended.
  - Held (not deleted) unless `--allow-label-deletes`: items refused only by the new tier tightening (a `BUCKET_2` item judged on the public route). Still under the 20% guard.
  - With an unknown route, or no current private grant: nothing else is deleted (documents that merely were not uploaded this run stay).
  - The dry run prints `label_refused_deletes_would_remove`, `label_refused_deletes_held` and `deletes_suppressed_no_route_or_grant` first.

## Safety rails in the script

- Dry run by default; `--apply` to upload.
- A failed run exits non-zero (an unknown exit code counts as failure, 99), so Task Scheduler shows it as failed. `last-run.json` keeps the last good run; a failure writes `%LOCALAPPDATA%\library-cloud-sync\last-failure.txt` (time, exit code, run file name) and a line in `runs.log`.
- Console output is counts only. File names and paths of skipped documents go to a PC-only report, `%LOCALAPPDATA%\library-cloud-sync\last-run-skipped.tsv`.
- Cost cap: a run stops before uploading anything if it would send more than `--max-tokens` (default 5 million, the free monthly allowance; raise it only with josh's spend approval, about US$0.75 per million beyond it). The estimate is cautious (UTF-8 bytes / 3), so real use is usually lower.
- A run that would delete more than 20% of a folder's items, or every item of a small folder, stops (an offline Google Drive looks like "everything was deleted"). A missing folder never causes deletes, and a file that exists but can't be read this run keeps its old cloud copy.
- Uploads run in parallel (`--workers`, default 4, max 8; run-sync.ps1 `-Workers`); state is saved after each upload. The upload id is read from the `cf` output, so the extra lookup is only a fallback.
- Partial runs (`--limit`, `--source`) never delete. A folder that suddenly yields nothing never causes deletes, and the 20% limit applies to each folder.
- If the screening rules change (patient filter spec, markers, script version), every reachable document in a full run is read and screened again. Partial runs (`--source`, `--limit`) and folders that are offline leave their unvisited items as they are until the next complete run.
- Before the first upload of each run it checks the instance's public endpoint is OFF, and sends nothing if it can't confirm that.
- Switching a source off (`enabled: false`) stops new uploads from it but does not remove what it already sent; remove those with `cf ai-search items delete` before switching off. (Health WA Library and attachments have never been uploaded.)
- Content that screening newly refuses is deleted first in each run, before any guard or cap can stop it. Every upload and delete is saved to state at once.
- One run at a time (lock file); `run-sync.ps1` runs it at below-normal CPU priority.

## Cost (Cloudflare AI Search, checked 13 Dec 2026)

Free each month: 5 million ingestion tokens, 10 GB storage, 1,000 searches of each kind. Beyond that: US$0.75 per million ingestion tokens, US$2 per GB-month, US$0.75 per 1,000 searches. The dry run prints the token estimate before anything is sent. Query rewriting uses a small Workers AI model per search (cents a month at Josh's volume).

## PC steps (one at a time; the PC test runner does these)

1. `git pull` in `C:\Users\joshs\ai-rules` (after this PR merges).
2. Check the CLI spelling first (`cf ai-search create --help`, `cf ai-search items upload --help`); on 13 Dec the PC's CLI used `--name` (namespace), `--id` (instance) and `--search`, and `create <namespace> <id>`; the script tries a second spelling if one is refused. Then `powershell -NoProfile -ExecutionPolicy Bypass -File mcp\library-cloud-sync\setup-instance.ps1` — creates `josh-private-library` and checks the public endpoint is off.
3. Dry run: `powershell -NoProfile -ExecutionPolicy Bypass -File mcp\library-cloud-sync\run-sync.ps1`. Check: `files_seen`, `included_by_source`, `skipped_by_reason`, `missing_roots` (should be 0) and `estimated_tokens_to_upload`. Stop and ask Josh if the estimated cost is over A$15.
4. Small real run: `run-sync.ps1 -Apply -Limit 20`, then search for one of those documents with `library_search`.
5. Full run: `run-sync.ps1 -Apply`.
6. Deploy the gateway (`josh-mcp-gateway` README / PR): after step 2, because the gateway binding needs the instance to exist.
7. `install-schedule.ps1` — daily 03:30, only when the PC is idle, low priority.

## Rollback

- Gateway: `npx wrangler rollback <previous version id>` (the deploy step records it).
- Copy: `cf ai-search delete josh-private-library --force` removes the instance and everything in it. `Unregister-ScheduledTask -TaskName 'Library cloud sync' -Confirm:$false` stops the daily run.

## Open

- **Clinical library:** only `BUCKET_1_PUBLIC_LITERATURE_COLAB_OK` documents from the clinical-library router are included until Josh confirms which other privacy buckets the private Clinical RAG already serves to cloud agents. `BUCKET_3*` is refused in code.
- `search_everywhere` (edge hub) does not use the copy yet; the gateway tool does.

Tests: `python -I -m pytest mcp/library-cloud-sync` (made-up data only; includes `test_route_matrix.py`).
