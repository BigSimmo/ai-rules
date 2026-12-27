---
name: remote-debug-bundle
description: Use when a Hermes fault needs diagnosing across machines. Run doctor and logs, make a redacted bundle, pass it over the link.
version: 1.0.0
metadata:
  hermes:
    tags: [debug, doctor, logs, bundle, tailscale]
    related_skills: [self-healing-and-watchdogs, incident-response-runbook]
---

# Remote debug bundle

Find and explain a fault on the other machine without leaving the chat. Hermes already has doctor, logs and a redacted bundle; this skill only strings them together and carries the bundle over the existing link.

## When to use
Josh reports something broken ("the PC bot is silent"), a watchdog alert fires, or the cloud needs to look at a PC fault (or the reverse).

## Steps
1. **Doctor:** run `hermes doctor` on the affected machine. Note failures, not the whole output.
2. **Logs:** read the recent log lines around the fault time (Perth time). Look for the first error, not the last.
3. **Bundle:** make the debug bundle with `hermes dump > bundle-dump.txt` (local, no upload), in a local working folder. Redact it before it moves: `hermes dump` lists API keys as set or not set, but scan it for key-like strings anyway. If the command fails or is unavailable, stop before transfer and tell Josh the bundle could not be made.
4. **Pass it over the link:** move the bundle to the other machine over the held-open Tailscale SSH route (cloud to PC with `ssh pc`, PC to cloud with the peer link or `ask-cloud.ps1`). Leave it in a working folder, not in a repo.
5. **Explain:** tell Josh in plain English what is wrong, the evidence (one or two sanitized lines or a safe summary), and the fix options.

## Blocked on purpose
- **`hermes debug share` is blocked.** Never run it.
- **The upload-to-web form stays blocked.** Never send a bundle to a website, paste service or public link.
- The bundle only ever goes machine to machine over Tailscale.

## Fixes
Only fixes on the allowed list in section 13 of the master plan (`C:\Users\joshs\AppData\Local\hermes\docs\hermes-master-plan.md`) may be applied. Anything else: describe it and ask Josh. Restarting the gateway is allowed; changing settings, rules or accounts is not without his yes.

## Safety
- Check the bundle and any quoted log excerpts for patient information, secrets and tokens before sharing. Remove those details locally from the copy. If uncertain, withhold the material and report only a safe status. If anything looks unredacted, stop and delete only your own temporary copy.
- Never print environment values or keys in chat.
- Delete the temporary bundle copy when the fault is closed, and say so.

## Check it worked
A planted fault is found and explained: report which check caught it and which log line proves it.
