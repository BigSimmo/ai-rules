# Cloud rules sync

_Last updated: 2026-12-30 by Cursor. Last checked: 2027-01-01 by Claude (partly: timers on each host)._

Added 19 Dec 2026 (josh: "ensure the system is working and setup correctly that updates and aligns documentation and rules and guards across all agents... no staleness"). This is the cloud-native path for rules distribution and freshness. It works while the PC sleeps. The PC scripts (`release-rules.ps1`, `post-merge-cloud-sync.ps1`, `sync-cloud-fast.ps1`, `daily-rules-check.ps1`) are unchanged and still run on the PC.

## What runs where

| Job | Where | What it proves |
|---|---|---|
| `.github/workflows/cloud-rules-freshness.yml` | GitHub Actions: every push to `main`, daily 03:17 UTC, manual | Generated mirrors equal `global-rules.md`; ledgers and indexes are current; publishes the `cloud-rules/manifest` commit status |
| `.github/workflows/cloud-rules-pr.yml` | GitHub Actions: every pull request to `main` | Same mirror, hash and ledger checks, so a source change cannot merge while generated files lag |
| `scripts/cloud-rules-pull.sh` | Each Linux cloud host, on a timer | The host holds the verified tip of `main`, with a receipt |
| `daily-rules-check.ps1` | PC (unchanged) | PC-installed copies match |

## The Actions run

`scripts/cloud-rules-check.py` runs, with no PC paths, secrets or network:

- `generate-public-rules.py --check` (public mirrors equal their source section)
- `check-rules-freshness.py --repo-only` (every generated mirror, plus recorded source hashes as warnings)
- `rule_ledger.py check`, `mcp/generate-fn-ledger.py --check`, `scripts/generate-skills-index.py --check`
- `check-stale-docs.py` and `check-doc-links.py --checkout-links .` as ratchets: they fail only if the count rises above `scripts/cloud-rules-check-baseline.json`. The existing counts are real debt; lower the baseline when you fix some.

Then `test-cloud-rules-pull.py`, `test-public-rules.py` and `test-freshness-paths.py`. A failure turns the run red, adds an annotation and a step summary naming the fix. `check-rules-freshness.py` without `--repo-only` still needs the PC's files and reports `blocked` on Linux; that is expected.

### Fixing a red run

A mirror differs: do not hand-edit it. In the same pull request, run `python scripts/regenerate-rule-mirrors.py`. After the wording change is reviewed, run `python refresh-manifest.py --write --private-change-reviewed --public-reviewed --path global-rules.md --path core.md --path working-rules.md --reviewed "<who reviewed what>"`, then `python generate-public-rules.py`, and commit both. Downstream project copies (`AGENTS.md`, `docs/agents/shared-context-and-memory.md` in PsychSift, Ward-Flow, Caring-contacts, Communication) then need `sync.sh --repos` and a PR in each repo. The pull-request check fails until those generated files and recorded hashes match.

Why this was red on the PC from 11 Dec: the generator refuses to run when a reviewed core/detail/public hash in `adapter-manifest.json` is stale, and nothing but the PC's daily check noticed. Many rule PRs merged without the refresh, so the check reported `matches_source_section` false for the public mirror and the repo copies derived from it every day.

## `scripts/cloud-rules-pull.sh`

Needs bash, git, python3, curl. It installs only if all hold:

1. The fetched commit is the tip of `main` according to the GitHub API, not just according to the git remote.
2. It reached `main` through a merged pull request, or carries a signature GitHub reports as verified. A direct unsigned push is refused.
3. The manifest hash computed from the fetched files (`scripts/cloud-rules-manifest.py`) equals the hash GitHub Actions published as the `cloud-rules/manifest` status on that commit. No status yet, or a failed run, means no install.

If any check fails it installs nothing and records `refused` with the reason in the receipt. Install is per file, atomic, after a backup under `$STATE/backups/s<sequence>-<time>/`; the sequence number, not the clock, decides which backup is newest, so a clock step never changes what `--undo` restores. Hashes are re-read from disk and a mismatch rolls back. A failed backup or install step removes its own temporary files. The 20 newest backups are kept.

