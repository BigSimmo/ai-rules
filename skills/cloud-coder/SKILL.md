---
name: cloud-coder
description: "Run on-demand Google Cloud Run Jobs on 'turn cloud on', 'use cloud', or 'Google Cloud max'."
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-17 antigravity: reconciled canonical skill and verified via sync_delivery"
---

# Cloud Coder (Google Cloud Run Jobs)

Use `cloud-coder` (on Windows `PATH`) whenever Josh says `"turn cloud on"`, `"use cloud"`, `"run in Google Cloud"`, or `"Google Cloud max"` for coding, builds, or tests (`coding-runner` / `coding-runner-max` in `us-west1`, project `gen-lang-client-0689052844`).

## Hard Rules
- **Never create or start a paid Compute Engine VM.** Always use these on-demand \$0-idle Cloud Run Jobs instead (they wake in ~8s and shut off automatically to \$0).
- **Non-PHI / public or synthetic repos only:** Never send patient-identifiable data, clinical consultation notes, WA Health files, or local secrets.
- **Protected branches:** The runner refuses to push to `main` or `master` (it creates a feature branch `cloud-run-*` when `-AutoPush` is set).

## Commands
- **Standard (`4 vCPU / 8 GiB`, default):**
  ```powershell
  cloud-coder -Size std -Mode codex -RepoUrl "https://github.com/BigSimmo/<repo>" -Prompt "<task>" -ReadLogs
  ```
- **Max (`8 vCPU / 32 GiB`, largest Cloud Run container):**
  ```powershell
  cloud-coder -Size max -Mode claude -RepoUrl "https://github.com/BigSimmo/<repo>" -Prompt "<task>" -AutoPush -ReadLogs
  ```
- **Direct shell command (builds/tests):**
  ```powershell
  cloud-coder -Size max -Mode shell -RepoUrl "https://github.com/BigSimmo/<repo>" -Cmd "npm test" -ReadLogs
  ```
- **Refresh expired GitHub/Codex/Claude logins (only when Josh asks for it; it copies local logins to the cloud runner, so report pass/fail only and never print or paste any value):**
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\joshs\Tools\cloud-coding-runner\sync-cloud-secrets.ps1
  ```
