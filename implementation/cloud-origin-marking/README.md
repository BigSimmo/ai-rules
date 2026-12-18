# Cloud-origin marking: live edits outside this repo (13 Dec 2026)

Spec: `docs/hermes-cloud-pc-shell-approval-spec.md`, "Origin marking". These launchers start PC agents and live
outside git, so each live edit is kept here as a patch (unified diff against the file as it was). Backups of the
originals are on the PC under `Backups\claude-work\cloud-origin-marking\20261213`.

Run `node --test test-cloud-origin-routes.mjs` with Node 24. The offline suite exercises the worker's origin
lookup and adapter policy from the versioned JavaScript patches, current `cloud-intake.mjs`, the repository
hook and shell gate. Only an in-memory recorder receives accepted tasks. The worker and sender patches
predate the vital-only rule, so current dispatch decisions come from `startForTask()`. Python and PowerShell
patches are checked as text with synthetic inputs for the corresponding intake decisions. This does not
verify installed launchers, file I/O, process exit codes or delivery.

| Patch | File on the PC | Route |
|---|---|---|
| `paperclip-pc-worker.patch` | `~/.paperclip/pc-worker/paperclip-pc-worker.mjs` | `paperclip`, `crosswalk`, `openclaw-node` |
| `run-openclaw.patch` | `~/.paperclip/adapters/run-openclaw.mjs` | `openclaw-node` |
| `hermes-external-agents-mcp.patch` | `%LOCALAPPDATA%/hermes/bin/external_agents_mcp.py` | `hermes-local-handoff`, `openclaw-node` |
| `hermes-pc-bridge-worker.patch` | `%LOCALAPPDATA%/hermes/pc-bridge/pc_worker.py` | `cloud-handoff-receiver` |
| `openclaw-task.patch` | `%LOCALAPPDATA%/hermes/bin/openclaw-task.ps1` | `openclaw-node` |

`run-openclaw.patch` records the first, blanket refusal. Since Josh's 13 Dec 2026 decision card (03:49Z, "Yes, all four") the live adapter refuses agent-origin work only when it asks for a vital-set action (`agentOriginRefusal`); `run-openclaw-vital.patch` records that version against the original, and `test-cloud-origin-routes.mjs` checks it.

`crosswalk-to-paperclip.patch` (route `crosswalk`) is retired: the mirror stopped 13 Dec 2026 (JOSA-308); see `archive/crosswalk-mirror-20261214/`.

Undo: copy the backup back over the file. The PC worker and the Hermes bridge pick up changes when they next start.
