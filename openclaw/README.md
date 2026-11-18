# OpenClaw local workflows

These Windows tools reuse installed Python, Node, MarkItDown, GitHub authentication, the native OpenClaw identity and Windows Task Scheduler. The existing five-minute Windows watchdog monitors local relay, desktop task and Tailscale health. Hosted integration checks and their notifications run on demand; that watchdog does not schedule them. No Gateway, daemon, memory writer or dependency is added. The local source is this directory; runtime copies belong under `C:/Users/joshs/Tools/OpenClaw/Integrations/workflows`.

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

`health` checks the local relay (`127.0.0.1:18889/healthz`), private Tailscale route (`phone_health.py --status`), and `Windows Browser (JOSH)` registration plus one fixed harmless `system.run` probe through the Gateway (`--node-health`). It returns bounded booleans and exit code 1 on a failed check; it never prints credentials or raw errors, changes settings, restarts services, adds a scheduler or calls a model. Browser interaction remains explicitly untested by this command. The Store Tray companion (`OpenClaw.Tray.WinUI.exe`) and the separate Browser Use fallback at port 9333 were deliberately retired/disabled; do not restore them.

`alerts --status` checks current issues without notifying or writing a cursor, returning exit 1 for failed/unavailable operational checks. The alert uses the gateway's `node.list` result for `Windows Browser (JOSH)` (`8f4c0d75...`) and its expanded native commands (`mcp.tools.call.v1`, `computer.act`, `screen.snapshot`, `system.run`, `browser.proxy`), treating the retired Store Tray `native_node` as informational only. A matching offline node or missing command produces a failure. Missing, ambiguous or malformed results produce an unverified check. Missing automatic-save and per-turn skill receipts remain visible under `limitations` without triggering outage notifications or a failing status exit. Notification mode (`alerts`) returns 0 when assessment/delivery succeeded, even when incidents exist, and 2 for notification/state failure. It sends through Windows toast notification with Telegram fallback (`notify-josh.ps1` / `watchdog_gw.py`). Serial invocations suppress unchanged alerts for 24 hours, report observed recovery and remind after 24 hours. Retiring old Tray checks does not send spurious recovery notifications. The bounded atomic `alerts-state.json` cursor stores fixed incident categories and a timestamp only. A failed notification leaves the previous cursor intact.

A confirmed failure stays open if the next reading is unverified. The status command shows the current unverified reading. Later on-demand invocations suppress duplicate notices until 24 hours have elapsed or recovery is confirmed; elapsed time alone does not launch a check or send a reminder. The local watchdog schedule check expects a five-minute trigger with no random delay. Its health does not establish scheduled hosted integration coverage. An unavailable or incomplete Windows Task Scheduler response gets one bounded retry. If both reads fail, status shows a fixed Scheduler error category. A valid response that reports misconfiguration is used immediately.

`hosted_health.mjs` uses the pinned installed SDK and existing native operator identity, with shared state read-only. Alongside browser-node registration it checks a fixed Windows command plan on the shell/browser helper, a browser profile read through the gateway's explicit Windows route, expanded commands and the configured Windows pin. Retired native Tray metadata is informational only. This on-demand probe does not run a shell command, start a browser session, or capture a screen. The separate `health` command probes fixed shell execution; browser actions require separate live tests.

If the local gateway SDK fails to load, status and alerts give a fixed explanation and leave hosted checks unverified. Check whether the BrowserNode package is being replaced, then verify its manifest, SDK import and the installed alert status after the replacement completes. The local connection and schedule checks still report independently.

A rejected retrieval request leaves Supermemory retrieval unverified. A completed tool response reporting failure or missing the known fixture is a failed check. The repository's CI runs the alert and hosted collector fixture suites on pull requests and main updates.

The same on-demand configuration read compares the global defaults with the checked policy chain `openai/gpt-6.1-terra` -> `openai/gpt-6-luna` (paid `openrouter/auto` removed), with both OpenAI models in the global allowlist. A mismatch alerts without running a model. This comparison reads global defaults independently of agent overrides; it does not establish the model route currently selected by an agent. Successful failover and restart persistence require separate verification.

The collector also reads health/configuration/plugin/skill metadata and checks retrieval of an existing synthetic fixture in `openclaw_josh` using existing Supermemory credits. It returns no memory content, raw errors, credentials, device payloads or configuration. Native scopes and pairings stay unchanged. The monitor expects Supermemory automatic capture and recall to be enabled. An explicitly disabled setting produces a failed setting check. Missing or malformed current metadata produces an unverified setting check. Automatic saving and per-turn skill selection remain unverified coverage gaps. Browser Handoff and hosted updater recovery are outside this check.

The sole recurring Windows watchdog is **Hermes-Always-On-Watchdog** (current user, Interactive/Limited, `Run-HiddenPs1.vbs` -> `watchdog.ps1`, 5-minute trigger), which checks `http://127.0.0.1:18889/healthz`, `OpenClaw Desktop After Gateway`, and `Tailscale` service and alerts via `notify-josh.ps1`. The older `OpenClaw Integration Health Alerts` and `OpenClaw Phone Gateway Health` tasks are Disabled (consolidated per L2G-2). Read current check results on demand with `workflows.py alerts --status` and `workflows.py health`.

`health` reports PC-initiated Gateway/node invocation only after observed command success; it never certifies an independently cloud-initiated request. `--e2e-chat` reports `functionalOk` separately from `cleanupOk`; overall `ok` and exit zero require both. `cleanupSessionKey` identifies the probe-owned session for cleanup if all bounded deletion attempts fail. Do not start a replacement probe to conceal failed cleanup.
