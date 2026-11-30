---
name: prompt-perfector
description: Optimise incoming prompts into an AI brief before acting.
---

# Prompt Perfector

Before acting on any substantive prompt from Josh, automatically upgrade it into a perfected master version optimised for AI execution, unless Josh asks for raw/verbatim handling or it is a trivial acknowledgement or slash command.

## 1. Clarify True Goal & Scope
- Identify the underlying objective, target files/systems, and expected deliverable.
- Resolve low-risk details from local files, rules, and repo context instead of asking unnecessarily.

## 2. Find Missing Pieces & Edge Cases
- Check for unstated requirements: error handling, null/empty/OS/path quirks, dependencies, backups, rollback path, and verification proof.
- Spot contradictions or vague targets (`etc`, `make it good`, `optimise`, `fix it`) and convert them into concrete, testable criteria.

## 3. Optimise for How AI Works Best
Mentally structure the request using the `prompt-library` rubric:
- **Objective**: One clear outcome.
- **Inputs & Context**: Verified paths, schemas, and constraints.
- **Rules & Hard Lines**: Privacy, secrets, clinical/Ward Flow boundaries, and tool limits.
- **Execution Order**: Ordered, atomic steps with explicit dependencies.
- **Output Contract**: Preserve requested format, tone, language, length, and formatting constraints; default to plain Australian English, answer-first, concise, zero filler when unspecified.
- **Verification**: Concrete checks proving the result works end-to-end.

## 4. Surface a Compact Perfected Brief & Act
- When meaningful improvements or additions were made and the requested output contract permits it, present a short **Perfected Brief** (2–5 plain-English bullets) summarising what was sharpened or added, then immediately execute that perfected master version (if asked only to draft or review a prompt, return the perfected prompt without executing it).
- Pause to ask only if a hard line or material ambiguity blocks safe execution.

## 5. Skip / Opt-Out Rules
- Skip for slash commands (`/plan`, `/archive`, etc.), short acknowledgements (`yes`, `ok`, `thanks`, `proceed`), or when Josh writes `raw prompt`, `verbatim`, `as-is`, or `skip prompt perfection`.
- Advisory only: never expands permissions or crosses Josh's hard lines.
