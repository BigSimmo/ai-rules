# F210 phase 1: one signed approval record for every agent (JOSA-965)

This page describes the implementation. Follow the [Agent contract](../AGENT-CONTRACT.md#rules) for current owner approval policy and use an authorised verifier where available. Phase 1 records decisions from Claude chat; phase 2 (below) takes them from any chat he is using. The Claude thread issues one Ed25519-signed record
(`approval_record.py`); every agent verifies it with the public key and acts only inside its scope. Josh never repeats
it or pastes it into another agent's chat. No keys or hosts are stored in this repo.

Record: `v, id, kind (typed|card), words | card{id,question,option}, claude_msg_id, said_at, issued_at, expires_at,
scope{targets,steps}, risk, key_id, sig`. Agents: hermes-local, hermes-cloud, openclaw-local, openclaw-cloud, codex,
claude-cli, dot, grok-bot, antigravity.

Refused: bad or unknown signature, scope or step mismatch, expired (24 h maximum), a card whose question differs, a
hard line (clinical sign-off, WA Health send, patient data, secrets, new spend, unrecoverable delete) approved by tap
only (the agent's own classifier decides; a record cannot downgrade itself), clearing an emergency stop (Josh-only),
replay of the same record id for the same target and step.

Hub: `hub_scan` re-verifies every refusal an agent logged, as of the refusal time. If the record was valid, the agent
is marked red and one Paperclip fix task opens per agent and refusal code. Fix the agent's guard; do not re-ask Josh.

Test: `python -m unittest test_approval_record` (four checks on all nine agents, one `[PROOF]` line each).
Not built (phase 2): the signing key on the PC, relay of records to each agent's inbox, per-agent adapter wiring,
the live run.

## Phase 2 (JOSA-993): any chat he is using, Telegram included

`channel_approval.py` is the one intake for every agent and channel; there are no per-bot paths. An agent calls
`take_approval(event, pending, ...)` when he replies. It writes ONE signed record (one per channel message; a repeat
returns the same record) to the store and each sink (Paperclip, hub), with `words`, `said_at` plus `said_at_awst`, `channel`,
`chat`, `msg_ref`, `scope`, `expires_at` plus `expires_at_awst`, `request_id`, `taken_by`, `asked_by`. Low risk lasts 1 hour, a hard line 30 minutes.

Accepted only when: the sender is verified (Telegram: numeric user id on the allowlist file, read at run time and never in
the repo; other channels: the host's verified-owner flag); the message is inbound, his own, not forwarded, not from a bot,
not edited, in his private chat; it answers the request asked in that chat and was sent after it; it is an affirmative
without a negation. Hard lines (agent classifier or keyword hints, either is enough) need typed words that name the
action: taps and a bare yes are refused. An agent never supplies words, so it cannot approve its own request; mail, web,
forwards and other bots are never his words. Clearing an emergency stop or resuming a paused agent is refused, in any field, after Unicode and punctuation normalisation.

`apply_with_undo` is the Hermes Cloud plain-yes path: apply, health check, auto-undo on failure, one automatic retry, no new ask.

Test: `python -m unittest test_channel_approval -v`.
Not built here (other repos, live): the Telegram, Hermes, OpenClaw and Codex adapters that call `take_approval`, the hub signing key and
sinks, the Hermes Cloud apply hook, the live allowlist file. Each needs its own PR, backup, undo and ledger line.

## Admin broker (JOSA-1142)

The admin broker no longer takes an unsigned chat quote as owner approval for a command that is not routine (the broker's hold list: Defender, firewall, accounts, disks and boot, remote access, Tailscale, system-folder permissions). Such a command needs a signed v2 record: `node scripts/admin-broker/admin.mjs approve-by-record <id> --sha256 <hash> --by <agent> --record <path|json>`. The record's scope target is `admin-request:<id>:<first 12 of the request hash>`, its step is `admin-run`, and a card must carry the question `Run admin request <id> (hash <12>)?`. A held command needs typed words, not a card. Keys come only from the file named by `OWNER_APPROVAL_PUBKEYS_PATH` (installed copy: admin-only `owner-approval-pubkeys.json` beside the install). The quote path stays for routine commands (see [routine approvals](routine-approvals.md)). Verifier: `scripts/admin-broker/owner-record.mjs`; Python-made test vectors: `scripts/admin-broker/fixtures/`.

Held commands accept either a signed v2 record (above) or `approve-by-agent` from a different agent: `node scripts/admin-broker/admin.mjs approve-by-agent <id> --sha256 <hash> --by <agent> --where "<Paperclip task or comment>"` (needs auto mode on; see [remote approval](remote-approval.md)). Either way the approving agent must not be the requester, and the broker checks that again when it runs the command, including for a stored record. A record's `expires_at` is read with the same timezone-aware parser as the verifier, so an offset such as `+0800` keeps its true expiry.

Key file formats differ. The admin broker's key file (`OWNER_APPROVAL_PUBKEYS_PATH`) holds `{key_id: raw base64 Ed25519 public key}` (32 bytes). Python `load_public_keys` in `approval_record.py` expects PEM public keys. Do not hand one file to both; convert the key for each reader.
