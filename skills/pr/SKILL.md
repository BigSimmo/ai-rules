---
name: pr
description: "Use when writing a PR body or triaging, fixing, and resolving PRs (/pr)."
metadata:
  credits:
    skill: show-me
    author: Dex Horthy
    organisation: Humanlayer
    url: "https://github.com/humanlayer/skills/blob/main/plugins/show-me/skills/show-me/SKILL.md"
---

Use this template for writing the PR body:

```markdown
## Summary

<diagram, diff-sketch, or tree>

## Evidence

- **Before:** <screenshot/output/failing test run>
  **After:** <screenshot/output/passing test run>

## Merge Danger

**Door:** <one-way or two-way>

<optional: description>

**Blast Radius:** <one-word description>

<optional: potential ramifications of merge>
```

## Sections

Skip all preambles and keep prose brief. Use the user's domain language from `GLOSSARY.md`.

### Summary

Pick the smallest view that makes the key point clear.

- Show logic or an algorithm as pseudocode:

```text
on(save)
  if content is unchanged
    return cached result
  write new content
  return fresh result
```

- Show runtime control flow as a call tree:

```text
submitForm
  createSession
    persistPrompt
    launchAgent
  navigateToSession
```

- Show UI structure as a component tree, including state and module boundaries that matter:

```text
<SessionPage> (apps/example/src/routes/session.tsx)
  useSessionEvents()
  <SessionToolbar>
    <RunSkillButton> (packages/ui)
```

- Show file responsibility or a broad refactor as a shallow file tree:

```text
src/
├── commands/       # parses user actions
├── sessions/       # owns session state
└── transport/      # sends API requests
```

- Show component interaction, control flow, or data flow with Mermaid:

```mermaid
sequenceDiagram
    participant User
    participant UI
    participant Daemon
    User->>UI: choose command
    UI->>Daemon: send expanded prompt
    Daemon-->>UI: stream result
```

- Use `diff` when the point is what changes and the surrounding shape already exists. Match the diff shape to the topic.

For a component change:

```diff
 <SessionPage>
   useSessionEvents()
   <SessionToolbar>
+    <RunSkillButton />
   <SessionTimeline>
+    <SkillResultCard />
```

For a file-layout change:

```diff
 src/
 ├── commands/
+│   └── show-me.ts       # expands the slash command
 ├── sessions/
-└── transport.ts
+└── transport/
+    ├── client.ts
+    └── stream.ts
```

For a call-tree or call-stack change:

```diff
 submitForm
   createSession
     persistPrompt
+    expandSkillMention
     launchAgent
-  navigateToSession
+  navigateToSession
+    subscribeToEvents
```

For a state or control-flow change:

```diff
 on(save)
-  write content
+  if content is unchanged
+    return cached result
+  write new content
+  invalidate cache
```

- Show the whole block when most of it is new, when omitted context would hide ownership or order, or when the user needs a copyable target shape:

```ts
function expandSkill(command: string): string {
  const skillName = command.slice(1);
  return `use the ${skillName} skill`;
}
```

#### Guidance

Place each visual next to the short text it supports. Keep only the calls, files, props, states, and boundaries needed to answer the user's current question or the options to resolve the current discussion point.

You may use one of these, you may use several, it is unlikely you will use all of them. Use your judgement and don't overwhelm the user.

### Evidence

Concrete evidence that the change works. Show a before and after.

Screenshots are S-tier - when the environment is set up for it and the change is visual.

Execution-based evidence is A-tier. Test results, console output. Show the exact test that now fails and passes, using pseudocode.

### Merge Danger

Describe whether it's a one-way or two-way door. You can walk back through two-way doors, but not one-way doors. A PR that is cheap to roll back is lower risk. Changes that involve destructive actions or hard-to-reverse decisions are one-way doors.

The blast radius is the potential impact or scope of the changes introduced by this PR. Consider all possibilities. Examples are layout shift, breakages for consumers, mobile responsiveness, etc.

## Publication target contract

When creating or updating pull requests via GitHub CLI (gh), always provide an explicit, literal host-qualified repository target:
--repo github.com/OWNER/REPO (or https://github.com/OWNER/REPO).
Never pass a bare OWNER/REPO selector without the github.com/ prefix; host publication hooks intercept and block unqualified selectors to prevent cross-repository publication errors.

## Merged skills (18 Oct 2026)

These former skills were folded into this one. Their full original instructions, scripts and references are kept under `references/merged/<name>/`; open the one that fits the task.

- `run-pr`: Run the automated open-PR maintenance sweep on bigsimmo/psychsift — fix failing CI on every open PR, address and resolve review threads, merge origin/main into branches with a real conflict, and push fixes. Use when the ... Full original: `references/merged/run-pr/ORIGINAL-SKILL.md`.
- `prlanded`: Verify a merged PR landed by content without orphaned late commits, record the landed entry in the review ledger, and plan cleanup only when explicitly requested. Use after a PR merges into main. Full original: `references/merged/prlanded/ORIGINAL-SKILL.md`.

# /pr — one-step PR triage and fixing (local `gh` only)

Repos: `BigSimmo/PsychSift`, `BigSimmo/Ward-Flow`, `BigSimmo/caring-contacts`, `BigSimmo/Communication`. Auth is the gh keyring (`gh auth status`). Never use `mcp_local_pc_*` tools (disabled locally).

## Modes
- `/pr` (list): one call per repo, in parallel:
  `gh pr list --repo BigSimmo/<Repo> --json number,title,author,isDraft,mergeStateStatus,reviewDecision,statusCheckRollup`
  Report a short table ranked by: failing checks, unresolved review threads, ready-to-merge. Group Dependabot PRs into one row per repo.
- `/pr <Repo> <N>` (review): follow the `pr-review` skill (bundle via `pr_prep.py`, never `gh pr checkout` in D:/Repos).
- `/pr fix <Repo> <N>` (unblock): follow `unblock-pull-request` (works in the bundle worktree, plain push to the PR branch).
- `/pr resolve <Repo> <N>`: reply first, resolve second for each unresolved `PRRT_` thread (`[fixed] <what>` or `[by-design] <why>`) via `gh api graphql` (`addPullRequestReviewThreadReply`, then `resolveReviewThread`).

## Speed rules
- Dependabot batch: diagnose ONE failing Dependabot PR (`gh run view <id> --log-failed`); if the cause is shared (e.g. secrets unavailable to Dependabot, lockfile), fix once on a branch or rerun the siblings (`gh run rerun <id> --failed`), don't re-diagnose each.
- Read `SUMMARY.md` from the bundle first; open diffs per file only when needed.
- Report plain English: verdict per PR, what you changed, CI state, what needs Josh.

## Authority
Creating/updating the PR branch is covered. Merging, pushing to `main`, force-push, or clinical sign-off: never without Josh's explicit yes.
