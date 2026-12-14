---
name: wa-health-mail-draft
description: Draft-only WA Health email workflow; agents never send, reply or forward from the WA Health mailbox (Josh sends drafts himself).
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
---

# WA Health Mail Draft

Handle WA Health email safely via `outlook-local` with strict Draft-Only enforcement.

## Hard rules
1. **Strictly Draft-Only:** Create or update Outlook Drafts only. Never call any send, reply, or forward tool on the WA Health mailbox while Draft-Only is active.
2. **No later send route:** There is no planned stage at which agents send WA Health mail. Josh sends every WA Health draft himself.
3. **Prohibited recipients (R24):** Never email WA Health IT, privacy, or mail management about this AI setup.
4. **Isolation:** Every agent, cloud agents and cloud models included, may read, search and draft WA Health mail through the mail connector (Josh, 26 Nov and 10 Dec 2026, confirmed 12 Dec 2026). A UMRN or MRN next to a likely patient name is masked. Never copy WA Health mail content to Gmail/Composio, Supermemory or other unfiltered memory; apply the A4 store/send patient filter before storing non-PHI summaries.