State is written with `umask 077`; the state dir itself and `receipt.json` (0644) stay readable so agent sessions can report the receipt, and installed rule files and their directories stay world-readable. An unreadable receipt is moved aside to `receipt.json.corrupt-<time>` and a fresh one is started; if the receipt cannot be written after an install, the run exits 1 and keeps `$STATE/install-unreceipted` (backup path, manifest, commit); the next run, if `main` still carries that manifest and the installed files are unchanged, records the install against that original backup instead of backing up the new files again, so `--undo` still returns to the rules from before it. Otherwise the record is dropped and the run installs normally. A clone directory left without `.git` by an interrupted first clone is removed and cloned again. Each git clone or fetch runs under `timeout -k 10 $CLOUD_RULES_GIT_TIMEOUT`. An inherited `CLOUD_RULES_LOCKED` no longer skips the lock.

Files installed (`INSTALL_SET` in `scripts/cloud-rules-manifest.py`): `core.md`, `hard-lines.md`, `working-rules.md`, `curated-supermemory-saving.md`, `clinical-rag-agent-keys.md`, `core-facts.md`, `public/shared-working-rules.md`, `public/shared-context-and-memory.md`, and `scripts/cloud-rules-manifest.py` itself, so a session hashes its rules with the tool from the same verified commit. Repo paths must be relative with no `.`, `..` or empty (`a//b`) parts and every destination must be absolute without them (trailing slashes on `CLOUD_RULES_TARGET_DIR` are dropped); anything else is refused. Default destination `$CLOUD_RULES_TARGET_DIR/<repo path>` (`/opt/ai-rules`). Override single files with a `CLOUD_RULES_TARGETS` file of `<repo path> <absolute destination>` lines. Whole-file install only; managed blocks inside a host's own files (for example Hermes `SOUL.md`) stay with that host's own apply flow.

Commands: no argument (pull), `--check` (verify, install nothing, write no receipt), `--status`, `--undo` (restore the last backup and hold updates), `--resume` (lift the hold, forget rolled-back manifests), `--force-reinstall` (see "Broken-canary test path"). Config comes from the environment or `/etc/ai-rules-cloud/pull.conf` (or the file named by `CLOUD_RULES_CONF`); see `docs/examples/ai-rules-cloud-pull.conf`. The conf file is sourced after the environment is read, so any setting it contains wins over the same variable set on the command line. To override a setting the conf sets, point `CLOUD_RULES_CONF` at an edited temporary copy.

### Receipt and staleness

`$STATE/receipt.json` (default `/var/lib/ai-rules-cloud/receipt.json`) holds `host`, `status` (`installed`, `unchanged`, `refused`, `fetch-failed`, `held`, `undone`, `rolled-back`, `waiting-canary`, `waiting-canary-overdue`, `config-error`, `rollback-failed`), `commit`, `manifest_sha256`, `checked_utc` (last successful or failed attempt), `installed_utc`, `files` (repo path, destination, sha256), `backup`, `verification` (merged PR numbers, signature state) and `last_error`.

Staleness is the receipt age: `cloud-rules-pull.sh --status` prints `FRESH` or `STALE` and exits 0, 1 or 2 (no receipt). It is STALE when `checked_utc` is older than `CLOUD_RULES_MAX_AGE_HOURS` (default 2, against a 15 minute timer), when the last status is not `installed` or `unchanged`, or when a hold from `--undo` is active. A receipt with a missing or invalid field (for example an unparseable `checked_utc`) is reported as STALE, exit 1. Any agent or monitor can run it, or read the JSON, without the PC. Report host and `--status` line to Paperclip; do not send Telegram for staleness unless it persists past quiet hours.

### Exit codes and new settings

| Exit | Meaning |
|---|---|
| 0 | Installed, unchanged, held, or waiting for the canary within the allowed time |
| 1 | Refused, fetch failed, rolled back, `rollback-failed`, or canary wait overdue (systemd `OnFailure` fires) |
| 2 | `--status` only: no receipt |
| 64 | Bad option or invalid `CLOUD_RULES_RING` |
| 66 | `--undo` with no backup |
| 70 | Cannot create the state directory |
| 75 | Another run is active |
| 78 | Configuration error (receipt status `config-error`; nothing fetched or installed) |

