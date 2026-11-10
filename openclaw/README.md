# OpenClaw local workflows

These on-demand Windows tools reuse installed Python, MarkItDown, GitHub authentication and canonical rules. They add no Gateway, scheduler, daemon, memory writer or dependency. The local source is this directory; runtime copies belong under `C:/Users/joshs/Tools/OpenClaw/Integrations/workflows`.

Invoke the installed `workflows.py` with Python 3.12:

```powershell
python C:/Users/joshs/Tools/OpenClaw/Integrations/workflows/workflows.py ingest --file 'design notes.docx'
python C:/Users/joshs/Tools/OpenClaw/Integrations/workflows/workflows.py search 'retry' --limit 10
python C:/Users/joshs/Tools/OpenClaw/Integrations/workflows/workflows.py digest
python C:/Users/joshs/Tools/OpenClaw/Integrations/workflows/workflows.py brief
python C:/Users/joshs/Tools/OpenClaw/Integrations/workflows/workflows.py health
python C:/Users/joshs/Tools/OpenClaw/Integrations/workflows/workflows.py alerts --status
python C:/Users/joshs/Tools/OpenClaw/Integrations/workflows/workflows.py alerts
```

Document inputs are deliberately selected non-sensitive engineering files in `C:/Users/joshs/Documents/OpenClaw/Engineering-Inbox`. Conversion writes sibling `Engineering-Converted`; original files are preserved. These are fixed owner paths, including when invoked from an isolated caller; the CLI cannot select another home. Only a selected TXT, Markdown, DOCX or text PDF is converted. The manifest holds source/hash/provenance metadata; literal search reads local converted Markdown. No raw documents are sent to semantic memory. Filename/path checks are precautions, not automatic sensitivity classification. Do not place private conversations, credential files or real clinical material in the inbox.

Intake rejects paths outside its nominated root, reparse points, hidden/sensitive names, unsupported formats, oversized files/Word archives, malformed manifests and externally changed outputs. An unchanged re-ingest is a no-op. Search reports changed sources explicitly, skips deleted originals without searching their retained conversion, and reports a missing-source count. Use serial operations; no multiwriter, OCR, semantic search, malicious-document certification or page-level citation guarantee is provided. Converter diagnostics are suppressed rather than echoed.

The digest reads bounded GitHub PR HEAD/check and existing summary-issue metadata for PsychSift, Communication and Caring Contacts. It requests no issue bodies, check logs, production endpoints or workflow dispatch. Ward is explicitly inaccessible in this implementation because its current guard refused that route; it must not be silently replaced or retried. Failure, pending, skipped, cancelled, stale metadata and unknown states remain distinct. Duplicate IDs are removed within a run. The tool has no persistent cursor, scheduled delivery or cross-run quieting; any later automation must use the existing OpenClaw scheduler and verify actual firing separately.

`brief` renders `C:/Users/joshs/ai-rules/core.md` and `curated-supermemory-saving.md` with byte hashes and a pointer to the existing PC guide. It edits no canonical source and installs no startup file. Rendering proves neither automatic refresh nor native OpenClaw instruction loading. Controller authority and independently owned memory configuration remain unchanged.

To install, first compare the intended target with any existing files and preserve unrelated work. Copy only `workflows.py`, `intake.py`, `digest.py`, `health.py` and `alerts.py`; create the two dedicated engineering folders; use a synthetic fixture to verify installed conversion/search and a real read-only digest. Record source revision/file hashes in the task receipt. Do not copy fixtures, logs, provider configuration, credentials or memory stores. Wire the command through the already selected Windows executor, and verify that route before claiming OpenClaw integration. No installation script or recurring job is added here.

Focused checks:

```powershell
python -B -m unittest -v test_workflows test_digest test_intake test_health test_alerts
```

Tests use synthetic inputs and the already installed offline converter. They verify real TXT/Markdown/Word/PDF conversion, provenance/search, original preservation, idempotency, rejection paths, metadata classification and byte-preserving brief generation. Run them from this directory, then applicable repository gates. No test requires a production service or model call.

`health` uses the existing authenticated loopback app API, checks the configured gateway and exact paired node IDs, reports the optional native desktop proxy switch separately, and executes one fixed harmless command through the local executor. It returns bounded booleans and exit code 1 on a failed check; it never prints credentials or raw errors, changes settings, restarts services, adds a scheduler or calls a model. Browser interaction and a cloud-originated request remain explicitly untested by this command. The separate Browser Use fallback at port 9333 was deliberately disabled; do not restore its background Chrome startup as a repair.

`alerts --status` returns the current issues without sending a notification or writing a cursor. `alerts` sends an exception summary through the existing `system.notify` app API. Serial invocations suppress an unchanged summary for 24 hours, report observed recovery and remind on the next invocation after 24 hours. The bounded atomic `alerts-state.json` cursor stores fixed check categories and a timestamp only. Notification failure leaves the previous cursor intact; acknowledgement means the app accepted the notification, not that Windows displayed it or Josh read it. Exit 0 means no issues, 1 means failed or unverified checks, and 2 means a notification/state failure. If the desktop app/API is unavailable, delivery through this route is unavailable too; inspect the command's output and exit code.

This is an operational **on-demand** command, with **no automatic schedule**. Hosted Supermemory and per-turn skill application receipts are unavailable through this local API. They are explicitly reported as unverified coverage gaps on every status check; they are never certified from configuration or connectivity. This command does not detect all memory failures or judge whether every task selected the right skill. Completing automatic hosted monitoring requires inspecting the actual hosted integration and its receipts, wiring this into the existing OpenClaw scheduler, and testing a scheduled firing, unchanged run, failure, recovery and delivery. Do not create a second scheduler or memory writer to bypass unavailable hosted access.
