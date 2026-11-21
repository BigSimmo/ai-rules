---
name: parallel-dispatch
description: Implements a high-throughput MapReduce fan-out and fan-in workflow across large collections of files, queries, or validation checks. Use for batch audits, large-scale migrations, and multi-file evaluations.
---

# Parallel Dispatch Skill (MapReduce Fan-Out / Fan-In)

The `parallel-dispatch` skill shards a large list of uniform items across multiple worker subagents, processes them in parallel, and merges their outputs into a single consolidated deliverable.

## Workflow Pipeline

```
[Large Batch / File List] 
         |
    (Shard into Batches)
         |
    +----+----+----+
    |    |    |    |
    v    v    v    v
 [Worker Subagents 1..N] (Parallel Execution)
    |    |    |    |
    +----+----+----+
         |
    (Fan-In Collection)
         |
         v
 [Consolidated Report]
```

## Execution Protocol

### Step 1: Sharding & Batch Sizing
- Group targets (files, endpoints, tests) into balanced chunks.
- Optimal batch size: 3–5 items per worker to balance briefing overhead against concurrency gains.

### Step 2: Parallel Dispatch
- Dispatch workers concurrently with `invoke_subagent`.
- Use `Model: 'flash'` for straightforward static checks, lint inspections, or documentation summaries to minimize latency and token spend.
- Provide a standardized output template so worker responses can be parsed deterministically.

### Step 3: Fan-In Aggregation & Synthesis
- Collect returned data structures from each worker.
- Eliminate duplicate observations across chunks.
- Sort by severity or component and output a unified, human-readable summary.
