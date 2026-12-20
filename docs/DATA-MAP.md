# Data map: what lives where

Built from existing rules on 2026-12-20 (B3, F62). It adds no new authority: [core.md](../core.md), [hard-lines.md](../hard-lines.md), [working-rules.md](../working-rules.md) §6a and §7, [public/shared-context-and-memory.md](../public/shared-context-and-memory.md) and [STANDING-DECISIONS.md](STANDING-DECISIONS.md) win if this page differs. Anything not confirmed in those files is marked **unverified**. No secrets, IDs or patient data belong on this page.

How to read it: **Lane** is the work lane (clinical, work, personal, projects, system, per the memory lane check). **Who can read** means which agents may read it under the current rules, not who has a technical login. **May leave?** asks whether the data may go to an outside AI or memory service.

| Data | Lane | Who can read | May leave to outside services? | Notes and source |
| --- | --- | --- | --- | --- |
| Clinical library (PsychSift guideline documents, index, OCR text, image captions) | clinical (non-patient reference) | Josh; agents working in the PsychSift project only | Guideline text goes to the embedding and answer provider the PsychSift project uses; never patient data. Anything else: **unverified**, ask Josh | PsychSift is separate from every other project. Clinical sign-off is Josh's alone (core.md). |
| Patient records and anything with a UMRN/MRN next to a likely patient name | clinical (patient) | Looking up, changing or exposing needs Josh's yes | No. Never to Supermemory, MiniMax or public tools; the one shared filter masks or refuses on every route | core.md "Clinical & mail"; patient-filter.mjs. Keep it 100% offline on the PC (Colab rule). |
| WA Health mail (`wa_health` mailbox) | work | All agents may read, search, summarise and draft; Josh sends | Never saved to Supermemory. Draft-only: no automatic send, never email WA Health IT, privacy or management | working-rules.md §6a; hard-lines.md. |
| Personal and other Outlook/Gmail mail (`personal`, `examined_learning`, `stoicable`, `psychexplained`) | personal / projects | Agents may read and draft; sending needs Josh to confirm the exact message in the chat he is in | Content passes the shared filter; **unverified** which outside services are used per mailbox | working-rules.md §6a. |
| Supermemory (shared memory) | all lanes, one lane line per save | Agents, one explicit namespace per call: verified personal preferences, `codex_continuity`, `psychsift_engineering`, `wardflow_design`, `caring_contacts_engineering`, `communication_engineering` | It is an outside service. No secrets, no patient data, no WA Health mail; skipped in private chats; PsychSift, Ward Flow and Caring Contacts kept separate | public/shared-context-and-memory.md; curated-supermemory-saving.md; scripts/memory_lane_check.py. |
| Notion | system / projects | Agents with the connector | Outside service. Documentation only (the task ledger is Paperclip). Saving WA Health attachments to Notion was permitted by Josh (working-rules.md §6a); patient identifiers never | core.md "Fleet & ledgers"; STANDING-DECISIONS.md. |
| Paperclip (task ledger, `Deferred`, `Lessons`) | system | Agents and Josh | Self-hosted on the Paperclip VM/PC (**unverified** exact network exposure). No secrets, patient IDs or WA Health mail in tasks | core.md; working-rules.md §7. |
| Google Drive (`AI-Agent-Storage`) | projects / system | Agents through the Drive route; `Ward-Flow-Synthetic` is synthetic-only | Outside service. Non-PHI only; never delete or trash Drive files | working-rules.md §7 (folder map). |
| Project files and repositories (PsychSift, Ward Flow, Caring Contacts, Communication, ai-rules, agent-estate, cloudflare-edge-hub) | by project | Agents with that project's checkout; projects stay isolated | GitHub hosts the repositories: no secrets, no real patient data, synthetic examples only | Each repo's AGENTS.md. |
| Estate ledgers (`ledger/estate-edits.jsonl`, `ledger/rule-ledger.jsonl`) | system | Agents and Josh | Stays in the repository; the plain-English digest (`scripts/audit_digest.mjs`) redacts secrets and patient-like text | Content-free by rule; no secrets or patient data. |
| Secrets (1Password, secrets folder, API keys, tokens) | system | Never printed; read only by the tool that needs them | No | hard-lines.md; core.md. Do not copy into any other row. |
| Backups (`Backups`, the archive folder, AI System Setup & Backups on Drive) | system | Local and Josh; deleting needs Josh's yes | Drive backup copies: non-PHI setup backups only; clinical or patient backups **unverified** | core.md "Secrets & deletes"; working-rules.md §7. |
| PC door and local agent data (pc-local, Dot door) | system | Per-agent tokens and profiles; Dot is limited to its own everyday profile folders, never sign-ins, keys or clinical folders | Logs are content-free | dot-pc-door/PC-LOCAL-DESIGN.md. |

## Lane rule

Patient-adjacent work never mixes with system work in one task, commit or memory save. The warn-mode check in [safety-limits.md](safety-limits.md) flags a mix; split the work instead.

## Gaps to confirm with Josh

1. Exactly which outside AI providers receive PsychSift guideline text, and under what retention (**unverified** here).
2. Where clinical backups live, if any, and whether any copy is on Drive (**unverified**).
3. Who can read the Paperclip VM data beyond the agents listed (**unverified**).
