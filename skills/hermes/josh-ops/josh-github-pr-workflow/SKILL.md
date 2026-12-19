---
name: josh-github-pr-workflow
description: "Cloud-native and local GitHub PR workflow using pr-engine and /pr."
version: 3.0.0
metadata:
  hermes:
    tags: [github, pull-requests, josh-ops, pr-engine]
    related_skills: [pr, github-pr-workflow, ci-diagnose]
---

# Josh GitHub PR Workflow

Run GitHub PR operations natively from **Hermes Cloud** (`/opt/data/bin/pr-engine`, `/opt/data/pr-mirrors/`, `/opt/data/pr-worktrees/`) or locally via `pr-engine` and the canonical **`pr`** skill (`/pr`). Zero PC dependency is required.

Active repos: `BigSimmo/ai-rules`, `BigSimmo/PsychSift`, `BigSimmo/Ward-Flow`, `BigSimmo/caring-contacts`, `BigSimmo/Communication`, `BigSimmo/Medications`, `BigSimmo/cloudflare-edge-hub`, `BigSimmo/hermes-agent`, `BigSimmo/agent-estate`.

1. Read the repository's current instructions first and keep products separate (never mix PsychSift, Ward Flow, or Caring Contacts; never send PHI or secrets).
2. Use `pr-engine` in an isolated PR worktree (`pr-engine workspace <owner/repo> <num>`): fix CI / `pr-engine rerun-flakes`, merge `origin/<base>` via `pr-engine sync-conflict` (never force-push, never push directly to `main`), and offload heavy builds via `pr-engine cloud-run`.
3. Reply with verified fix/rationale before resolving review threads (`pr-engine resolve-threads <owner/repo> <num> --plan <json>`).
4. **Landing.** Use the [Agent contract](../../../../AGENT-CONTRACT.md#rules) for exact-head review, merges and deployment. Keep the PsychSift auto-merge restriction.
5. Notification changes: boolean fields must use `-F` (not `-f`) in `gh`, and read back state.
