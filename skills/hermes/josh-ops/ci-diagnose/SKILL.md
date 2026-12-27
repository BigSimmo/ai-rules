---
name: ci-diagnose
description: Use when a GitHub pull request has failing checks. Diagnose with the gh tool, read-only when only asked why; fixes on a feature branch when asked to fix.
version: 1.2.0
metadata:
  hermes:
    tags: [github, ci, checks, diagnosis, gh]
    related_skills: [josh-github-pr-workflow, github-pr-workflow, pr, systematic-debugging]
---

# CI diagnose

Find out why a check is failing and say so in plain English. The diagnosis only reads. If you were asked only why, report and stop.

## When to use
A PR shows red checks, an alert reports a failed run, or Josh asks "why is CI failing?".

## Steps (all read-only, on the PC with `gh`)
1. Require an explicit repo and PR (or commit). Confirm the target and its current head: `gh pr view <n> -R <owner/repo> --json number,headRefOid,url,state`. Check the real remote first, and that `gh auth status` works (status only, never print tokens).
2. List checks: `gh pr checks <n> --repo <owner/repo>`. Note which fail and which pass.
3. Find the exact run from the check's link: accept only a github.com Actions URL for that repo and a numeric run ID. Check with `gh run view <run-id> -R <owner/repo> --json headSha,status,conclusion,jobs` that `headSha` equals the PR head and that it is the latest attempt; otherwise stop and refresh the target.
   - Tell the states apart: pending (`gh pr checks` exits 8), cancelled and skipped are not failures. Pending means wait and report, without endless polling.
   - Read only the failing job: `gh run view <run-id> -R <owner/repo> --job <job-id> --log-failed`, into a bounded, sanitized working file, never streamed raw into chat. Find the first real error, not the cascade after it.
   - No failed log (expired, no permission) or a check that is not GitHub Actions: say what is missing; give only a source-based hypothesis, clearly marked unconfirmed.
4. Compare with the last green run on the base branch for the same workflow (`gh run list -R <owner/repo> --workflow <workflow> --branch <base> --status success --limit 1 --json headSha,url,conclusion`). If there is no matching run, say the baseline is unavailable.
5. Say whether the cause is the code change, a flaky test, a missing secret or setting, or an outside service. Say what you could not tell.

## Report (short)
- Which check failed, in one sentence.
- Evidence: one or two log lines (no secrets).
- Likely cause and confidence.
- The proposed fix, as a plan. Apply it only as below.

## Asked only why: stop here
- No edits, pushes, merges, re-runs, cancels, branch-protection or label changes. A request to diagnose never counts as a request to re-run.
- Josh asked for the fix, or the PR belongs to your own task: fix on a feature branch through `josh-github-pr-workflow` without waiting for Josh's yes. Never push to `main`, never merge with checks failing, never change labels or branch protection, never bypass a `hold` or another agent's `working:` label. Merging and review follow the [Agent contract](../../../../AGENT-CONTRACT.md#rules).
- External CI providers (not GitHub Actions) are out of scope: report only the details link.
- Secrets: never copy log lines that contain them.

## Check it worked
A deliberately failing check is diagnosed correctly, with the right log line quoted and nothing changed in the repo.

## Pitfalls
- Re-running a job can hide a flaky failure; read the log first.
- A local pass is not hosted CI.
