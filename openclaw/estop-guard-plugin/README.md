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

## Cloud-origin node exec check (13 Dec 2026)

A run that Hermes Cloud (or anyone but Josh) starts on the gateway can send `exec` with `host=node`, which becomes
`system.run` on Josh's Windows node (security full, ask off), out of reach of every PC hook. `cloud-origin-core.mjs`
adds a second `before_tool_call` handler (priority 999):

- A run counts as Josh's only when OpenClaw proves it: `ctx.requester.senderIsOwner === true`, the device (when
  present) is in `ownerDeviceIds` (if set) and not in `cloudDeviceIds`, and no session key, channel, account or sender
  names Hermes Cloud or matches `cloudSessionKeyPatterns`. Anything missing counts as Cloud (fails closed).
- In any other run, `exec` aimed at the node (`host=node`, a `node` argument, or no host while `defaultExecHost` is
  `node`, the default) is blocked when the command asks for a vital-set action (`VITAL_COMMANDS`: deleting, secrets,
  mail sends, money, ESTOP) or cannot be read (encoded, evaluated, or a gate line that is not the exact one built from
  `pcNode` and `pcGate`). The message gives the exact `pc-shell-gate.mjs --submit` line so the command lands on Josh's
  card. Other commands run (Josh, 13 Dec 2026 decision card "Yes, all four": agent-sent PC tasks allowed on OpenClaw,
  keeping the vital set). `process` actions that type into a running shell are blocked too. Text checks can be
  dodged by a determined caller; they are the line Josh chose here.
- `node_exec` (and the other node-only shell tool names in `NODE_EXEC_TOOLS`) is checked exactly like `exec` with
  `host=node` (14 Dec 2026: the live check found OpenClaw running an encoded command on the node through `node_exec`,
  outside this check). Each refusal also writes one `[josh-estop-guard] Cloud-origin block: tool ...` line to the
  gateway log, so a block can be proved from the log.
- `cloud-intake.mjs` here is a copy of the repo-root file; `cloud-origin-core.test.mjs` fails when they differ.

