# Shared rules delivery, permissions, and ledgers

_Last updated: 2027-01-01 by Claude. Last checked: 2027-01-01 by Claude (partly: PC and cloud delivery runs, scheduled PC checks and Windows scripts were read but not run)._

Use the [Agent contract](AGENT-CONTRACT.md#rules) for review and authority. This page covers delivery.

## Three-lane approval model

| Lane | Scope | Approval needed | Execution route |
| --- | --- | --- | --- |
| **Lane 0: Auto-upkeep** | Sync already-approved rules to Windows clients, refresh manifests, and verify freshness | None (standing approval) | Daily check (`daily-rules-check.ps1`) and `sync_delivery.py` |
| **Lane 1: Agent-merged rule text** | Non-guard rule text and doc changes (from Josh's explicit `"Make this a standing rule..."` request, an agent's own proposal, or `ai-rules/proposals/`) | The agent merges the PR with a normal merge commit once required checks pass and all review threads are resolved, with an outside review only where the Agent contract asks for one (Josh, 22 Dec 2026). The merge gate still wants `REVIEW: APPROVE <sha>` for core rule text (`core.md`, `global-rules.md`, `working-rules.md`, `hard-lines.md`) and other paths on its list; meet it or use Josh's override, never bypass it. Follow [working-rules.md §3](working-rules.md#3-git-and-parallel-work) and applicable repository controls. | After merge, `sync.sh` + `--check`, or `release-rules.ps1 -Apply -ExpectedRevision <full merged commit SHA>` pins the release to the merged commit and checks freshly fetched `origin/main` before creating the detached release worktree. For Hermes Cloud verification and delivery, follow the section below. Notion updates use their explicit route. |
| **Lane 2: Reviewed guard changes** | Changing or accepting hook guards, write-guards, guard-tripwire baselines, or hard-line permissions | Always high risk: independent `REVIEW: APPROVE <sha>` and Josh's exact words for that change (24 Dec 2026 21:25 AWST, replacing 19 Dec 2026 09:55 for guards; one line covers that exact file everywhere it is used, with tests, a backup and an undo, never the emergency stop or patient filter, 26 Dec 2026; main pushes stay blocked). Live installs need a backup, a one-step undo and a check. Weakening a hard line is not allowed. | After merge, install with a backup and verify; `guard-tripwire` baselines are accepted by the installing agent after the check |

## Optional post-merge Cloud verification and delivery

### Switchboard check for a merged rules PR

From Codex on the PC, run `python -B switchboard_rules.py --pr 969` with the actual
release PR number. The default only reads. Supply `--openclaw-stage DIR` to check
an existing `before.md` and `candidate.md` against the gateway and merged block.
The check compares the merged PR with current main and this checkout. It reads
the managed block on both cloud hosts in parallel. Exit 0 means both files
match, 1 means drift or incomplete evidence, and 2 means the release check failed.
Fresh session behaviour still needs a separate check.

For an authorised rollout add `--notify` to wake each confirmed outdated target
through the installed Codex Switchboard connector. This sends only a PR number
and core digest in a fixed question. Each target has its own stop check. The
connector uses the existing ask route and Switchboard host routing. A notice
does not install files, sign approvals or grant a cloud agent any tools.
An answer proves a response only. Use the observed hashes for installation status.

The PC keeps one record per release and target in `~/Backups/switchboard-rules`.
On an uncertain answer, preserve the record and reconcile the same request ID.
The connector may retry a pre-start capacity refusal once. Its `-again` receipt
is separate. Native notice lookup covers the original ID only. Reconcile a
missing fallback receipt with the operator read-only and never replay an unknown
delivery. The recorded answer is a snapshot. Run the default check again for fresh file
status. Do not repeat a pending activation. Reuse the original staged candidate
when it still matches, follow the signed activation steps below for Hermes,
and use [OpenClaw's managed operator](openclaw/README.md#applying-a-hosted-rules-update)
for OpenClaw. Stop if the baseline changes. Check each live file again after activation.

Run `python -B -m unittest test_switchboard_rules` for the offline tests.

### Cloud delivery

Cloud remains a separate rollout step. From a clean checkout of the exact merged
revision, run `post-merge-cloud-sync.ps1` for a no-write preview or add `-Check`
for read-only verification. Delivering a reviewed, merged revision needs no separate yes from Josh
(22 Dec 2026 18:47 AWST), except a guard change or anything held for a trial:
take a backup, note the undo and check it after. The operator can
run the wrapper with `-Apply`; `-UseInbox` selects its existing inbox delivery
route. `release-rules.ps1 -Apply -IncludeCloud` refuses unless Josh himself also passes `-OwnerApprovedCloud`. This wrapper does not run `refresh-manifest.py` or change acceptance
requirements. Wrapper exit 5 means the post-delivery snapshot is pending, not that
delivery failed or that the new rules are verified. Re-run the emitted read-only
`-Check -RequireSnapshotAfter <timestamp>` command with the original cutoff
(`required_snapshot_after` in JSON); a plain `-Check` cannot prove this delivery.
Do not re-apply merely to obtain evidence. The original child exit remains in
`apply_rc`, distinct from `rules_check_rc`.

## Unified permissions matrix and auditor

- `permissions-matrix.json` (schema v1) is the machine-readable inventory of Josh's standing permissions and hard lines (including WA Health strictly Draft-Only, single in-chat exact-message confirmation on the other 4 Outlook mailboxes, self-merge rules (including ai-rules rule text), Lane 1 fanout, Lane 2 guard gates, Supermemory PHI/secret bans, standing allowances, and PsychSift/Ward Flow isolation).
- Run `python -B audit-permissions.py --check` (or `--json`) to validate the matrix schema, verify mandatory hard-line invariants, confirm `%LOCALAPPDATA%\hermes\healthwa\PERMISSIONS.md` matches without contradiction, and check syntax of runtime configs (`.claude/settings.json`, `.codex/config.toml`, `.gemini/config/config.json`, `.grok/config.toml`, `%LOCALAPPDATA%\hermes\config.yaml` and two Hermes profile configs) without ever printing secrets.

## Dual ledgers and tracking surfaces

- A successful apply reports `runtime_verification: target_receipts_required`. Check installed fingerprints and fresh native runtime receipts for each affected target before widening. The rollout report can complete while targets remain unverified and includes hosted probes. Use offline fixtures for rehearsal.
- The generated clipboard follow-up reuses the same revision, repository and state file. It reruns the local release path. If the fetched revision advances, review and authorise the new revision before applying it.
- `-Rollback` previews a Git revert. Before activation, capture the prior target fingerprints and rehearse restoration through their supported routes. On failure, pause expansion and reconcile partial delivery or peer edits before restoring. Verify recovery in a fresh session.

- **Rule & behaviour ledger (`rule_ledger.py`):** Appends, queries, validates, and deterministically renders `ledger/rule-ledger.jsonl` into `ledger/RULES-LEDGER.md` (with optional `--notion-page <uuid>` marker-checked mirror). Every rule or permission change records `approved_words`, `approval_surface`, `git_commit`, `core_sha256`, and `supersedes_id`.
  - Append and render writers for the same file share the adjacent `.rule-ledger.jsonl.lock` marker. A crash can leave it in place. Pause incoming writes in Windows and WSL, inspect the marker's host, runtime, PID and creation time, and confirm the recorded process has exited and both runtimes have no active writer. For an empty marker, confirm both runtimes are idle. From the intended checkout root, release the abandoned marker with `python -B -c "from pathlib import Path; Path('ledger/.rule-ledger.jsonl.lock').unlink()"`. Retry through the same command, then run `python -B rule_ledger.py check`.
- **Rollout status (`rules-rollout.py`):** Run `python -B rules-rollout.py` for live machine-readable delivery status across Windows managed copies, Hermes Cloud, OpenClaw Cloud native receipts, and the offline Codex prompt check. Rejects stale (>60 min) or `MULTIPLE_BLOCKS` cloud snapshots.
- **Delivery contract (`sync-contract.json`, read by `sync_delivery.py`):** lists every managed block and its target; `expected_block_count` must equal the number of rows. Core facts (`core-facts.md`) go to every core host as the separate `josh-core-facts` block, beside the core block. A row marked `optional` (the OpenClaw Local workspace `AGENTS.md` core block) is skipped when its target file does not exist: sync prints `SKIPPED` and the freshness check lists it under `optional_targets_skipped`. It is never created by sync.
- **Paperclip `Lessons` project (was Crosswalk `lessons`, archived 14 Dec 2026):** Serves as the Lesson-to-Rule inbox for corrections ("Lesson:", a no, or a repeated instruction). Crosswalk is retired. Josh stopped using it on 15 Dec 2026, and the relay and OpenClaw connector were removed on 18 Dec 2026. Keep tasks and discussion in Paperclip, notes in Supermemory, secrets in 1Password and files in Drive.
- **Paperclip (`JOSA-67` and Agent Ops):** Holds every rollout task, every request to an agent and the discussion about it.
- **Notion:** Docs-only (Cloud Paperclip is the live task board); serves as the read-only generated mirror for rollout receipts and the rule ledger (markers verified before update and exact receipts read back afterward). Open sessions keep what they loaded until started fresh.
