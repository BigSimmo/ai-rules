# Proposal: Browser Use Cloud personal sign-in

**Requested by Josh:** “I approve personal logins. Edit the rules.”

## Proposed change

Allow Browser Use Cloud for Josh-authorised personal account sign-in and OAuth consent, including Google Drive, when needed for a task. Josh completes passwords, multi-factor authentication and consent using a secure supported owner-controlled flow; agents must not receive or type passwords, codes or other secrets into chat, commands or logs. Keep session links private, enforce the existing spend cap, and stop the cloud browser after use.

This change does not authorise patient data, WA Health content, banking, webmail access, public exposure, access to personal Chrome/Edge profiles, or bypassing browser/provider safeguards. A Google account sign-in does not grant mailbox access. A cloud browser cannot complete an OAuth flow whose callback is bound to a different machine's localhost; use a supported HTTPS/device flow or local handover. Stop if an owner-controlled takeover is unavailable. Retain session cleanup and per-job and weekly spend controls.

The release must reconcile the canonical browser ladder in `global-rules.md` and the two conflicting rules in `skills/hermes/web/browser-fallback/SKILL.md`, then review generated projections and existing guard compatibility. Do not weaken sensitive-origin blocks or bypass enforcement. Work from a clean current branch or worktree; preserve the dirty checkout.

## Release state

Proposal only. Existing rules and safeguards remain in force until independently reviewed, approved through the rules release process, and deployed. No rule or guard has been changed by this file.
