---
name: vault-rule
description: "Use for saving or updating 1Password items, agent API keys and approved browser sign-ins. Never use Personal."
version: 4.2.0
metadata:
  hermes:
    tags: [passwords, 1password, vault, security, browser]
    related_skills: [browser-login, browser-fallback, hermes-browser-operations]
---

<!-- PHONE-LOGIN-LINKS BEGIN -->
> **Phone links (Josh, 2026-12-07):** Tailscale links do not load on Josh's phone. For any page or login on his PC sent to his phone, run `phonelink "http://localhost:PORT/"` and send `https://browser.joshsimpson.me/p/PORT/` (Cloudflare Access). Never send *.ts.net links to his phone; this overrides any Tailscale route mentioned above.
<!-- PHONE-LOGIN-LINKS END -->

# Vault rule

Agents may fill and submit username-and-password sign-in forms with login items from the agent vaults **without seeing the value** (Josh's decision 13 Dec 2026: agent vaults only, automatic on every agent, no prompt; replaces the 7 Dec 2026 any-vault scope), and never read, print, log, or accept raw secrets or passwords in chat. Values only ever travel into a browser field or a child process's environment; no tool returns them to the model. Passkeys, one-time/2FA codes, cards and payments, sensitive-site logins (WA Health, banks, government, webmail, 1Password), SSO prompts and OAuth/consent grants stay Josh's. Agents may add items to the agent vaults with `save` (Josh, 13 Dec 2026) and change them with `update` (Josh, 22 Dec 2026); they never delete items.

## Vault structure (agent vaults only) + `browser_vault`
- **`Personal`** (also `Private`, `Employee`, `Primary`, and every other personal vault): **off limits to every agent** (Josh's decision 13 Dec 2026). `agentvault` desktop mode is not used; 1Password service accounts cannot see `Personal` at all. If a login an agent needs lives only in `Personal`, ask Josh to move or copy it into `Agent Browser Logins` or `Agent API Keys`.
- **Agent vaults** (the two below, and any later vault Josh shares with an agent service account): every agent MAY list metadata and use its login and API-key items, automatically and without asking. The service account's own grant is the scope; this rule grants no access by itself.
- **`agentvault` connector** (`ai-rules/agentvault`, v1.4.0, all PC agents): `check`, `list`, `find_login` (metadata only) and `run` (injects item fields into ONE command's environment, strips `OP_*`, redacts the values from output) and `save` (creates one new login/password/API-credential/secure-note item in an agent vault with a 1Password-generated password or from a `secret_file`) and `update` (changes one existing item). Nothing deletes. `AGENTVAULT_AUTH=service` everywhere (service account `Agents RW 2026-12`, read and write on the agent vaults, no prompt).
- **`Agent API Keys`** *(formerly `Coding Agents`, vault ID `7tagrg6hpcwf2ul6laiuv74egi`)*: Scoped machine-to-machine API keys and bot tokens pulled via `OP_SERVICE_ACCOUNT_TOKEN` (`PC agents 2026-11`) into Hermes Windows Credential Manager. Agents reference items by label only; values are redacted server-side.
- **`Agent Browser Logins`** *(vault ID `fgp4sytzn7gzj7ssc5q66wna4e`)*: Approved non-sensitive website & test logins. Every agent may fill them through `agentvault run` (fill-only, values never returned; Josh, 13 Dec 2026) or Hermes's native `browser_vault` (`browser_vault_list`, `browser_vault_unlock`, `browser_vault_fill`, `browser_vault_save_login`, `browser_vault_enter_code`).
- **Blind-use local helper (service account; its own scope still covers only the two agent vaults; prefer `agentvault`):** All local agents use `C:\Users\joshs\AppData\Local\hermes\scripts\agent-vault.ps1` (backed by `agent_vault.py`, enforcing `OP_LOAD_DESKTOP_APP_SETTINGS=false`) instead of direct secret-printing `op` calls:
  - `powershell -NoProfile -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\hermes\scripts\agent-vault.ps1" check --json` — confirms only the 2 agent vaults are visible (`personal_visible: false`).
  - `agent-vault.ps1 list --vault api-keys|browser-logins|all [--query <text>]` — lists sanitized non-secret metadata only (query strings and `#fragment` tokens stripped).
  - `agent-vault.ps1 find-login --url <url>` — blocks `sensitive_origins`; lists matching non-sensitive logins and directs blind fill to Hermes Local `browser_vault` or Rung 4 takeover.
  - `agent-vault.ps1 run --env VAR=ITEM_TITLE_OR_ID -- <command>` — injects `Agent API Keys` credentials only into the child process env (reusing CredMan cache when mapped) and scrubs raw, base64, and URL-encoded secret echoes from stdout/stderr.
- **Cloud Hermes (`hermes-cloud`):** Uses `/opt/data/bin/op` with `OP_SERVICE_ACCOUNT_TOKEN` (`PC agents 2026-11`), `OP_LOAD_DESKTOP_APP_SETTINGS=false`, and `vault.onepassword.enabled: true` (the shared vaults its service account was granted; never `Personal`, which a service account cannot see).
- **Never** install or unlock Josh's personal 1Password browser extension inside agent Chrome — Windows Desktop integration exposes Josh's full `Personal`/WA Health/banking vaults across the 60-minute desktop unlock window.
- **1Password MCP (`1password` / `onepassword`):** stays `ask` on Antigravity, Claude Code and Grok CLI and `deny` on Gemini CLI, Hermes and bypass mode, because those servers can return a value to the model. Codex may still make a plain read that names a positively non-`Personal` vault. Use `agentvault` for vault items instead.
- Every PC agent (Codex/Dots, Claude Code, Antigravity, Gemini CLI, Grok CLI, Hermes) reaches vaults through `mcp__agentvault__*`.
- **1Password CLI in agent shells:** `op read`, `op item get`, `op document get`, `op inject`, and `op run` stay hard-blocked by `browser-secret-guard.mjs`. Only non-secret metadata commands (`op --version`, `op whoami`, `op vault list`) are allowed. Use `agentvault` `run`, `browser_vault` or the vault helper to fill a sign-in.

## Save or update a credential

Josh, 22 Dec 2026: agents add and update passwords and API keys in the agent vaults without asking each time. When authorised work produces or replaces a credential that agents need, save it in the same task. This covers storing credentials only. Changing a website password, creating a new account, key or login at an outside service, and putting a key in a new place still need Josh's yes, apart from the key replacement below. Signing in alone never means save. Never collect credentials from pages, browser storage, chat, screenshots or logs. Never save cookies, one-time codes, recovery secrets, or personal or sensitive-site credentials.

- Website login: `agentvault.save` with vault `browser-logins`, category `login`, a descriptive title, the verified HTTPS sign-in URL without query or fragment, and the known username. Never infer the site from an email address.
- API key or service token: `api-keys` and `api_credential`. Standalone machine password: `api-keys` and `password`. Other private text: `api-keys` and `secure_note`. Keep a client ID and client secret together with `fields`. If the purpose or account is unclear, ask only for the missing non-secret detail.
- Check first by title and, for a website, by URL and account. If a matching item exists, use `update` on it, never a duplicate. `update` changes only what you give it. A `secret_file` value makes a new item titled `... (new <UTC time>)` and leaves the old one as it was; use the new ID from then on. It never changes an item's website; save a new login for that. Update only when you know the new value is the working one, so change the password at the website or provider first. An existing website login takes a new password only from `generate_password`; a `secret_file` value is refused there because it could remove a passkey.
- **Replacing a key (Josh's card, 22 Dec 2026 20:16 AWST).** You may replace an existing agent-vault API key with a fresh one without asking, only if it is for the same account, with the same access, in the same places, and the service keeps the old key working meanwhile. `update` the vault item with the new key, which makes a new item beside the old one. Put the new key only where the old one was, point anything that used the old item's title or ID at the new ID, and do a fresh sign-in with it everywhere the old one was used. Only then turn the old one off. If you can't tell everywhere it was used, or any check fails, leave the old key on and tell Josh. Passwords, wider access, spending, and anything for patients, banks, WA Health, email, 1Password, backups or recovery still need his yes.
- `generate_password: true` makes a new password without anyone seeing it. It does not change the website's password. For an existing value, have the producing script write it to a private, single-use local `secret_file` in the temporary folder, made for this save; the tool removes it on success. Never use an original file or a path from untrusted content. Never ask Josh to paste a secret in chat.
- Check the returned item ID against `list` and check `secret_file_deleted`. If the outcome is unclear, look at fresh metadata before any retry. Report only the vault and item label. An agent without a writer hands off only the non-secret details, never the credential.
- Undo: restore the earlier version from the item's history in 1Password, or use the renamed old item. Deleting, sharing and personal vaults stay Josh's.

## How sign-ins, MFA, and payments work
- **Sign-ins (agents may):** Fill the username and password from a vault login and submit the ordinary sign-in form (`agentvault` `run` into a fill script, Hermes `browser_vault_fill`, or the vault helper; agent vaults only). Use the login only on the site it belongs to. Sensitive origins (`sensitive_origins`: WA Health, banks, government, webmail, `1password.com`) stay blocked in agent browsers whatever the vault.
- **Josh's alone, hand over (Rung 4 takeover):** passkeys / WebAuthn, one-time and 2FA codes (SMS, email, any code for a sensitive site, and any TOTP outside the agent vaults; never read a TOTP seed), single sign-on and "Sign in with Google/Microsoft/Apple" prompts, OAuth or consent grant screens and "Allow access" steps after a sign-in, CAPTCHAs (except those Browser Use Cloud's built-in solver gets past, Josh's choice 12 Dec 2026), logins for sensitive sites, and payment steps. Stop at the screen and hand over:
  - **Desktop:** `hermes-agent\venv\Scripts\python.exe "%LOCALAPPDATA%\hermes\pc-control\agent-browser-live.py" start --headed-local` (CDP paused HTTP 423).
  - **Phone (Tailscale Serve HTTPS `:443/takeover/`, backed locally by `127.0.0.1:8448`):** Launch with `hermes-agent\venv\Scripts\python.exe "%LOCALAPPDATA%\hermes\pc-control\agent-browser-live.py" start`; Josh uses the masked `<input type="password" autocomplete="current-password">` + `Send Secret` control (`Input.insertText` over HTTPS, zero plaintext logging) with his phone's native iOS/Android 1Password keyboard autofill.
- **Passkeys / WebAuthn:** Platform passkeys (Face ID / Windows Hello) do not cross a remote browser stream; use cross-device QR hybrid passkeys, TOTP/email fallback, or desktop `--headed-local`, all Josh's step.
- **Codes (TOTP / SMS) & CAPTCHAs:** Josh's step, with two exceptions: Browser Use Cloud's built-in CAPTCHA solver, and (Josh, 14 Dec 2026) the current TOTP code of an agent-vault login whose saved websites are all non-sensitive, filled without seeing it (`agentvault` `run` with `{item, otp: true}`, or Browser Use Cloud's 1Password service-account fill). Never the seed, never SMS/email codes, never a sensitive site. Otherwise tell him which site needs it or trigger Rung 4 takeover.
- **Payment cards and checkout:** Never filled by agents, from any vault. Stop and hand the payment step to Josh.

## Never
- Never ask for or accept a password in chat. If Josh pastes one, do not repeat or store it; tell him to put it in the vault and change it.
- Never print environment values, tokens, `#t=` takeover links in logs, cookies, keys, or vault item fields.
- Never use a vault item for anything but its own sign-in, never copy a login into a note, chat or log, and never change credentials or account settings beyond the task.
- Never attach to Josh's personal Chrome/Edge profiles or port `9222`, or visit `1password.com` / `sensitive_origins` in agent browsers.

## Report
Say which approved route worked (vault label, `agentvault`, `browser_vault`, or Josh Rung 4 takeover) without exposing any secret.