| Variable | Default | Effect |
|---|---|---|
| `CLOUD_RULES_UNIT_BUDGET` | 540 | Seconds the supervisor allows one run. Exit 78 unless `CLOUD_RULES_HEALTH_TIMEOUT` + 3 * `CLOUD_RULES_GIT_TIMEOUT` <= budget - 60. The three git timeouts cover a filtered clone, a plain clone retry and the fetch, which can run one after another. The example unit sets `TimeoutStartSec` and this to the same value. If you raise the health or git timeout, raise both. |
| `CLOUD_RULES_GIT_TIMEOUT` | 120 | Seconds for each git clone or fetch (`timeout -k 10`). Must be a whole number above 0 (exit 78). |
| `GITHUB_TOKEN_FILE` | unset | Optional file holding a read-only GitHub token, used as `GITHUB_TOKEN` when that is not set (`GITHUB_TOKEN` wins). Keep it 0600, owned by the pull user; a group- or world-readable token file (this one or the canary token file) logs a warning without the value and the run goes on. Sent to curl on stdin only, never in argv, the log or the receipt, and withheld from the health command. A missing, unreadable or empty file falls back to unauthenticated (60 API calls per hour per IP) with a log line; content with a quote, backslash or newline is exit 78. The Paperclip VM exhausts the unauthenticated limit, so set it there. |
| `CLOUD_RULES_CANARY_MAX_WAIT_H` | 6 | Hours a `main`-ring host may wait on one manifest. Beyond it: exit 1, status `waiting-canary-overdue`. The first-seen time is kept in `$STATE/waiting-since` and restarts for a new manifest. |

Configuration errors (exit 78, checked before any network call): non-numeric health timeout or budget, a health or git timeout of 0 (which `timeout` reads as no limit); health timeout plus the sequential git timeouts too close to the budget; `CLOUD_RULES_RING=canary` without `CLOUD_RULES_HEALTH_CMD`; `CLOUD_RULES_RING=main` with no canary URL, a non-https URL (unless `CLOUD_RULES_CANARY_ALLOW_HTTP=1`), a URL with no host, a bad port or a space, or a token file that is unreadable, empty or holds a quote, backslash or newline; `GITHUB_TOKEN` holding a quote, backslash or newline. `GITHUB_TOKEN` now reaches curl on stdin (`-K -`), never in the argument list, and is not passed to the health command.

A canary that is merely slow (unreachable, soaking, on another manifest) is still a quiet wait, exit 0, until the max-wait limit.

### Half-finished installs and checked restores

Before swapping files the script records `$STATE/install-in-progress` (backup path, manifest and the `--force-reinstall` flag) and removes it after the install is verified, just before the receipt. If a run is killed in between, the next run finds the marker, restores from the recorded backup (not from the half-swapped files), holds that manifest back until `--resume` or a new change, writes `rolled-back` and exits 1. An interrupted `--force-reinstall` drill is rolled back the same way but its manifest is not held back, so the next normal run reinstalls `main`.

Every restore (`--undo`, install failure, failed health check, interrupted install) checks each step and re-hashes each file against the hash recorded in the backup's `map.tsv` before the install. A `map.tsv` that is empty, lacks its final newline, or has a line that is not an absolute destination, a 0/1 flag and an optional sha256 is refused before any file is touched. Each backup also writes `map.check` (entry count and sha256 of `map.tsv`) and only then renames the finished `map.tsv` into place, so a map with a row missing or changed, or a sequence-named backup without `map.check`, is refused too; a backup dir with no `map.tsv` never finished and `--undo` skips it. Any failure writes `rollback-failed`, holds updates, and exits 1. `--undo` returns that non-zero code. A rolled-back receipt is written only when the files are verified back.

### Canary health check and automatic roll-back

