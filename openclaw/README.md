# OpenClaw local workflows

These Windows tools reuse installed Python, Node, MarkItDown, GitHub authentication, the native OpenClaw identity and Windows Task Scheduler. One fixed task runs integration alerts once daily at 9 am Perth time while the PC is awake and Josh is signed in. No Gateway, daemon, memory writer or dependency is added. The local source is this directory; runtime copies belong under `C:/Users/joshs/Tools/OpenClaw/Integrations/workflows`.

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

Intake rejects paths outside its nominated root, reparse points, hidden/sensitive names, unsupported formats, oversized files/Word archives, malformed manifests and externally changed outputs. An unchanged re-ingest is a no-op. Search reports changed sources explicitly, skips deleted originals without searching their retained conversion, and reports a missing-source count. Conversions can overlap. Index publication and search use a bounded lock in the output directory. If publication is interrupted, the next search or ingest can finish publishing a staged payload that matches the committed index at its usual Markdown path. Converter diagnostics are suppressed rather than echoed.

The digest reads bounded GitHub PR HEAD/check and existing summary-issue metadata for PsychSift, Communication and Caring Contacts. It requests no issue bodies, check logs, production endpoints or workflow dispatch. Ward is explicitly inaccessible in this implementation because its current guard refused that route; it must not be silently replaced or retried. Failure, pending, skipped, cancelled, stale metadata and unknown states remain distinct. Duplicate IDs are removed within a run. The tool has no persistent cursor, scheduled delivery or cross-run quieting; any later automation must use the existing OpenClaw scheduler and verify actual firing separately.

`brief` renders `C:/Users/joshs/ai-rules/core.md` and `curated-supermemory-saving.md` with byte hashes and a pointer to the existing PC guide. It edits no canonical source and installs no startup file. Rendering proves neither automatic refresh nor native OpenClaw instruction loading. Controller authority and independently owned memory configuration remain unchanged.

To install, first compare the intended target with any existing files and preserve unrelated work. Runtime files are `workflows.py`, `intake.py`, `digest.py`, `health.py`, `alerts.py` and `hosted_health.mjs`. Do not copy tests, provider configuration, credentials or memory stores. Existing document folders and digest routes remain unchanged. After installing the alert files, run `install_alert_task.ps1` from this source directory once, then verify a real timer firing and task action readback. The installer refuses an existing task so ownership must be inspected before replacement.

Focused checks:

```powershell
python -B -m unittest -v test_workflows test_digest test_intake test_health test_alerts
node --test test_hosted_health.mjs
```

Tests use synthetic inputs and the already installed offline converter. They verify real TXT/Markdown/Word/PDF conversion, provenance/search, original preservation, idempotency, rejection paths, metadata classification and byte-preserving brief generation. Run them from this directory, then applicable repository gates. No test requires a production service or model call.

`health` uses the existing authenticated loopback app API, checks the configured gateway and exact paired node IDs, reports the optional native desktop proxy switch separately, and executes one fixed harmless command through the local executor. It returns bounded booleans and exit code 1 on a failed check; it never prints credentials or raw errors, changes settings, restarts services, adds a scheduler or calls a model. Browser interaction and a cloud-originated request remain explicitly untested by this command. The separate Browser Use fallback at port 9333 was deliberately disabled; do not restore its background Chrome startup as a repair.

`alerts --status` checks current issues without notifying or writing a cursor, returning exit 1 for failed/unavailable operational checks. The alert uses the gateway's `node.list` result for the exact paired Windows command and browser nodes. A matching offline node produces a failure. Missing, ambiguous or malformed results produce an unverified check. The standalone `health` command still reports desktop inventory, which can disagree with the gateway. Missing automatic-save and per-turn skill receipts remain visible under `limitations` without triggering outage notifications or a failing status exit. Notification mode (`alerts`) returns 0 when assessment/delivery succeeded, even when incidents exist, and 2 for notification/state failure. It sends through the existing `system.notify` app API. Serial invocations suppress unchanged alerts for 24 hours, report observed recovery and remind after 24 hours. Retiring an old unverified coverage gap does not send an empty recovery notification. The bounded atomic `alerts-state.json` cursor stores fixed incident categories and a timestamp only. A failed notification leaves the previous cursor intact. Acknowledgement means the app accepted the notification. If the app/API is unavailable, this delivery route is unavailable too and the scheduled task reports failure.

A confirmed failure stays open if the next reading is unverified. The status command shows the current unverified reading, and the monitor suppresses duplicate notices until the next daily reminder or confirmed recovery. The schedule check flags a random trigger delay because it can move the run past 9 am. An unavailable or incomplete Windows Task Scheduler response gets one bounded retry. If both reads fail, status shows a fixed Scheduler error category. A valid response that reports misconfiguration is used immediately.

`hosted_health.mjs` uses the pinned installed SDK and existing native operator identity, with shared state read-only. Alongside registration it checks native Tray device-info dispatch, a fixed Windows command plan on the shell/browser helper, a browser profile read through the gateway's explicit Windows route, and the configured Windows pin. The daily probe does not run a shell command, start a browser session, or capture a screen. Actual shell execution and browser actions require separate live tests.

If the local gateway SDK fails to load, status and alerts give a fixed explanation and leave hosted checks unverified. Check whether the BrowserNode package is being replaced, then verify its manifest, SDK import and the installed alert status after the replacement completes. The local connection and schedule checks still report independently.

A rejected retrieval request leaves Supermemory retrieval unverified. A completed tool response reporting failure or missing the known fixture is a failed check. The repository's CI runs the alert and hosted collector fixture suites on pull requests and main updates.

The same configuration read checks the global model chain `openai/gpt-6.1-terra` → `openai/gpt-6-luna` → `openrouter/auto`, with both OpenAI models in the global allowlist. A mismatch alerts without running a model. This check reads global defaults independently of agent overrides. Successful failover and restart persistence require separate verification.

The collector also reads health/configuration/plugin/skill metadata and checks retrieval of an existing synthetic fixture in `openclaw_josh` using existing Supermemory credits. It returns no memory content, raw errors, credentials, device payloads or configuration. Native scopes and pairings stay unchanged. The monitor expects Supermemory automatic capture and recall to be enabled. An explicitly disabled setting produces a failed setting check. Missing or malformed current metadata produces an unverified setting check. Automatic saving and per-turn skill selection remain unverified coverage gaps. Browser Handoff and hosted updater recovery are outside this check.

The sole recurring route is Windows task **OpenClaw Integration Health Alerts**: current user, Interactive/Limited, existing pythonw, daily 9 am Perth trigger, four-minute deadline and IgnoreNew overlap policy. It does not wake the PC. There are no ongoing model calls. Two isolated hosted scheduler tests could not reach the Windows executor; their single test job was removed before installing the local task. Read current task state with `Get-ScheduledTask -TaskName 'OpenClaw Integration Health Alerts' | Get-ScheduledTaskInfo` and current check results with `workflows.py alerts --status`. To remove this owned schedule: `Unregister-ScheduledTask -TaskName 'OpenClaw Integration Health Alerts' -Confirm:$false`. No monitoring or notification is claimed while the PC is asleep/signed out; automatic save, per-turn skill-use proof and phone delivery remain outside the verified scope.
