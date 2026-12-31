# Safety limits (B3): blast radius, dry run, reading-only, clinical lane, audit digest

_Last updated: 2026-12-21 by Claude. Last checked: 2027-01-01 by Claude._

All of this is **warn mode**: it reports and never blocks; enforce is switched on only by a reviewed config change on Josh's yes. It only adds protection; it never loosens a guard, patient filter, ESTOP, the WA Health mail rule or a hard line. Config lives in one file, [safety-limits.json](../safety-limits.json); logic in [safety-limits.mjs](../safety-limits.mjs); wiring in `b3SafetyChecks` in [shared-guard-adapter.mjs](../shared-guard-adapter.mjs) (every host that runs the adapter, local file tools and shell/MCP calls alike).

## The switch

| Setting | Effect |
| --- | --- |
| `mode: "warn"` in safety-limits.json (shipped default) | Over-limit calls print `[shared-guard] SAFETY WARN <code>: <reason>` to stderr and add a `safety-warn-<code>` line to the guard log. Nothing is refused. |
| `mode: "enforce"` (file, reviewed PR, only on Josh's yes; an env `enforce` is ignored outside tests) | A needs-approval blast radius, a reading-only breach or a clinical lane mix is refused with `BLOCKED: ...`. |
| `SAFETY_LIMITS_MODE=off` | Silences the checks (for a test). |
| Anything else, a missing file or a broken module | Warn defaults; a fault here is skipped, never a block. |

To go back from enforce: set `SAFETY_LIMITS_MODE=warn` (one step) or revert the config.

## What each check does

- **F99 blast radius.** Caps per action: >50 files, >20 deletes, >10 outbound messages, >1 repo. Over a cap: `warn`; over twice a cap, or any cap in enforce mode: `needs-approval`. Counts come from what the guard can see (file targets of a file or patch tool, delete tools, recipients of a send tool). Repos and shell-side counts are 0 unless a caller passes them, so a missing count never warns. Tune caps in the JSON.
- **F100 dry run on a copy (optional).** Above any cap you may run `node scripts/dry_run_copy.mjs --target <dir> -- <command>`. It copies the directory to a temp folder, runs the command there, prints added/modified/deleted files, checks the original is unchanged and removes the copy (`--keep` to inspect). Then apply the real change as a second step. The copy cannot protect against a command that writes to absolute paths in the original; read the command first.
- **F41 reading-only profile.** A turn flagged as reading untrusted mail or web content (payload `reading_untrusted_content: true` or env `AGENT_READING_UNTRUSTED=1`) may not merge, deploy, spend, send, delete or write in the same step. Patterns are in the JSON. Rule text: skill `untrusted-content-quarantine`. The flag is set by the agent or host that opens the content; an unflagged turn is not checked (the flag is not detected automatically).
- **F133 clinical lane.** Flags one task, commit (`git commit` checks staged paths) or memory save that mixes clinical-lane markers (clinical project paths, WA Health addresses, the existing patient filter) with system-lane markers (guard, hook, ledger and rule files). Reports never contain matched text.
- **F132 plain-English audit.** `node scripts/audit_digest.mjs [--date YYYY-MM-DD | --all] [--out file]` renders the ledgers into a dated markdown digest, with secrets and patient-like text removed by the existing filter. Read-only.

### F133 verification

Run `node test-safety-limits.mjs` from the repository root. The offline regression workflow runs the same command. The suite drives the guard adapter with synthetic inputs and asserts these outcomes:

| Entry point | Expected outcome |
| --- | --- |
| Patch tool | Either lane alone is allowed. A patch spanning both lanes is blocked in enforce mode. |
| Git commit guard | A file outside the index does not affect the decision. Staging files from both lanes blocks the proposed commit in enforce mode. The test stages files in a temporary repository and submits a proposal to the guard. |
| Wrapped MCP memory save | A mixed save warns in warn mode and blocks in enforce mode. Either lane alone is allowed. |
| Diagnostics and receipts | Mixed operations report a decision without echoing fixture paths or content. |

JOSA-1009 tracks live library delivery separately. For a local gateway check, run `node --test tests/delivery.test.ts` in `BigSimmo/josh-mcp-gateway`. Its synthetic tests exercise the strict setting, missing and unknown labels, tier restrictions, and allowed labelled controls. Live acceptance still requires the deployed revision and a synthetic readback of all four cases on that revision.

## F92 second opinion before risky or unusual actions

Warn mode by default. An action needs a **second-opinion record** from a different agent when `b3SafetyChecks` already flagged it (blast radius, reading-only breach, clinical lane mix; no new detector) or when it matches an unusual kind in `secondOpinion.unusual_kinds` in [safety-limits.json](../safety-limits.json): `bulk_delete`, `settings_change`, `outside_address` (a send tool with a recipient outside `internal_domains`; empty means every recipient counts) and `guard_file`. Logic: [second-opinion.mjs](../second-opinion.mjs); wiring: the end of `b3SafetyChecks`.

| Setting | Effect |
| --- | --- |
| `secondOpinion.mode: "warn"` (shipped default) | A missing or invalid record prints `[shared-guard] SAFETY WARN second-opinion-missing: ...` with the full fingerprint and adds a `safety-warn-second-opinion-missing` guard log line. Never blocks. |
| `mode: "enforce"` (file, reviewed PR, only on Josh's yes; env `enforce` is ignored outside tests) | Refused unless a valid record exists. |
| `SECOND_OPINION_MODE=off` | Skips the check. `SAFETY_LIMITS_MODE=off` also skips it. |
| Unknown value, missing section, missing or broken module | Warn defaults or skipped; never a block. To undo enforce: set `SECOND_OPINION_MODE=warn`. |

**The record** is a small JSON file `<dir>/<fingerprint>.<reviewer>.json` with `fingerprint`, `verdict` (`approve` or `reject`), `reviewer`, `actor`, `created_at` and `expires_at` (default 30 minutes, `ttl_minutes`). `<dir>` is `SECOND_OPINION_DIR`, else `secondOpinion.dir`, else `hermes/run/second-opinion` under the guard state area. It is valid only if the fingerprint matches, the verdict is approve, it has not expired, and the reviewer is not the acting agent. The acting agent id comes from the payload `agent_id`, else `SECOND_OPINION_ACTOR` or `AGENT_ID`.

**The fingerprint** is the sha256 of the normalised action: lower-case full tool name (including the `mcp__<server>__` prefix), the exact command text (only leading/trailing whitespace trimmed and CRLF turned into LF, so spacing inside quotes and newlines between statements count), the working directory the guard saw, and key-sorted arguments. The same command in another folder, or the same tool on another MCP server, gets a different fingerprint. Any change to the action gives a new fingerprint, so an approval cannot be reused for a different action.

**Helper** (reports never contain secrets or patient-like text; they use the existing audit-digest and patient-filter redaction):

```
node scripts/second_opinion.mjs request [--tool FULL_NAME] [--cwd DIR] [--input-json JSON] [--actor ID] <command text>   # prints fingerprint + plain-English summary; writes nothing
node scripts/second_opinion.mjs record --fingerprint <hex> --verdict approve|reject --reviewer <id> --actor <id>   # refuses reviewer == actor
```

Normal route: the reviewer copies the fingerprint the guard printed and records against it; `request` is only for reproducing that fingerprint from the same tool name, cwd and input.

Before enforce: `outside_address.internal_domains` ships empty, so in warn mode every outbound mail or message is flagged; fill it with the real internal domains first or enforce will block all sends needing a record. The reviewer identity is self-declared (a flag or env value, not proven), so enforce also needs real agent identity from the host first.

Limits to know: the record store is honour-based (an agent that can write files could forge a record), so enforce is a speed bump and an audit trail, not a lock; the agent id is whatever the host supplies; an unknown actor id cannot be compared, so records still need a named reviewer. Tune the unusual kinds on a week of warn logs before enforcing. Tests: `node test-second-opinion.mjs`.

## Tuning before enforce

Tune the patterns and caps on a week of warn logs before switching to enforce: read the `safety-warn-*` lines in the guard log, fix false positives (harmless redirections such as `2>/dev/null` are already ignored by the write pattern), and only then flip the mode in a reviewed PR.

Tests: `node test-safety-limits.mjs`, `node test-second-opinion.mjs`. The data map for this estate is kept privately, outside this repository.