Set `CLOUD_RULES_HEALTH_CMD` (and optionally `CLOUD_RULES_HEALTH_TIMEOUT`, default 120 seconds, which must be above 0 and, with three times `CLOUD_RULES_GIT_TIMEOUT`, stay at most `CLOUD_RULES_UNIT_BUDGET` minus 60) to a command that proves the agent still works with the new rules, ideally by asking the agent itself which manifest it runs. It runs after every install. It runs under `timeout -k 10` without `GITHUB_TOKEN`; its output is cut to 300 bytes and `Bearer ...` (in any letter case) and GitHub token patterns are redacted before it reaches the log or the receipt. If it fails or times out, the previous files are restored, the receipt says `rolled-back` (so `--status` is STALE and the fleet check fails), and that manifest is never reinstalled. The next different change on `main` installs normally; `--resume` forgets the bad list.

### Broken-canary test path

To prove roll-back works on a host without a new rules commit, run a drill with a health check that always fails:

```
CLOUD_RULES_HEALTH_CMD='echo drill; false' cloud-rules-pull --force-reinstall
cloud-rules-pull --status        # STALE, status rolled-back
```

This one-line form works only when the host's conf file does not set `CLOUD_RULES_HEALTH_CMD`, because the conf is sourced after the environment and its value wins. On a host whose conf sets it (canary hosts must), run the drill against a temporary copy and leave the real conf unchanged:

```
tmp=$(mktemp) && sed '/^CLOUD_RULES_HEALTH_CMD=/d' /etc/ai-rules-cloud/pull.conf > "$tmp" \
  && echo "CLOUD_RULES_HEALTH_CMD='echo drill; false'" >> "$tmp"
CLOUD_RULES_CONF="$tmp" cloud-rules-pull --force-reinstall
cloud-rules-pull --status        # STALE, status rolled-back
rm -f "$tmp"
```

