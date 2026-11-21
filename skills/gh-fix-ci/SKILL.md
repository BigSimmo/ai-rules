---
name: "gh-fix-ci"
description: "Use when a user asks to debug or fix failing GitHub PR checks that run in GitHub Actions; use `gh` to inspect checks and logs, summarize failure context, diagnose and repair within the user-authorized task, and verify the result. External provider diagnostics may use already-authorized supported read-only tools; otherwise report the details URL and capability gap."
---


# GitHub PR checks: diagnose, repair and verify

## Overview

Use supported GitHub tools or gh to inspect the scoped PR head and failing checks, diagnose from logs/source, make authorized local repairs and run focused plus required verification. A request to fix CI authorizes routine in-scope reversible repair; do not request a second plan approval. Diagnosis-only tasks stop at diagnosis. Publication follows the requested finish stage and current spending/exposure bound; merge/deploy, credentials, permissions and mandatory confirmations retain their separate boundaries.

Use an existing authorized connected tool or GitHub CLI session. Check authentication metadata without printing tokens. Missing authentication or scopes require the supported user connection flow; do not create credentials or expand grants.

## Inputs

- `repo`: path inside the repo (default `.`)
- `pr`: PR number or URL (optional; defaults to current branch PR)
- `gh` authentication for the repo host

## Quick start

- `python "<path-to-skill>/scripts/inspect_pr_checks.py" --repo "." --pr "<number-or-url>"`
- Add `--json` if you want machine-friendly output for summarization.

## Workflow

1. Verify gh authentication.
   - Run `gh auth status` in the repo.
   - If unauthenticated, ask the user to run `gh auth login` (ensuring repo + workflow scopes) before proceeding.
2. Resolve the PR.
   - Prefer the current branch PR: `gh pr view --json number,url`.
   - If the user provides a PR number or URL, use that directly. Verify the repository, branch and current remote head; keep every GitHub command explicitly targeted where required.
3. Inspect failing checks (GitHub Actions only).
   - Preferred: run the bundled script (handles gh field drift and job-log fallbacks):
     - `python "<path-to-skill>/scripts/inspect_pr_checks.py" --repo "." --pr "<number-or-url>"`
     - Add `--json` for machine-friendly output.
   - Manual fallback:
     - `gh pr checks <pr> --json name,state,bucket,link,startedAt,completedAt,workflow`
       - If a field is rejected, rerun with the available fields reported by `gh`.
     - For each failing check, extract the run id from `detailsUrl` and run:
       - `gh run view <run_id> --json name,workflowName,conclusion,status,url,event,headBranch,headSha`
       - `gh run view <run_id> --log`
     - If the run log says it is still in progress, fetch job logs directly:
       - `gh api "/repos/<owner>/<repo>/actions/jobs/<job_id>/logs" > "<path>"`
4. Scope non-GitHub Actions checks.
   - If `detailsUrl` is not a GitHub Actions run, label it as external and keep its run/log identifiers separate from GitHub Actions identifiers.
   - Use existing authorized supported read-only diagnostics for an external provider when available. Otherwise report its details URL and the missing capability. Do not install tools, request new access or trigger runs to fill the gap.
5. Summarize failures for the user.
   - Provide the failing check name, run URL (if any), and a concise log snippet.
   - Call out missing logs explicitly.
6. Group and repair confirmed causes.
   - Use a concise plan only when it helps. Preserve ownership and unrelated work; batch related findings and assess bot feedback against source. Ask only for an actual missing decision or changed consequence.
7. Verify the requested stage.
   - Run focused checks plus required gates, preserving valid evidence for unchanged inputs. Inspect provider effects and apply the existing bounded-task spending rule before chargeable work; do not weaken checks to get green.
8. Complete and report.
   - If publication is authorized, verify the exact repository/branch, push the owned batch and read back its remote head and check state. Otherwise deliver the local repair. Distinguish failed, pending, skipped and passing evidence; keep merge/deployment separate.

## Bundled Resources

### scripts/inspect_pr_checks.py

Fetch failing PR checks, pull GitHub Actions logs, and extract a failure snippet. Exits non-zero when failures remain so it can be used in automation.

Usage examples:
- `python "<path-to-skill>/scripts/inspect_pr_checks.py" --repo "." --pr "123"`
- `python "<path-to-skill>/scripts/inspect_pr_checks.py" --repo "." --pr "https://github.com/org/repo/pull/123" --json`
- `python "<path-to-skill>/scripts/inspect_pr_checks.py" --repo "." --max-lines 200 --context 40`

## Merged skills (18 Oct 2026)

These former skills were folded into this one. Their full original instructions, scripts and references are kept under `references/merged/<name>/`; open the one that fits the task.

- `ci-review`: GitHub Actions and CI review for workflow triggers, caching, secrets, matrix coverage, required checks, artifact handling, and flaky gates. Use when reviewing CI config. Full original: `references/merged/ci-review/ORIGINAL-SKILL.md`.
- `pr-review-ci-fix`: PR review and CI triage for GitHub and GitLab using existing authorized tools. Historical procedural text does not add a second approval for already-authorized local repairs; publication, comments, spending and access retain their current boundaries. Full original: `references/merged/pr-review-ci-fix/ORIGINAL-SKILL.md`.
- `pr-unblock-swarm`: Use when authorized to address named PR conflicts, CI failures or human/bot review feedback; local-only work stops before remote changes. Full original: `references/merged/pr-unblock-swarm/ORIGINAL-SKILL.md`.
