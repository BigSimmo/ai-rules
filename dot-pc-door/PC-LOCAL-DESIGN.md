# pc-local: one shared PC door for every agent

Status: installed and live on Josh's PC (verified 17 Dec 2026). `pc-local-owner` (`127.0.0.1:8751`,
scheduled task `PC_Local_Owner`, `server.py --mode owner`) and `pc-local-dot` (`127.0.0.1:8750`) are
installed and enforcing `401` auth; future edits to the guarded door go through a reviewed PR with backup, one-step undo and verify,
and gateway deploys follow the same rule. Original design note (14 Dec 2026) preserved below.

## The answer

Grow the existing Dot PC door (`server.py` in this folder) into one Windows service that every
agent on or off the PC shares, with one token per agent and three access profiles. Do not write a
second door: the Dot door already has the vital fence (`hardstops.py`, ESTOP), the patient filter,
the secrets fence and a content-free audit log, and those are the parts that must not drift.

Why: today each Claude Code, Codex and Hermes session starts its own MCP helpers (22-47 each),
which is the main cause of the PC sitting at 100% CPU (pc-cpu-cleanup, 14 Dec). Josh also wants
Codex and the other agents to have full local PC access. One shared, guarded door gives both:
fewer processes and full access through one place that is checked and logged.

## Shape

```
Local agents (Codex, Claude Code, Hermes, OpenClaw)
   --http://127.0.0.1:8751/mcp + own token-->  pc-local (runs as Josh)   profile Full
Cloud agents (Dot, Hermes Cloud, OpenClaw Cloud)
   --gateway (OAuth / service key) --> Access + tunnel --> 127.0.0.1:8750 (runs as dot-agent)   profile Everyday or Read-only
```

Two processes from the same code, because Windows accounts are the strongest wall:

| Instance | Windows account | Port | Profiles it accepts | Reachable from |
| --- | --- | --- | --- | --- |
| `pc-local-owner` | Josh | 127.0.0.1:8751 | Full, Read-only | This PC only (never tunnelled) |
| `pc-local-dot` (today's Dot door) | dot-agent | 127.0.0.1:8750 | Everyday, Read-only | Gateway through Access + tunnel |

The Full profile is never reachable from the cloud: `tokens.json` validation refuses any Full token on
the Dot instance, and the owner instance refuses any token not minted for it. A cloud agent that needs Josh-account work asks
a local agent through Paperclip, as now.

## Profiles

| Profile | Who | Tools | Paths |
| --- | --- | --- | --- |
| Full | Codex, Claude Code, Hermes and OpenClaw on the PC | `pc_status`, `run_command` (off by default on the owner instance until Josh turns it on), `list_dir`, `read_file`, `write_file`, `search_files`, `process_list`, `process_stop` (only processes this door itself started, tracked by PID and start time), `open_app`, `screenshot` | Everything Josh's account can reach, minus the protected list |
| Everyday | Dot, other cloud agents | Today's five Dot door tools | Everyday profile folders (Windows ACLs, as installed 14 Dec) |
| Read-only | Anything new or under test | `pc_status`, `list_dir`, `read_file`, `search_files` | Same as its instance, read only |

Tokens: one per agent, stored as SHA-256 digests in `state\tokens.json` (`{name, profile, expires}`),
90-day expiry, minted by the install script into the agent's own vault item. No shared token.

## Safety design (fits the existing guards)

1. **ESTOP on every call.** Both the local ESTOP file (via `hardstops.py`, already wired) and the
   cloud ESTOP record (Edge Hub `GET /api/estop`, the same record the gateway now checks, gateway
   PR 9). Either one set, corrupt or unreadable: every tool refused at once (fail closed, no grace window),
   intended to match `server.py` (which refuses all tools when its ESTOP mirror is stale). Allowing reads during ESTOP would be a change; it is not proposed here.
2. **One rule set.** Every `run_command` and write goes through the existing shared fence
   (`hardstops.py`) and, for the owner instance, the same `pc-shell-gate` vital list. pc-local adds
   no rules of its own except the protected list below, so there is no second copy to drift.
3. **Protected list, always refused (all profiles):** guard and rule files (`ai-rules` hooks, `hardstops.*`,
   `pc-shell-gate.*`, `rules.json`), `.ssh`, 1Password and `.agentvault` data, browser profiles
   (`AppData\Local\*\User Data`), cloud CLI credentials (`.aws`, `.azure`, `.wrangler`, `.cloudflared`),
   Windows Credential Manager, raw Outlook stores, clinical-named folders. This is today's
   `PROFILE_NEVER` / `SECRET_*` / `CLINICAL_PATH_RE` set, shared by import rather than copied.
4. **Patient filter.** Every result leaving through the gateway passes `patient_filter.py`
   (store/send tier: UMRN/MRN next to a likely name is masked), as the Dot door does today. The
   owner instance applies it to every call too, whoever the caller is.
5. **Audit log.** Append-only `state\audit.jsonl` (tool, profile, agent name, outcome, timing; never
   content), copied nightly into the encrypted Hermes backup. A daily count goes to the status board.
6. **Destructive actions wait for Josh.** Recursive deletes outside work folders, registry writes,
   service/driver/user/firewall changes and anything `hardstops.py` marks as approval-needed return
   `needs_approval` with a request id; the approval comes only through Josh's Claude chat (13 Dec
   decision). The approval carries a single-use code generated by the door and shown only to Josh
   (never returned to the calling agent), checked against a digest, expiring in 15 minutes. No
   Telegram, no self-approval.
