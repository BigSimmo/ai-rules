---
name: bug-hunter
description: Find hidden bugs, edge cases, race conditions, error-handling gaps, state inconsistencies, null/undefined hazards, boundary failures, and behavioral regressions. Use when asked to hunt bugs or review for defects.
---

# Bug Hunter

Trace realistic execution paths, invalid inputs, empty states, concurrent operations, retries, stale cache/state, network failures, permission failures, and boundary values.

Favor reproducible defects over style concerns. For each finding, explain the trigger, expected behavior, actual risk, and the smallest proof or test that would catch it.

If possible, run or recommend the smallest targeted check that exercises the suspected failure.
