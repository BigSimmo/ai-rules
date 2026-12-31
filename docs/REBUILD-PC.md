# Rebuild this PC (live-state checklist)

_Last updated: 2027-01-01 by Claude. Last checked: 2027-01-01 by Claude (partly: versions and the backup table)._

Written 11 Dec 2026 from the live machine (Surface Laptop Studio, Windows 11 Home). Use it with the longer step-by-step
guide `C:\Users\joshs\Tools\bin\REBUILD-PC-30MIN.md` (built by `build-clean-recovery-bundle.ps1`). If the two disagree,
check the live machine, then fix whichever is wrong. Nothing here contains a secret: secrets come back from 1Password. The export script strips secret-looking values and the output is not committed or cloud-synced by default.

## 1. Before you need it: refresh the golden config

Run `scripts\export-golden-config.ps1` from the ai-rules repo with `powershell -NoProfile -File` (read-only; safe any time).
It writes `%LOCALAPPDATA%\golden-config\<yyyyMMdd>\` (local only; the script refuses an output folder inside a git repo) with:

- `scheduled-tasks\*.xml`: every non-Microsoft scheduled task (about 89); secret-looking values in command lines are replaced with `REDACTED`
- `mcp\*`: MCP server layout for Claude, Gemini, Codex, Hermes and the Paperclip baseline, with env var names only
  (values, headers and URL query strings removed)
- `versions.json`: tool versions
- `power-scheme.txt`: active power scheme settings (a real `.pow` export needs an elevated shell:
  `powercfg /export <file> <GUID>`; active scheme on 11 Dec was Balanced, `381b4222-f694-41f0-9685-ff5bb260df2e`)

The output is **not** under `Backups\claude-work`, so `AI_Setup_Backups_Drive_Sync` does not upload it. Skim the files
(`mcp\*` and the task XML for anything that looks like a credential), then copy the folder to
`Backups\claude-work\golden-config\` yourself if you want it in the Drive backup. Never commit it.

## 2. What to reinstall (versions seen on 11 Dec 2026)

| Item | Seen | Install |
| --- | --- | --- |
| Windows 11 Home | 10.0.26300 | Sign in as `joshs` |
| Git for Windows | 2.55.0 | `winget install Git.Git` |
| GitHub CLI `gh` | 2.105.0 | `winget install GitHub.cli`, then `gh auth login` (Josh) |
| Node.js | 24.19.0 | `winget install OpenJS.NodeJS.LTS` |
| Python | 3.12.10 (Hermes bundles its own 3.14) | `winget install Python.Python.3.12` |
| uv | 0.13.9 | `winget install astral-sh.uv` |
| Tailscale | 1.104.7 | `winget install Tailscale.Tailscale`, sign in (Josh) |
| 1Password desktop + CLI `op` | CLI 2.42.0 | `winget install AgileBits.1Password` (desktop app) and `winget install AgileBits.1Password.CLI`; sign in and keep the desktop app unlocked |
| cloudflared | 2026.12.0 | `winget install Cloudflare.cloudflared` |
| Hermes Agent | 0.23.2 | `%LOCALAPPDATA%\hermes` (restore from the nightly backup, section 4) |
| Paperclip | Cloud VM since 11 Dec 2026 (not on the PC) | Nothing to reinstall for the board itself. Re-create the PC worker, bridges and scripts under `~\.paperclip` (section 5) and set the user env `PAPERCLIP_API_URL` to the cloud API (global-rules §7) |

Also from the 30-minute guide: Google Drive for desktop (`josh@stoicable.com`, mounts `G:`), OneDrive, Claude Code,
Codex, Gemini CLI, Zotero (local API on `127.0.0.1:23119`).

## 3. Order of work

1. Sign in: Windows, 1Password, Google Drive, Tailscale, GitHub (Josh does these).
2. Install the tools in section 2.
3. Clone `ai-rules` and the repos from the newest Drive bundle (`Estate Backups\<date>\`), then run `& 'C:/Program Files/Git/bin/bash.exe' C:/Users/joshs/ai-rules/sync.sh` (bare `bash` is WSL on this PC).
4. Restore configs, Hermes and Paperclip data (section 4).
5. Re-register scheduled tasks from the newest golden-config export:
   `Get-ChildItem <export>\scheduled-tasks\*.xml | % { $x = Get-Content $_ -Raw; $u = ([xml]$x).Task.RegistrationInfo.URI; $i = $u.LastIndexOf('\'); Register-ScheduledTask -TaskName $u.Substring($i + 1) -TaskPath $u.Substring(0, $i + 1) -Xml $x }`
   (the real task name and folder come from each XML's `RegistrationInfo\URI`, not the file name: the export replaces spaces with underscores and prefixes root tasks with `_`).
6. Re-apply Tailscale Serve and any PC `cloudflared` tunnel still in use (the tunnel credential comes from 1Password). Paperclip itself runs on the cloud VM since 11 Dec 2026, so there is no PC Paperclip tunnel to restore.
7. Run the checks: `Start-ScheduledTask 'Hermes Weekly E2E'` and read `%LOCALAPPDATA%\hermes\logs\weekly-e2e.log`.

## 4. Where the backups are

| What | Where | Restore |
| --- | --- | --- |
| Hermes databases and config | `%LOCALAPPDATA%\hermes\backups\nightly-encrypted\daily\hermes-pc-*.zip.enc` (task `Hermes_Nightly_Encrypted_Backup`, 02:30) | `nightly-backup-unified.py` with the key item "Hermes PC Nightly Backup Key" in the Agent API Keys vault |
| Paperclip database | Cloud VM backups in R2 since 11 Dec 2026. The 7 legacy local Paperclip PC tasks (including `Paperclip_Daily_Drive_Copy` and `Paperclip_R2_Backup_Pull`) were retired and unregistered on 16 Dec 2026 (XML & launcher backups archived in `Backups\claude-work\paperclip-local-retire-20261216\`); local `:3100` is permanently retired | Restore from R2 into the VM database; needs a read key for the bucket (see section 5) |
| Git repos | Drive `Estate Backups\<date>\*.bundle` (task `Estate weekly Drive copy`) | `git clone <bundle>` |
| Scheduled task XML | `Backups\scheduled-task-backups\` and `%LOCALAPPDATA%\golden-config\<date>\scheduled-tasks\` (or the reviewed copy in `Backups\claude-work\golden-config\<date>\`) | `Register-ScheduledTask -Xml` |
| MCP and tool config | `%LOCALAPPDATA%\golden-config\<date>\mcp\` (names only) and `Backups\config-backups\` | re-enter secrets from 1Password |
| Work in progress | `Backups\claude-work\` (swept to Drive by `AI_Setup_Backups_Drive_Sync`) | copy back |
| Rule master | GitHub `BigSimmo/ai-rules` | `git clone` |

Machine-bound items cannot be restored from a backup and must be re-enrolled on a new PC: DPAPI blobs
(`cloud-key.dpapi`, `watchdog_device.dpapi`), Tailscale node identity, and the 1Password service account token (store it in
Windows Credential Manager target `agentvault/OP_SERVICE_ACCOUNT_TOKEN`).

## 5. Known gaps (11 Dec 2026, updated 12 Dec 2026)

- Hermes Local's encrypted nightly backups stay on the PC disk (`hermes-nightly*` is excluded from Drive uploads by rule), so a dead disk falls back to the newest older archive on Drive.
- Some PC code may be in no repo: the cloud dispatcher (`_dispatch-cloud-api.py` in the Hermes PC control folder) and the Paperclip cloud build kit. Re-create them from Drive bundles or the PC backup folders. The Paperclip PC worker and bridges have a source snapshot in `BigSimmo/agent-estate` (`pc/`), and an Outlook MCP server copy is in `BigSimmo/mcp-servers` (`servers/outlook-local`); compare either with the PC or backup copy before installing it.
- Nobody holds a read key for the Paperclip R2 backups yet and no restore from them has been tried.
- `edge-backup.ps1` copies files that are already in git; the edge hub's own data (D1 database, hub state, OAuth store) has no backup beyond Cloudflare's built-in history, and the edge backup key is held only in this PC's Credential Manager.
- What stops when the PC is off: the PC worker that runs Paperclip tasks for PC agents, the local mail and Zotero connectors behind the gateway (clinical library questions are answered from the online copy since 31 Dec 2026), the Dot PC door, and every scheduled backup job in section 4. Cloud Paperclip, the edge hub and the cloud agents keep running.

- No elevated `.pow` power-scheme export is saved yet (needs an administrator shell).
- The 30-minute guide still names `D:\Repos\Database`; use the repos listed in `adapter-manifest.json` instead.
