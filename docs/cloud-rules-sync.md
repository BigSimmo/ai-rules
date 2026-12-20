# Cloud rules sync

Added 19 Dec 2026 (josh: "ensure the system is working and setup correctly that updates and aligns documentation and rules and guards across all agents... no staleness"). This is the cloud-native path for rules distribution and freshness. It works while the PC sleeps. The PC scripts (`release-rules.ps1`, `post-merge-cloud-sync.ps1`, `sync-cloud-fast.ps1`, `daily-rules-check.ps1`) are unchanged and still run on the PC.

## What runs where

| Job | Where | What it proves |
|---|---|---|
| `.github/workflows/cloud-rules-freshness.yml` | GitHub Actions: every push to `main`, daily 03:17 UTC, manual | Generated mirrors equal `global-rules.md`; ledgers and indexes are current; publishes the `cloud-rules/manifest` commit status |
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

A mirror differs: do not hand-edit it. After the wording change is reviewed, run `python refresh-manifest.py --write --private-change-reviewed --public-reviewed --path global-rules.md --path core.md --path working-rules.md --reviewed "<who reviewed what>"`, then `python generate-public-rules.py`, and commit both. Downstream project copies (`AGENTS.md`, `docs/agents/shared-context-and-memory.md` in PsychSift, Ward-Flow, Caring-contacts, Communication) then need `sync.sh --repos` and a PR in each repo.

Why this was red on the PC from 11 Dec: the generator refuses to run when a reviewed core/detail/public hash in `adapter-manifest.json` is stale, and nothing but the PC's daily check noticed. Many rule PRs merged without the refresh, so the check reported `matches_source_section` false for the public mirror and the repo copies derived from it every day.

## `scripts/cloud-rules-pull.sh`

Needs bash, git, python3, curl. It installs only if all hold:

1. The fetched commit is the tip of `main` according to the GitHub API, not just according to the git remote.
2. It reached `main` through a merged pull request, or carries a signature GitHub reports as verified. A direct unsigned push is refused.
3. The manifest hash computed from the fetched files (`scripts/cloud-rules-manifest.py`) equals the hash GitHub Actions published as the `cloud-rules/manifest` status on that commit. No status yet, or a failed run, means no install.

If any check fails it installs nothing and records `refused` with the reason in the receipt. Before installing it backs up the current files under `$STATE/backups/s<sequence>-<time>/` (the sequence number, not the clock, decides which backup is newest) and writes an install journal, `$STATE/INSTALLING`, naming that backup. Each file is swapped atomically; hashes are re-read from disk and a mismatch rolls back. The journal is removed only once the files and the health check pass. If a run dies half way (killed, timed out, power loss), the next run finds the journal, restores that backup first, records `rolled-back` and exits 1; the run after that installs normally. The 20 newest backups are kept.

A roll-back checks every restore step and re-hashes each restored file against its backup. If any step fails, the receipt says `rollback-failed`, the run exits 1 (so `OnFailure` fires), and the journal stays, so every later run retries the restore before doing anything else. Fix the cause (for example a full disk or a missing backup file), then let the timer run or run `--undo`.

State is written with `umask 077`. The state dir itself and `receipt.json` stay readable so agent sessions can report the receipt; the health check's output is cut to 300 bytes and `Bearer ...` and GitHub token patterns are redacted before it goes into the receipt.

Files installed (`INSTALL_SET` in `scripts/cloud-rules-manifest.py`): `core.md`, `hard-lines.md`, `working-rules.md`, `curated-supermemory-saving.md`, `clinical-rag-agent-keys.md`, `core-facts.md`, `public/shared-working-rules.md`, `public/shared-context-and-memory.md`, and `scripts/cloud-rules-manifest.py` itself, so a session hashes its rules with the tool from the same verified commit. Paths must be relative with no `.` or `..` parts, and every destination must be absolute; anything else is refused. Default destination `$CLOUD_RULES_TARGET_DIR/<repo path>` (`/opt/ai-rules`). Override single files with a `CLOUD_RULES_TARGETS` file of `<repo path> <absolute destination>` lines. Whole-file install only; managed blocks inside a host's own files (for example Hermes `SOUL.md`) stay with that host's own apply flow.

