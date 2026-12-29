# OpenClaw gateway ESTOP guard (proposal, not deployed)

**Why:** OpenClaw runs its agent loop on the hosted gateway (Hostinger, `/data/.openclaw`), not on the PC. The PC's shared guard and ESTOP therefore never see OpenClaw cloud tool calls. The local BrowserNode only executes routed commands and cannot run a `before_tool_call` hook. This plugin closes that gap on the gateway itself.

**What it does:** It registers a `before_tool_call` hook at priority 1000. While ESTOP is active, it blocks every tool call except a small read-only allowlist, which matches the PC guard's "reads stay allowed" behaviour.

ESTOP sources, any of which can hold:

1. Marker files on the gateway host. The defaults are `/data/.openclaw/ESTOP` and `/data/.openclaw/state/stop-all-agents.json`.
   - A file that exists is active unless it says `active:false` or its expiry has passed.
   - Zone-less times are read as AWST.
   - A stop with no expiry of its own holds until Josh lifts it, however old the file is, as in `protect-ward-flow.mjs`. `hard_max_at` never ends a stop.
   - Corrupt JSON fails closed.
   - v2 files (`schema_version: 2`) are integrity-checked with the same SHA-256 digest as `protect-ward-flow.mjs` (`computeEstopDigest`, same field order). A digest mismatch, a missing or malformed `integrity`, a bad v2 schema, or v2-only fields without `schema_version: 2` count as corrupt: the stop stays ACTIVE with no automatic lapse, so a hand-edited `active:false` does not release it.
2. Optional remote state, set with `remoteUrl` plus `remoteTokenEnv`, for example the Edge Hub ESTOP status that Telegram `/stop` and `/go` drive.
   - Only the hub's public status is accepted (`stopped`, `corrupt`, `effective_expiry`, `server_time`). It needs no token. The older `active` answer is no longer read and never releases a stop.
   - `stopped` or `corrupt` being true is a stop. Only `stopped:false` with `corrupt:false` and a `server_time` (UTC, ending in Z) within two minutes releases it, and that time must be at least 90 seconds after the last stop this process saw. A delayed or out-of-date answer therefore can't drop a newer stop; a real resume takes up to about two minutes to show. Anything else keeps the last known state.
   - Results are cached for 15 s.
   - Until the endpoint has produced one successful check, writes are blocked immediately (fail-closed). After a successful check, a failing endpoint blocks writes once that result is 10 minutes stale; a network blip before then changes nothing. `remoteStaleMs` can shorten but not lengthen this (capped at 600000), and a backwards clock step counts as unverified.
   - While the endpoint keeps answering `stopped:true` the hold stays active, whatever expiry the answer carries.

Any internal error fails closed.

## Core node check (19 Dec 2026; replaces the Cloud-origin node exec check)

