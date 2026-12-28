# OpenClaw local workflows

The verified permanent Hostinger endpoint is `joshsimpson.me`. On 21 November
2026 the old preview hostname reset HTTPS connections and the custom domain
returned a parked page. A replacement preview restored the existing paired node;
Hostinger then confirmed the root/www CDN targets. Josh approved correcting only
those Cloudflare records, preserving mail. Public HTTPS and an authenticated
WebSocket upgrade passed for the repaired domain. The relay and collector now
pin the permanent domain, avoiding dependence on a rotating preview hostname.
For any future endpoint change, verify the same app in hPanel and the exact DNS
mapping, test with the existing identity, then update both the relay config and
collector pin. Preserve rollback copies and restart only the existing relay task.
Verify signed health, actual Windows command and browser dispatch, and the
private phone route after reconnection.

For browser diagnostics, carry the returned `suggestedTargetId` or stable `tabId`
into subsequent actions. Raw Chromium targets can change during navigation.
Screenshot processing can outlast the collector's 20-second metadata deadline.
For a diagnostic `GatewayClient` screenshot request, use an explicit bounded
90-second RPC timeout and focus the owned tab first. The 21 November check
completed three sequential captures and closed the owned tab. This checks the
current route without establishing the cause of every earlier timeout.

The Tray Node Mode alert uses two independent signals: the saved `EnableNodeMode` boolean (`AppData/Roaming/OpenClawTray/settings.json`, maintained `true` by `TrayWatchdog`) and the exact hosted Tray connection (`native_node`). A mismatch between the two signals (enabled while disconnected, or connected while disabled) is a failure; missing evidence stays unverified. This alert only reports and deduplicates: it never changes Tray settings or dispatches a device command. Its parser, reconnect and recovery fixtures run in the existing CI alert job. Preserve the separately maintained installed Telegram sender when applying source changes.

These Windows tools reuse installed Python, Node, MarkItDown, GitHub authentication, the native OpenClaw identity and Windows Task Scheduler. The existing five-minute Windows watchdog monitors local relay, desktop task and Tailscale health. Hosted integration checks also have their existing daily 09:00 Perth alert task; the separate watchdog does not schedule them. No Gateway, daemon, memory writer or dependency is added. The local source is this directory; runtime copies belong under `C:/Users/joshs/Tools/OpenClaw/Integrations/workflows`.

## Gateway ESTOP guard plugin

`estop-guard-plugin/` is the hosted-gateway guard (its own README has the detail). Its `hardstops.mjs` and `patient-filter.mjs` are byte copies of the repository-root files and must be copied with `cloud-intake.mjs` when the folder is deployed; its test fails when they differ.

## Applying a hosted rules update

The standing decision of 19 Dec 2026 permits agents to apply a merged managed
rules block to the hosted OpenClaw `SOUL.md`. Take a backup of the live file,
retain the one-step undo, then verify the write with a health check and readback.

Use the merged-to-`main` PR mode (`--pr` and `--commit`, which requires the merged PR's `core.md` to match current `main`'s authoritative `core.md` without requiring a Codex turn), or preview/verify a native Codex-turn approval (`--preview-pr` with `--session-id`/`--turn-id`/`--text-sha256`). `apply_managed_rules.mjs` refuses symlinks, verifies the Hub ESTOP endpoint (`scripts/check-stop-page.mjs`, fail-closed) before reserving, writing, or rolling back, cleans up an empty/partial claim directory if reservation writing fails before dispatch, never blindly resends an interrupted write, and guards any rollback with `expectedHash` matching `candidateSha256`. `probe` confirms the installed gateway can read the pinned workspace and its live file hash. Compare it with the staged preimage hash.

```powershell
node openclaw/apply_managed_rules.mjs probe
node openclaw/apply_managed_rules.mjs --pr $pr --commit $mergeCommit --before $before --candidate $candidate
node openclaw/apply_managed_rules.mjs --pr $pr --commit $mergeCommit --before $before --candidate $candidate --apply
python -B openclaw_rule_approval.py --preview-pr $pr --before $before --candidate $candidate
node openclaw/apply_managed_rules.mjs --session-id $sessionId --turn-id $turnId --text-sha256 $textSha256 --before $before --candidate $candidate
```

For the native Codex-turn route, the preview prints `Approve OpenClaw rules PR #<number> <full SHA-256>`.
Show Josh the PR, merge commit, target, and both file hashes with that reply.
The digest binds those details using a versioned OpenClaw-specific prefix.
In that native-approval mode, the Windows operator accepts the short reply or the
existing long approval sentence recorded as Josh's native user turn (requiring the
session ID, turn ID, and SHA-256 of the exact user message). Only `--apply` writes
to the gateway.

Review the exact implementation before using it for live writes. With `--apply`,
the Windows operator checks the Hub ESTOP state (holding if stopped or unreadable)
and re-verifies the merged PR and staged managed block, then uses its existing
authenticated gateway connection. The gateway gets both `expectedHash` and
`expectedWorkspace` for the conditional save. The local claim under
`Backups/claude-work/openclaw-codex-rules` reserves the commit once and keeps the
preimage, approval/PR reference and outcome. If the request is interrupted, read the
live hash and original claim before any recovery. A stale preimage, different
owner decision or superseding rollout requires a current plan. Verify the result
with an independent readback and a fresh OpenClaw session.

