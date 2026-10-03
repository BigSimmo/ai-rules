<!-- BEGIN:nextjs-agent-rules -->

# This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.

This block is written and re-added by `next dev` — verify at `node_modules/next/dist/server/lib/generate-agent-files.js`. Removing it from a diff only re-creates the uncommitted change; committing it with your work keeps the tree clean.

<!-- END:nextjs-agent-rules -->

# Ward Flow repository boundary

This is the dedicated `BigSimmo/Ward-Flow` repository. Before any repository write, confirm that
both the fetch and push destinations are this repository and that the checkout belongs to its Git
history. If either destination is missing or points elsewhere, stop and report it. Never repair a
wrong checkout by repointing a shared remote: use a separate Ward Flow clone or worktree.

Work on a task branch in an isolated worktree created from this repository's verified `main`.
Check the worktree path, branch and base before editing. Keep the main checkout and other agents'
changes intact. Do not create Ward Flow worktrees from a Database or PsychSift checkout, use the
old local Ward line, or link dependencies from that checkout. Use this repository's lockfile for
dependencies. Publication to GitHub or a provider still needs the authority stated below.

# Requested stage, decisions and startup context

Complete the stage Josh requested: an audit is complete when its usable findings/evidence are delivered; Fast Preview when its affected appearance/interactions are evidenced; local engineering when the change and required local gates are verified. Integration, publication, CI observation, merge and deployment require their applicable authority and separate evidence. Local completion does not require a coordinator or provider action that was not requested.

Ask only when material uncertainty changes scope, meaning, safety, ownership or consequential authority; resolve accessible facts and ordinary reversible choices yourself and continue independent authorised work. Preserve direct owner decisions for clinical, privacy, product-sensitive or true ownership conflicts. At startup/resume, read the current entry point, relevant rules, exact task row/canonical checkpoint and scoped code-map section; retain the full ledger/history and primary evidence without reading it all routinely. Follow the existing receipt contract and compact-route qualifications; a timestamp alone is not new verification.

# How these rules are organised

Read and follow [task lifecycle and receipt handoff](docs/task-receipts.md) at task start, checkpoint, blocker, resume and completion. Reuse the original task identity; local receipt export is a handoff, not canonical reconciliation.

This file is the always-loaded Ward Flow core. Some older checks locate policy headings in this
file; the repository boundary above governs their interpretation. Open a reference file only when
its topic applies and its instructions have been verified for this repository.

**Read these first:** the repository boundary above, `# API and provider confirmation boundary`,
and `# Local server safety`. Verify the actual destination before any push, pull request or deploy.

Several `docs/agents/` files were copied from PsychSift. They are background only where they name
another repository, remote, provider or CI workflow. Do not execute their Git or provider procedures
for Ward Flow. The `Run PR` sweep is disabled here until a Ward Flow specific workflow is written.

| Topic | Full text |
| --- | --- |
| Gate selection, the verification tier table, the gate arbiter | [`docs/agents/verification-gates.md`](docs/agents/verification-gates.md) |
| Historical PR workflow; do not execute its GitHub procedures in Ward Flow | [`docs/agents/pull-request-workflow.md`](docs/agents/pull-request-workflow.md) |
| The `upload` shortcut | [`docs/agents/upload-shortcut.md`](docs/agents/upload-shortcut.md) |
| Button and route wiring, the bundle budget | [`docs/agents/wiring-and-bundle-budget.md`](docs/agents/wiring-and-bundle-budget.md) |
| External skill precedence, evidence and calibration | [`docs/agents/external-skill-precedence.md`](docs/agents/external-skill-precedence.md) |
| Deleting code you believe is dead | [`docs/agents/dead-code-deletion.md`](docs/agents/dead-code-deletion.md) |
| Claude Code hook scripts | [`docs/agents/claude-hook-scripts.md`](docs/agents/claude-hook-scripts.md) |
| The `bug-hunter` shortcut | [`docs/agents/bug-hunter-shortcut.md`](docs/agents/bug-hunter-shortcut.md) |
| Repository skills | [`docs/agents/repository-skills-and-issues.md`](docs/agents/repository-skills-and-issues.md) |
| Codex dependency, review throttling, desktop worktree, reasoning effort, productivity, GitHub review, Cloud; Cursor Cloud | the `docs/agents/codex-*.md` and `docs/agents/cursor-cloud.md` pointers below |

