# Instruction review · JOSA-704
16 December 2026 · Perth

## What runs

The Windows task **Josh AI weekly instruction refresh** uses the signed-in user's ordinary permissions. It checks on logon and Windows network connection, hourly for a changed main revision and daily at 08:30. Sunday at 08:00 Perth starts a new weekly reporting period. The next available run catches up. A disconnected PC cannot reach the published branch. While disconnected the last native proof remains historical.

The separate **Agent instructions · Paperclip reconciliation** Codex heartbeat runs on this device at 08:40 Perth. It reads pending report metadata, verifies private issues via the connector and returns receipts. No cloud runner is assumed. Check the actual scheduled result and the JSON report, not just the existence of a schedule.

## Scope

Only established shared text inside the reviewed sync contract is eligible. The updater reads data from the verified BigSimmo/ai-rules main revision. It does not install new executable code from that branch. It checks rendered source consistency and refuses changed protected boundaries or target mappings. Body changes must match an exact prior published merge snapshot within the lookback window. An older unknown version is held for review. Source age alone is insufficient. Unmanaged text and local edits stay in place. The first changed file is the canary. A failed later batch rolls back its own edits where ownership is intact. A verified canary remains in place.

The weekly scan looks for known retired wording in selected sources. It does not interpret every line of every skill or delete historical copies. It records unresolved candidates for review. Separate managed skills, hooks, privacy decisions, project policy, access, cloud activation, live database changes, billing and personal actions stay outside this updater.

A file match means installed text only. A pending revision is a record for follow-up, not a remote deployment. Hosted, paused, manual and unverified clients require their own delivery route. Never unpause agents or infer that existing conversations have reloaded instructions.

## Operation and recovery

Use the installed folder under %LOCALAPPDATA%/AgentInstructionReview. Run python -B refresh.py --preview for a read-only comparison with the locally available published revision. Regular invocation fetches the current release if necessary. The local state/latest.json stores target names, issue keys, timestamps, pending revisions and counts. Do not copy source text, credentials, clinical records or mail into Paperclip.

Unexpected edits remain local. Check the release and local diff before proposing a correction. If the source moved, repeat comparison against the new release. No lock takeover. For an interrupted update compare retained recovery files with the actual target before restoring anything. Disable only this named scheduler and pause its Codex reporting heartbeat to stop this automation. Do not revert unrelated client changes.
