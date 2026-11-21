---
name: diff-integrity-review
description: Audit Git diffs before committing or pushing to prevent accidental file truncations, test case floor drops, dead code creation, and bundle budget violations.
when_to_use: when inspecting staged git diffs, preparing pull requests, verifying pre-commit checks, or safeguarding against accidental code regressions.
---

# Diff & Test Integrity Review

## Overview

High-velocity AI-assisted pair programming can occasionally cause subtle regressions: accidental file truncation during search-and-replace, quiet deletion of unit tests to make a suite pass, unreferenced dead code exports, or ballooning bundle sizes. This skill provides an essential pre-commit / pre-push verification audit.

---

## 1. Whole-File Truncation Guard

- [ ] **Diff Delta Inspection:**
  - Before committing, review the staged diff stats (`git diff --staged --stat`).
  - Look for large negative line deltas on large files. If a 1,000-line file suddenly has -800 lines with no corresponding architectural simplification explanation, halt and inspect immediately.
- [ ] **Syntax & Boundary Completeness:**
  - Verify that file endings are not cut off mid-function or mid-component. Ensure brackets, exports, and declarations remain intact.

---

## 2. Test Suite Floor & Test Case Preservation

- [ ] **No Silently Dropped Tests:**
  - Verify that the total number of passing assertions and test suites in Vitest did not decrease.
  - Ban `.skip()`, `xit()`, or commenting out failing test blocks just to obtain a green CI check.
- [ ] **Test Assertion Freshness:**
  - Ensure new features have accompanying tests that actually exercised the failure state (Red-Green-Refactor) rather than asserting on pre-existing mocks.
- [ ] **Diff Integrity Script:**
  - Run the project diff integrity check when present:
    ```bash
    npm run check:diff-integrity
    ```

---

## 3. Dead Code & Orphaned Export Detection

- [ ] **No Accidental Unused Exports:**
  - When modifying or refactoring modules, ensure old unused exports are either properly cleaned up or referenced.
  - Check against dead-code-candidate rules:
    ```bash
    npm run check:dead-code-candidate
    ```
- [ ] **Clean Git Status:**
  - Ensure no temporary scratch files, debug logs (`*.log`), or unversioned test output artifacts are accidentally staged.

---

## 4. Bundle Budget & Dependency Weight

- [ ] **Bundle Budget Safeguards:**
  - Audit added third-party packages or heavy dynamic modules.
  - Run bundle check before committing:
    ```bash
    node scripts/check-bundle-budget.mjs
    ```
- [ ] **Dynamic Imports for Heavy Subtrees:**
  - Charts, large tables, and modals not needed on initial render should use `next/dynamic` or React `Suspense` lazy loading.

---

## 5. Pre-Push Verification Checklist

```
1. Run focused unit tests:
   npx vitest run <path-to-changed-test.ts>

2. Check staged diff line counts:
   git diff --staged --stat

3. Verify formatting on owned files:
   npm run format -- --files <owned-files>

4. Run typecheck:
   npm run typecheck
```
