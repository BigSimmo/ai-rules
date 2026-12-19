# F210 phase 1: one signed approval record for every agent (JOSA-965)

This page describes the phase 1 implementation. Follow the [Agent contract](../AGENT-CONTRACT.md#rules) for current owner approval policy and use an authorised verifier where available. Phase 1 records decisions from Claude chat. The Claude thread issues one Ed25519-signed record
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
