# Per-agent pause (JOSA-979)

Approved by Josh, 19 Dec 2026 17:35 AWST. Principles: a kill switch per agent; fail closed on safety and privacy, fail open on convenience.

## Pause one agent

```
node scripts/agent-pause.mjs pause <agent> [--for 2h] [--reason "why"]   any agent or Josh
node scripts/agent-pause.mjs resume <agent>                              Josh only (an agent caller is refused, and the shell guard denies it)
node scripts/agent-pause.mjs status [<agent>]
node scripts/agent-pause.mjs check <agent> [--json]                      exit 0 running, 10 paused, 3 unreadable (also paused)
node scripts/estop.mjs check --agent <agent>                             global stop first, then that agent's pause
```

One file per agent: `%LOCALAPPDATA%\hermes\agent-pauses\<agent>.json` (`HERMES_AGENT_PAUSE_DIR` overrides; OpenClaw `/data/.openclaw/agent-pauses`,
plugin config `agentPauseDir`). The agent is identified by `HERMES_AGENT_ID`, `PAPERCLIP_AGENT_ID` or `AGENT_ID` (hooks), or `ctx.agentId` (OpenClaw).
A paused agent's non-read-only tool calls are refused with `AGENT_PAUSED`; clearly read-only checks still run, as under ESTOP. Nobody else is affected.

Honoured by: `evaluateHardstops` (JS and Python, so every hook, the PC shell gate adapters and the Dot door that call it), the OpenClaw ESTOP plugin,
and non-hook callers (Paperclip hand-out, schedulers) through the `check` commands. The agent id is lower-cased and reduced to `[a-z0-9._-]`, so a
name can never point at another file.

Failure direction: a missing file, or an agent with no identity, is "not paused" (the global ESTOP still covers everyone). A present file that is
unreadable, malformed or has an unreadable expiry means paused, for that one agent only.

## Privacy-check audit (fail closed)

| Check | Before | Now |
| --- | --- | --- |
| `shared-guard-adapter.mjs` `denyIfStoreSendPhi` (every MCP write) | a throwing filter surfaced as an unhandled error | refuses the write with a clear reason |
| `hermes-pc-control/_approve-cloud.py` `_patient_identifier_hit` | filter missing or erroring returned "no hit" unless the text said "WA Health" or "Medicare" | treated as a hit (`patient_filter_unavailable`) |
| `sync_cloud_fast.py` `_patient_identifier_hit` | same | same fix |
| `run-ward-shell-hook.mjs`, `memory-guard.mjs`, `mail-guard.mjs`, `pc-shell-gate.mjs`, `precompact-capsule.mjs`, `curated-memory/runtime/guard.py` | an error already propagates to the hook's crash path (deny) | unchanged |

Convenience paths stay fail-open and are covered by a test: the ESTOP corrupt-state alert write (`estopCorruptAlert`) and a missing pause directory never change a decision.

Audited, not changed: `antigravitySupermemoryGuard` reads a private-session state file in a bare `try/catch {}`; an unreadable (not missing) file should count as private. It is not exported, so it needs its own change.
