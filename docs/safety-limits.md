# Safety limits (B3): blast radius, dry run, reading-only, clinical lane, audit digest

All of this is **warn mode**: it reports and never blocks until switched to enforce. It only adds protection; it never loosens a guard, patient filter, ESTOP, the WA Health mail rule or a hard line. Config lives in one file, [safety-limits.json](../safety-limits.json); logic in [safety-limits.mjs](../safety-limits.mjs); wiring in `b3SafetyChecks` in [shared-guard-adapter.mjs](../shared-guard-adapter.mjs) (every host that runs the adapter, local file tools and shell/MCP calls alike).

## The switch

| Setting | Effect |
| --- | --- |
| `mode: "warn"` in safety-limits.json (shipped default) | Over-limit calls print `[shared-guard] SAFETY WARN <code>: <reason>` to stderr and add a `safety-warn-<code>` line to the guard log. Nothing is refused. |
| `SAFETY_LIMITS_MODE=enforce` (env, per process) or `mode: "enforce"` (file, reviewed PR) | A needs-approval blast radius, a reading-only breach or a clinical lane mix is refused with `BLOCKED: ...`. |
| `SAFETY_LIMITS_MODE=off` | Silences the checks (for a test). |
| Anything else, a missing file or a broken module | Warn defaults; a fault here is skipped, never a block. |

To go back from enforce: set `SAFETY_LIMITS_MODE=warn` (one step).

## What each check does

- **F99 blast radius.** Caps per action: >50 files, >20 deletes, >10 outbound messages, >1 repo. Over a cap: `warn`; over twice a cap, or any cap in enforce mode: `needs-approval`. Counts come from what the guard can see (file targets of a file or patch tool, delete tools, recipients of a send tool). Repos and shell-side counts are 0 unless a caller passes them, so a missing count never warns. Tune caps in the JSON.
- **F100 dry run on a copy.** Above any cap, first run `node scripts/dry_run_copy.mjs --target <dir> -- <command>`. It copies the directory to a temp folder, runs the command there, prints added/modified/deleted files, checks the original is unchanged and removes the copy (`--keep` to inspect). Then apply the real change as a second step. The copy cannot protect against a command that writes to absolute paths in the original; read the command first.
- **F41 reading-only profile.** A turn flagged as reading untrusted mail or web content (payload `reading_untrusted_content: true` or env `AGENT_READING_UNTRUSTED=1`) may not merge, deploy, spend, send, delete or write in the same step. Patterns are in the JSON. Rule text: skill `untrusted-content-quarantine`. The flag is set by the agent or host that opens the content; an unflagged turn is not checked (the flag is not detected automatically).
- **F133 clinical lane.** Flags one task, commit (`git commit` checks staged paths) or memory save that mixes clinical-lane markers (clinical project paths, WA Health addresses, the existing patient filter) with system-lane markers (guard, hook, ledger and rule files). Reports never contain matched text.
- **F132 plain-English audit.** `node scripts/audit_digest.mjs [--date YYYY-MM-DD | --all] [--out file]` renders the ledgers into a dated markdown digest, with secrets and patient-like text removed by the existing filter. Read-only.

## Tuning before enforce

Tune the patterns and caps on a week of warn logs before switching to enforce: read the `safety-warn-*` lines in the guard log, fix false positives (harmless redirections such as `2>/dev/null` are already ignored by the write pattern), and only then flip the mode in a reviewed PR.

Tests: `node test-safety-limits.mjs`. The data map for this estate is kept privately, outside this repository.
