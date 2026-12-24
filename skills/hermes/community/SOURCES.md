# Community skills (tier B, approved by Josh, ruling R10, 15 Nov 2026)

Pinned-source copies. Each was read by an Opus reviewer (docs/run/stage2/tierB-review.md) and scanned with the Sentry skill-scanner (getsentry/skills, Apache-2.0) before adding. Do not update from upstream without a new scan.

| Skill | Source | Commit | Changes from upstream | Scan |
|---|---|---|---|---|
| planning-with-files | https://github.com/OthmanAdi/planning-with-files (.hermes/skills/planning-with-files) | 51bf62d | removed scripts/session-catchup.py (reads ~/.claude session history); 22 Dec 2026: removed the --validate claim (check-complete always exits 0); do not install the unpinned adapter plugin | clean |
| implementing-secret-scanning-with-gitleaks | https://github.com/mukul975/Anthropic-Cybersecurity-Skills (skills/) | 54a7988 | scripts/ removed | 3 findings = documented example AWS keys and a redaction regex (false positives) |
| detecting-indirect-prompt-injection | same | 54a7988 | scripts/ removed; 22 Dec 2026: model scans the whole text in overlapping pieces | 1 high: zero-width characters inside a detector constant (false positive) |
| securing-github-actions-workflows | same | 54a7988 | scripts/ removed | clean |
| detecting-dependency-confusion | same | 54a7988 | scripts/ removed; 22 Dec 2026: pip setting moved to pip.conf; step running a missing script removed; ask before publishing | clean |
| auditing-mcp-servers-for-tool-poisoning | same | 54a7988 | scripts/ removed; use mcp-scan inspect (local) mode only, never default scan; 22 Dec 2026: skill text now says so (pinned snyk-agent-scan 0.7.5 inspect; no proxy, no real keys, no curl \| sh) | clean |
| literature-review | https://github.com/K-Dense-AI/scientific-agent-skills (skills/) | 2d2065f | removed scripts/generate_schematic.py and generate_schematic_ai.py (send prompts to OpenRouter). Text still mentions schematic and parallel-cli steps: do not use them; set no OPENROUTER key | clean |
| citation-management | same | 2d2065f | removed scripts/search_google_scholar.py (Google Scholar scraper with a free public proxy option; reference examples marked upstream only, SKILL.md still mentions it, do not use) | 6 medium (network lookups to DOI/PubMed/OpenAlex, expected) |
| clinical-reports | same | 2d2065f | none. Synthetic or de-identified input only; Josh reviews every output | clean |

"Anthropic" Cybersecurity Skills is not made by Anthropic. K-Dense skills go to the cloud Researcher only; security skills read-only on Reviewer and Tester roles.
