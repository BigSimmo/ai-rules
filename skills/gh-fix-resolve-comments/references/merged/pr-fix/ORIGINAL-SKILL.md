---
name: pr-fix
description: >-
  Fix all open CI failures, test/typecheck/lint/format errors, and review comments/threads on a GitHub Pull Request. Simple end-to-end workflow to get a PR green and review-resolved.
---

# PR Fix: CI Failures & Review Comments

A simple, unified workflow to take an open Pull Request with failing checks or open review comments, diagnose and fix the issues locally, push the updates, and mark threads resolved.

## When to Use

Use this skill whenever asked to:
* "Fix PR #<number>" or "Fix CI and comments on this PR"
* "Make PR #<number> green"
* "Address review feedback and failing tests on PR"
* "Run pr-fix" or "pr-ci-fix"

---

## Preconditions & Authority

1. **Verify Checkout & Target PR:** Confirm you are in the correct repository (`git remote get-url origin`) and on the PR's feature branch (`gh pr checkout <number>` if not already on it).
2. **Authority Check:** Pushing commits, replying to PR comments, and resolving threads touch live GitHub resources. Ensure the user has asked to fix/resolve the PR before pushing to GitHub.

---

## Simple 5-Step Workflow

### Step 1: Diagnose Open Issues (CI & Review Comments)

Run read-only inspection commands to identify what needs fixing:

1. **Check CI status:**
   ```powershell
   gh pr checks <pr-number>
   ```
   Note which checks failed (e.g. Format, Lint, Typecheck, Unit Tests, Build, Visual Tests).

2. **Fetch unresolved review comments & threads:**
   ```powershell
   gh api graphql -f query='
     query($owner: String!, $repo: String!, $pr: Int!) {
       repository(owner: $owner, name: $repo) {
         pullRequest(number: $pr) {
           headRefOid
           reviewThreads(first: 50) {
             nodes {
               id
               isResolved
               isOutdated
               path
               line
               comments(first: 5) {
                 nodes { id author { login } body createdAt }
               }
             }
           }
         }
       }
     }' -F owner=":owner" -F repo=":repo" -F pr=:pr-number
   ```
   List each unresolved thread, its file path, line number, and requested change.

---

### Step 2: Fix Review Comments Locally

For each unresolved review comment:
1. **Inspect code:** Open the exact file and line cited.
2. **Determine action:**
   * **Actionable change:** Implement the smallest sufficient fix.
   * **No-code explanation:** If the comment was a misunderstanding or deliberate design, prepare a concise technical explanation.
3. Keep track of which thread ID corresponds to each fix or explanation.

---

### Step 3: Fix Failing CI Checks Locally

Reproduce and repair CI failures using the smallest local check:

1. **Format Failures:**
   ```powershell
   npm run format
   ```
   If design-system adoption manifest is tracked, also run:
   ```powershell
   npm run design-system:adoption:update
   ```

2. **Typecheck & Lint Failures:**
   ```powershell
   npm run typecheck
   npm run lint
   ```
   Fix any reported compiler or lint errors directly in source.

3. **Test Failures:**
   Run the exact failing test file locally:
   ```powershell
   npm test -- <path-to-failing-test>
   ```
   Diagnose the failure, fix the root cause, and re-run until it passes green.

4. **Local Gate Verification:**
   Before pushing, run the project's PR verification gate:
   ```powershell
   npm run verify:pr-local
   ```
   Ensure the decisive proof line passes.

---

### Step 4: Commit and Push

1. **Stage explicit files only** (never `git add -A`):
   ```powershell
   git add <modified-file-1> <modified-file-2> ...
   ```
2. **Commit with a clear message:**
   ```powershell
   git commit -m "fix(pr): resolve CI checks and review feedback"
   ```
3. **Push to feature branch:**
   ```powershell
   git push origin <feature-branch>
   ```
4. **Record the pushed SHA:**
   ```powershell
   git rev-parse HEAD
   ```

---

### Step 5: Reply and Resolve Review Threads on GitHub

Follow the repository contract (**reply first, resolve second**):

1. **Reply to each thread:**
   * For fixed code:
     ```text
     <!-- codex-thread-disposition:resolved -->
     <!-- codex-thread-result:fixed-head:<40-character-pushed-commit-sha> -->
     Addressed: <brief summary of fix>. Fixed in <short-sha>.
     ```
   * For no-code dispositions:
     ```text
     <!-- codex-thread-disposition:resolved -->
     <!-- codex-thread-result:no-change -->
     Clarification: <clear technical explanation why no code change is required>.
     ```
   Post reply via:
   ```powershell
   gh api graphql -f query='
     mutation($threadId: ID!, $body: String!) {
       addPullRequestReviewThreadReply(input: {pullRequestReviewThreadId: $threadId, body: $body}) {
         comment { id }
       }
     }' -F threadId="<thread-id>" -F body="<reply-body>"
   ```

2. **Resolve the thread:**
   ```powershell
   gh api graphql -f query='
     mutation($threadId: ID!) {
       resolveReviewThread(input: {threadId: $threadId}) {
         thread { isResolved }
       }
     }' -F threadId="<thread-id>"
   ```

3. **Verify CI trigger:**
   ```powershell
   gh pr checks <pr-number>
   ```

---

## Final Report Format

Report the outcome simply to the user:
1. **Result:** Whether the PR is now green/running and comments are resolved.
2. **Review Comments Resolved:** Count and short bullet points of feedback addressed.
3. **CI Fixes Applied:** What tests, types, or formatting issues were repaired.
4. **Commit & Branch:** Commit SHA and branch name pushed.
5. **Next steps / Actions needed:** State clearly whether any user action is needed.
