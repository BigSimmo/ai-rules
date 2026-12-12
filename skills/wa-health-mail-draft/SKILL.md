---
name: wa-health-mail-draft
description: Draft-only WA Health email workflow; never send/reply/forward until R52 guard + signed PERMISSIONS.md allow.
---

# WA Health Mail Draft

Handle WA Health email safely via `outlook-local` with strict Draft-Only enforcement.

## Hard rules
1. **Strictly Draft-Only:** Create or update Outlook Drafts only. Never call any send, reply, or forward tool on the WA Health mailbox while Draft-Only is active.
2. **Post-S3 gate (R52 + A11):** Even after the R52 mail guard is live+tested and `healthwa\PERMISSIONS.md` is signed by Josh, every WA Health send still requires a saved draft ID, SHA-256 content match, and Josh's explicit per-message OK.
3. **Prohibited recipients (R24):** Never email WA Health IT, privacy, or mail management about this AI setup.
4. **Isolation:** Every agent, cloud agents and cloud models included, may read, search and draft WA Health mail through the mail connector (Josh, 26 Nov and 10 Dec 2026, confirmed 12 Dec 2026). A UMRN or MRN next to a likely patient name is masked. Never copy WA Health mail content to Gmail/Composio, Supermemory or other unfiltered memory; apply the A4 store/send patient filter before storing non-PHI summaries.
