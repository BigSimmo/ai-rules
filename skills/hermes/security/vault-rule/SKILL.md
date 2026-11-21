---
name: vault-rule
description: Use when a task needs personal details, a card, an API key or a sign-in. How agents handle credentials safely.
version: 1.1.0
metadata:
  hermes:
    tags: [passwords, 1password, vault, security]
    related_skills: [browser-login, browser-fallback, hermes-browser-operations]
---

# Vault rule

Personal details and API keys live in a vault. Agents use them by label and never read a password. Sign-ins are Josh's.

## Where they live
- The 1Password **"Hermes Agent"** vault is the main one.
- **Hermes's own vault** is the backup.
- An agent sees a **label** (for example "home address"), never a password.

## What happens
- **Personal details (not logins)** come from the vault by label.
- **Logins:** agents never fill a login from the vault and never open, start or complete a sign-in or consent page. Josh signs in himself in the agent browser profile. If a sign-in is missing, write it to the needs-Josh list and carry on.
- **Codes (authenticator or SMS) are Josh's step.** Tell him which site needs one.
- **Payment cards are never filled.** Stop and hand the payment step to Josh.

## Never
- Agents never ask for or accept a password in chat. If Josh pastes one, do not use or repeat it; tell him to put it in the vault and change it.
- An API key held in 1Password is referenced by its item name, never written in plain text in files, chat, logs, memory or prompts.
- Never print environment values or keys.

## Report
Say which route worked (vault label, or asked Josh) without showing any secret.