Some headings remain for existing policy checks, including `## Bare PR publication is not readiness work`,
`# Search chrome behaviour`, `## Anti-conflict and CI-speed operating procedure`, and
`## Codex Cloud environment`. A heading does not make copied PsychSift instructions applicable.

<!-- BEGIN:dependency-shortcut -->

# Ward Flow — dedicated repository entry point

[`docs/ward-flow/README.md`](docs/ward-flow/README.md) is the product entry point for Ward Flow's
mission and design. Its old worktree, fold and publication instructions are superseded by this
repository boundary. The working engine is authoritative for behaviour and the latest approved app
is authoritative for appearance. For the 2 October 2026 stale-rules repair, the owner reconfirmed
the current local `main` design as the baseline. Historical drawings and token prescriptions do
not authorise restyling it; preserve understandable status and accessible controls.
Synthetic data only. Do not use real patient information before
the separately required clinical, privacy and legal reviews.

### Where work happens

- Work only on your own task branch and worktree in this `BigSimmo/Ward-Flow` Git repository.
  Verify `git remote get-url origin` and the push URL identify `BigSimmo/Ward-Flow` before writing.
  A checkout inside the former Database/PsychSift repository is the wrong project, even if its
  folder name mentions Ward Flow. Do not change that repository's shared Git configuration.
- Before editing an exact file, check the shared sign-out at `D:/Repos/ward-flow-logs/sign-out.md`.
  An active overlap needs the other owner's release or Josh's scoped takeover approval for that
  exact file. Sign out every file on every task branch, including `codex/*` and files outside the
  old Ward directories. Include `repo=BigSimmo/Ward-Flow` in each new sign-out and `RELEASED` line
  so claims remain attributable if a worktree is later removed. Preserve existing work and keep
  the log append-only; older Database claims remain separate physical files.
- Make small commits on the task branch. Never clean, reset, discard, force-push or rewrite unclear
  work. Stage named files only; never use `git add -A`. Keep a recoverable base before replacing
  files. Use dependencies from this repository's lockfile, not from the former Database checkout.

### Checks and shared run slots

Use the smallest focused checks while editing and the selected public-repository gate before
publication. One wide run at a time across the PC; narrow checks use the shared run slots. Do not
run old Ward Flow scripts that hard-code the former Database worktree or local ward line. Confirm
that a script's checkout, base and provider effects fit this repository before running it. A test
pass in the old checkout does not prove this public repository or a deployed service.
Stop servers, browsers and other processes you started when the task no longer needs them. Check
ownership before stopping a process that might belong to another chat.

### Publication and provider safety

- Before a push or PR, verify the actual Git remote and GitHub target are `BigSimmo/Ward-Flow`.
  Never push Ward Flow work to `BigSimmo/PsychSift` or `BigSimmo/Database`. A wrong or unknown
  destination is a hard stop, including when a command names a repository explicitly.
- `origin/main` here is Ward Flow's public main branch. Do not treat it as the former clinical
  application's production branch. Review the actual workflows and deployment triggers before an
  authorised push or merge. Direct main pushes, merges, deployment, provider calls and access
  changes require their own applicable user authority.
- The Azure Function, Storage and planned PostgreSQL backend are separate from PsychSift's
  Supabase and Railway resources. Verify Azure resource identity before any live mutation. Never
  use PsychSift credentials, deployments or database migrations for Ward Flow.
