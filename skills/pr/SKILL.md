---
name: pr
description: "Triage, fix CI/conflicts, resolve threads, and land PRs (/pr)."
metadata:
  owner: ai-rules
  agents-extra: "openclaw-cloud"
  version: "1.1.2"
  last-verified: "2027-01-01 claude: paid Cloud Run needs the cost and Josh's yes for that run"
---

# /pr — Autonomous GitHub PR Autopilot

Canonical PR sweep, diagnosis, repair, thread resolution, and landing skill across Josh's active `BigSimmo/*` repositories.

## Modes
- `/pr` — Multi-repo sweep: run `pr-engine sweep --json` (group Dependabot with `pr-engine dependabot-batch <owner/repo>`). Report ranked summary (`failing-ci`, `merge-conflict`, `unresolved-threads`, `behind-main`, `owner-gate`, `ready-to-merge`).
- `/pr <repo> <num>` — Resolve routine PRs autonomously within the repository rules. For PsychSift, never change auto-merge.
  1. `pr-engine diagnose <owner/repo> <num> --json`
  2. `pr-engine workspace <owner/repo> <num>` (never touch dirty working clones; untrusted cross-repo forks stay quarantined)
  3. Fix failing CI or `pr-engine rerun-flakes <owner/repo> <num> --wait` (offload heavy builds/tests via `pr-engine cloud-run <owner/repo> <num> --cmd "<cmd>"`; this is paid Google Cloud, locked off by default, so give him the estimated cost and get his express yes in his current chat for that run, as in `cloud-coder`)
  4. `pr-engine sync-conflict <owner/repo> <num>` (merges `origin/<base>` — never force-push; resolve any conflicts, ensure zero `<<<<<<<` markers, commit with `--commit`, push)
  5. Fix review comments, then reply-first and resolve-second via `pr-engine resolve-threads <owner/repo> <num> --plan <json>` (`[fixed] <what> (<sha>)` or `[addressed] <why>`)
  6. Verify CI, local checks and review threads. For eligible repositories other than PsychSift, run `pr-engine land <owner/repo> <num> --auto --cleanup`. For PsychSift, leave auto-merge untouched and follow its manual merge rules.
- `/pr fix <repo> <num>` — Targeted CI + merge-conflict repair (`diagnose` -> `workspace` -> fix / `rerun-flakes` / `sync-conflict` -> push).
- `/pr resolve <repo> <num>` — Targeted review-thread fix + atomic `pr-engine resolve-threads`.
- `/pr land <repo> <num>` — For PsychSift, leave auto-merge untouched and follow its manual merge rules. For other eligible PRs, run `pr-engine land <owner/repo> <num> --auto --cleanup`.

## 3-Tier Runtime Ladder (Any Agent)
1. **Cloud Shell** (Hermes Cloud, OpenClaw Cloud, Codex Cloud): run `/opt/data/bin/pr-engine` directly against `/opt/data/pr-mirrors/` and `/opt/data/pr-worktrees/` (`pr-engine cloud-run` for heavy builds only with Josh's express yes for that run). Zero PC required.
2. **Local Shell** (Antigravity, Claude Code, Codex, Gemini CLI, Grok CLI, Hermes Local, OpenClaw Local, Cursor): run `pr-engine` natively in isolated `pr-<repo>-<num>` worktrees via `pr-engine workspace`.
3. **Chat / MCP-Only Cloud Agents** (Grok Bot, Claude Web/iOS, Dot, Notion AI): use GitHub MCP / Composio directly for PR triage, single-file edits, thread reply+resolve, CI reruns, and merges; dispatch multi-file or conflict repairs 1-hop to Hermes Cloud.

## Fix Loops & Deduplication
- **Smart 3-cycle fix loop:** Run at most 3 diagnose -> fix -> push cycles per PR, including automated Codex or Antigravity review-fix loops. Stop immediately and report if the **identical error signature repeats twice**.
- **Dependabot batch dedup:** Run `pr-engine dependabot-batch <owner/repo>` to group open Dependabot PRs by shared failing check/error signature; diagnose/fix once and rerun siblings.
- **No direct checkout in primary clones:** Always work in `pr-engine workspace` (or cloud mirror worktree). Never check out PRs inside primary `Repos` clones.

## Authority and safety
- Follow the [Agent contract](https://github.com/BigSimmo/ai-rules/blob/main/AGENT-CONTRACT.md#rules) for independent reviews (none by default, two at most, plus whatever line the repository's merge gate asks for), merge and deployment authority. Use the ordinary PR path when the selected helper still enforces an older gate. Preserve repository requirements and the PsychSift auto-merge restriction.
- **Hard lines:** Never push directly to `main`, never force-push, never leak secrets or PHI, and never run untrusted cross-repo fork code unless explicitly inspecting read-only (`--allow-fork-read-only`).

## Opening a PR (when creating new PRs)
Use `--repo github.com/OWNER/REPO` with concise **Summary**, **Evidence** (before/after checks), and **Merge Danger** (door + blast radius) sections, keeping repo-specific PR template headers intact when required.

Write PR Markdown directly to a UTF-8 file without a byte-order mark. Use an editor, a single-quoted PowerShell here-string, or a Bash here-document with a quoted delimiter to preserve backticks and backslashes. Use spaces for indentation and spell literal escapes such as `\t` in code spans.

From the ai-rules checkout, run `python tools/pr_body.py <body-file>` on that file. If it reports an error, fix the text from its original source and check again. Pass the checked file with `--body-file` to `gh pr create` or `gh pr edit`, or read its text directly into the PR API body field when using MCP. With file access unavailable, inspect the body for control characters and pass the original Markdown as structured text.