Josh, 19 Dec 2026 (guard strip: "remove all the guards and rules you can ... while also ensuring you keep the core
useful ones"; cloud origin gets the same core checks as every origin and no extra refusal). The Cloud-origin second
`before_tool_call` hook (`decideCloudExec`) is removed: no more run-origin test, vital-set keyword refusals (delete,
mail, money, bank, pay, secret words, inline code such as `python -c`), guard-file paths, folder-copy, unknown-node-
command, exec-approvals or typing-into-a-shell refusals, and no pc-shell-gate submit line.

The single ESTOP hook (priority 1000) now also runs `decideCoreNode` (`cloud-origin-core.mjs`) for calls that reach
the PC node (`exec` with `host=node` or no host while `defaultExecHost` is `node`, `node_exec` and the other node
shell tools, `file_write`/`file_fetch`/`dir_list`/`dir_fetch`, `nodes invoke`, node MCP tools, agent runs on the PC),
for every run, Josh's own included. It refuses only:

- the emergency stop: anything naming `ESTOP`, `stop-all-agents`, `timed_resume`, a kill switch, `release-hold`,
  `/api/estop`, `estop-edge-cache` or `holds.json` (only Josh releases an ESTOP);
- secrets: `.ssh`, SSH key names, `D:\secrets`, `.env`, `.netrc`/`.npmrc`, Windows credential stores, `op
  read/item/inject/run/document`, agent CLI, gh and Docker sign-in files, and Chrome/Edge `Login Data`, `Cookies`,
  `Local State`;
- encoded or evaluated commands (`-EncodedCommand`, `FromBase64String`, `Invoke-Expression`), which would hide one of
  the above;
- a malformed call whose command or path cannot be read (fail closed).

Paths are resolved the Windows way first (`parsePath`: `\\?\` prefixes, `..`, NTFS streams, trailing dots).
Config: `plugins.entries.josh-estop-guard.config.cloudGuard.enabled` and `defaultExecHost`; the other `cloudGuard`
keys are still accepted by the schema and ignored. After deploying, the gateway log shows `Core node check active`.
`cloud-intake.mjs` here is a copy of the repo-root file; `cloud-origin-core.test.mjs` fails when they differ.

Since 19 Dec 2026 (13:51 AWST, "Keep mask and mail rule") node exec, the file-transfer tools, node MCP tools and MCP-shaped or unknown tools also get the shared core check: a command run on the PC goes through the shared hardstops (push to main, force-push, secret print, protected delete) and the arguments a call carries go through the one shared core content filter (secrets, card/bank numbers, TFN/Medicare/passport numbers, a UMRN next to a likely patient name). `hardstops.mjs` and `patient-filter.mjs` here are byte copies of the repo-root files; copy them with `cloud-intake.mjs` when the folder is deployed. The test fails when they differ.

## Rollout (needs Josh's go-ahead; gateway restart 02:00-04:00 AWST, idle only)

1. Copy this folder to the gateway, for example `/data/.openclaw/plugins/josh-estop-guard`.
2. Add the folder to `plugins.load.paths` and enable `josh-estop-guard` in the gateway `openclaw.json`. Set `estopFiles` and, optionally, `remoteUrl` and `remoteTokenEnv`. The token goes in an env var, never in the config file.
3. Restart the gateway gracefully inside the window.
4. Confirm the config and runtime files: `node verify-loaded.mjs /data/.openclaw/openclaw.json` (checks `plugins.load.paths` contains this folder, all required plugin files exist, `openclaw.plugin.json` id matches, optional `remoteUrl` is valid, and `josh-estop-guard` is enabled). Before restarting, capture the log byte offset (`OFFSET=$(stat -c%s /data/.openclaw/gateway.log 2>/dev/null || echo 0)`) or start timestamp; after restart, run the fail-closed log gate: `node verify-loaded.mjs /data/.openclaw/openclaw.json --log /data/.openclaw/gateway.log --after-byte "$OFFSET" --require-log` (or `--since <ISO-8601>` / `--pid <pid>`). This verifies `[josh-estop-guard] ESTOP guard active` was emitted by the current gateway invocation with no later load error.
   - **Fail-closed startup watchdog (required because OpenClaw itself fails open):** If the plugin does not load, the gateway runs with NO ESTOP guard (nothing inside the plugin can prevent that). Wire the gateway host entrypoint / systemd `ExecStartPost` (or restart wrapper) to pass a current-invocation boundary (`--after-byte`, `--since`, or `--pid`) alongside `--log <gateway-log> --require-log` and **stop the gateway / refuse traffic** on any non-zero exit code. Treat a missing current-invocation startup log line as a failed rollout.
5. Verify: create the marker file, ask the agent to run any command, and expect "BLOCKED: Global emergency stop". Then remove the marker and confirm commands run again.
6. Rollback: take the path out of `plugins.load.paths` and restart.

## Open questions

- `verify-loaded.mjs` only reads `openclaw.json`. Live OpenClaw configs use `plugins.load.paths` plus `plugins.entries.josh-estop-guard.enabled` (or `plugins.enabled`); keep confirming on the live host after edits. Whether `api.logger.info` exists on the plugin API remains unconfirmed on current builds (`register()` falls back to `console.log`).
- Zone handling: v2 times are parsed with this plugin's ISO-only parser, stricter than `parseEstopTime` locally; an unusual v2 time format fails closed (stays active).
- The default read-only tool names follow OpenClaw 2026.11.3 built-ins. Check them against the gateway's tool list.
- The edge Worker's public `https://<edge-worker-host>/api/estop/state` endpoint (not on the Hub's own hostname, which answers 404 there) is live and tokenless (returns `stopped`, `corrupt`, `effective_expiry`, `server_time`). Set `remoteUrl` to that URL in live `openclaw.json` alongside local marker files and a Hermes-side writer (verified live on the Hostinger gateway separately).

## Test

`node --test 'openclaw/estop-guard-plugin/*.test.mjs'` (46 pass; a bare directory argument fails on Node 22 because it tries to import `index.js`, which needs the OpenClaw SDK). This covers the pure logic only. The OpenClaw SDK wiring in `index.js` is untested until it is deployed on the gateway.
