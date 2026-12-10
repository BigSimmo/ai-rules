---
name: notion-task-ledger
description: Read historical Notion task records. Route live work to Paperclip.
version: 1.2.0
author: Josh (BigSimmo), Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [notion, task, ledger, legacy, read-only]
    related_skills: []
---

# Legacy Notion task ledger

Use this skill only to read historical task records or handle the narrow legacy exception in [working rules §7](../../../../working-rules.md#7-memory-records-and-backups). Notion is not a live task board.

## Route current work

- Paperclip is the sole live master coding and operations board. Use [route-a-task](../../../route-a-task/SKILL.md) and [paperclip-handoff](../../../paperclip-handoff/SKILL.md) for the verified workspace, one canonical issue, one owner and a source-backed result.
- If Paperclip is unavailable, use the existing authorised Crosswalk fallback as specified in §7. Check for an existing task first. Do not bypass a denial or mirror it between boards.
- Do not create, backfill, resume or routinely refresh Notion task rows. Do not migrate or delete existing rows, modify their schema, or put task state into memory. Notion Docs, Prompt Vault and approved rule mirrors are separate from this skill.

## Historical lookup

- Query the existing `dot Task Ledger` by stable source reference and project. The data source is `collection://ef3ca511-c488-4aba-ba1f-a5e20767a333`. Fetch the schema first when it is not already verified; use parameterised SQL or rows mode when properties include mentions or links.
- Check any linked authoritative receipt before treating a historical status as current. Missing access, absent evidence, and a changed status elsewhere do not authorise a retry or a write.
- Ordinary reconciliation is read-only. The only exception is an already-authorised pause or close of an exact existing legacy row allowed by §7. Verify identity, ownership, current state and evidence; update only the fields necessary for that transition, then reread the exact row. Never use that exception for freshness, a new task or a transfer.
- Keep credentials, identifiable patient information, and raw work mail out of receipts and handoffs. Do not copy clinical or personal records into task systems.
