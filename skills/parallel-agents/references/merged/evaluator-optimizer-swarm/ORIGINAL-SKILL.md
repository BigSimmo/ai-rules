---
name: evaluator-optimizer-swarm
description: Iterative generator-critic multi-agent loop that continually refines, tests, and hardens code or documentation until all verification criteria pass. Use for tricky algorithms, strict schema outputs, and test suite generation.
---

# Evaluator-Optimizer Swarm Skill

The `evaluator-optimizer-swarm` skill establishes a feedback loop between two specialized agents: an **Optimizer (Generator)** that drafts and refines solutions, and an **Evaluator (Critic)** that subjects those solutions to tests and edge cases.

## The Generator-Critic Loop

```
  +-----------------------------------------------------+
  |                                                     |
  v                                                     |
[Generator Subagent] ---> [Evaluator Subagent]          |
   (Drafts Fix)              (Runs Tests / Audits)      |
                                  |                     |
                                  +--> [Fails?] --------+
                                  |    (Pass Feedback)
                                  v
                             [Passes?]
                                  |
                                  v
                              [Complete]
```

## Protocol Steps

### 1. The Generator (Optimizer) Pass
The generator drafts an initial solution based on task requirements and constraints.

### 2. The Evaluator (Critic) Pass
The critic agent receives the draft and evaluates it using:
- Automated tests (`npm test`, linters, type checks).
- Boundary stress testing (empty inputs, concurrency, null states).
- Schema validation against expected output contracts.

### 3. Feedback Cycle
If the evaluator discovers failures or regressions:
- It returns a concrete, reproducible failure log to the generator.
- The generator revises the draft specifically addressing the reported defects.
- Loop repeats until all tests pass cleanly or max iterations (e.g. 3 rounds) are reached.

### 4. Final Lock-In
Once the evaluator signs off with zero defects, the orchestrator commits the validated code.
