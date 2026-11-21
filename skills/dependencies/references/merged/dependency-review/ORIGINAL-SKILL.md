---
name: dependency-review
description: Dependency review for package risk, outdated dependencies, peer ranges, vulnerable packages, lockfile integrity, bundle impact, and upgrade compatibility. Use when asked to review dependencies without performing updates.
---

# Dependency Review

Inspect manifests, lockfiles, package manager config, engines, direct dependency age, peer ranges, known vulnerabilities, transitive risk, bundle-heavy packages, and duplicated libraries.

Do not update packages unless the user explicitly asks for dependency maintenance. For review tasks, report risk and recommended sequence.

Prefer package-manager-native audit and outdated commands when available.
