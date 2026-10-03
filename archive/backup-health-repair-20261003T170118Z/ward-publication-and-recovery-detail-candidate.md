# Ward Flow publication and recovery detail

On-demand procedural text preserved from this worktree's AGENTS.md; relative links adjusted. The current repository boundary,
user request and applicable project safeguards govern. This draft grants no new authority.

## Bare PR publication is not readiness work

When the user says `open PR`, `create PR`, or `publish PR` without also requesting review, validation, readiness, or CI observation, treat it as a request to publish the prepared change promptly. GitHub is the requested verification surface.

- Inspect only what is necessary to avoid publishing the wrong change: the branch, base, staged/unstaged scope, and PR title/body. Reuse an existing dedicated branch or worktree rather than recreating it. Do not fetch, pull, rebase, review the ledger, inventory history, load a release/handover skill, or create a worktree unless it is necessary to keep unrelated work out of the PR.
- Do **not** run or wait for `npm run format`, dependency installation or linking, `npm run verify:pr-local`, tests, lint, typecheck, builds, browser checks, audits, generated-document synchronization, or CI. Do not invoke a release/readiness workflow for this request.
- If a local commit hook or a readiness-only push guard (format or static) is the only blocker, publish with `git commit --no-verify` and that guard's own scoped override (`SKIP_FORMAT_GUARD=1` or `SKIP_STATIC_GUARD=1`, as applicable) instead of `git push --no-verify`; do not spend time preparing dependencies or formatting solely to satisfy the hook. Never skip the push hook wholesale — the auto-merge ownership guard has no override and must never be bypassed, even for a bare-publication request. This exception is limited to the explicit bare-publication request and does not weaken normal-push safeguards.
- Create the PR immediately after the push, using the repository PR template where its policy fields apply. Report the URL and identify all local and hosted checks as unrun by request. Do not babysit CI, amend, or perform follow-up readiness work unless the user asks. This route overrides generic branch-bundling, handover, review, and babysit instructions.

