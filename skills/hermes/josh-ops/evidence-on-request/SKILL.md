---
name: evidence-on-request
description: "Use when Josh asks to see the evidence, proof or test output for finished work. Otherwise keep reports short."
version: 1.0.0
metadata:
  hermes:
    tags: [evidence, reporting, josh-ops]
    related_skills: [ci-diagnose, review-preset, delegation]
---

# Evidence only when Josh asks

## Default
Finish a code task with a short report: the result first, the state reached (written, tested, pushed, merged, deployed), anything that failed or was not checked, and "Nothing needed from you" or a short numbered list of what he must do. Always still check the work. This skill limits what you show, not how honest or thorough you are. Never hide a known failure.

Do not send screenshots, log dumps, proof packs, hashes, long transcripts or evidence tables unless asked.

## When he asks
Triggers: "show me the evidence", "give me the test output", "prove it".
Give the smallest useful proof, once:
- the exact command, when it ran, and the exit result
- the commit, run or attempt it applies to
- counts taken from the real output (for example 12 passed, 0 failed)
- the file path of any artifact
- what was not checked

Prefer a short excerpt or a link over a full log. If the work has changed since the check, say the evidence is old. Run a permitted local check only. For CI diagnosis, follow `ci-diagnose` and report the latest observed result without triggering another workflow.

## Never
- Invent or tidy output to fit a template. No receipt means "not verified".
- Include secrets, full sign-in status output, unrelated mail or bulk logs. If removing them destroys the meaning, say safe evidence cannot be shared and give a minimal status.
- Create a new ledger or exporter. Keep proof in the existing task folder.
- Treat an old green check as current, or a rendered report as delivered.

## Test
Asked once, the answer arrives once, with a real command, exit code and count.