This workflow trusts the local Windows operator and merged GitHub state (plus legacy native Codex records when verifying older approvals).
The local evidence JSON is not a portable authorization token. For older
approvals without both hashes, `python -B openclaw_rule_approval.py` with the same
legacy reference and staging flags can establish historical evidence only.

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

To install, first compare the intended target with any existing files and preserve unrelated work. Runtime files are `workflows.py`, `intake.py`, `digest.py`, `health.py`, `alerts.py` and `hosted_health.mjs`. Do not copy tests, provider configuration, credentials or memory stores. Existing document folders and digest routes remain unchanged. After installing the alert files, run `install_alert_task.ps1` from this source directory once (or pass `-Update` to back up the existing task XML before replacing it), then verify a real timer firing and task action readback. The installer refuses an existing task without `-Update` so ownership must be inspected before replacement.

Focused checks:

```powershell
python -B -m unittest -v test_workflows test_digest test_intake test_health test_alerts
node --test test_hosted_health.mjs
```

Tests use synthetic inputs and the already installed offline converter. They verify real TXT/Markdown/Word/PDF conversion, provenance/search, original preservation, idempotency, rejection paths, metadata classification and byte-preserving brief generation. Run them from this directory, then applicable repository gates. No test requires a production service or model call.

`health` checks the local relay (`127.0.0.1:18889/healthz`), private Tailscale route (`phone_health.py --status`), and `Windows Browser (JOSH)` registration plus one fixed harmless `system.run` probe through the Gateway (`--node-health`). It returns bounded booleans and exit code 1 on a failed check; it never prints credentials or raw errors, changes settings, restarts services, adds a scheduler or calls a model. Browser interaction remains explicitly untested by this command. The WinUI Tray companion (`OpenClaw.Tray.WinUI.exe`) runs with `EnableNodeMode=true` (`AppData/Roaming/OpenClawTray/settings.json`) and is monitored for settings/connection parity. The separate Browser Use fallback at port 9333 is disabled. `alerts --status` checks `collect_agent_browser_hidden`, and `workflows.py` also exposes `pc-status`, `pc-notify`, and `pc-record` (delegating to installed `pc_actions.py` on Windows).

`alerts --status` checks current issues without notifying or writing a cursor, returning exit 1 for failed/unavailable operational checks. The alert uses the gateway's `node.list` result for `Windows Browser (JOSH)` (`8f4c0d75...`) and its expanded native commands (`mcp.tools.call.v1`, `computer.act`, `screen.snapshot`, `system.run`, `browser.proxy`), evaluating the WinUI Tray `native_node` connection together with its saved Node Mode setting (`AppData/Roaming/OpenClawTray/settings.json`). It also folds the fixed harmless `system.run` probe (`local_execution`) into the single `hosted_health.mjs --include-node-health` gateway session, checks `agent_browser_hidden`, reads `tools.exec.mode` (`pc_exec_mode`, must be `full`), and evaluates hosted memory/disk (`hosted_memory`, optional `hosted_disk`), safety guard parity (`hosted_guard`, covering `josh-estop-guard`, `vital-path-guard`, and `shared-guard`), Supermemory safety metadata (`supermemory_legacy_config_key`, `supermemory_guard`, `supermemory_base_url_dead`, `supermemory_raw_auto_capture`), and weekly offsite backup recency (`hosted_offsite`); it alerts when the OpenAI sign-in has under 3 days left or any OpenAI `usage.status` window is at 80% or more. A paired iPhone node being offline appears under `observations` only and never alerts. The `OpenClaw Integration Health Alerts` task runs once daily at 09:00 Perth (`install_alert_task.ps1`) with a 12-minute (`PT12M`, 720-second) execution limit. Worst-case outage checks (395 seconds with combined Task Scheduler query and single gateway session) plus all source notification fallbacks (110 seconds) allow 505 seconds; the installed shared Telegram route currently uses at most 305 seconds. The `PT12M` task limit leaves time for startup/cleanup during an outage and adds no probe, retry or additional schedule. `alerts --status` validates the daily interval as `alert_task`. `workflows.py status` runs `health` and `alerts --status` and prints one PASS/FAIL line per check, exiting 0 only when all pass. A matching offline node or missing command produces a failure. Missing, ambiguous or malformed results produce an unverified check. Missing automatic-save and per-turn skill receipts remain visible under `limitations` without triggering outage notifications or a failing status exit. Notification mode (`alerts`) returns 0 when assessment/delivery succeeded, even when incidents exist, and 2 for notification/state failure. The source sender attempts Windows toast notification and always sends Telegram (`notify-josh.ps1` / `watchdog_gw.py`) regardless of toast exit code so locked/unattended PCs still deliver. The current installed sender uses the separately maintained shared `CloudConnection/alert_delivery.py` Telegram route; reconcile carefully and preserve that runtime difference when installing updates. Serial invocations suppress unchanged alerts for 24 hours, report observed recovery and remind after 24 hours. Retiring old Tray checks does not send spurious recovery notifications. The bounded atomic `alerts-state.json` cursor stores fixed incident categories and a timestamp only. A failed notification leaves the previous cursor intact.