Commands: no argument (pull), `--check` (verify, install nothing, write no receipt), `--status`, `--undo` (restore the last backup and hold updates), `--resume` (lift the hold and forget rolled-back manifests). Config comes from the environment or `/etc/ai-rules-cloud/pull.conf`; see `docs/examples/ai-rules-cloud-pull.conf`. `GITHUB_TOKEN`, if set, reaches curl on stdin (`-K -`), never on the command line, and is not passed to the health command.

Exit codes: 0 done (installed, unchanged, held, or waiting for the canary within the wait limit); 1 refused, fetch failed, rolled back or roll-back failed; 2 `--status` with no receipt; 64 bad option or ring; 66 `--undo` with no backup; 69 waiting for the canary longer than `CLOUD_RULES_CANARY_MAX_WAIT_HOURS`; 70 cannot create the state dir; 75 another run holds the lock; 78 configuration error. A configuration error is found before any git or network call and is recorded as `refused` with `config error: ...`.

### Receipt and staleness

`$STATE/receipt.json` (default `/var/lib/ai-rules-cloud/receipt.json`) holds `host`, `status` (`installed`, `unchanged`, `refused`, `fetch-failed`, `held`, `undone`, `rolled-back`, `rollback-failed`, `waiting-canary`), `commit`, `manifest_sha256`, `checked_utc` (last successful or failed attempt), `installed_utc`, `files` (repo path, destination, sha256), `backup`, `verification` (merged PR numbers, signature state), `last_error` and, while a main-ring host waits for the canary, `waiting_since_utc`. An unreadable receipt is moved aside to `receipt.json.corrupt-<time>` and a fresh one is started.

Staleness is the receipt age: `cloud-rules-pull.sh --status` prints `FRESH` or `STALE` and exits 0, 1 or 2 (no receipt). It is STALE when `checked_utc` is older than `CLOUD_RULES_MAX_AGE_HOURS` (default 2, against a 15 minute timer), when the last status is not `installed` or `unchanged`, or when a hold from `--undo` is active. Any agent or monitor can run it, or read the JSON, without the PC. Report host and `--status` line to Paperclip; do not send Telegram for staleness unless it persists past quiet hours.

### Canary health check and automatic roll-back

Set `CLOUD_RULES_HEALTH_CMD` (and optionally `CLOUD_RULES_HEALTH_TIMEOUT`, default 120 seconds) to a command that proves the agent still works with the new rules, ideally by asking the agent itself which manifest it runs. It runs after every install (`timeout -k 10`). If it fails or times out, the previous files are restored, the receipt says `rolled-back` (so `--status` is STALE and the fleet check fails), and that manifest is never reinstalled. If the restore itself fails, the receipt says `rollback-failed` instead (see above). The next different change on `main` installs normally; `--resume` forgets the bad list.

`CLOUD_RULES_RING=canary` without `CLOUD_RULES_HEALTH_CMD` is a configuration error (exit 78): a canary with no health check is always green. Dry-run the command under the real unit's sandbox first (`systemd-run --pty -p User=ai-rules -p ProtectHome=true -p PrivateTmp=true ...`), because a check that cannot reach the agent from inside the unit rolls back every change.

Under systemd, set `CLOUD_RULES_UNIT_BUDGET` to the unit's `TimeoutStartSec` (the example unit uses 600 for both). A run refuses to start (exit 78) unless `CLOUD_RULES_HEALTH_TIMEOUT` + `CLOUD_RULES_GIT_TIMEOUT` (default 120, the limit on each git clone or fetch) + 180 seconds for the API calls is below the budget, so the service manager does not kill a run during its health check.

### Canary ring and soak

Set `CLOUD_RULES_RING` to `canary` or `main` (leave unset for no ring gating).
Before installing, a `main`-ring host fetches `CLOUD_RULES_CANARY_STATUS_URL` (`--max-time 30`) and proceeds only if the canary receipt holds the same `manifest_sha256` with status `installed` or `unchanged`, `hold` false, and `installed_utc` at least `CLOUD_RULES_SOAK_MINUTES` old (default 30).
The soak is measured on the canary's own clock: its receipt's `checked_utc` minus `installed_utc` must be at least the soak, so the canary has been seen holding the manifest for the whole soak. Each run logs the measured difference between the canary's `checked_utc` and this host's clock.
If the canary is unreachable, invalid, held, rolled back, on another manifest, or still soaking, the host installs nothing, writes status `waiting-canary` with the reason, and exits 0. Once it has been waiting longer than `CLOUD_RULES_CANARY_MAX_WAIT_HOURS` (default 24, counted from `waiting_since_utc`; 0 turns this off) it still installs nothing but exits 69, so `OnFailure` raises an alert on every run until the canary goes green.
A missing or non-https `CLOUD_RULES_CANARY_STATUS_URL`, or an unreadable, empty or malformed token file, is a configuration error (exit 78), not a wait.
`--status` treats `waiting-canary` like any non-installed status (`STALE`, exit 1).

