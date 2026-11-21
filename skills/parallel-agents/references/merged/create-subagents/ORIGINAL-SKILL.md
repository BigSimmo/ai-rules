---
name: create-subagents
description: Dynamically creates, tools, and dispatches specialized subagent personas at runtime for focused tasks. Use when standard generic subagents lack domain-specific instructions or require tailored tool permissions.
---

# Create Subagents Skill

The `create-subagents` skill defines the exact process for instantiating custom, scoped subagents tailored to ad-hoc project needs.

## How to Define and Launch Subagents

### 1. Define Persona (`define_subagent`)
Call `define_subagent` to register a new subagent type for the current session:

```json
{
  "name": "sql-optimizer",
  "description": "Postgres database tuning specialist",
  "system_prompt": "You are a senior PostgreSQL DBA. Your sole job is to review EXPLAIN ANALYZE queries, check index usage, and rewrite SQL for maximum speed. Do not edit application code.",
  "enable_write_tools": false,
  "enable_subagent_tools": false,
  "enable_mcp_tools": true
}
```

### 2. Configure Capabilities & Tool Permissions
- **Read-Only Specialists:** Set `enable_write_tools: false` for researchers, auditors, and evaluators to ensure zero accidental file mutations.
- **Workers with Side Effects:** Set `enable_write_tools: true` only when code modifications or terminal commands are explicitly required.
- **Recursive Delegation:** Keep `enable_subagent_tools: false` by default to prevent uncontrolled nested agent spawning.

### 3. Launching the Subagent (`invoke_subagent`)
Launch the custom subagent by specifying its registered `TypeName`:

```json
{
  "Subagents": [
    {
      "TypeName": "sql-optimizer",
      "Role": "Database Query Tuner",
      "Model": "flash",
      "Prompt": "Analyze the slow query in src/lib/analytics.ts and recommend the optimal composite index."
    }
  ]
}
```

### 4. Lifecycle Management
- Track subagent status using `manage_subagents(Action: 'list')`.
- Terminate completed or stuck subagents using `manage_subagents(Action: 'kill', ConversationIds: [...])`.