- Keep browser, server, local PostgreSQL, hosted Azure and deployed behaviour as separate evidence.
  Do not call a backend ready until its authenticated shared save/reload and conflict path pass.

**Writing to Josh:** plain Australian English, answer first, short sentences, and state what is
verified, what remains unverified and any action he must take.

## Dependency shortcut

For the full Codex dependency shortcut workflow, see [`docs/agents/codex-dependency-shortcut.md`](docs/agents/codex-dependency-shortcut.md).

<!-- END:dependency-shortcut -->

<!-- BEGIN:bug-hunter-shortcut -->

## Bug-hunter shortcut

For the `bug-hunter` targeted defect-discovery shortcut, its execution rules, and its scope and safety limits, see [`docs/agents/bug-hunter-shortcut.md`](docs/agents/bug-hunter-shortcut.md).
<!-- END:bug-hunter-shortcut -->

<!-- BEGIN:codex-review-throttling -->

## Codex review throttling and routing

For Codex review throttling, branch routing, and review thread resolution guidance, see [`docs/agents/codex-review-throttling.md`](docs/agents/codex-review-throttling.md) and [`docs/codex-review-protocol.md`](docs/codex-review-protocol.md).

<!-- END:codex-review-throttling -->

<!-- BEGIN:local-server-safety -->

# Local server safety

- If the user says `run`, execute `npm run ensure` and return the printed URL.
- If the user asks for UI/frontend changes, browser QA, screenshots, mobile checks, or a local app link, run `npm run ensure` before opening or testing the app, even if the user did not say `run`.
- Never assume `localhost:3000`, `localhost:3001`, or `localhost:3002`.
- Never attach to a local server unless `/api/local-project-id` confirms it is this project.
- Do not kill or modify other projects' local servers. If the stable project port is busy, let `npm run ensure` choose the next safe project URL.
- Do not run a permanent watcher. Only start or verify the server when the current chat task needs the app or the user asks to run it.

<!-- END:local-server-safety -->

<!-- BEGIN:codex-desktop-worktree-setup -->

# Claude Code hook scripts

For the `.claude/hooks/*.sh` contract — the executable bit in the index, hook registration, line endings, failure behaviour, timeouts, and SessionStart output, see [`docs/agents/claude-hook-scripts.md`](docs/agents/claude-hook-scripts.md).

# Codex Desktop worktree setup

For Windows Codex Desktop worktree bootstrap and dry-run instructions, see [`docs/agents/codex-desktop-worktree-setup.md`](docs/agents/codex-desktop-worktree-setup.md).

<!-- END:codex-desktop-worktree-setup -->

# Reasoning effort calibration

For the Codex reasoning-effort baseline, the Cloud `xhigh` confirmation gate, and the
plan-effort/build-effort table, see
[`docs/agents/codex-reasoning-effort.md`](docs/agents/codex-reasoning-effort.md).

<!-- BEGIN:process-hardening -->

# Process hardening phases

## Bare PR publication is not readiness work

