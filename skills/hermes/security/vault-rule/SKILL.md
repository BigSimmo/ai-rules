---
name: vault-rule
description: Use when a task needs personal details, a card, an API key, or a browser sign-in. Agents may sign in with logins from any non-Personal 1Password vault; Personal, passkeys, codes, SSO, consent grants and payments stay Josh's.
version: 2.3.0
metadata:
  hermes:
    tags: [passwords, 1password, vault, security, browser]
    related_skills: [browser-login, browser-fallback, hermes-browser-operations]
---

# Vault rule

Agents may fill and submit username-and-password sign-in forms with login items from any 1Password vault except `Personal`, and never read, print, log, or accept raw secrets or passwords in chat. `Personal` stays human-only. Passkeys, one-time/2FA codes, SSO prompts, OAuth/consent grants and payments stay Josh's.

## Vault structure (`Personal` off-limits; every other vault usable) + `browser_vault`
- **`Personal`**: Strictly human-only (WA Health, clinical tools, banks, cards, email, myGov, Tailscale recovery, 1Password account). **No agent may read, list, search, fill from or open it**, by name, ID, `op://` path, item ID or default vault. A vault named `Private`, `Employee` or `Primary` is treated as `Personal`. If a vault cannot be positively identified as non-`Personal`, do not use it.
- **Any other vault** (including the two below and any shared or future vault the account exposes): agents MAY use its login items to fill and submit sign-in forms. This permits use of what the service account, `browser_vault` or the hook already exposes; it grants no access by itself.
- **`Agent API Keys`** *(formerly `Coding Agents`, vault ID `7tagrg6hpcwf2ul6laiuv74egi`)*: Scoped machine-to-machine API keys and bot tokens pulled via `OP_SERVICE_ACCOUNT_TOKEN` (`PC agents 2026-11`) into Hermes Windows Credential Manager. Agents reference items by label only; values are redacted server-side.
- **`Agent Browser Logins`** *(vault ID `fgp4sytzn7gzj7ssc5q66wna4e`)*: Approved non-sensitive website & test logins for Hermes's native `browser_vault` (`browser_vault_list`, `browser_vault_unlock`, `browser_vault_fill`, `browser_vault_save_login`, `browser_vault_enter_code`).
- **Blind-use local helper (all PC agents; its own scope is unchanged by this rule and still covers only the two agent vaults):** All local agents use `C:\Users\joshs\AppData\Local\hermes\scripts\agent-vault.ps1` (backed by `agent_vault.py`, enforcing `OP_LOAD_DESKTOP_APP_SETTINGS=false`) instead of direct secret-printing `op` calls:
  - `powershell -NoProfile -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\hermes\scripts\agent-vault.ps1" check --json` — confirms only the 2 agent vaults are visible (`personal_visible: false`).
  - `agent-vault.ps1 list --vault api-keys|browser-logins|all [--query <text>]` — lists sanitized non-secret metadata only (query strings and `#fragment` tokens stripped).
  - `agent-vault.ps1 find-login --url <url>` — blocks `sensitive_origins`; lists matching non-sensitive logins and directs blind fill to Hermes Local `browser_vault` or Rung 4 takeover.
  - `agent-vault.ps1 run --env VAR=ITEM_TITLE_OR_ID -- <command>` — injects `Agent API Keys` credentials only into the child process env (reusing CredMan cache when mapped) and scrubs raw, base64, and URL-encoded secret echoes from stdout/stderr.
