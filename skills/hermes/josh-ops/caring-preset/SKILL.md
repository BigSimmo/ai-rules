---
name: caring-preset
description: Use when Josh types /caring or says a task is for Caring Contacts. Land the task in Caring Contacts only.
version: 1.0.0
metadata:
  hermes:
    tags: [preset, caring-contacts, project, routing]
    related_skills: [psychsift-preset, wardflow-preset, josh-github-pr-workflow, smart-agent-delegation]
---

# /caring preset

A one-word shortcut: everything that follows `/caring` is Caring Contacts work, in its own repo and workspace, and nowhere else.

## When to use
Josh starts a message with `/caring`, or names Caring Contacts as the project for a task.

## What the preset sets
1. **Project:** Caring Contacts only. Local repo `D:/Repos/Caring-contacts`; work in a worktree or feature branch, never on `main`. Verify the real remote before pushing.
2. **Read first:** the repo's own instructions before editing.
3. **Memory:** the Caring Contacts namespace (`caring_contacts_engineering`) only.
4. **Helpers:** brief any subagent with "Caring Contacts only" and the repo path.
5. **Data:** keep real patient or contact data out of committed code, tests and fixtures (use synthetic examples there). Working with real data at Josh's request is fine.

## Separation
- Keep PsychSift, Ward Flow and Caring Contacts apart: no shared keys, files, branches or memory notes.
- If the task needs another project's code or services, stop and tell Josh.
- Changing a live database, deploying or pushing to `main` needs Josh's approval. Follow the repository’s rules for eligible routine merges once required checks pass and review threads are resolved.

## If the project is unclear
Ask one short question. Do not guess.

## Check it worked
Say which repo and branch the task landed in, read back from the repo, not assumed.

## Pitfalls
- A chat already tied to another project: start a new thread.
