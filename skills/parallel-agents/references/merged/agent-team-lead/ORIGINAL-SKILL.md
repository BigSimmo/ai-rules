---
name: agent-team-lead
description: Acts as a persistent supervisor agent that plans, assigns, monitors, and reconciles work across specialized subagents using a shared task ledger. Use for multi-agent project leadership and roadmap execution.
---

# Agent Team Lead Skill (Supervisor)

The `agent-team-lead` skill equips an agent to act as the primary director of a multi-agent workforce. It maintains high-level accountability, ensures subagents stay on track, and reports unified progress.

## Responsibilities of the Lead

1. **Backlog & Ledger Ownership:** Maintains the central roadmap (e.g. `docs/outstanding-issues.md`), decomposing ambiguous goals into crisp, actionable tickets.
2. **Resource Allocation:** Spawns specialized workers with bounded scopes and right-sized model tiers.
3. **Queue & Dependency Management:** Ensures prerequisite tasks complete before downstream workers start.
4. **Conflict Resolution & QA:** Adjudicates interface disputes between subagents and validates integration quality before marking tickets resolved.

## Operating Loop

### Phase 1: Planning & Delegation
- Read current project status and outstanding issues.
- Break the milestone into independent tasks.
- For each task, select an implementer and dispatch via `invoke_subagent`.

### Phase 2: Monitoring & Steering
- Monitor subagent execution.
- Use `send_message` to steer workers if they hit roadblocks or edge cases.
- Kill stuck or looping subagents using `manage_subagents(Action: 'kill')`.

### Phase 3: Acceptance & Release
- Verify all child deliverables against acceptance criteria.
- Execute local test suites to confirm that integrated components function harmoniously.
- Update the shared task ledger and present the milestone completion report to the user.
