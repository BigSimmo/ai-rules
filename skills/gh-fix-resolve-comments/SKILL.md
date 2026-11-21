---
name: gh-fix-resolve-comments
description: Fix and resolve GitHub pull request review comments end to end. Use when the user asks Codex to address all of its GitHub comments, fix PR review feedback, resolve review threads after making changes, or complete a GitHub comment cleanup workflow for the current branch or a specified PR.
---

# GitHub Fix And Resolve Comments

Use this skill to turn unresolved GitHub PR review threads into local fixes, verify the fixes, and then resolve only the review threads that were actually addressed.

## Safety Rules

- Treat GitHub thread resolution as a write action. Reuse the current task's valid exact approvals and requested finish stage. A request to prepare/update a PR covers normal feature-branch publication within its approved exposure/spending bound; coding alone does not publish. Reply/resolution, review submission, merge and closure need their applicable scoped authority; no repeated approval for unchanged authorized work.
- If the user says "fix all your comments" or "address and resolve all comments", interpret that as permission to resolve addressed review threads after verification.
- A repo-issued `@codex resolve...` task is permission to reply to and resolve only the addressed threads in that task; it is not permission to push, merge, or perform a fresh review.
- Do not resolve threads that still require human input, new authorization, or an unresolved tradeoff. Fully dispositioned non-actionable or superseded threads may be resolved when the task explicitly requests cleanup.
- Preserve unrelated local work. Inspect `git status` and ownership before editing; stage only exact owned files. Routine task-local commits are included in authorized repair work. Push only when the requested finish stage and current exposure/spending authority cover publication.
- Resolve accessible authentication metadata, repository, branch and PR identity using authorized read-only tools before asking. If still unresolved, pause only the dependent action, name the precise gap and continue independent work. Do not read tokens or expand grants.

## Workflow

1. Resolve the target PR.
   - Read root `AGENTS.md` and any repo review protocol first. Repository-specific single-pass, severity, reply-marker, and provider rules take precedence.
   - If the user provides a PR URL, repo, or number, use that target.
   - Otherwise inspect the current branch with `git status`, `git branch --show-current`, `git remote -v`, and `gh pr view --json number,url,headRefName,baseRefName`.
   - Confirm `gh auth status` before GitHub reads or writes.
2. List unresolved review threads.
   - Run `python C:/Users/joshs/.claude/skills/gh-fix-resolve-comments/scripts/review_threads.py --repo OWNER/REPO --pr NUMBER --json-out review-threads.json`.
   - Use the JSON output for thread IDs, paths, line anchors, `isResolved`, `isOutdated`, authors, bodies, and URLs.
   - Prefer thread-aware GraphQL data over flat comment lists because flat lists do not preserve resolution state.
3. Decide what is actionable.
   - If this is an automatic repair task, work only the existing unresolved threads. Do not perform a fresh review, add standalone findings, request another review, or expand to a later head without an explicit human request.
   - Group unresolved comments by behavior or file.
   - Fix comments authored by Codex or comments the user explicitly asked you to own.
   - Include third-party comments only when the user asked for all review comments, not just Codex comments.
   - Keep a mapping from each addressed thread ID to the local change that addresses it.
4. Implement fixes.
   - Make the smallest code, config, test, or documentation changes that satisfy the thread.
   - If the right response is explanatory instead of a code change, disposition it concisely. Resolve it only when the task asks for thread cleanup and no human decision remains.
   - If a requested fix would cause a regression or conflicts with another comment, stop and report the tradeoff.
5. Verify.
   - Run the smallest relevant local check first, then broaden only when the changed surface requires it.
   - Do not resolve threads if verification for their changes fails or could not be run for a relevant reason.
6. Resolve addressed threads.
   - Re-list threads immediately before resolving so stale or already-resolved state is detected.
   - If the repository defines a trusted disposition marker, begin each fixed or fully dispositioned thread reply with that marker. Do not emit the marker for blocked threads.
   - Resolve only the reviewed list of addressed thread IDs:

```bash
python C:/Users/joshs/.claude/skills/gh-fix-resolve-comments/scripts/review_threads.py --repo OWNER/REPO --pr NUMBER --resolve THREAD_ID THREAD_ID
```

7. Final report.
   - List threads fixed and resolved, threads left open and why, files changed, checks run, checks not run, GitHub writes performed, and any required follow-up.
   - Treat addressed-but-open threads as incomplete unless the repo's marker workflow is expected to close them or a concrete human blocker is recorded.
   - Confirm whether any commit, push, PR review, or GitHub reply was made.

## Helper Script

Use `C:/Users/joshs/.claude/skills/gh-fix-resolve-comments/scripts/review_threads.py` for thread-aware GitHub operations through `gh api graphql`.

Examples:

```bash
python C:/Users/joshs/.claude/skills/gh-fix-resolve-comments/scripts/review_threads.py --repo owner/repo --pr 123
python C:/Users/joshs/.claude/skills/gh-fix-resolve-comments/scripts/review_threads.py --repo owner/repo --pr 123 --include-resolved --json-out review-threads.json
python C:/Users/joshs/.claude/skills/gh-fix-resolve-comments/scripts/review_threads.py --repo owner/repo --pr 123 --resolve PRRT_kwDO...
```

The script never edits local files, stages changes, commits, pushes, replies to comments, or submits reviews. It only reads review-thread state and resolves explicit thread IDs when `--resolve` is passed.

## Merged skills (18 Oct 2026)

These former skills were folded into this one. Their full original instructions, scripts and references are kept under `references/merged/<name>/`; open the one that fits the task.

- `resolve-pr-threads`: Review, triage, fix, and resolve pull request review comments and threads (from CodeRabbit, Codex, or human reviewers) on GitHub PRs. Follows the repository reply-first, resolve-second protocol with structured outcome ta... Full original: `references/merged/resolve-pr-threads/ORIGINAL-SKILL.md`.
- `pr-fix`: Fix all open CI failures, test/typecheck/lint/format errors, and review comments/threads on a GitHub Pull Request. Simple end-to-end workflow to get a PR green and review-resolved. Full original: `references/merged/pr-fix/ORIGINAL-SKILL.md`.