Canary fetch rules:
- The URL must be `https`. Plain `http` is refused unless `CLOUD_RULES_CANARY_ALLOW_HTTP=1` (for tests). Redirects are not followed and the reply is capped at 64 KB.
- If the canary needs a login, put a bearer token in a file and set `CLOUD_RULES_CANARY_TOKEN_FILE`. The token is passed to curl on stdin, so it never shows in process lists or logs. An unreadable or empty file, or a token with a quote, backslash or newline, is exit 78.
- The canary receipt's `checked_utc` must be newer than `CLOUD_RULES_MAX_AGE_HOURS` (default 2). A missing, unreadable or old value means the canary is not checked often enough, so the host waits.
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
- Inside the lag window after `--changed-utc`, a host on the old manifest, waiting for the canary (`waiting-canary`), or with no report since the change is PENDING. After the window each of those fails. A held host, another bad status, or a report that did not come from a session fails at any time.
- Every time must name its zone (`Z` or an offset); a naive `--changed-utc` or `--now` is refused (exit 2). A report dated more than 5 minutes in the future is ignored as invalid. `--expected-manifest` must be 64 lowercase hex characters.
- Exit 0 means all pass (and prints a `[PROOF]` line), 1 means at least one fail, 3 means nothing failed but some hosts are still pending, 2 means bad arguments.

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

## Broken-canary drill (documented test path)

This is the test path JOSA-1171 step 2 refers to, for when no new rules commit exists on `main`. It proves the roll-back on a real host against the real `main` and the real GitHub checks, without touching the host's live rules dir, receipt or hub reports.

1. Offline first, on any machine with this repo: `python3 -I test-cloud-rules-pull.py PullTests.test_broken_canary_change_rolls_itself_back PullTests.test_failed_rollback_after_health_failure_is_not_reported_as_rolled_back`. Both must pass.
2. On the canary host, as the unit's user, use a scratch state and target so the run is a fresh install and the health check fails:

   ```
   D="$(mktemp -d)"; mkdir -p "$D/target"; echo 'previous rules' > "$D/target/core.md"
   sha256sum "$D/target/core.md" > "$D/before.sha"
   CLOUD_RULES_CONF=/nonexistent CLOUD_RULES_STATE="$D/state" CLOUD_RULES_TARGET_DIR="$D/target" \
     CLOUD_RULES_HOST=canary-drill CLOUD_RULES_RING=canary CLOUD_RULES_HEALTH_CMD=false \
     /usr/local/bin/cloud-rules-pull; echo "exit $?"
   ```

   Expect exit 1, and show: `python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["status"])' "$D/state/receipt.json"` prints `rolled-back`; `sha256sum -c "$D/before.sha"` passes and no other rule file was left in `$D/target`; `$D/state/bad-manifests` holds the manifest of `main`. A second run with the same settings exits 1 without reinstalling (the manifest is known bad).
3. Clean up with `rm -rf "$D"`. The live install was never touched, so there is no env to restore. Do not run `rules-session-report.sh` against the scratch state: its report would claim the drill as the canary's real state.

The "main-ring hosts did not install" part of the proof needs a real new manifest on the live canary: with a failing health check the canary records `rolled-back`, so the main-ring hosts keep printing `waiting-canary` and the fleet check shows them PENDING, then FAIL after the lag window. The scratch drill cannot show that, because it never reports to the hub.

## Not solved by this repo

- Hosts must install the timer; that is a deploy on each host (backup plus undo, then verify with `--status`).
- It delivers whole files, not managed blocks inside files other tools own, and not guards, hooks or skills.
- It does not update downstream project repositories' copies; those need their own PRs.
- The PC checks keep running; nothing here reads the PC's installed copies.