A confirmed failure stays open if the next reading is unverified. The status command shows the current unverified reading. Later on-demand invocations suppress duplicate notices until 24 hours have elapsed or recovery is confirmed; elapsed time alone does not launch a check or send a reminder. The local watchdog schedule check expects a five-minute trigger with no random delay. Its health does not establish scheduled hosted integration coverage. An unavailable or incomplete Windows Task Scheduler response gets one bounded retry. If both reads fail, status shows a fixed Scheduler error category. A valid response that reports misconfiguration is used immediately.

`hosted_health.mjs` uses the pinned installed SDK and existing native operator identity, with shared state read-only. Alongside browser-node registration it checks a fixed Windows command plan on the shell/browser helper, a browser profile read through the gateway's explicit Windows route, expanded commands and the configured Windows pin. Tray connectivity is reported independently of command capabilities and approval. The Node Mode alert uses that connectivity, while command approval remains informational. By default, this on-demand probe does not run a shell command, start a browser session, or capture a screen; `alerts` passes `--include-node-health` to run the fixed `OPENCLAW_HEALTH_OK` `system.run` probe in that same gateway session. The separate `health` command also probes fixed shell execution; browser actions require separate live tests.

If the local gateway SDK fails to load, status and alerts give a fixed explanation and leave hosted checks unverified. Check whether the BrowserNode package is being replaced, then verify its manifest, SDK import and the installed alert status after the replacement completes. The local connection and schedule checks still report independently.

A rejected retrieval request leaves Supermemory retrieval unverified. A completed tool response reporting failure or missing the known fixture is a failed check. The repository's CI runs the alert and hosted collector fixture suites on pull requests and main updates.

The on-demand configuration check compares global defaults with the policy in `model-policy.json` (Josh D12, 21 Nov 2026, updated 22 Nov). A mismatch alerts without running a model.

<!-- model-policy -->
Allowed primary models are `openai/gpt-6.2-sol` or `openai/gpt-6.1-sol`.
The first fallback must be `openai/gpt-6-luna`. Any additional fallbacks must use `minimax/*`.
Every model in the global chain must appear in the allowlist. The check rejects `openrouter` in allowlist keys or agent model overrides.
<!-- end model-policy -->

After an authorised policy change, run `node openclaw/model-policy.mjs` from the repository root. Replace the marked blocks in `hosted_health.mjs` and this guide with the output. Run `node --test openclaw/test_hosted_health.mjs` to check both copies. The installed collector needs no policy file at runtime.

The check looks for the excluded provider in agent overrides. It cannot establish the route an agent selected. Successful failover and restart persistence require separate verification.

The collector also reads health/configuration/plugin/skill metadata and checks retrieval of an existing synthetic fixture in `openclaw_josh` (read from the plugin's `namespace` setting, or the legacy `containerTag`, whose routes shut down 31 Dec 2026) using existing Supermemory credits. It flags `supermemory_legacy_config_key: true` when `containerTag` or an empty `namespace` is present, reports `supermemory_base_url_dead` (`http://127.0.0.1:9`), `supermemory_guard_ok`, raw `supermemory_raw_auto_capture` (which must stay `false` in plugin config as fail-safe), and effective `supermemory_auto_capture` from the freshness-checked hosted `state/estate-status.json` contract. It returns no memory content, raw errors, credentials, device payloads or configuration. Native scopes and pairings stay unchanged. The monitor expects Supermemory automatic capture (effective switch) and recall to be enabled and raw config `autoCapture` to remain `false`. An explicitly disabled effective setting, missing dead `baseUrl`, failed guard check, or raw `autoCapture: true` produces a failed check. Missing or malformed current metadata produces an unverified setting check. Automatic saving and per-turn skill selection remain unverified coverage gaps. Browser Handoff and hosted updater recovery are outside this check.

The sole recurring Windows watchdog is **Hermes-Always-On-Watchdog** (current user, Interactive/Limited, `Run-HiddenPs1.vbs` -> `watchdog.ps1`, 5-minute trigger), which checks `http://127.0.0.1:18889/healthz`, `OpenClaw Desktop After Gateway`, and `Tailscale` service and alerts via `notify-josh.ps1`. The existing `OpenClaw Integration Health Alerts` task separately checks hosted integrations daily at 09:00 Perth. The legacy `OpenClaw Phone Gateway Health` task remains disabled; it is not another active alert route. Read current check results on demand with `workflows.py alerts --status` and `workflows.py health`.

`health` reports PC-initiated Gateway/node invocation only after observed command success; it never certifies an independently cloud-initiated request. `--e2e-chat` reports `functionalOk` separately from `cleanupOk`; overall `ok` and exit zero require both. `cleanupSessionKey` identifies the probe-owned session for cleanup if all bounded deletion attempts fail. Do not start a replacement probe to conceal failed cleanup.