- **Cloud Hermes (`hermes-cloud`):** Uses `/opt/data/bin/op` with `OP_SERVICE_ACCOUNT_TOKEN` (`PC agents 2026-11`), `OP_LOAD_DESKTOP_APP_SETTINGS=false`, and `vault.onepassword.enabled: true` (`Agent API Keys` + `Agent Browser Logins`, never `Personal`).
- **Never** install or unlock Josh's personal 1Password browser extension inside agent Chrome — Windows Desktop integration exposes Josh's full `Personal`/WA Health/banking vaults across the 60-minute desktop unlock window.
- **1Password MCP (`1password` / `onepassword`):** `ask` on Antigravity, Claude Code and Grok CLI; `deny` on Gemini CLI `BeforeTool`, Hermes and bypass mode. **Codex** may call it for a plain read (`get_item`, `list_items`, `search_items`, `read_item`, `resolve_*`) only when the call names a vault that is positively non-`Personal`. The hook refuses a call with no vault, an unknown vault ID (only the two agent-vault IDs above are accepted by ID; other vaults by name), a `Personal`/`Private`/`Employee`/`Primary` name or `op://` path, an account-wide search, and any TOTP, card, payment or passkey reference. Name the vault every time.
- Codex reaches the two agent vaults through `mcp__agentvault__*` (service account only, pinned vault IDs).
- **1Password CLI in agent shells:** `op read`, `op item get`, `op document get`, `op inject`, and `op run` stay hard-blocked by `browser-secret-guard.mjs`. Only non-secret metadata commands (`op --version`, `op whoami`, `op vault list`) are allowed. Use `browser_vault`, the vault helper or the Codex-scoped MCP to sign in.

## How sign-ins, MFA, and payments work
- **Sign-ins (agents may):** Fill the username and password from a non-`Personal` vault login and submit the ordinary sign-in form (Hermes `browser_vault_fill`, the vault helper, or the Codex-scoped MCP). Use the login only on the site it belongs to. Sensitive origins (`sensitive_origins`: WA Health, banks, government, webmail, `1password.com`) stay blocked in agent browsers whatever the vault.
- **Josh's alone, hand over (Rung 4 takeover):** passkeys / WebAuthn, one-time and 2FA codes (TOTP, SMS, email, including a TOTP stored on a non-`Personal` item: do not read or enter it), single sign-on and "Sign in with Google/Microsoft/Apple" prompts, OAuth or consent grant screens and "Allow access" steps after a sign-in, CAPTCHAs, any login that lives in `Personal`, and payment steps. Stop at the screen and hand over:
  - **Desktop:** `hermes-agent\venv\Scripts\python.exe "%LOCALAPPDATA%\hermes\pc-control\agent-browser-live.py" start --headed-local` (CDP paused HTTP 423).
  - **Phone (Tailscale Serve HTTPS `:443/takeover/`, backed locally by `127.0.0.1:8448`):** Launch with `hermes-agent\venv\Scripts\python.exe "%LOCALAPPDATA%\hermes\pc-control\agent-browser-live.py" start`; Josh uses the masked `<input type="password" autocomplete="current-password">` + `Send Secret` control (`Input.insertText` over HTTPS, zero plaintext logging) with his phone's native iOS/Android 1Password keyboard autofill.
- **Passkeys / WebAuthn:** Platform passkeys (Face ID / Windows Hello) do not cross a remote browser stream; use cross-device QR hybrid passkeys, TOTP/email fallback, or desktop `--headed-local`, all Josh's step.
- **Codes (TOTP / SMS) & CAPTCHAs:** Josh's step only. Tell him which site needs it or trigger Rung 4 takeover.
- **Payment cards and checkout:** Never filled by agents, including a card saved in a non-`Personal` vault. Stop and hand the payment step to Josh.

## Never
- Never ask for or accept a password in chat. If Josh pastes one, do not repeat or store it; tell him to put it in the vault and change it.
- Never print environment values, tokens, `#t=` takeover links in logs, cookies, keys, or vault item fields.
- Never use a vault item for anything but its own sign-in, never copy a login into a note, chat or log, and never change credentials or account settings beyond the task.
- Never attach to Josh's personal Chrome/Edge profiles or port `9222`, or visit `1password.com` / `sensitive_origins` in agent browsers.

## Report
Say which approved route worked (non-`Personal` vault label, `browser_vault`, or Josh Rung 4 takeover) without exposing any secret.
