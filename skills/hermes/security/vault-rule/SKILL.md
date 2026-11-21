---
name: vault-rule
description: Use when a task needs a login, code, card or API key. How Hermes gets credentials safely.
version: 1.0.0
metadata:
  hermes:
    tags: [passwords, 1password, vault, autofill, security]
    related_skills: [browser-login, browser-fallback, hermes-browser-operations]
---

# Vault rule

Logins live in a vault. Hermes uses them but never reads the password.

## Where credentials live
- The 1Password **"Hermes Agent"** vault is the main one.
- **Hermes's own vault** is the backup.
- Hermes sees a **label** (for example "Outlook login"), never the password itself.

## What happens
- **No login autofill by agents.** Agents never fill a login from the vault; Josh signs in himself in the agent browser profile. The vault supplies personal details (not logins).
- **Authenticator codes are automatic** when the key is stored in the 1Password item.
- **SMS codes need Josh.** Ask him for that one step; suggest moving the site to an authenticator.
- **Payment cards are never filled.** Stop and hand the payment step to Josh.

## If the login is not available (in order)
1. "Hermes Agent" vault in 1Password.
2. Hermes's own vault.
3. The desktop password card.
4. Write the sign-in you need to the needs-Josh list and carry on; do not improvise.

## Never
- Agents never ask for or accept a password in chat. If Josh pastes one, do not use or repeat it; tell him to put it in the vault and change it.
- An API key held in 1Password is referenced by its item name, never written in plain text in files, chat, logs, memory or prompts.
- Never print environment values or keys.

## Report
Say which route worked (vault, own vault, card, or asked Josh) without showing any secret.
