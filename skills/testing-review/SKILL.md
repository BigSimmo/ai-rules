---
name: testing-review
description: Reviews unit/integration/E2E coverage, checks for fragile/flaky tests, asserts clinical safety checks, and reviews verification
---

# Testing Review Skill

Use this skill when reviewing test coverage, testing harnesses, and test execution paths (Vitest + Playwright).

## Repository Review Protocol

Follow `AGENTS.md` review throttling and `docs/codex-review-protocol.md` before starting. Do not review opportunistically or mutate files during pure review. After a completed branch/PR review, use `npm run ledger:append` to create an immutable review record; never edit the frozen `docs/branch-review-ledger.md` table.

## Review Checklist

### 1. Test Harness Coverage

- **Unit Tests:** Ensure new or modified utils, helper scripts, and backend libraries have corresponding Vitest unit tests (`*.test.ts`).
- **E2E/UI Tests:** Verify frontend routes and interactive components are covered by Playwright specs (`ui-*.spec.ts`).
- **Clinical Safety Assertions:** Check that tests verify critical safety boundaries, such as correct citation indexing, fallback behavior on weak RAG evidence, and tenant data isolation.

### 2. Flakiness & Mocking

- **Mocking External APIs:** Ensure test flows do not hit live external APIs (like OpenAI) directly. Mock these services with predictable fixtures.
- **Verification Gates:** Use the smallest focused check for localized behavior, `verify:ui` only when shared Chromium coverage is proportionate, and `verify:release` only after explicit user approval for comprehensive release confidence.

## Merged skills (18 Oct 2026)

These former skills were folded into this one. Their full original instructions, scripts and references are kept under `references/merged/<name>/`; open the one that fits the task.

- `qa-testing-strategy`: Risk-based test strategy for software delivery. Use when defining coverage, setting CI gates, managing flaky tests, or establishing release criteria. Full original: `references/merged/qa-testing-strategy/ORIGINAL-SKILL.md`.
- `test`: Choose and run the smallest relevant local Database test, reproduce failures deterministically, and widen verification only when Full original: `references/merged/test/ORIGINAL-SKILL.md`.
- `vitest`: Vitest fast unit testing framework powered by Vite with Jest-compatible API. Use when writing tests, mocking, configuring coverage, or working with test filtering and fixtures. Full original: `references/merged/vitest/ORIGINAL-SKILL.md`.
