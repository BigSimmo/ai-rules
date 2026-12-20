# Core facts (read first; newer than any memory search hit)

Last checked: 2026-12-19. Full source: docs/STANDING-DECISIONS.md. Newest entry wins.

- Git: agents may merge any green PR once review threads are resolved and an independent reviewer approves the exact head; they may deploy within scope, and change live production. Each live change needs a backup, a one-step undo and a check after (Josh, 19 Dec 2026).
- Never push `main` directly (PRs only). Never force-push shared branches. PsychSift has no standing auto-merge.
- Josh keeps billing and new spend, clinical sign-off, sending mail, secrets, deletes and ESTOP.
- Clinical sign-off is Josh's alone. An agent may record one only on his exact typed sign-off statement for that item.
- Workplace (WA Health) mail is draft-only by default. It is sent only when Josh expressly and specifically says to send that message (his typed words naming it); never otherwise. Confirm before sending any email or invite. Never email WA Health IT/privacy/mail management.
- WA Health mail is never saved to Supermemory. Skip Supermemory in private chats.
- Patient details never leave for an outside AI or memory service (Supermemory, MiniMax, public tools); inside Josh's own tools, mask name+UMRN and carry on (Josh, 19 Dec 20:10).
- One shared content filter on every route masks or refuses only: secrets (passwords, keys, tokens), bank/card numbers, TFN/Medicare/passport numbers, and a UMRN/MRN next to a likely patient name.
- Patient records: looking up, changing or exposing them needs Josh's yes. Ward Flow is synthetic data only. Keep PsychSift and Ward Flow separate.
- A question with no owner answer in 24 hours defaults to the agent's recommended option. Record the choice and its undo on the task. Hard lines always wait for Josh.
- Paperclip is the only task ledger (parked work in `Deferred`, lessons in `Lessons`). Crosswalk is retired. Todoist is for Josh's work and personal life only, never projects or coding; its inbox is the capture inbox, sorted daily by an agent. Docs in Notion.
- Paperclip's monthly cap is AUD 60. Railway alerts at 50/75/90%. MiniMax is the only paid model fallback. Give each phase a token and money estimate; stop for a check at 50% over either.
- Never print secrets. Irreversible deletes need Josh's yes. Never delete or trash Google Drive files.
- ESTOP: any agent may set it; only Josh clears it.
- Agent browsers keep their own cookies. Never attach to Josh's personal Chrome/Edge profile or port 9222 without his express permission each time.
- Telegram approval routes are kept (Josh, 19 Dec 18:09). Quiet hours 21:00-07:00 AWST: keep working, hold messages to Josh until 07:00.
- Use the cheapest adequate model; GPU-suited work (embedding, OCR, bulk scoring) goes to Colab (Josh, 19-20 Dec).
