---
name: using-git-worktrees
description: Use when starting feature work that needs isolation from current workspace or before executing implementation plans - ensures an isolated workspace exists via native tools or git worktree fallback
---

# Using Git Worktrees

## Overview

Ensure work happens in an isolated workspace. Prefer your platform's native worktree tools. Fall back to manual git worktrees only when no native tool is available.

**Core principle:** Detect existing isolation first. Then use native tools. Then fall back to git. Never fight the harness.

**Announce at start:** "I'm using the using-git-worktrees skill to set up an isolated workspace."

## Step 0: Detect Existing Isolation

**Before creating anything, check if you are already in an isolated workspace.**

```bash
GIT_DIR=$(cd "$(git rev-parse --git-dir)" 2>/dev/null && pwd -P)
GIT_COMMON=$(cd "$(git rev-parse --git-common-dir)" 2>/dev/null && pwd -P)
BRANCH=$(git branch --show-current)
```

**Submodule guard:** `GIT_DIR != GIT_COMMON` is also true inside git submodules. Before concluding "already in a worktree," verify you are not in a submodule:

```bash
# If this returns a path, you're in a submodule, not a worktree — treat as normal repo
git rev-parse --show-superproject-working-tree 2>/dev/null
```

**If `GIT_DIR != GIT_COMMON` (and not a submodule):** You are already in a linked worktree. Skip to Step 2 (Project Setup). Do NOT create another worktree.

Report with branch state:
- On a branch: "Already in isolated workspace at `<path>` on branch `<name>`."
- Detached HEAD: "Already in isolated workspace at `<path>` (detached HEAD, externally managed). Follow host/project branch rules before dependent writes or publication."

**If `GIT_DIR == GIT_COMMON` (or in a submodule):** You are in a normal repo checkout.

Use the project setup and the user's declared preference. Ordinary task-owned isolation is included in an authorised coding task; ask only if placement or exposure involves a consequential unresolved choice. Mandatory project isolation is not optional.

Honor any existing declared preference without asking. If the user declines optional isolation, work in place only when the project permits it. Mandatory isolation remains a blocker for dependent writes.

## Step 1: Create Isolated Workspace

**You have two mechanisms. Try them in this order.**

### 1a. Native Worktree Tools (preferred)

The current task or project requires or authorises an isolated workspace. Do you already have a way to create a worktree? It might be a tool with a name like `EnterWorktree`, `WorktreeCreate`, a `/worktree` command, or a `--worktree` flag. If you do, use it and skip to Step 2.

Native tools handle directory placement, branch creation, and cleanup automatically. Using `git worktree add` when you have a native tool creates phantom state your harness can't see or manage.

Only proceed to Step 1b if you have no native worktree tool available.

### 1b. Git Worktree Fallback

**Only use this if Step 1a does not apply** — you have no native worktree tool available. Create a worktree manually using git.

#### Directory Selection

Follow this priority order. Explicit user preference always beats observed filesystem state.

1. **Check your instructions for a declared worktree directory preference.** If the user has already specified one, use it without asking.

2. **Check for an existing project-local worktree directory:**
   ```bash
   ls -d .worktrees 2>/dev/null     # Preferred (hidden)
   ls -d worktrees 2>/dev/null      # Alternative
   ```
   If found, use it. If both exist, `.worktrees` wins.

3. **If there is no other guidance available**, default to `.worktrees/` at the project root.

#### Safety Verification (project-local directories only)

**MUST verify the exact selected project-local directory is ignored before creating worktree (set LOCATION to that directory):**

```bash
git check-ignore -q -- "$LOCATION" 2>/dev/null
```

**If NOT ignored:** Use an already authorised location outside the checkout, or make a task-scoped ignore change only when authorised. Do not create a compulsory commit or edit shared configuration to bypass a blocker.

**Why critical:** Prevents accidentally committing worktree contents to repository.

#### Create the Worktree

```bash
# Determine path based on chosen location
path="$LOCATION/$BRANCH_NAME"

git worktree add "$path" -b "$BRANCH_NAME"
cd "$path"
```

**Denied isolation:** If required isolation cannot be created or verified, preserve the current checkout and continue only independent read-only work. Use an already authorised isolated location if available; report the precise blocker for dependent writes. Do not fall back to edits, setup or tests that mutate the original checkout.

## Step 2: Project Setup

Read the owning project's setup instructions and inspect commands before executing them. Reuse installed dependencies and an existing authorised isolated checkout where valid. Dependency installation, downloads, lifecycle scripts and builds may mutate files or contact providers; execute only necessary commands within the current task, provider and spending authority. Never run an automatic package install merely because a manifest exists.

## Step 3: Verify Clean Baseline

Choose the smallest relevant baseline check plus required project gates. Reuse traceable valid evidence when its relevant inputs match. Inspect commands for mutation, network/provider and cost before running:

```bash
# Use project-appropriate command
npm test / cargo test / pytest / go test ./...
```

**If checks fail:** Identify the pre-existing failure and its effect on this task. Continue independent authorised work; ask only if a consequential decision blocks dependent work.

**If required checks pass:** Report ready for the requested local stage, with exact evidence scope. An unavailable mandatory check remains blocked.

### Report

```
Worktree ready at <full-path>
Tests passing (<N> tests, 0 failures)
Ready to implement <feature-name>
```

## Quick Reference

| Situation | Action |
|-----------|--------|
| Already in linked worktree | Skip creation (Step 0) |
| In a submodule | Treat as normal repo (Step 0 guard) |
| Native worktree tool available | Use it (Step 1a) |
| No native tool | Git worktree fallback (Step 1b) |
| `.worktrees/` exists | Use it (verify ignored) |
| `worktrees/` exists | Use it (verify ignored) |
| Both exist | Use `.worktrees/` |
| Neither exists | Check instruction file, then default `.worktrees/` |
| Directory not ignored | Use an authorised external location or scoped ignore change; no compulsory commit |
| Permission error on create | Preserve checkout; block dependent writes when isolation is required |
| Tests fail during baseline | Report scope; continue independent work |
| Setup needed | Inspect project commands and authority; no automatic install |

## Common Rationalizations

| Excuse | Reality |
|--------|---------|
| "I'm obviously not in a worktree — no need to check" | Run Step 0. Harness-created isolation and submodules both fool eyeballing; the detection commands settle it. |
| "`git worktree add` is quicker than hunting for a native tool" | A native tool (e.g. `EnterWorktree`) owns placement, branching, and cleanup. Bypassing it is the #1 mistake — it creates phantom state your harness can't see or manage. |
| "The worktree directory is surely ignored already" | Run `git check-ignore`. An unignored worktree directory commits the whole tree into the repo. |
| "Any directory name works" | Explicit instructions beat an existing project-local directory, which beats the `.worktrees/` default. |
| "The workspace is fresh — baseline tests can wait" | A dirty baseline makes every later failure ambiguous. Use valid focused baseline evidence; ask only if a consequential failure blocks dependent work. |

## Merged skills (18 Oct 2026)

These former skills were folded into this one. Their full original instructions, scripts and references are kept under `references/merged/<name>/`; open the one that fits the task.

- `newtask`: Bootstrap a fresh git worktree off origin/main at the start of a task — avoids stale-base, cold-worktree, and reserved-port traps. Full original: `references/merged/newtask/ORIGINAL-SKILL.md`.
