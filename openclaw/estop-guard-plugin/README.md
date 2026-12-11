# OpenClaw gateway ESTOP guard (proposal, not deployed)

**Why:** OpenClaw runs its agent loop on the hosted gateway (Hostinger, `/data/.openclaw`), not on the PC. The PC's shared guard and ESTOP therefore never see OpenClaw cloud tool calls. The local BrowserNode only executes routed commands and cannot run a `before_tool_call` hook. This plugin closes that gap on the gateway itself.

**What it does:** It registers a `before_tool_call` hook at priority 1000. While ESTOP is active, it blocks every tool call except a small read-only allowlist, which matches the PC guard's "reads stay allowed" behaviour.

ESTOP sources, any of which can hold:

1. Marker files on the gateway host. The defaults are `/data/.openclaw/ESTOP` and `/data/.openclaw/state/stop-all-agents.json`.
   - A file that exists is active unless it says `active:false` or its expiry has passed.
   - Zone-less times are read as AWST.
   - Every hold has a 7-day ceiling.
   - Corrupt JSON fails closed.
2. Optional remote state, set with `remoteUrl` plus `remoteTokenEnv`, for example the Edge Hub ESTOP status that Telegram `/stop` and `/go` drive.
   - The JSON must include `active` as a boolean and may include `expires_at`.
   - Results are cached for 15 s.
   - If the endpoint can't be verified for 10 minutes, writes are blocked (fail-closed). A network blip under 10 minutes changes nothing.

Any internal error fails closed.

## Rollout (needs Josh's go-ahead; gateway restart 02:00-04:00 AWST, idle only)

1. Copy this folder to the gateway, for example `/data/.openclaw/plugins/josh-estop-guard`.
2. Add the folder to `plugins.load.paths` and enable `josh-estop-guard` in the gateway `openclaw.json`. Set `estopFiles` and, optionally, `remoteUrl` and `remoteTokenEnv`. The token goes in an env var, never in the config file.
3. Restart the gateway gracefully inside the window.
4. Verify: create the marker file, ask the agent to run any command, and expect "BLOCKED: Global emergency stop". Then remove the marker and confirm commands run again.
5. Rollback: take the path out of `plugins.load.paths` and restart.

## Open questions

- The default read-only tool names follow OpenClaw 2026.11.3 built-ins. Check them against the gateway's tool list.
- The Edge Hub ESTOP status endpoint and its auth have not been confirmed yet. Until then, rely on the marker files plus a Hermes-side writer.

## Test

`node --test openclaw/estop-guard-plugin/estop-core.test.mjs` (7 pass). This covers the pure logic only. The OpenClaw SDK wiring in `index.js` is untested until it is deployed on the gateway.
