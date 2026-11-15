---
name: ci-diagnose
description: Use when a GitHub pull request has failing checks. Diagnose with the gh tool, read-only until Josh approves a fix.
version: 1.1.0
metadata:
  hermes:
    tags: [github, ci, checks, diagnosis, gh]
    related_skills: [josh-github-pr-workflow, github-pr-workflow, unblock-pull-request, systematic-debugging]
---

# CI diagnose

Find out why a check is failing and say so in plain English. This skill only reads; fixing waits for Josh.

## When to use
A PR shows red checks, an alert reports a failed run, or Josh asks "why is CI failing?".

## Steps (all read-only, on the PC with `gh`)
1. Require an explicit repo and PR (or commit). Confirm the target and its current head: `gh pr view <n> -R <owner/repo> --json number,headRefOid,url,state`. Check the real remote first, and that `gh auth status` works (status only, never print tokens).
2. List checks: `gh pr checks <n> --repo <owner/repo>`. Note which fail and which pass.
3. Find the exact run from the check's link: accept only a github.com Actions URL for that repo and a numeric run ID. Check with `gh run view <run-id> -R <owner/repo> --json headSha,status,conclusion,jobs` that `headSha` equals the PR head and that it is the latest attempt; otherwise stop and refresh the target.
   - Tell the states apart: pending (`gh pr checks` exits 8), cancelled and skipped are not failures. Pending means wait and report, without endless polling.
   - Read only the failing job: `gh run view <run-id> -R <owner/repo> --job <job-id> --log-failed`, into a bounded, sanitized working file, never streamed raw into chat. Find the first real error, not the cascade after it.
   - No failed log (expired, no permission) or a check that is not GitHub Actions: say what is missing; give only a source-based hypothesis, clearly marked unconfirmed.
4. Compare with the last green run on the base branch (`gh run list --branch <base>`) to see what changed.
5. Say whether the cause is the code change, a flaky test, a missing secret or setting, or an outside service. Say what you could not tell.

## Report (short)
- Which check failed, in one sentence.
- Evidence: one or two log lines (no secrets).
- Likely cause and confidence.
- The proposed fix, as a plan. Do not apply it.

## Stop here until Josh approves
- No edits, pushes, merges, re-runs, cancels, branch-protection or label changes before his yes. A request to diagnose never counts as a request to re-run. After he approves, the fix goes on a feature branch through `josh-github-pr-workflow`; never push to `main`, never merge with checks failing.
- External CI providers (not GitHub Actions) are out of scope: report only the details link.
- Secrets, patient data: never copy log lines that contain them.

## Check it worked
A deliberately failing check is diagnosed correctly, with the right log line quoted and nothing changed in the repo.

## Pitfalls
- Re-running a job can hide a flaky failure; read the log first.
- A local pass is not hosted CI.
