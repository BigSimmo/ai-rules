---
name: vault-rule
description: Use when a task needs personal details, a card, an API key, or a browser sign-in. Clean 2-agent-vault + Personal structure and safe handover rules.
version: 2.2.0
metadata:
  hermes:
    tags: [passwords, 1password, vault, security, browser]
    related_skills: [browser-login, browser-fallback, hermes-browser-operations]
---

# Vault rule

Agents use scoped vault references by label and never read, print, or accept raw secrets or passwords. Browser sign-ins belong to Josh.

## Vault structure (`Personal` + `Agent API Keys` + `Agent Browser Logins`) + `browser_vault`
- **`Personal`**: Strictly human-only (WA Health, clinical tools, banks, cards, email, myGov, Tailscale recovery, 1Password account). **No agent can see or read it.**
- **`Agent API Keys`** *(formerly `Coding Agents`, vault ID `7tagrg6hpcwf2ul6laiuv74egi`)*: Scoped machine-to-machine API keys and bot tokens pulled via `OP_SERVICE_ACCOUNT_TOKEN` (`PC agents 2026-11`) into Hermes Windows Credential Manager. Agents reference items by label only; values are redacted server-side.
- **`Agent Browser Logins`** *(vault ID `fgp4sytzn7gzj7ssc5q66wna4e`)*: Approved non-sensitive website & test logins for Hermes's native `browser_vault` (`browser_vault_list`, `browser_vault_unlock`, `browser_vault_fill`, `browser_vault_save_login`, `browser_vault_enter_code`).
- **Blind-use local helper (all PC agents):** All local agents use `C:\Users\joshs\AppData\Local\hermes\scripts\agent-vault.ps1` (backed by `agent_vault.py`, enforcing `OP_LOAD_DESKTOP_APP_SETTINGS=false`) instead of direct secret-printing `op` calls:
  - `powershell -NoProfile -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\hermes\scripts\agent-vault.ps1" check --json` — confirms only the 2 agent vaults are visible (`personal_visible: false`).
  - `agent-vault.ps1 list --vault api-keys|browser-logins|all [--query <text>]` — lists sanitized non-secret metadata only (query strings and `#fragment` tokens stripped).
  - `agent-vault.ps1 find-login --url <url>` — blocks `sensitive_origins`; lists matching non-sensitive logins and directs blind fill to Hermes Local `browser_vault` or Rung 4 takeover.
  - `agent-vault.ps1 run --env VAR=ITEM_TITLE_OR_ID -- <command>` — injects `Agent API Keys` credentials only into the child process env (reusing CredMan cache when mapped) and scrubs raw, base64, and URL-encoded secret echoes from stdout/stderr.
- **Cloud Hermes (`hermes-cloud`):** Uses `/opt/data/bin/op` with `OP_SERVICE_ACCOUNT_TOKEN` (`PC agents 2026-11`), `OP_LOAD_DESKTOP_APP_SETTINGS=false`, and `vault.onepassword.enabled: true` (`Agent API Keys` + `Agent Browser Logins`, never `Personal`).
- **Never** install or unlock Josh's personal 1Password browser extension inside agent Chrome — Windows Desktop integration exposes Josh's full `Personal`/WA Health/banking vaults across the 60-minute desktop unlock window.
- **1Password MCP (`1password` / `onepassword`):** Always gated (`ask` on Antigravity, Claude Code, Grok CLI; `deny` on Codex, Gemini CLI `BeforeTool`, Hermes, and bypass mode).
- **1Password CLI in agent shells:** `op read`, `op item get`, `op document get`, `op inject`, and `op run` are hard-blocked by `browser-secret-guard.mjs`. Only non-secret metadata commands (`op --version`, `op whoami`, `op vault list`) are allowed.

## How sign-ins, MFA, and payments work
- **Sign-ins (Rung 4 takeover):** Agents never fill personal logins or start/complete sign-in or consent pages autonomously. Hand over to Josh:
  - **Desktop:** `hermes-agent\venv\Scripts\python.exe "%LOCALAPPDATA%\hermes\pc-control\agent-browser-live.py" start --headed-local` (CDP paused HTTP 423).
  - **Phone (Tailscale Serve HTTPS `:443/takeover/`, backed locally by `127.0.0.1:8448`):** Launch with `hermes-agent\venv\Scripts\python.exe "%LOCALAPPDATA%\hermes\pc-control\agent-browser-live.py" start`; Josh uses the masked `<input type="password" autocomplete="current-password">` + `Send Secret` control (`Input.insertText` over HTTPS, zero plaintext logging) with his phone's native iOS/Android 1Password keyboard autofill.
- **Passkeys / WebAuthn:** Platform passkeys (Face ID / Windows Hello) do not cross a remote browser stream; use cross-device QR hybrid passkeys, TOTP/email fallback, or desktop `--headed-local`.
- **Codes (TOTP / SMS) & CAPTCHAs:** Josh's step only. Tell him which site needs it or trigger Rung 4 takeover.
- **Payment cards:** Never filled by agents; stop and hand the payment step to Josh.

## Never
- Never ask for or accept a password in chat. If Josh pastes one, do not repeat or store it; tell him to put it in the vault and change it.
- Never print environment values, tokens, `#t=` takeover links in logs, cookies, or keys.
- Never attach to Josh's personal Chrome/Edge profiles or port `9222`, or visit `1password.com` / `sensitive_origins` in agent browsers.

## Report
Say which approved route worked (scoped vault label, `browser_vault`, or Josh Rung 4 takeover) without exposing any secret.
