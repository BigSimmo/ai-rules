---
name: wa-health-mail-draft
description: "Draft-only WA Health email workflow (read, triage, draft; never send, reply, or forward — Josh sends)."
metadata:
  owner: ai-rules
  version: "1.1.0"
  last-verified: "2026-12-16 hooks-policy-docs: updated for 16 Dec 2026 organising autonomy, unmasked authorised reads, 5 active mailboxes, and universal subagent draft-only access"
---

# WA Health Mail Draft

Handle WA Health email safely via `outlook-local` (or the Josh Personal MCP Gateway) across the 5 active mailboxes (`wa_health`, `personal`, `examined_learning`, `stoicable`, `psychexplained`; Curtin retired 12 Dec 2026) with strict Draft-Only enforcement.

## Hard rules
1. **Strictly Draft-Only:** Suggest who needs a reply and why, then wait. Only write or update a draft when Josh asks or accepts the suggestion for that email. Keep chat-only wording out of Outlook. Background jobs never draft. Never call any send, reply, or forward tool (`outlook_send*`, `outlook_send_draft`, `outlook_reply`, `outlook_forward`) on the WA Health mailbox, and never permanently delete non-draft mail. Josh sends every WA Health draft himself from Outlook Drafts.
2. **Full organising autonomy (16 Dec 2026):** Moving, archiving, folder filing (`outlook_move`, `outlook_create_folder`), tagging (`outlook_categorise`), flagging (`outlook_flag`), marking read (`outlook_mark`) and `tags_only: false` filing are authorised without prompts. Subagents have read/search/organise access and the same draft restrictions (subagents never send, never mutate mailbox rules, and never run non-dry-run `mail_inbox_sweep` unless explicitly delegated).
3. **Unmasked authorised reads:** Every agent (main and subagent, local and cloud via the mail connector) may read, search, inspect attachments/OCR, and display WA Health mail content directly in Josh's authorised private chats without artificial redaction walls (Josh, 26 Nov & 16 Dec 2026).
4. **Prohibited recipients (R24):** Never email WA Health IT, email administrators, privacy, governance, or management about this AI setup, and never send or draft to `agentmail.to`.
5. **Isolation & Supermemory:** Apply UMRN/MRN + patient-name masking/refusal only on external store/send routes (`patient-filter.mjs` / A4 store-send filter). Never copy WA Health mail content to Gmail/Composio, Supermemory, or unfiltered memory; automatic Supermemory capture is suppressed on turns invoking mail tools.
