# OpenClaw gateway ESTOP guard (proposal, not deployed)

**Why:** OpenClaw runs its agent loop on the hosted gateway (Hostinger, `/data/.openclaw`), not on the PC. The PC's shared guard and ESTOP therefore never see OpenClaw cloud tool calls. The local BrowserNode only executes routed commands and cannot run a `before_tool_call` hook. This plugin closes that gap on the gateway itself.

**What it does:** It registers a `before_tool_call` hook at priority 1000. While ESTOP is active, it blocks every tool call except a small read-only allowlist, which matches the PC guard's "reads stay allowed" behaviour.

ESTOP sources, any of which can hold:

1. Marker files on the gateway host. The defaults are `/data/.openclaw/ESTOP` and `/data/.openclaw/state/stop-all-agents.json`.
   - A file that exists is active unless it says `active:false` or its expiry has passed.
   - Zone-less times are read as AWST.
   - Every hold has a 7-day ceiling. This matches `ESTOP_DEFAULT_HOLD_MS` (= `ESTOP_MAX_HOLD_MS`, 7 days) in `protect-ward-flow.mjs`.
   - Corrupt JSON fails closed.
   - v2 files (`schema_version: 2`) are integrity-checked with the same SHA-256 digest as `protect-ward-flow.mjs` (`computeEstopDigest`, same field order). A digest mismatch, a missing or malformed `integrity`, a bad v2 schema, or v2-only fields without `schema_version: 2` count as corrupt: the stop stays ACTIVE with no automatic lapse, so a hand-edited `active:false` does not release it.
2. Optional remote state, set with `remoteUrl` plus `remoteTokenEnv`, for example the Edge Hub ESTOP status that Telegram `/stop` and `/go` drive.
   - The JSON must include `active` as a boolean and may include `expires_at`.
   - Results are cached for 15 s.
   - Until the endpoint has produced one successful check, writes are blocked immediately (fail-closed). After a successful check, a failing endpoint blocks writes once that result is 10 minutes stale; a network blip before then changes nothing. `remoteStaleMs` can shorten but not lengthen this (capped at 600000), and a backwards clock step counts as unverified.
   - While the endpoint keeps answering `active:true` the hold stays active: the remote is the live source of truth, so the 7-day ceiling applies to marker files, not to a remote that is still asserting the stop.

Any internal error fails closed.

## Rollout (needs Josh's go-ahead; gateway restart 02:00-04:00 AWST, idle only)

1. Copy this folder to the gateway, for example `/data/.openclaw/plugins/josh-estop-guard`.
2. Add the folder to `plugins.load.paths` and enable `josh-estop-guard` in the gateway `openclaw.json`. Set `estopFiles` and, optionally, `remoteUrl` and `remoteTokenEnv`. The token goes in an env var, never in the config file.
3. Restart the gateway gracefully inside the window.
4. Confirm the config would load it: `node verify-loaded.mjs /data/.openclaw/openclaw.json` (checks `plugins.load.paths` contains this folder and `josh-estop-guard` is enabled). After restart, look in the gateway log for `[josh-estop-guard] ESTOP guard active ... Watching files: ...`. If the plugin does not load, the gateway runs with NO ESTOP guard (fails open, and nothing inside the plugin can change that), so treat a missing log line as a failed rollout.
5. Verify: create the marker file, ask the agent to run any command, and expect "BLOCKED: Global emergency stop". Then remove the marker and confirm commands run again.
6. Rollback: take the path out of `plugins.load.paths` and restart.

## Open questions

- Unverified: `verify-loaded.mjs` only reads `openclaw.json`. `plugins.load.paths` is the key used in this rollout; the "enabled" shape is a guess (it accepts `plugins.entries.josh-estop-guard` not set to `enabled:false`, or the id in a `plugins.enabled` array). Whether `api.logger.info` exists on the plugin API is also unconfirmed; `register()` falls back to `console.log`.
- Zone handling: v2 times are parsed with this plugin's ISO-only parser, stricter than `parseEstopTime` locally; an unusual v2 time format fails closed (stays active).
- The default read-only tool names follow OpenClaw 2026.11.3 built-ins. Check them against the gateway's tool list.
- The Edge Hub ESTOP status endpoint and its auth have not been confirmed yet. Until then, rely on the marker files plus a Hermes-side writer.

## Test

`node --test 'openclaw/estop-guard-plugin/*.test.mjs'` (25 pass; a bare directory argument fails on Node 22 because it tries to import `index.js`, which needs the OpenClaw SDK). This covers the pure logic only. The OpenClaw SDK wiring in `index.js` is untested until it is deployed on the gateway.
