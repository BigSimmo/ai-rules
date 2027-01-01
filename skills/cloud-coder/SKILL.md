---
name: cloud-coder
description: "On-demand Google Cloud Run Jobs — locked off by default; requires Josh's express permission in chat every time before unblocking or starting."
metadata:
  owner: ai-rules
  version: "1.1.1"
  last-verified: "2027-01-01 claude: cost stated before asking, matching working rules 1 and 8"
---

# Cloud Coder (Google Cloud Run Jobs)

> [!CAUTION]
> **LOCKED OFF BY DEFAULT — EXPRESS PERMISSION REQUIRED (Josh, 30 Dec 2026 19:54 & 22:31 AWST):** `cloud-coder` is fail-closed blocked by `C:\Users\joshs\AppData\Local\hermes\gcp-cloud-blocked.json` (`blocked: true`). Never unblock or launch `cloud-coder` without Josh's express permission in his current chat for that run (even if GCP credit remains). Before asking, give him the estimated cost and the approved limit it sits inside. If there is no approved limit, or the cost goes beyond it, it needs his exact payment line (working rules §8). Afterwards report what it used and confirm nothing is still running. Re-lock after any approved run finishes.

Use `cloud-coder` (on Windows `PATH`) **only when** Josh expressly authorises turning it on in his current chat (`"turn cloud on"`, `"use cloud"`, `"run in Google Cloud"`, or `"Google Cloud max"` with explicit confirmation to lift the block for that run) for coding, builds, or tests (`coding-runner` / `coding-runner-max` in `us-west1`, project `gen-lang-client-0689052844`).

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
