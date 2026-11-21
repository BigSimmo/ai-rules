---
name: code-review
description: Review the current working diff for correctness bugs plus reuse, simplification, and efficiency cleanups. Use when the user asks to review their changes, review the diff, or sanity-check code before committing or pushing. Supports effort levels (low/medium/high/max) and optional --comment (post inline PR comments) or --fix (apply findings to the working tree).
---

# Code Review (working diff)

Thin wrapper over the current host's supported built-in diff review, when available. Discover the actual command and supported arguments; do not infer capabilities from a different client.

When invoked:

1. **Use the supported built-in review.** If the current host exposes a built-in `code-review` command/skill that resolves to something *other than this file*, check its actual schema, task scope and applicable provider, cloud, spending and delegation authority before invoking it. Pass only the user's supported arguments. Do not silently drop an unsupported consequential option or translate it into another service: report the limitation and use the authorised inline scope where suitable. This wrapper does not establish that any host supports `ultra` or a cloud review.

2. **Recursion guard.** If invoking `code-review` would resolve back to *this* skill (name collision), do **not** call it again — perform the review inline instead:
   - Preserve the requested scope. For the default current-change review, establish repository/HEAD and inspect all relevant layers: `git diff --cached` for index changes, `git diff` for unstaged changes, and `git ls-files --others --exclude-standard` plus file reads for relevant untracked candidates. `git diff HEAD` can show their combined tracked result, but does not replace inspecting layer identity where stage/working changes overlap. Include staged/working deletions and both rename sides. Do not prefer a committed branch diff merely because the checkout has a feature branch.
   - For an explicitly requested committed-branch review, establish and verify its actual base (request/upstream/project instructions), resolve the merge-base and head SHA, and inspect `git diff <merge-base>..<head>`. Report dirty/untracked work excluded from that requested scope; do not silently switch scopes on recursion fallback. Fail/report a missing base rather than guessing `main`.
   - Record base/head or index/working/untracked identity needed for the claim, selected files, exclusions and checks. Unchanged HEAD alone is insufficient to reuse a working-change review.
   - Read each changed file for surrounding context, not just the hunk.
   - Report findings ranked most-severe first: correctness bugs first, then reuse / simplification / efficiency cleanups. For each finding give `file:line`, a one-sentence defect statement, and a concrete failure scenario (inputs/state → wrong result).
   - Scale breadth to the requested effort: `low`/`medium` = a few high-confidence findings; `high`/`max` = broader coverage that may include less certain findings.
   - With `--fix`, apply accepted findings within current ownership and authorization. With `--comment`, verify explicit posting authority plus repository/PR/head and inline location before sending via available tooling. A review request alone does not authorize comments. Preserve provider, cloud and spending gates; do not use unavailable built-ins or extra paid routes as a fallback.

Never invent findings — if the diff is clean, say so plainly.

> Note: A requested `ultra` or other provider-backed review requires a currently supported native route and its applicable authority and spending admission. This wrapper cannot launch an unavailable route or infer billing/inclusion. An unsupported route is a reported limitation, not permission to add another provider.

## Merged skills (18 Oct 2026)

These former skills were folded into this one. Their full original instructions, scripts and references are kept under `references/merged/<name>/`; open the one that fits the task.

These are optional historical references, not additional workflows. Select only a reference that matches the current task and product. Host and project rules govern authority, required independent or specialist review, and provider/cloud/spending gates. A reference does not start another review or grant delegation. For Ward Flow, swarms are only for milestone reviews before client demonstrations; ordinary PR publication alone does not trigger a swarm. Do not apply Database or PsychSift procedures to Ward Flow. Preserve the requested scope and reuse valid scope-bound evidence.

- `review`: Historical user-review/rich-result guidance only; use for that content task, not as the default software diff review. Full original: `references/merged/review/ORIGINAL-SKILL.md`.
- `code-quality-review`: Reviews code quality, naming structures, control flow patterns, abstraction complexity, duplication, and maintainability. Use Full original: `references/merged/code-quality-review/ORIGINAL-SKILL.md`.
- `requesting-code-review`: Use at explicit review checkpoints with scope-bound evidence and project-mandated independent review. Full original: `references/merged/requesting-code-review/ORIGINAL-SKILL.md`.
- `review-steering`: Compiles REVIEW.md and keeps CLAUDE.md accurate as the two sanctioned surfaces for steering Anthropic's managed Code Review service, translating this repo's rules into terse reviewer imperatives. Use when creating or upd... Full original: `references/merged/review-steering/ORIGINAL-SKILL.md`.
- `review-swarm`: Optional specialist panel only when current task, host and project rules permit delegation and require this scope. Ward Flow permits swarms only for milestone reviews before client demonstrations. Preserve required independent review; do not trigger a swarm merely for PR publication. Full original: `references/merged/review-swarm/ORIGINAL-SKILL.md`.
- `repo-auditor`: Reviews module dependencies, broken imports, unused files, and structural cleanup. Use during repo-wide audits or refactoring. Full original: `references/merged/repo-auditor/ORIGINAL-SKILL.md`.
- `differential-review`: Performs security-focused differential review of code changes (PRs, commits, diffs). Adapts analysis depth to codebase size, uses git history for context, calculates blast radius, checks test coverage, and generates comp... Full original: `references/merged/differential-review/ORIGINAL-SKILL.md`.
- `diff-integrity-review`: Audit Git diffs before committing or pushing to prevent accidental file truncations, test case floor drops, dead code creation, and bundle budget violations. Full original: `references/merged/diff-integrity-review/ORIGINAL-SKILL.md`.
- `pr-review-toolkit`: Comprehensive PR review using specialized agents Full original: `references/merged/pr-review-toolkit/ORIGINAL-SKILL.md`.
- `spec-and-standards-review`: Review the changes since a fixed point (commit, branch, tag, or merge-base) along two axes: Standards (does the code follow this repo's documented coding standards?) and Spec (does the code match what the originating iss... Full original: `references/merged/spec-and-standards-review/ORIGINAL-SKILL.md`.
