---
name: review-swarm
description: Dispatches a parallel panel of specialized subagents to concurrently review code across security, performance, accessibility, testing, and architecture. Use before major merges, releases, or PR publication.
---

# Review Swarm Skill

The `review-swarm` skill conducts an exhaustive, multi-dimensional code audit by fanning out specialized review subagents in parallel across a branch or diff.

## When to Use
- Pre-merge reviews on large pull requests or feature branches.
- Clinical and privacy safety audits for sensitive medical or patient workflows.
- Performance and bundle-size audits before production deployment.

## The Review Panel

Spawn the panel concurrently via `invoke_subagent` with read-only tools:

1. **Security & Privacy Auditor:**
   - Evaluates: Secret exposure, injection vectors, authentication, authorization (RLS), and PHI/PII data handling.
   - Output: Severity-ranked vulnerabilities (Critical, High, Medium, Low).
2. **Performance & Bundle Auditor:**
   - Evaluates: Re-render churn, memory leaks, unindexed database queries, unnecessary heavy dependencies, and Core Web Vitals.
   - Output: Concrete latency and memory bottlenecks with optimization recommendations.
3. **Accessibility (a11y) & UX Auditor:**
   - Evaluates: WCAG 2.1 AA compliance, ARIA attributes, semantic markup, keyboard focus traps, and mobile screen density.
   - Output: Broken navigation paths, missing accessible names, and interactive widget violations.
4. **Test & Verification Auditor:**
   - Evaluates: Test coverage, edge-case assertions, race conditions, brittle mocks, and test suite execution integrity.
   - Output: Gaps in test assertions and reproduction scripts for uncovered edge cases.

## Review Aggregation & Reconciliation
1. **Deduplication:** The orchestrator groups overlapping observations from multiple reviewers.
2. **Severity Filtering:** Separates blocking defects (must fix before merge) from advisory or stylistic suggestions.
3. **Actionable Checklist:** Presents findings in a concise, numbered summary with file and line references.
