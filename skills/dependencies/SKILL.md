---
name: dependencies
description: Maintain Database dependencies safely by checking compatible stable versions, release notes, peer and engine constraints, old API
---

# Dependencies

1. Inspect branch, status, Node/npm versions, `package.json`, lockfile, npm configuration, and active repo processes.
2. Compare direct dependencies with stable compatible releases and group risky ecosystems coherently.
3. Read migration notes for framework, runtime, build, test, lint, database, and security-sensitive updates.
4. Search for old APIs and make only the smallest compatibility changes.
5. When an update is requested, regenerate the existing npm lockfile and verify install integrity, focused behavior, then broader local gates. Keep review-only requests read-only.
6. Do not use force flags, switch package managers, publish, deploy, or call provider APIs without approval.

## Merged skills (18 Oct 2026)

These former skills were folded into this one. Their full original instructions, scripts and references are kept under `references/merged/<name>/`; open the one that fits the task.

- `dependency-review`: Dependency review for package risk, outdated dependencies, peer ranges, vulnerable packages, lockfile integrity, bundle impact, and upgrade compatibility. Use when asked to review dependencies without performing updates. Full original: `references/merged/dependency-review/ORIGINAL-SKILL.md`.
- `find-npm-packages`: Use when you need to find the 2-3 most popular and well-maintained npm packages relevant to a frontend checklist rule, validate they meet quality thresholds, and add them to the rule's frontmatter. Full original: `references/merged/find-npm-packages/ORIGINAL-SKILL.md`.
- `node-best-practices`: Enforce, audit, and implement Node.js and Next.js backend best practices based on Yoni Goldberg's nodebestpractices guide (error handling, async hygiene, security headers, input validation, and architecture). Full original: `references/merged/node-best-practices/ORIGINAL-SKILL.md`.