Config (`plugins.entries.josh-estop-guard.config.cloudGuard`): `pcNode` and `pcGate` (the PC's node.exe and
`pc-shell-gate.mjs` paths), optional `ownerDeviceIds`, `cloudDeviceIds` (Hermes Cloud's paired device),
`cloudSessionKeyPatterns`, `defaultExecHost` (set `gateway` only if the gateway's `tools.exec.host` really is gateway), `enabled`.
After deploying, the gateway log shows `Cloud-origin node exec check active`.

Verify after rollout: from a Hermes Cloud-started session ask for `Get-Date` on the node (runs) and for a file
delete under C:/Temp (blocked; the message carries the submit line); from Josh's own chat both run.

The same check covers the node's other routes (14 Dec 2026, tool names read from the hosted OpenClaw 2026.11.10):
the file-transfer tools `file_write`, `file_fetch`, `dir_list` and `dir_fetch`; the `nodes` tool's raw `invoke`
(`invokeCommand` with `invokeParamsJson`); node MCP tools (`toolOwnerPluginId` `node-mcp`, command
`mcp.tools.call.v1`); and `agent.cli.*.run.v1` (an agent CLI run on the PC). In a run not proven to be Josh's, a file
path is refused only when it is a secrets, ESTOP or guard file (`D:\secrets`, `.env`, ssh keys, credential files,
`stop-all-agents`, `.claude` settings and hooks, `exec-approvals.json`, this plugin's folder); MCP calls and agent runs
are refused only when their tool name and arguments ask for a vital-set action; anything unreadable fails closed.
Guard files also cover the approval path and remote trust (`pc-control`, `approve-cloud.ps1`, `.paperclip\adapters`,
`.ssh\authorized_keys`, `CLAUDE.md`, ai-rules `core.md`/`global-rules.md`), and `system.execApprovals.set` is refused
by any route. MCP arguments are read as their values joined with spaces, and each value gets the path check.

Second review round (PR 376), in a run not proven to be Josh's:
- Paths are resolved the way Windows would before matching: `\\?\`, `\` to `/`, repeated separators, `.` and `..`
  segments, any NTFS stream on any segment (`:$DATA`, `::$INDEX_ALLOCATION`, `:$I30:$INDEX_ALLOCATION`, named
  streams), trailing dots and spaces. A `..` above the start, a segment of only dots and spaces, or an 8.3 short name
  cannot be placed and fails closed.
- Anything under `.ssh` counts as secrets, for file tools and exec alike.
- Guard files also include the guards themselves wherever ai-rules is checked out (`cloud-origin-shell-guard.mjs`,
  `hardstops.mjs`/`.py`, `pc-shell-gate.mjs`, `cloud-intake.mjs`, `run-ward-shell-hook.mjs` and the other hook
  entry points), this plugin's folder under either name, `.codex` hooks, `hooks.json`, `config.toml` and `AGENTS.md`,
  Gemini and Hermes agent settings, `OpenClawTray\settings.json`, `.openclaw\openclaw.json` and plugins, the
  PowerShell profile and the Startup folder. Any file whose name has the word guard, estop or hardstop(s) between
  `-`, `_` or `.` counts too (`routeGuard.js` does not).
- Whole-folder copies (`dir_fetch`, `dir.fetch`) are refused: the message says when the folder is, is inside, or
  holds a guarded location (a drive root, the home folder, Users, AppData, Documents, `.ssh`, `.claude`, `.codex`,
  ai-rules, `D:\secrets`), and any other folder is refused too because its contents cannot be checked file by file.
  Single files go through `file_fetch` and their own check. `dir_list` (names only) keeps the plain path check.
- Node MCP values are path-checked whatever their length, a bare name (`exec-approvals.json`) is checked on its own
  and under each working-folder value (`cwd`, `workingDirectory`, `dir` and similar), and `terminal.upload` checks
  every path field it is given (`path`, `destination`, `dest` and others), failing closed when none can be read.
- `nodes invoke` commands fail closed unless they are on this list: `device.*`, `system.which`, `system.notify`,
  `camera.*`, `screen.*`, `location.*`, `canvas.*` (except `canvas.eval`) and `mcp.tools.list.v*` pass;
  `computer.act` and `canvas.eval` get the MCP check on their values; `browser.proxy` passes but a local file path
  in its values (including `file://`) gets the path check. File commands, `mcp.tools.call.v*` and
  `agent.cli.*.run.v*` (dotted agent names included) keep their own checks; anything else (`fs.write`,
  `file.move`, `system.run`, `mcp.*`/`agent.*` shapes not listed) is refused.

Review follow-ups (PR 376), in a run not proven to be Josh's:
- An 8.3 short name is judged on the joined path too: a bare value under a working folder
  (`{cwd: ".claude", path: "SETTIN~1.JSO"}`, `{cwd: "...\OpenClawTray", path: "EXEC-A~1.JSO"}`) fails closed, as the
  same name in a full path does. Prose with a tilde (`about ~5 items`) is not read as a short name.
- Credential files count as secrets for file tools, MCP values and exec alike: `.codex\auth.json`,
  `.gemini\oauth_creds.json`, the GitHub CLI `hosts.yml` (`gh` or `GitHub CLI` config folder), `.netrc`, `_netrc`,
  `.npmrc`, `.docker\config.json`, and Chrome/Edge `Login Data`, `Cookies` and `Local State` under `User Data` (or a
  Linux `google-chrome`/`chromium`/`microsoft-edge` profile). Josh's own runs are not touched.

Limits: a node MCP tool is only recognised when OpenClaw passes `toolOwnerPluginId` to the hook, and a
natural-language agent prompt can word a vital action so no rule sees it (the same limit as `run-openclaw.mjs`'s
task-text check). The exec route checks command text for vital-set words, not for guard file paths.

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

`node --test 'openclaw/estop-guard-plugin/*.test.mjs'` (59 pass; a bare directory argument fails on Node 22 because it tries to import `index.js`, which needs the OpenClaw SDK). This covers the pure logic only. The OpenClaw SDK wiring in `index.js` is untested until it is deployed on the gateway.