An explicit bare PR request authorises prompt publication of the prepared, correctly scoped change.
Follow [the full publication procedure](docs/agents/publication-and-recovery-detail.md#bare-pr-publication-is-not-readiness-work)
before acting: it preserves the narrow format/static exceptions and the non-bypassable ownership guard.
No CI babysitting or readiness work is implied. For normal engineering pushes, format every owned
candidate file with `npm run format -- --files <exact-owned-paths>`, commit that result and run the
selected gate. Never format or stage another owner's files. Verify the actual remote and hook scope.
See [verification gates](docs/agents/verification-gates.md) for required policy tree checks.

## Do not pay twice for the verdict GitHub is about to reach

For current Ward Flow gate selection, selector limits and evidence reuse, see [`docs/agents/task-efficiency.md`](docs/agents/task-efficiency.md). Unknown CI coverage requires running the selected gate or reporting it blocked; a declared workflow is not an observed verdict. The copied gate-claim examples in [`docs/agents/verification-gates.md`](docs/agents/verification-gates.md) require Ward-specific revalidation before use.
<!-- END:process-hardening -->

<!-- BEGIN:page-and-button-wiring -->

# Deleting code you believe is dead

For what must hold before removing an exported symbol, and the `check:dead-code-candidate` refusal list, see [`docs/agents/dead-code-deletion.md`](docs/agents/dead-code-deletion.md).

# Deleting tests, or letting a tool delete them for you

For the 2026-08-31 whole-file truncation incident (`#Y30AXB`), the `check:diff-integrity` test-case floor and truncation-artefact rules, and how a deliberate reduction is recorded in `diff-integrity.json`, see [`docs/agents/test-deletion-guard.md`](docs/agents/test-deletion-guard.md).

# Page and button wiring

For the button, navigation, new-route, and gate rules, see [`docs/agents/wiring-and-bundle-budget.md`](docs/agents/wiring-and-bundle-budget.md).

# Bundle budget

For the three `bundle-budget.json` safeguards, how chunks are attributed, and how to measure them, see [`docs/agents/wiring-and-bundle-budget.md`](docs/agents/wiring-and-bundle-budget.md).
<!-- END:page-and-button-wiring -->

<!-- BEGIN:search-chrome-behaviour -->

# Search chrome behaviour

This heading remains for tools that locate repository policy sections. PsychSift search chrome and
clinical UI instructions do not apply to Ward Flow. Follow Ward Flow's approved design and screen
verification documents for interface work.

<!-- END:search-chrome-behaviour -->

<!-- BEGIN:external-skill-precedence -->

# External skill precedence

For how repository contracts outrank generic external skills and output-style plugins, see [`docs/agents/external-skill-precedence.md`](docs/agents/external-skill-precedence.md).

## Evidence and calibration are never compressed

For the rules on pasting the decisive gate line, stating verified versus assumed, verifying third-party fix claims, and writing PR titles and descriptions as parsed input, see [`docs/agents/external-skill-precedence.md`](docs/agents/external-skill-precedence.md).
<!-- END:external-skill-precedence -->

<!-- BEGIN:ward-flow-provider-safety -->

# Ward Flow provider safety

Ward Flow does not use PsychSift's Supabase or Railway resources. A separate Ward Flow Railway
target was documented on 27 September 2026 in `docs/hosting.md`; those dated records do not prove
its current deployment state. Do not apply PsychSift migration, RAG or clinical database instructions
to Ward Flow. For any provider action, verify the named Ward Flow resource, data boundary and user
authority before acting.

<!-- END:ward-flow-provider-safety -->

<!-- BEGIN:api-confirmation-boundary -->

# API and provider confirmation boundary

- Never run, modify, test, or otherwise interact with Azure, GitHub/GitLab, hosted CI, production-like services, or provider-backed workflows without explicit user confirmation.
- Treat indirect API usage inside scripts, tests, release checks, PR tooling, and review automation as confirmation-required too.
- Prefer local, static, mocked, or offline checks. If a recommended verification would touch a provider, report the command and ask before running it.
- Live PR/CI tooling, Azure resource checks, and release gates that call providers are not automatic.
- The inherited `Run PR` shortcut is disabled in this repository; it targets PsychSift's PR queue.

<!-- END:api-confirmation-boundary -->

<!-- BEGIN:upload-shortcut -->

# `upload` shortcut

For the `upload` safe Git handoff workflow — protected branches, required inspection, safe versus confirmation-required actions, branch cleanup, syncing, and the final report, see [`docs/agents/upload-shortcut.md`](docs/agents/upload-shortcut.md).
<!-- END:upload-shortcut -->

<!-- BEGIN:run-pr-shortcut -->

<!-- BEGIN:pr-branch-sync -->

## Open PR branch sync (anti-churn)

The inherited branch-sync procedure targets PsychSift and is disabled for Ward Flow. Verify this
repository and the named PR before any separate authorised sync.
<!-- END:pr-branch-sync -->

## Run PR shortcut

Disabled for Ward Flow. Do not use the inherited PsychSift PR sweep or treat it as GitHub authority.
<!-- END:run-pr-shortcut -->

## Babysit the pull request, then stop

The inherited PsychSift PR observation procedure is disabled for Ward Flow. Use only a specifically
authorised Ward Flow PR task, with its exact repository and head verified.

## Automated review coverage (owner decision, 2026-08-22)

The inherited PsychSift review workflow does not establish Ward Flow review or publication authority.

## PR bundling (reduce one-task-one-PR churn)

Bundle Ward Flow changes only after checking the exact branch, owner and user-authorised scope.
<!-- BEGIN:anti-conflict-speed -->

## Anti-conflict and CI-speed operating procedure

Before authorised publication, read [the full conflict/CI procedure](docs/agents/publication-and-recovery-detail.md#anti-conflict-and-ci-speed-operating-procedure).
Verify the Ward Flow target, actual head, CI/deployment triggers and selected gate. Leave unrelated
PRs alone. Auto-merge is user-owned: never change its state, force-push, rewrite history or change
target/base while armed. Missing checks are not passing. A clean `git merge-tree` distinguishes a
behind branch from a conflict. PR observations, replies and syncs require their applicable authority.
Keep zero retries for blocking browser tests; quarantine needs three same-SHA reproductions.

<!-- END:anti-conflict-speed -->

<!-- BEGIN:codex-productivity-defaults -->

## Codex productivity defaults

For Codex-specific productivity shortcuts and operating rules, see [`docs/agents/codex-productivity-defaults.md`](docs/agents/codex-productivity-defaults.md).

<!-- END:codex-productivity-defaults -->

<!-- BEGIN:repo-productivity-skills -->

## Repository productivity skills

For the repo-local skill catalogue and the foundational orchestration skills, see [`docs/agents/repository-skills-and-issues.md`](docs/agents/repository-skills-and-issues.md).
<!-- END:repo-productivity-skills -->

## Codex GitHub review behavior

For separately authorised Ward review handling and historical review provenance, see
[`docs/agents/codex-github-review.md`](docs/agents/codex-github-review.md). The inherited
auto-fix workflow and enforcing checker are absent here; reply markers do not prove closure.

## Codex Cloud environment

For the Codex Cloud environment specification, access profiles, MCP limits, and acceptance checks, see [`docs/agents/codex-cloud-environment.md`](docs/agents/codex-cloud-environment.md).

## Cursor Cloud specific instructions (not Codex Cloud)

For Cursor Cloud agent setup, live-vs-demo mode detection, verification commands, and GitHub
connector guidance, see [`docs/agents/cursor-cloud.md`](docs/agents/cursor-cloud.md).

# Commit as you go — the thing that loses work here is interruption, not carelessness

At coherent completion, a real pause/transfer/end, checkout/branch change or risky restoration,
preserve owned work under the current commit authority. Identify uncommitted paths, blocked/unrun
checks and the next action in the existing checkpoint. Ordinary conversation is not a recovery boundary.
Commit each coherent owned unit with its formatting; stage named files only, never `git add -A`.
Mutation testing requires committing first. Never discard or overwrite peer work to clear a hook,
and never call an unverified commit passing. An ownership or required gate blocker remains blocking.

Before a commit, mutation test or recovery, read [the full preservation and index-check contract](docs/agents/publication-and-recovery-detail.md#commit-as-you-go--the-thing-that-loses-work-here-is-interruption-not-carelessness).
Unrelated dirty files alone do not block a commit; checks inspect the proposed disposable index.
Generated-document checks observe with `--check` and do not rewrite or stage files automatically.
Required gates, genuine staged/ownership conflicts and unknown inputs still block.

