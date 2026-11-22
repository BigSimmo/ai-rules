# Offsite backup script (Ward Flow bundles)

`ward-flow-offsite-backup.sh` makes the nightly git bundles of two sources (the historical Ward/backup branches of the PsychSift/Database repository and every local branch of the dedicated Ward-Flow repository), restore-checks each, copies them to a backup folder that a sync client uploads, and keeps the newest seven. It is installed by hand on the PC as a scheduled task; this folder is the reviewed copy, kept in this private repository.

## Settings

Set these in the environment, or as plain `KEY=value` lines in `settings.env` beside the installed script (or the file named by `BACKUP_SETTINGS`). The environment wins over the file. Nothing in the file is executed.

| Setting | Required | Meaning |
|---|---|---|
| `SOURCE_REPO` | yes | Worktree root of the PsychSift/Database repository (Ward/backup branches are taken from it) |
| `DEDICATED_REPO` | yes | Worktree root of the Ward-Flow repository |
| `BACKUP_DEST` | yes | Folder the bundles are published to (for example a folder inside a synced drive) |
| `BACKUP_HOME` | no | Staging, log and lock folder; default `$HOME/.ward-flow-offsite` |
| `ALLOWED_OWNER` | no | GitHub owner both origins must belong to; when unset only the repository names are checked |
| `DRY_RUN` | no | `1` builds and restore-checks both sources but never writes the destination |

The script refuses to run when a required setting is missing, and refuses overlapping source, staging and destination folders.

## Changes in this version (22 Nov 2026)

- **Race-safe lock.** A lock is a directory made by one atomic `mkdir` with an owner file. It is cleared automatically only when it is older than 6 hours and its owner process is gone; clearing is serialised by a `.clearing` token and a re-read of the same owner record, so two late runs cannot both win. A young or live lock still exits 75. The same functions are in `lock-lib.sh` for the race test.
- **Locks are released before the slow staging delete.** On 21 and 22 Nov the run was stopped at its end and left both locks behind. Leftover staging folders older than 1 day are tidied at the start of the next run, after the exit trap is set.
- **Time-limited sync-client check.** The check no longer calls `cmd.exe /c tasklist` (it hung for 11 minutes on 22 Nov); the process list and the `attrib` call each have a 20 second limit, and `attrib` gets a Windows path.
- **Restorable HEAD.** Each bundle carries a HEAD naming a selected branch (`main`, then `master`, else the first selected branch), so `git clone <bundle> <dir>` checks out a branch; the restore check verifies it.
- **No machine-specific values.** Repository identity is checked by repository name (plus `ALLOWED_OWNER` when set); all paths come from settings.

## Tests

- `N=200 bash backup-scripts/ward-flow-offsite/lock-race-test.sh`: 200 races of three runs on a stale lock; expect 0 double winners (synthetic folders in a temporary directory only).
- The script itself was run end to end on scratch repositories (settings, missing-setting refusal, stale and young locks, restorable HEAD) and, before these portability changes, on the real repositories (dry run and a scheduled-task run, both sources restore PASS).

No patient data is involved: the sources are git history of a synthetic-data project.
