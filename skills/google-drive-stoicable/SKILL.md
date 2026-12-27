---
name: google-drive-stoicable
description: Save and organise Drive files in josh@stoicable.com.
metadata:
  owner: ai-rules
  agents-extra: "openclaw-cloud"
  version: "1.1.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
---

# Google Drive (`josh@stoicable.com`) — Unified Saving & Routing

Use `josh@stoicable.com` (2 TB) as the single canonical Google Drive for AI agent outputs, Colab notebooks/exports, cross-agent handoffs, organised email attachments (WA Health ones only in their own folder, below), and clean setup backups. Follow the [Agent contract](https://github.com/BigSimmo/ai-rules/blob/main/AGENT-CONTRACT.md#tools) for the save default and retention. Root map: `G:\My Drive\README-DRIVE-MAP.md` (`1puRnPesM4exi-r5YPsUk4M7FNLOg_aiR`).

**"Save this":** when Josh says it about a file, page or answer, save it at once to the folder below that fits, check it is there, then tell him the folder and give the link (working rules §7). `AI-Agent-Storage` is shared with his second account: nothing private goes there.

## 1. Canonical Folder Map (`C:\Users\joshs\Tools\drive-store\folders.json`)

| Folder / Category | Drive ID | Windows Path (`GoogleDriveFS`) | `drive-store` Flag & Rules |
|---|---|---|---|
| `AI-Agent-Storage` (root) | `1zPC7wt0BMqbJRE-SekxEaxUrNMnS_ckq` | `G:\My Drive\AI-Agent-Storage` | Shared `writer` with `examinedlearning@gmail.com`; **public, de-identified, or synthetic only** |
| `Agent-Artifacts` | `18W7Y9Yic7ABL1eLZHYr11LuU1GG0Bxu1` | `G:\My Drive\AI-Agent-Storage\Agent-Artifacts` | `--category artifacts` (default): Docs, Sheets, Slides, reports, diagrams |
| `Colab-Notebooks` | `1YqFt1njNzu9tvDI9EeMyLKbZ_cKEA0mk` | `G:\My Drive\AI-Agent-Storage\Colab-Notebooks` | `--category notebooks`: `.ipynb` notebooks (`colab_headless_mcp.py` fallback uses this) |
| `Research-Exports` | `1gjYU9KXAls5dNMWgE2ENeyLwGsmC_sDr` | `G:\My Drive\AI-Agent-Storage\Research-Exports` | `--category research`: literature exports, stats, 300 DPI charts (never recurse `Clinical-OCR-*`) |
| `Handoffs` | `1bt8_uKZHHkI_FRO9CdqGUS5gRFSk2f6B` | `G:\My Drive\AI-Agent-Storage\Handoffs` | `drive-store handoff` / `receive`: `<YYYY-MM-DD>_<topic>/` + `HANDOFF.json` + `RECEIVED_<agent>.json` |
| `Projects` | `15t_N8wv2YKcLD_bWkk7GVo5UBw4SMheX` | `G:\My Drive\AI-Agent-Storage\Projects` | `--category projects --project <Name>` (strictly isolated subfolders below) |
| `Projects\PsychSift` | `1u5ZX_8846yafPARtfgTtbyOSHApeXR8K` | `G:\My Drive\AI-Agent-Storage\Projects\PsychSift` | Non-PHI PsychSift artifacts (isolated from Ward Flow & Caring Contacts) |
| `Projects\Ward-Flow-Synthetic` | `1G_neok1VZvh1R1w5FcSJ0_pLs6EAOT8H` | `G:\My Drive\AI-Agent-Storage\Projects\Ward-Flow-Synthetic` | Strictly synthetic Ward Flow mockups/datasets only (`--synthetic-ok` allowed here only) |
| `Projects\Caring-Contacts` | `1dRm1XihgkHiGE34oC0D8HRMedQ2DDSKG` | `G:\My Drive\AI-Agent-Storage\Projects\Caring-Contacts` | Standalone Caring Contacts non-PHI artifacts |
| `Projects\Agent-Ops` | `1QFaZv_IwZc3Qb-B5HY6w5x_ASNaTHEUx` | `G:\My Drive\AI-Agent-Storage\Projects\Agent-Ops` | Cross-agent tooling, audits, runbooks (`Josh-AI-Stack-Field-Guide.pdf` `1CZeyNxMiCOwFkdmhYV_ur1jRM_7B9YfZ`) |
| `Projects\General` | `1nM_WRi-wxx1f2kEc1bjtqogzE3HKV9ya` | `G:\My Drive\AI-Agent-Storage\Projects\General` | General non-PHI project artifacts |
| `Inbox` | `1snO5Fl7TieHI69wtscc15r-EwKkuY9b4` | `G:\My Drive\AI-Agent-Storage\Inbox` | `--category inbox`: unsorted non-PHI quick drops awaiting triage |
| `Archives` | `1xNgNvn1jdAsCXkFxvd8NZzADaIY6A2j1` | `G:\My Drive\AI-Agent-Storage\Archives` | `--category archives`: durable archives (`Useful Codex Saves` `1yLxq4_bHzuH-tOXEtKuXsnwv4fNoom_E`, `Gemini Artifacts` `19rKgW6ro6avMAIQ5GzfP_vm9ou7IN3qz`) |
| `AI System Setup & Backups` | `1ZFWENdYhvWJ-Zx75xGqHua0_AbGCco8p` | `G:\My Drive\Estate Backups\AI System Setup & Backups` | `--category backups` / `save-ai-backup-to-drive.ps1` (clean secret-free setup ZIPs) |
| `Estate Backups` | `1DjHAyowmqefFDhIC5OzedH4bzWJmhcQF` | `G:\My Drive\Estate Backups` | Weekly repository & encrypted backups + `Legacy-Root-Backups` (`1BSv0m9Toq5lC6Yk-47SEIZ4pnBwe6YRq`) |
| `Emails` | `1H_VIXHcYrh_uDeeMzROCiXpAY2o2UVle` | `G:\My Drive\Emails` | Canonical non-WA email root (`Attachments` `1V8uJS4hfaWwI5m4M5mtbZwVNxxbeqgHr` via `mail_drive_docs.py`; `Outlook-Legacy` `1q7MVVDwsp0MEC1cTV3lvpGZB_px1ON84`); scannable, not for general `put` |
| `Clinical Reference & Study` | `1SNAAsQihDu-TB-1YOQXFAHLKBQBJbz4I` | `G:\My Drive\Clinical Reference & Study` | Organised study `.gdoc` guides (`Psychiatry Guides`, `Interview Prep`, `Duplicates`); scannable |
| `Health WA\Library` | `1jIm-uV41-8MIT65Ebxe_XQi1HkPmPn7k` | `G:\My Drive\Health WA\Library` | OCR-verified clean non-patient WA Health reference docs (`mail_drive_docs.py`) |
| `Health WA\Patient documents` | — | `G:\My Drive\Health WA\Patient documents` | Exclusively `doc_catalogue.py` under `%LOCALAPPDATA%\hermes\healthwa\PERMISSIONS.md`; never scan/read/write here |
| `Health WA\Work Documents` | (look up; do not record here) | `G:\My Drive\Health WA\Work Documents` | WA Health email attachments, patient documents included; never shared, never deleted by a clean-up |

## 2. `drive-store` v2 CLI & `gws-stoicable` Reference

- **Cross-agent CLI:** `drive-store` (`C:\Users\joshs\Tools\bin\drive-store.cmd` on Windows; `/opt/data/.local/bin/drive-store` on Cloud Hermes; stdlib Python 3.10+ using `C:\Users\joshs\Tools\drive-store\folders.json` + embedded IDs).
  - `drive-store put <path> [--category artifacts|research|notebooks|handoffs|projects|inbox|archives|backups] [--project PsychSift|Ward-Flow-Synthetic|Caring-Contacts|Agent-Ops|General] [--name slug] [--no-date] [--summary "..."] [--agent name] [--transport auto|drivefs|gdrive|composio] [--resolve-link] [--synthetic-ok] [--dry-run] [--json]`
  - `drive-store handoff <path> --to <agent|josh> --topic <slug> [--note "..."] [--agent from] [--json]` (merges multi-file `HANDOFF.json` across `drivefs`/`gdrive`/`composio` + updates `Handoffs/_INDEX.*`)
  - `drive-store receive [<handoff_id_or_topic>] [--for <agent>] [--out <dir>] [--ack] [--transport auto|drivefs|gdrive|composio] [--json]` (verifies SHA-256 before `os.replace`, writes `RECEIVED_<agent>.json` on `--ack`)
  - `drive-store scan [<query>] [--scope all|ai|emails|library|root|<folder_id>] [--read-preview] [--max-chars 4000] [--limit 30] [--transport auto|drivefs|gdrive|composio] [--json]` (previews `.md`/`.txt`/`.json`/`.csv`/`.ipynb`/`.docx`/`.pdf`/Google Docs/Sheets/Slides; redacts secrets/PHI and enforces ancestor guards blocking `Health WA\Patient documents` & `Clinical-OCR-*`)
  - `drive-store list [--category ...] [--project ...] [--recent N] [--query text] [--transport auto|drivefs|gdrive] [--json]`
  - `drive-store get <ref> [--out path] [--category ...] [--project ...] [--transport auto|drivefs|gdrive] [--json]`
  - `drive-store doctor [--check-cloud-sync] [--json]` (also run daily by `C:\Users\joshs\AppData\Local\hermes\pc-control\alerts\daily-watch.ps1`)
  - Fail-closed safety scanner blocks `.env`/`.key`/`.pem`/`.p12`/`.pfx`/`.sqlite`/`.db`/`.ocbackup`/`auth.json`/`state.db`/`hermes-nightly`/browser profiles/cookies, `healthwa`/`wa_health`/`wa-health`, `patient` (unless `--synthetic-ok` in `Ward-Flow-Synthetic`), UMRN/Medicare/DVA patterns, secrets (`PRIVATE KEY`, `ntn_`/`secret_`, `sk-`, `ghp_`/`github_pat_`, `AIza`, `xox[baprs]-`, Telegram tokens, Postgres URLs with creds, JWTs), ZIP member/text hazards, OneDrive destinations, and cross-project contamination.
- **Google Workspace CLIs (`C:\Users\joshs\AppData\Local\hermes\pc-control\gws-stoicable.ps1` / `.cmd`):**
  - `gdrive`: defaults to `josh@stoicable.com` (Antigravity shell PATH; other shells use `drive-store` or `composio`).
  - `gdocs` / `gslides`: pass `AGY_ACCOUNT=josh@stoicable.com` (`gdocs.cmd` binary ready; falls back to DriveFS / Composio `googledocs` if unavailable).
  - **`gsheets`:** pass `AGY_ACCOUNT=account-2` (or `gws-stoicable -Tool gsheets`; `account-2` resolves to `josh@stoicable.com`, whereas passing `josh@stoicable.com` directly to `gsheets` fails).

## 3. Per-Agent Primary & Fallback Routes

| Agent | Primary Route | Named Fallback | Notes |
|---|---|---|---|
| **Antigravity** | `drive-store` / `G:\My Drive` / `gdrive` (`josh@stoicable.com`) | `gws-stoicable` (`gsheets`=`account-2`); `composio` MCP is disabled locally on AG | `gdocs.cmd` binary ready; use `drive-store` / `gdrive` locally |
| **Gemini CLI / Grok CLI** | `drive-store` / `G:\My Drive` | `drive-store` CLI (`composio` MCP disabled locally on Grok) | `gdrive` CLI is not on global PATH outside Antigravity |
| **Claude Code** | `drive-store` / `G:\My Drive` | `composio` MCP via Codex Hub (`http://127.0.0.1:8746/composio`, `googledrive`) | `gdrive` CLI not on global PATH |
| **Claude Desktop** | `composio` MCP (`googledrive`) | `drive-store` / `G:\My Drive` (when granted) | Verify `claude.ai` Drive connector points to `josh@stoicable.com` |
| **Codex / Dot Local Work** | `drive-store` / `G:\My Drive` | Codex Hub `composio` (`http://127.0.0.1:8746/composio`, once registered in `config.toml`) | Verify `google-drive@openai-curated` account before use |
| **Hermes Local (`default` / `questions`)** | `drive-store` / `G:\My Drive` | `composio` MCP (`googledrive`) | `joshmail` keeps `composio` off; routes via `mail_drive_docs.py` / `doc_catalogue.py` only |
| **OpenClaw Local** | `drive-store` / `G:\My Drive` via `exec` | Cloud `composio` | No local `composio` plugin |
| **Cloud Hermes (`/opt/data`)** | `/opt/data/.local/bin/drive-store --transport composio` / `composio execute GOOGLEDRIVE_*` (`googledrive_varda-flag`) | `pc 'drive-store ...'` | Never select `one_drive_*` in Composio |
| **OpenClaw Cloud / Cloud Dot** | `composio` plugin (`googledrive`, `josh@stoicable.com`) | Stage to `C:\Users\joshs\...` + `drive-store` | BrowserNode `file-transfer` excludes `G:/My Drive/**` |

## 4. Verified Composio `googledrive` Slugs

- **Search:** `GOOGLEDRIVE_FIND_FILE` (`q`, `pageSize`, `folder_id`) or `GOOGLEDRIVE_FIND_FOLDER` (`name_exact`, `parent_folder_id`)
- **Create text file / folder:** `GOOGLEDRIVE_CREATE_FILE_FROM_TEXT` (`file_name`, `text_content`, `parent_id`, `mime_type`) and `GOOGLEDRIVE_CREATE_FOLDER` (`name`, `parent_id`)
- **Upload binary/file:** `GOOGLEDRIVE_UPLOAD_FILE` (`file_to_upload`, `folder_to_upload_to`) or `GOOGLEDRIVE_CREATE_FILE` (`name`, `parents`, `mimeType`, `file_to_upload`)
- **Read metadata / download:** `GOOGLEDRIVE_GET_FILE_METADATA` (`fileId`, `fields`) and `GOOGLEDRIVE_DOWNLOAD_FILE` (`fileId`, optional `mime_type` for Google Docs export; returns `downloaded_file_content.s3url` on Cloud Hermes `composio` v0.4.3)
- **Trash (reversible):** `GOOGLEDRIVE_TRASH_FILE` (`file_id`)

## 5. Colab 30 TB Exception & Hard Safety Rules

1. **Colab 30 TB exception:** Save finished notebooks (`Colab-Notebooks`) and public/synthetic exports (`Research-Exports`) to `josh@stoicable.com` (`colab_headless_mcp.py` falls back to `drive-store put --category notebooks` when `gdrive` is absent from PATH). Keep bulky training datasets, GGUF models, and native Colab VM `drive.mount()` on `examinedlearning@gmail.com`'s 30 TB Drive (`Colab Notebooks`, `1NkQRZMaNstGn7fkrolecpqp0IGy9kqLf`, `AGY_ACCOUNT=examinedlearning@gmail.com`).
2. **Save to Google Drive.** OneDrive is available for reading and use within the relevant access boundaries.
3. **Keep every file saved in Google Drive.** Never delete, trash or empty the trash. Public sharing still requires explicit approval.
4. **Email, clinical & project boundaries:** Never route WA Health mail through `Emails` or `AI-Agent-Storage`. Keep `PsychSift`, `Ward-Flow-Synthetic` (synthetic-only), and `Caring-Contacts` strictly separate. Never save secrets, `.env`, keys, tokens, raw DB dumps, or browser profiles.
5. **Auto-mirror clean setup ZIPs:** Save clean, secret-free AI setup/migration ZIPs to `AI System Setup & Backups` (`1ZFWENdYhvWJ-Zx75xGqHua0_AbGCco8p`) via `save-ai-backup-to-drive` / `drive-store put --category backups`.
