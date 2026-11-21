---
name: teamwork-preview
description: Launches and organizes an autonomous team of collaborating specialized subagents across a shared project. Use when tackling broad, multi-domain features or large-scale project improvements that benefit from role-based teamwork.
---

# Teamwork Preview Skill

The `teamwork-preview` skill organizes and coordinates a team of autonomous subagents to collaborate on large-scale tasks. It establishes a central supervisor that assigns workstreams, shares progress, and integrates results.

## When to Use
- Broad multi-domain features (e.g., front-end UI, backend API, database schema, and test suite).
- Project-wide audits across security, performance, accessibility, and documentation.
- Large migrations where tasks can be split across distinct modules.

## Coordination Architecture

```
                 +-----------------------+
                 | Team Lead (Supervisor)|
                 +-----------+-----------+
                             |
         +-------------------+-------------------+
         |                   |                   |
+--------v-------+  +--------v-------+  +--------v-------+
| UI Specialist  |  | API / Database |  | QA / Verifier  |
| (Worktree A)   |  | (Worktree B)   |  | (Read-Only)    |
+----------------+  +----------------+  +----------------+
```

## Team Workflow

### 1. Team Assembly & Role Definition
Identify the necessary expert roles and spawn them with `invoke_subagent`:
1. **Architect / Lead:** Breaks down the high-level roadmap into distinct work tickets.
2. **Specialist Workers:** Assigned specific ownership over non-overlapping directories or tasks.
   - Set `Workspace: 'branch'` for workers making independent code changes to prevent file locking and merge conflicts.
   - Set `Model: 'flash'` for fast reconnaissance, linting, or documentation.
   - Set `Model: 'pro'` or `'inherit'` for architectural or complex logic changes.

### 2. Task Delegation & Shared State
- Maintain a single shared task ledger (e.g., `docs/outstanding-issues.md` or a central checklist).
- Dispatch tasks using clear acceptance criteria: what file to touch, what test must pass, and what evidence to return.
- Communicate with running subagents via `send_message` to provide course corrections or hand off completed dependencies.

### 3. Integration & Team Delivery
- As subagents complete their assignments, review their changes against team standards.
- Merge isolated branches sequentially to ensure no interface breakages.
- Run comprehensive repository gates and provide the final executive summary.
