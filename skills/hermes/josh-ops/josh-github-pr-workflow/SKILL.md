---
name: josh-github-pr-workflow
description: "Use for GitHub PR work: read, review, comment, publish via the PC."
version: 2.1.0
metadata:
  hermes:
    tags: [github, pull-requests, josh-ops]
    related_skills: [github-pr-workflow, ci-diagnose]
---

# Josh GitHub PR workflow

Do GitHub work on the PC with `pc` (host guidance: `C:/Users/joshs/AppData/Local/hermes/AGENTS.md`), in the right repo, using the PC's own `gh` and git. Do not copy tokens or use cloud GitHub credentials.

Canonical repos: `BigSimmo/PsychSift`, `BigSimmo/Ward-Flow`, Caring Contacts at `D:/Repos/Caring-contacts`, Communication at `D:/Repos/Communication`. Verify the actual remote before publishing.

1. Read the repository's current instructions first and keep products separate.
2. A PR request covers pushing a feature branch and creating or updating the PR. Pushing to `main`, merging, deploying, billing and access changes are Josh's to approve. Never force-push, or merge with required checks failing.
3. Reply with the verified fix or rationale before resolving a review thread; read the thread or PR back to confirm.
4. Run the focused local gates plus the project's mandatory checks (`gates`); a local pass is not hosted CI.
5. Notification changes: boolean fields must be real booleans (`-F` not `-f` in gh); read back the subscription state. Don't invent a replacement watcher.
6. If the PC is offline, say so and continue independent work.