`--force-reinstall` takes the normal path for current `main`: full verification, backup, install, health check, restore. Expect exit 1, receipt `rolled-back` with `health check failed`, and the files back as they were (compare hashes with the previous receipt's `files`). The drill does not add the manifest to the bad list, so the next normal run reinstalls `main` and the receipt returns to `installed`. A drill on a canary-ring host makes the fleet gate fail until that run, so announce it. `--force-reinstall` with a passing health check is a plain reinstall. `test-cloud-rules-pull.py` covers this path (`test_force_reinstall_proves_rollback_without_a_new_commit`).

### Canary ring and soak

Set `CLOUD_RULES_RING` to `canary` or `main` (leave unset for no ring gating).
Before installing, a `main`-ring host fetches `CLOUD_RULES_CANARY_STATUS_URL` (`--max-time 30`) and proceeds only if the canary receipt holds the same `manifest_sha256` with status `installed` or `unchanged`, `hold` false, and a soak of at least `CLOUD_RULES_SOAK_MINUTES` (default 30).
The soak is measured on the canary's own clock: its receipt's `checked_utc` minus `installed_utc`, so the canary has been seen holding the manifest for the whole soak. Each run logs the measured difference between the canary's `checked_utc` and this host's clock.
If the canary is missing, unreachable, invalid, held, rolled back, on another manifest, or still soaking, the host installs nothing, writes status `waiting-canary` with the reason, and exits 0, until `CLOUD_RULES_CANARY_MAX_WAIT_H` (default 6) passes since that manifest was first seen; then it exits 1 with `waiting-canary-overdue`.
`--status` treats `waiting-canary` like any non-installed status (`STALE`, exit 1).


Canary fetch rules:
- The URL must be `https` and name a host (`https://` alone, a bad port or a space is exit 78). Plain `http` is a configuration error (exit 78) unless `CLOUD_RULES_CANARY_ALLOW_HTTP=1` (for tests). Redirects are not followed and the reply is capped at 64 KB.
- If the canary needs a login, put a bearer token in a file and set `CLOUD_RULES_CANARY_TOKEN_FILE`. The token is passed to curl on stdin, so it never shows in process lists or logs. A missing, unreadable or empty token file, or a token with a quote, backslash or newline, is a configuration error (exit 78).
- The canary receipt's `checked_utc` must be newer than `CLOUD_RULES_MAX_AGE_HOURS` (default 2). A missing, unreadable or old value means the canary is not checked often enough, so the host waits.
- A canary URL that answers with an HTTP error (such as 401) and no token file set waits with a reason that names `CLOUD_RULES_CANARY_TOKEN_FILE`, so the receipt no longer says only "unreachable or failed". Add the setting to the host's `pull.conf` (the example conf lists it); an older conf without it is the usual cause.
- `CLOUD_RULES_RING` must be empty, `canary` or `main`; anything else exits 64 before any network call.
- While a host waits (main differs from its installed files), each run does full verification, about 3-4 GitHub API calls. The quota-free path applies again once main matches the installed files.
- `--check` with `CLOUD_RULES_RING=main` consults the canary read-only and prints `would wait for canary: <reason>` or `would install`; it never writes `waiting-canary`.
- The receipt's `verified_commit` is set only on `installed` and verified `unchanged`; the manifest tool is run before verification only when it is identical to the one at that commit.

## systemd

Examples in `docs/examples/`: `ai-rules-cloud-pull.service`, `.timer` (every 15 minutes, `Persistent=true`), `-failed.service` (journal error on failure) and `.conf`.

```
install -m 0755 scripts/cloud-rules-pull.sh /usr/local/bin/cloud-rules-pull
cp docs/examples/ai-rules-cloud-pull.{service,timer} docs/examples/ai-rules-cloud-pull-failed.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now ai-rules-cloud-pull.timer
cloud-rules-pull --check     # first dry run
```

No systemd: `*/15 * * * * /usr/local/bin/cloud-rules-pull >>/var/log/ai-rules-pull.log 2>&1`.

The first install works only after this workflow has run on `main` (the status must exist). Create the `ai-rules` user and `/opt/ai-rules` first.

## Fleet gate: `scripts/rules-fleet-check.py`

A pull receipt on disk only shows what a host once wrote. The gate asks for proof from inside a live session: each agent reports its rules fingerprint to a hub, and the gate reads those reports.

- For every required host it takes the newest report. A host fails if it has no report, the report did not come from a live session (a file does not count), it is held or not `installed`/`unchanged`, or the report is older than the allowed lag (default 2 hours).
- A host on the wrong manifest fails once main's rules changed more than the allowed lag ago; inside that window it is only pending. Inside the window a stale report or a `waiting-canary` host is also pending; a held, refused, rolled-back or `waiting-canary-overdue` host fails at once.
- `--changed-utc` (and `--now`) must carry `Z` or an offset; a naive time is rejected (exit 2), not read as local time. Reports with a naive `reported_utc`, or one more than 5 minutes after `--now`, are ignored, so that host fails as having no report unless an older valid report exists. `--expected-manifest` must be 64 lowercase hex characters and `--max-lag-hours` must be positive (exit 2).
- Exit 0 means all pass (and prints a `[PROOF]` line), 1 means at least one fail, 2 means bad arguments, 3 means nothing failed but some hosts are still pending.

## Hosts

- **OpenClaw Cloud:** run the timer on the OpenClaw Cloud host with `CLOUD_RULES_HOST=openclaw-cloud`; point `CLOUD_RULES_TARGET_DIR` at the directory its agents load rules from. Check with `cloud-rules-pull --status`.
- **Hermes Cloud:** same, `CLOUD_RULES_HOST=hermes-cloud`. This replaces the PC-relayed `sync-cloud-fast.ps1` for file delivery; `SOUL.md` managed blocks still need Hermes' own apply flow.
- **Paperclip VM:** same, `CLOUD_RULES_HOST=paperclip-vm`, destination `/opt/paperclip/...` as its agents expect. A deploy to `/opt/paperclip` still needs backup, one-step undo and verify under the project rules.

The destination paths above are defaults, not confirmed against each host's live layout. Confirm each host's real load path before enabling the timer.

## Proving what a session loaded

An agent can run `scripts/rules-session-report.sh` from inside its own session to show which rules it actually loaded.
It hashes the rule files in the directory the session reads (`RULES_LOADED_DIR`), takes the commit, status and hold from the pull receipt, and sends one report to the Edge Hub check-in endpoint.
Set `RULES_REPORT_URL`, `RULES_REPORT_TOKEN_FILE` and `RULES_REPORT_HOST`; the token is read from the file and handed to curl on stdin, so it never appears on a command line or in the log.
It exits 0 when the hub accepts the report, 2 when there is no pull receipt or it has no commit yet, such as after a failed first pull (nothing is sent), and 1 for any other failure. It hashes with the `scripts/cloud-rules-manifest.py` installed with the rules in `--dir` (falling back to its own checkout's copy only when that is missing), so point `--dir` at the one directory the rules were installed into (hosts using `CLOUD_RULES_TARGETS` across several directories are not supported yet). Pass the session's start time with `--session-started 2026-12-20T05:00:00Z` (or `RULES_SESSION_STARTED_UTC`) to add `session_started_utc` to the report, so the hub can tell whether the session started after the last install; without it the report is unchanged.

### Reporting from a live session (`--hook`)

A timer or cron job is not an agent session, so a report sent from one would be false proof, and the fleet gate rejects reports that do not come from a live session. `rules-session-report.sh --hook` is for the agent's own session start:

- It reads `RULES_REPORT_URL`, `RULES_REPORT_TOKEN_FILE` (a path) and `RULES_REPORT_HOST` from `$RULES_REPORT_CONF` (default `/etc/ai-rules-cloud/report.conf`; example in `docs/examples/ai-rules-session-report.conf`), sets `session_started_utc` to now, allows 45 seconds, and always exits 0, so a hub or network fault cannot block a session. A failure logs `session continues` and sends nothing.
- Wire the one command `/usr/local/bin/rules-session-report --hook` into whichever of these the host really offers, then confirm a report appears on the hub from a real session: the agent's session-start hook, or the first step of the host's own native per-session job (for example the 15-minute agent job on Hermes Cloud, or an OpenClaw Cloud job that runs an agent turn). Per host: **Hermes Cloud** and **OpenClaw Cloud** use the agent's session-start hook or native job; **Paperclip VM** uses the heartbeat or run start of its agents. The exact setting names are host specific and have not been checked from this repo; confirm them on the host.
- The 30 minute soak needs reports from live sessions across 30 minutes, so the host needs agent sessions that start at least that often (a 15 minute agent job does). If none do, the soak cannot pass and that is the correct result.

### Delivering the rules to `SOUL.md` (`scripts/soul-managed-block.py`)

Hermes Cloud and OpenClaw Cloud agents load rules from `SOUL.md`, which the pull never touches. The script writes the installed `core.md` between two marker lines in `SOUL.md` and changes nothing else:

```
<!-- BEGIN:josh-hermes-shared-core -->
<!-- END:josh-hermes-shared-core -->
```

```
soul-managed-block.py --soul SOUL.md --source /opt/ai-rules/core.md --dry-run   # show, write nothing
soul-managed-block.py --soul SOUL.md --source /opt/ai-rules/core.md             # write; backup SOUL.md.ai-rules-bak.<block>-<n>
soul-managed-block.py --soul SOUL.md --undo                                     # put the block back from the newest backup (repeat to go further back)
```

Annotated BEGIN lines such as `<!-- BEGIN:josh-hermes-shared-core source=core.md -->` match `josh-hermes-shared-core` (matching `sync_cloud_fast.py`, `sync-cloud-rules.ps1`, and `openclaw/hosted_health.mjs`); pass `--block-name <name>` (or `--legacy-markers` for the old `ai-rules managed block` pair) if a host uses another marker. Companion files (`core-facts.md`, `curated-supermemory-saving.md`, `clinical-rag-agent-keys.md`) are already delivered standalone by `INSTALL_SET` and can be written with `--block-name` if desired.

A marker counts only on a line of its own (spaces or tabs around it are allowed), so a marker quoted in prose or a code span is ordinary text. Each marker line must appear once, BEGIN first, or nothing is written. Missing markers exit 3 unless `--append-if-missing` is given (the first run on a new file). The file is replaced atomically through a new temp file in the same directory, keeping its mode, owner and group (owner and group are set back when the runner may, which root always may). A symlinked `SOUL.md` is refused: point `--soul` at the real file. SOUL.md must already exist, the newest 10 backups are kept, and a run that changes nothing writes nothing. `--undo` puts only the managed block back to what the newest backup held and keeps the text outside the block as it is now, so edits made after the update survive; it first copies the current file to `SOUL.md.ai-rules-pre-undo.<block>-<n>` (newest 10 kept). When the newest backup had no block (the `--append-if-missing` run), `--undo` removes the appended block. This is optional and off until a host runs it, and it is not part of the pull's own roll-back.

Do not add it to the pull unit as `ExecStartPost=`: that unit runs as `ai-rules` with `ProtectHome=true`, `ProtectSystem=strict` and write access only to `/opt/ai-rules` and `/var/lib/ai-rules-cloud`, so it cannot write a `SOUL.md` in the agent's home. Give it a separate oneshot unit and timer that runs as the user who owns `SOUL.md` (or as root, which keeps the file's owner and group). It needs to read `/opt/ai-rules/core.md` and the script, and to write the directory that holds `SOUL.md`, because the temp file, backups and pre-undo copies are made next to it. For example, after `install -m 0755 scripts/soul-managed-block.py /usr/local/bin/soul-managed-block`:

```
# /etc/systemd/system/ai-rules-soul-block.service
[Unit]
Description=Write the installed ai-rules core.md into the agent's SOUL.md managed block
After=ai-rules-cloud-pull.service

[Service]
Type=oneshot
# the user who owns SOUL.md (or root, which keeps the file's owner and group)
User=<agent user>
ExecStart=/usr/local/bin/soul-managed-block --soul <dir>/SOUL.md --source /opt/ai-rules/core.md
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=<dir>
PrivateTmp=true
NoNewPrivileges=true

# /etc/systemd/system/ai-rules-soul-block.timer
[Timer]
OnCalendar=*:07/15
Persistent=true

[Install]
WantedBy=timers.target
```

Run the timer a few minutes after the pull timer, check the first run with `--dry-run`, and keep `--undo` as the one-step undo.

### Placing token files without recording the value

All three token files (`GITHUB_TOKEN_FILE`, `CLOUD_RULES_CANARY_TOKEN_FILE`, `RULES_REPORT_TOKEN_FILE`) are read from disk and never taken from a command line. OpenClaw Cloud's command tool records its input, so a command that contains the token would put it in a job record. This repo has found no OpenClaw route that avoids that: do not send the value through that tool. Place each file from a session on the host that is not recorded (for example `install -o ai-rules -g ai-rules -m 0600 /dev/stdin /etc/ai-rules-cloud/canary-token`, typed at the console; the file must be owned by the user that reads it: `ai-rules` for the pull's `GITHUB_TOKEN_FILE` and canary token, the agent user for `RULES_REPORT_TOKEN_FILE`, or a root-owned 0600 file is unreadable and the pull fails with exit 78 for the canary token or quietly runs unauthenticated for the GitHub token), or from a host secret store if the host provides one that writes a file; whether OpenClaw Cloud has such a store is not known from here.

## Not solved by this repo

- Hosts must install the timer; that is a deploy on each host (backup plus undo, then verify with `--status`).
- It delivers whole files, not managed blocks inside files other tools own, and not guards, hooks or skills.
- It does not update downstream project repositories' copies; those need their own PRs.
- The PC checks keep running; nothing here reads the PC's installed copies.
- `RULES-HOLD.txt` only holds PC-side `sync_source.py` routes (`post-merge-cloud-sync.ps1`, `sync-cloud-rules.ps1`, and `cloud-rules-pull.sh` ignore it). During a freeze, hold cloud pulls on each host with `cloud-rules-pull --undo` (or pause `ai-rules-cloud-pull.timer`), and release with `cloud-rules-pull --resume` afterwards.
