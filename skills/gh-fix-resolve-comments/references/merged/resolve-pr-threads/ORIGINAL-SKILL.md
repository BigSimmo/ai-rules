---
name: resolve-pr-threads
description: >-
  Review, triage, fix, and resolve pull request review comments and threads (from CodeRabbit, Codex, or human reviewers) on GitHub PRs. Follows the repository reply-first, resolve-second protocol with structured outcome tags.
---

# Resolve PR Threads

Automates the review, fix, and resolution workflow for GitHub Pull Request review comments and threads.

## Preconditions & Authority

1. **Verify Repository & Target Branch:** Confirm the local checkout, PR number, and remote branch match the intended repository (e.g. `BigSimmo/Ward-Flow`).
2. **Authority Boundary:** Pushing commits to remote PR branches, posting PR comments, and resolving threads touch live external GitHub services. Ensure explicit user confirmation or active PR-fixing authority before executing live mutations.

## Workflow

### 1. Inventory Active Review Threads
Fetch unresolved review threads and line comments for the target PR:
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
            comments(first: 10) {
              nodes {
                id
                author { login }
                body
                createdAt
              }
            }
          }
        }
      }
    }
  }' -F owner=":owner" -F repo=":repo" -F pr=:pr_number
```
Filter for `isResolved == false` and focus on active (non-outdated) threads.

### 2. Triage & Diagnose
For each unresolved comment:
* **Locate the Code:** Inspect the exact file and line cited in the comment.
* **Assess Validity:**
  * **Defect / Actionable Fix:** Real bug, missing test, fragile type, accessibility gap, or style violation.
  * **False Positive / Intentional Design:** The reviewer misunderstood context, or the existing pattern is deliberately chosen.
  * **Needs Input / Trade-off:** Requires clinical, architectural, or user direction.

### 3. Implement the Scoped Fix Locally
* Keep changes minimal and strictly targeted to the finding.
* Verify with the smallest deterministic check (focused test, typecheck, or lint):
  ```powershell
  npm test -- path/to/test.test.ts
  ```
* Do not expand into unrelated files or opportunistic refactoring.

### 4. Commit and Push
* Stage only the modified files:
  ```powershell
  git add <explicit-file-paths>
  git commit -m "fix(<scope>): address review feedback on <issue>"
  ```
* Push the commit to the PR branch:
  ```powershell
  git push origin <branch>
  ```
* Record the pushed 40-character commit SHA (`git rev-parse HEAD`).

### 5. Reply First, Resolve Second
Following the repository review protocol:
1. **Reply to the Thread:**
   * For code fixes, include a concise explanation of the remedy, the commit reference, and the machine-readable tags:
     ```text
     <!-- codex-thread-disposition:resolved -->
     <!-- codex-thread-result:fixed-head:<40-char-commit-sha> -->
     Addressed: <brief explanation of change>. Fixed in <short-sha>.
     ```
   * For no-code dispositions (false positive, intentional design, or already handled):
     ```text
     <!-- codex-thread-disposition:resolved -->
     <!-- codex-thread-result:no-change -->
     Clarification: <clear technical rationale explaining why no code change was needed>.
     ```
   * Post via GitHub CLI or MCP:
     ```powershell
     gh api graphql -f query='
       mutation($threadId: ID!, $body: String!) {
         addPullRequestReviewThreadReply(input: {pullRequestReviewThreadId: $threadId, body: $body}) {
           comment { id }
         }
       }' -F threadId="<thread-id>" -F body="<reply-body>"
     ```
2. **Resolve the Thread:**
   * After the reply is successfully posted (and fix is pushed), mark the thread as resolved:
     ```powershell
     gh api graphql -f query='
       mutation($threadId: ID!) {
         resolveReviewThread(input: {threadId: $threadId}) {
           thread { isResolved }
         }
       }' -F threadId="<thread-id>"
     ```

### 6. Verify PR Check Status
* Once all threads are addressed, verify that CI runs have started on the new head SHA:
  ```powershell
  gh pr checks <pr_number>
  ```
* Report a clean summary of:
  * Threads resolved with fixes (and their commit SHAs).
  * Threads resolved with explanation (no code change).
  * Threads left open (if pending user direction).
  * Current CI status.
