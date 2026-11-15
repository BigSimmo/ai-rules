---
name: ci-diagnose
description: Use when a GitHub pull request has failing checks. Diagnose with the gh tool, read-only until Josh approves a fix.
version: 1.0.0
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
1. Confirm the repo and PR: `gh pr view <n> --repo <owner/repo>`. Check the real remote first.
2. List checks: `gh pr checks <n> --repo <owner/repo>`. Note which fail and which pass.
3. Read the failed run's log: `gh run view <run-id> --log-failed`. Find the first real error, not the cascade after it.
4. Compare with the last green run on the base branch (`gh run list --branch <base>`) to see what changed.
5. Say whether the cause is the code change, a flaky test, a missing secret or setting, or an outside service. Say what you could not tell.

## Report (short)
- Which check failed, in one sentence.
- Evidence: one or two log lines (no secrets).
- Likely cause and confidence.
- The proposed fix, as a plan. Do not apply it.

## Stop here until Josh approves
- No edits, pushes, re-runs or label changes before his yes. After he approves, the fix goes on a feature branch through `josh-github-pr-workflow`; never push to `main`, never merge with checks failing.
- External CI providers (not GitHub Actions) are out of scope: report only the details link.
- Secrets, patient data: never copy log lines that contain them.

## Check it worked
A deliberately failing check is diagnosed correctly, with the right log line quoted and nothing changed in the repo.

## Pitfalls
- Re-running a job can hide a flaky failure; read the log first.
- A local pass is not hosted CI.