7. **No new exposure.** The owner instance binds 127.0.0.1 only and is not added to any tunnel. It
   refuses any request whose Host header is not `127.0.0.1:8751` or `localhost:8751`, and any request
   carrying an Origin header (stops a web page in a browser reaching it by DNS rebinding). The
   Dot instance stays behind Access + door token, path `/pc-door/mcp`, as live since 14 Dec.
8. **Off switch.** A `DISABLED` file in the folder or state dir stops each instance (exists today).

## Lightweight by design

- One long-running Python process per instance, standard library only (as `server.py` today), run by
  Task Scheduler at start-up with restart-on-failure plus the 5-minute watchdog pattern used for the
  Paperclip PC worker. Target under 40 MB memory and near-zero idle CPU.
- Agents point at it through the shared MCP hub (PR 415) instead of each starting helpers. Retire
  per-session `pc-monitor` and shell helpers once each agent's config points here.
- Python is bundled (embeddable distribution inside the install folder) so a broken machine-wide
  Python, as on 14 Dec, cannot stop the door.

## Build steps (each a PR; install and gateway deploy wait for Josh)

1. `server.py`: token map with profiles and expiry; `run_command` off on the owner instance by default; profile-based tool lists; `search_files`,
   `process_list`, `process_stop`; cloud ESTOP read; tests for every profile and refusal.
2. Install script: second instance as Josh (no admin needed), bundled Python, tokens into agent vaults.
3. Agent configs: Codex, Claude Code, Hermes, OpenClaw point at 8751 through the hub.
4. Gateway: Dot keeps `pc-door` (Everyday); add a read-only cloud profile only if Josh wants it.
5. Remove the per-session helpers it replaces; measure process count and CPU before and after.

## Honest limits

- On the owner instance the protected list is a text fence inside the door, not a Windows wall: a
  `run_command` runs as Josh and could reach a protected path by an indirect route. Build step 1
  therefore ships `run_command` OFF on the owner instance; turning it on is a separate Josh decision
  (or run it under a separate low-rights local-agent account, like dot-agent).
- Full access as Josh means a confused or misled agent can do real damage inside the allowed area.
  The protected list, ESTOP, the shared fence and the log reduce the risk; they do not remove it.
- Prompt-injected content (a web page, an email) can still steer a local agent that holds a Full
  token. The existing untrusted-content rules apply; pc-local cannot tell a good instruction from a bad one.
- Screen and app control (`open_app`, `screenshot`) stay owner-instance only, matching the 14 Dec
  decision that desktop clicking goes through Hermes/OpenClaw screen control.
