---
name: swarm-orchestration
description: Coordinates dynamic multi-agent swarms using hierarchical, mesh, or adaptive topologies. Use for complex, multi-stage workflows requiring inter-agent communication, runtime delegation, and adaptive task redistribution.
---

# Swarm Orchestration Skill

The `swarm-orchestration` skill manages self-coordinating clusters of specialized agents. It defines how agents discover tasks, communicate over message channels, pass execution tokens, and handle node failures.

## Swarm Topologies

1. **Hierarchical (Supervisor/Workers):** A root supervisor assigns tasks to specialist leaf agents and collects results. Best for engineering, verification, and code generation.
2. **Mesh (Collaborative Peers):** Agents send messages to each other directly to exchange context and negotiate interfaces. Best for open-ended research and cross-functional design.
3. **Adaptive Pipeline:** Agents trigger downstream agents sequentially based on output conditions (e.g., Ingest -> Extract -> Validate -> Alert).

## Swarm Lifecycle & Coordination

### 1. Swarm Definition
- Define worker agent types using `define_subagent` if custom system instructions or restricted toolsets are needed.
- Restrict write capabilities for observational or research nodes to eliminate accidental mutations.

### 2. Message Bus & Event Handling
- Use `send_message` to pass messages between agent conversation IDs.
- Structure inter-agent communication in clear JSON envelopes:
  ```json
  {
    "sender": "researcher-agent-id",
    "status": "COMPLETED",
    "artifacts": ["docs/analysis.md"],
    "next_action": "REQUIRES_IMPLEMENTATION"
  }
  ```
- Use `schedule` with `TimerCondition: 'any'` or specific subagent IDs if an idle timeout or heartbeat check is needed.

### 3. Fault Tolerance & Deadlock Avoidance
- **Fail-Closed:** If an agent encounters a fatal error or hangs, the orchestrator terminates the rogue agent using `manage_subagents(Action: 'kill')` and re-assigns the sub-task.
- **Max Hop Limit:** Cap inter-agent message exchanges (recommended limit: 5 hops) to prevent infinite loops.
- **Single Source of Truth:** Keep all authoritative state in the project repository or ledger, not solely in volatile agent memory.
