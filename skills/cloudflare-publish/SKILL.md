---
name: cloudflare-publish
description: Publish to Cloudflare with the agents' own key instead of asking Josh to sign in. Use before any cf or wrangler command, or when Cloudflare asks for a login.
metadata:
  owner: ai-rules
  version: "1.2.1"
  last-verified: "2026-12-24 claude-code: a real wrangler deploy and delete of a throwaway Worker with this key, through agentvault on the PC; cf deploy itself still untested. 2027-01-01 claude cloud chat: read, then create and delete a throwaway KV namespace with curl; billing, members and tokens refused; wrangler from the cloud untested"
---

# Cloudflare publish

Do not ask Josh to run `cf auth login` or `wrangler login`, and do not use his passkey or saved login.
Josh approved one agents' key on 22 Dec 2026 (18:58 AWST).

- **Item:** `Cloudflare deploy - agents` in the `Agent API Keys` vault. Expires 22 Dec 2027.
- **Can:** change Workers, their routes, KV, D1, queues and Secrets Store; read R2 and the zone.
- **Cannot (by design):** billing, members, API keys, Access sign-in rules, DNS records, changing R2.

## Steps
1. Follow the target repository's own rules first: backup, one-step undo, checks, emergency stop. This key adds a route, not an approval.
2. Run the command through agentvault `run`, so the value is never seen. Use `shell: "bash"` and
   `env: {"CLOUDFLARE_API_TOKEN": {"item": "Cloudflare deploy - agents", "vault": "Agent API Keys"}}`.
   Pass the repository's absolute path as `cwd`, or the command runs in agentvault's own folder, and raise
   `timeout_sec` for a slow publish.
3. Set the account inside the command, because plain `env` strings are read as vault item names:
   `export CLOUDFLARE_ACCOUNT_ID=<accountId from the repository's Cloudflare config>`.
4. Run `cf` or `wrangler` from the repository. The key takes priority over any stored login. If the `cf`
   command hangs on Windows, start its script with `node` and a time limit.
5. Check the live result, and undo if it fails.

## Claude cloud chats (Josh, 1 Jan 2027: one shared key, pasted by him)
Chats on the cloud setting `AI System (Cloudflare)` already have this key as a network secret. They can use it but not see it.
1. Right before each live change, check the stop page with `curl https://<edge-hub-host>/api/estop/state` (the host is in
   `/mnt/project-files/docs-register/HUB-WRITE.md` and the setting's allowed list). Go on only if it says `stopped:false` and
   `corrupt:false`, with a `server_time` within two minutes. Anything else, or no answer, counts as stopped: change nothing.
   The key itself does not obey the emergency stop.
2. Call `https://api.cloudflare.com/client/v4/...` with `curl` and no `Authorization` header; the setting adds it.
   Never print request headers or try to read the key.
3. The same backup, undo and check rules apply. Chats started before the setting was chosen don't have the key.
4. If the key is replaced, Josh must paste the new one into that setting too. Undo: remove the network secret.

## Other hosts
Without agentvault, use this host's fill-only route to the same item (such as Hermes `agent-vault.ps1 run`).
If there is none, pass the publish to an agent that has one (Codex on the PC, through an open Paperclip task; the fields are in the `paperclip-handoff` skill), or stop and report. Never use `op read` or `op item get`, and never copy the key into a file,
a chat, a repository, a CI secret or another vault. The cloud setting above is the only approved second place.

## If it is refused
- Report the exact error and permission. Do not fall back to Josh's login, another agent's key or a new key.
- Access changes use the separate key `Cloudflare token - Access edit (agents)`, within its own rules.
- A wider permission or a new key needs Josh's yes. Replacing this key with one of the same access follows the shared rule (`working-rules.md` §5).
- Website pages: the browser pass covers Paperclip only. Josh's hub page stays his own sign-in.