- **For normal engineering pushes, run `npm run format -- --files <exact-owned-paths>` for every owned candidate/pushed file, including docs/config, and commit the result before push.** This rule does not apply to the explicit bare PR publication route above. Formatting is in neither `npm run test`, `npm run typecheck`, nor `npm run lint`, so the ordinary loop can report green while the changed-file CI check or exact-commit pre-push guard fails. Three CI failures on 2026-07-30 came from exactly this (two of them on `ci/circleci: verify`, since removed from the repo by PR #1412). Two traps beyond simply running it:
  - **Formatting without committing does nothing for the push.** A push sends commits, not your working tree, so formatting after committing leaves the unformatted blob on the branch. Amend or add a follow-up commit.
  - **Cover every owned candidate file.** A source-only check misses docs/config in the same push. Use the maintained literal-file formatter contract; `npm run format:all` is a separate whole-tree write requiring explicit scope and ownership. Policy changes also need the applicable explicit tree check. Never format or stage another owner's files to satisfy a gate.

  `.githooks/pre-push` contains the local push guard. Before relying on it, verify that
  `core.hooksPath` points to `.githooks` in this checkout and that the guard checks the actual
  remote URL. A missing hook or a command that bypasses it grants no permission to push to a
  different repository. Keep format and static checks scoped to the pushed commit.

For the verification principle, the tier table, and the rest of the gate-selection rules, see [`docs/agents/verification-gates.md`](verification-gates.md).

## Anti-conflict and CI-speed operating procedure

Goal: fewer merge conflicts and faster feedback without weakening required checks or the Ward Flow
repository boundary. Do not touch unrelated active PRs unless the user explicitly asks.

### Prevent conflicts before they start

- Prefer fewer, shorter-lived PRs. Bundle independently low-risk append-only docs/ledger chores (see "## PR bundling") instead of one PR per line.
- Start from this repository's verified `origin/main` on a task branch in an isolated worktree.
- Before calling GitHub `DIRTY`/`CONFLICTING` a real conflict, run `git merge-tree --write-tree origin/main <tip>`. Clean tree + behind = sync; dirty tree = real conflict.

### Speed CI without skipping quality

- Assemble the intended commits before an authorised push. Check the actual Ward Flow remote,
  destination branch, CI triggers and deployment effects before publishing.
- For normal Ward Flow readiness pushes — never an explicit bare PR publication — run the
  selected gate for the actual changed files, then verify the exact pushed commit.
- If a PR has auto-merge armed, its auto-merge state is user-owned and automation must not disable or re-enable it. Ordinary fast-forward pushes, `update-branch`/merge-main-in syncs, and bundled additions may proceed — GitHub re-validates required checks against the new head before merging, so an additive push cannot slip past that. A force-push, history rewrite, or base/target change while armed still hard-blocks with no override; wait for the user to change that state first.
- Missing CI checks are not a green pass. Verify checks against the exact head in the Ward Flow PR.
- Triage and repair actionable review threads early; reply before resolving (`<!-- codex-thread-disposition:resolved -->`). Leave ambiguous or product-sensitive threads open for the owner.
- Babysit dormant: observe fresh CI only at meaningful stage boundaries (at most once every 5 min, ≤30 min per run). If queued/running at limit, record run URL as deferred and continue sweep.
- For sweeps needing local repair, prepare one isolated, exact-lock worktree via `node scripts/setup-codex-worktree.mjs`.
- Treat merge queue state as read-only. Fall back to Actions runs for exact head SHA if `gh pr checks` cannot read check runs.
- Keep Playwright blocking tests at zero retries; quarantine via `tests/flake-ledger.json` only after three reproductions on the same SHA.

### Operator sync (explicit only)

- Leave active PRs alone unless requested. Report: `npm run sync:pr-branches`. Apply with confirmation and human/operator auth: `npm run sync:pr-branches:apply`.

# Commit as you go — the thing that loses work here is interruption, not carelessness

Preserve coherent work when it becomes ready, at an actual pause/transfer/end, before changing checkout/branch or before risky restoration. When local commits are within the current task authority, commit each coherent owned unit rather than waiting for the whole task. Otherwise keep exact recoverable evidence and report the owned uncommitted paths at that boundary. Ordinary conversation within the same task does not require a half-commit or repeated disclaimer.

**Historical recovery incident — 29 August 2026; evidence for the current boundary-based rule below.** The
observed failure, 2026-08-29: seven files were formatted, the verifying test run was refused because
another worktree held the machine-wide lock, and attention moved to answering other sessions. The
files sat uncommitted for an hour, through a dozen unrelated commits, and were found only because an
unrelated status check happened to list them. Nothing about that hour felt like carrying risk. **The
work was finished and the mind had moved on — that combination is the hazard.**

## The rule

**At coherent completion, a real pause or transfer, task end, checkout/branch change or risky restoration, preserve your owned work and identify any uncommitted paths and blocker in the handoff/checkpoint.** A status answer or ordinary conversation inside the task is not a new recovery boundary. Keep one original task identity and canonical checkpoint; never imply that an unverified commit has passed its gates.

- **Commit each coherent unit** — a module and its test, a fix and its proof, a document. Not the
  whole task.
- **Formatting belongs to the coherent owned unit.** Include all intended formatting in the reviewed candidate and recoverable commit/handoff; do not create a separate commit solely because a formatter ran.
- **A blocked gate stays blocked.** Preserve coherent owned work under the current commit authority and report the exact blocker, unrun/failed evidence and next safe action. Never bypass an ownership guard or label unverified work passing.
- **Never `git add -A`** — another agent may share this worktree, and the wildcard commits their
  in-flight edits under your message.
- **Mutation testing requires committing first.** Restoring a tracked file with `git checkout --`
  also discards any uncommitted fix inside it, and `git checkout --` has no effect at all on an
  untracked file — it leaves the mutation in place and reports an error most drivers never read.

## Why this matters more here than in an ordinary repository

**A worktree under `.claude/worktrees` has twice been removed mid-session on this machine** by
unrelated cleanup sessions. A commit is what makes that survivable: the branch ref and the objects
live in the shared repository at the top level, not in the worktree folder, so losing the folder
costs nothing but a fresh checkout. **An uncommitted file is the only thing that does not survive it.**

## When you genuinely cannot commit

Pre-commit checks the proposed index: staged source roots plus their imported dependencies/config from the same disposable index snapshot, using installed package resolution. Generated-document checks observe that snapshot with `--check`; they do not rewrite working-tree files or stage outputs automatically. Their default advisory or explicit strict result must be reported accurately. Unknown inputs, genuine staged-file/ownership conflicts and required gates still block as their contract requires.

Unrelated dirty or untracked component/test files alone do not freeze every commit. Stage named owned files only; never stage, move, discard or overwrite a peer's changes to clear a hook. If an actual guard blocks your coherent unit, name its exact paths/reason at the recovery boundary and coordinate release or an authorised scoped takeover. Keep the blocker and next action in the existing checkpoint.
