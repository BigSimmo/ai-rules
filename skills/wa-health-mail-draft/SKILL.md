---
name: wa-health-mail-draft
description: "Read, organise and draft WA Health email. Josh sends every WA Health email himself."
metadata:
  owner: ai-rules
  version: "1.3.1"
  last-verified: "2027-01-01 claude: shared filter stated for every route, matching working rules 6a"
---

# WA Health Mail Draft

Handle WA Health email safely via `outlook-local` (or the Josh Personal MCP Gateway) across the 5 active mailboxes (`wa_health`, `personal`, `examined_learning`, `stoicable`, `psychexplained`; Curtin retired 12 Dec 2026) with the approval requirements below.

## Hard rules
1. **Per-email approval (30 Dec 2026).** Suggest first. Only write or update a draft when Josh asks or accepts the suggestion for that email. Keep chat-only wording out of Outlook. Background jobs never draft. **WA Health email is draft-only: Josh sends every one himself, and no approval lets an agent send, reply to or forward it (settled 31 Dec 2026).** Every send, reply or forward from any other mailbox requires Josh's explicit approval in the chat he is using for that exact email. Bind approval to the sending mailbox, all recipients (To/Cc/Bcc), subject, body and the exact attachment names and bytes, including on work mail. Approval is single-use and any change requires fresh approval. Send only through a verified, enabled one-use guarded draft route. Otherwise hold the draft. Agents must never send email to WA Health about policy or access, including automation policy or access requests, even with approval. Unrelated mail to WA Health teams may be sent under the same approval and guard requirements. Clinical and privacy safeguards still apply. Use the guarded draft route for replies and forwards too. Never permanently delete non-draft mail.
2. **Full organising autonomy (16 Dec 2026):** Moving, archiving, folder filing (`outlook_move`, `outlook_create_folder`), tagging (`outlook_categorise`), flagging (`outlook_flag`), marking read (`outlook_mark`) and `tags_only: false` filing are authorised without prompts. Subagents have read/search/organise access and the same draft restrictions (subagents never send, never mutate mailbox rules, and never run non-dry-run `mail_inbox_sweep` unless explicitly delegated).
3. **Unmasked authorised reads:** Every agent (main and subagent, local and cloud via the mail connector) may read, search, inspect attachments/OCR, and display WA Health mail content directly in Josh's authorised private chats without artificial redaction walls (Josh, 26 Nov & 16 Dec 2026). The one shared content filter still applies on every route: it masks or refuses only secrets, card and bank numbers, TFN, Medicare and passport numbers, and a UMRN/MRN next to a likely patient name. Never work around it.
4. **Prohibited address (R24).** Never send or draft to `agentmail.to`.
5. **Isolation & Supermemory:** The shared filter in point 3 covers reading too; store and send routes also use `patient-filter.mjs` (A4 store-send filter). Never copy WA Health mail content to Gmail/Composio, Supermemory, or unfiltered memory; automatic Supermemory capture is suppressed on turns invoking mail tools.
