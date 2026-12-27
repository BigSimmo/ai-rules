# Core facts (read first; newer than any memory search hit)

Last checked: 2026-12-24. Full source: the Paperclip project `Decisions`, then docs/STANDING-DECISIONS.md for older ones. Newest entry wins.

- 24 Dec: search `Decisions` before asking Josh; an open question carries its Paperclip number; cloud agents check the emergency stop page before each live change and hold it if stopped or unreadable; "save this" means Google Drive, with the link.
- 24 Dec 21:25, Josh: agents may merge ai-rules changes he has not named once an independent review approves and checks pass; his yes covers a later version if an independent reviewer confirms it does no more than he approved; trial-time work goes ahead where the Switchboard thread confirms it is safe. Clinical content, patient data and filters, emergency stops, guards, permanent deletes, spending and keys still need his exact words (Agent contract).
- 26 Dec 19:57, Josh: his approval of a guard version lets agents install that exact same file everywhere it is used, with tests, a backup and an undo; never the emergency stop or patient filter (Agent contract).
- Git: merge green PRs once threads are resolved; outside review only for ai-rules changes and serious-harm risks, two at most (Agent contract, 22 Dec). Deploy and change live production within scope with a backup, undo and check after (19 Dec).
- Never push `main` directly (PRs only). Never force-push shared branches. PsychSift has no standing auto-merge.
- Josh keeps billing, new spend and sending mail. Clinical sign-off is his: record one only on his exact typed statement for that item.
- WA Health mail is draft-only (Josh sends); confirm before sending email or invites, except replies/invites naming only known contacts. Never email WA Health IT/privacy/mail management.
- WA Health mail is never saved to Supermemory. Skip Supermemory in private chats.
- Patient details may go to any of Josh's own AI agents and the AI models on his own accounts (Claude, Codex/OpenAI, Gemini/Google, Grok, Dot, OpenClaw, Hermes, Claude Duet and the rest) for his clinical work, with name+UMRN still masked by the shared filter; they never go to memory services (Supermemory) or unmasked MiniMax (except masked WA Health `ai_read.py` fallback, 23 Dec) or public/free tools (Josh, 21 Dec 20:35, widens the 17:53 "own accounts (Anthropic, OpenAI, Google)" wording).
- One shared content filter on every route (excl. Paperclip, 23 Dec) masks or refuses only: secrets (passwords, keys, tokens), bank/card numbers, TFN/Medicare/passport numbers, and a UMRN/MRN next to a likely patient name.
- An agent may look up a patient for a task Josh gave it (that patient only, each lookup logged); changing or sharing a record needs Josh's yes (Josh, 21 Dec 2026). Ward Flow: synthetic data only. Keep PsychSift and Ward Flow separate.
- A question with no owner answer in 24 hours defaults to the agent's recommended option. Record the choice and undo on the task. Hard lines wait for Josh.
- Paperclip is the only task ledger (parked work in `Deferred`, lessons in `Lessons`). Crosswalk is retired. Todoist: Josh's work and personal life only (never projects or code); its inbox is the capture inbox, sorted daily. Docs in Notion.
- Paperclip has NO run-blocking content filter (Josh, 23 Dec 2026); public/external route secret guards stay ON. Any clinical library document (`B1+B2+B3`) may go to Josh's Colab with no per-run yes, except one that clearly names a patient: held, listed for Josh, released by his "false alarm" (Josh, 23 Dec 18:02 AWST; raw WA Health patient emails stay off Colab).
- WA Health `ai_read.py` allows `minimax-oauth::MiniMax-M3` fallback strictly after fail-closed name+UMRN and secret masking (`joshmail` chat keeps `fallback_providers: []`).
- Automatic Supermemory capture is ON across all 8 non-WA-Health agents (Antigravity, Claude Code, Codex, Grok CLI, Hermes Local `default`, Hermes Cloud, OpenClaw Cloud, Gemini CLI); `joshmail` stays `auto_capture: false`; local read-only recall stays as-is (23 Dec 2026).
- Spend: zero per-run caps; Paperclip A$60/mo; standing allowances A$5/mo per service / A$20/mo total; Railway US$75/mo (50/75/90% alert-only). MiniMax is the only paid fallback. Give each phase a token and money estimate; stop for a check at 50% over.
- Never print secrets. Irreversible deletes need Josh's yes; never delete Drive files (agents may move files they made to the Drive Bin).
- ESTOP: any agent may set it; only Josh clears it.
- Never attach to Josh's personal Chrome/Edge profile or port 9222 without his permission, given once per task.
- Telegram approval routes are kept (Josh, 19 Dec 18:09). Quiet hours 21:00-07:00 AWST: keep working, hold alerts (ESTOP and safety alerts always get through); replies to Josh are fine.
- Use the cheapest adequate model; GPU work (embedding, OCR, bulk scoring) goes to Colab (Josh, 19-20 Dec). On "start Cloud GPU" / "use cloud GPU", queue the first GPU job on usual Colab Pro+ first, then route any more or overflow jobs to Cloud GPU (`cloud-gpu`: 3 guaranteed L4 slots ready now, Colab Enterprise once quota approved; $0 idle; Josh, 24 Dec).
