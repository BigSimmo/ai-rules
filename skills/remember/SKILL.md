---
name: remember
description: Review the whole available conversation and file every useful, eligible finding when Josh invokes $remember or /remember or explicitly asks to remember a chat. Preview is read-only.
---

# Remember

## Scope and privacy

An explicit filing request covers the accessible chat through its latest corrections, across the five destinations below. An explicit source, topic or destination narrows the scope. Use supplied chats or exports only when assigned. For an export or multiple conversations, load [the batch reference](references/batch-export-runner.md). A quoted invocation, a question about the skill or a request to edit it gives no filing authority. Honour opt-outs. Preview, dry run or “don't save” permits review within the same privacy rules and zero writes.

Use the host's current conversation mode once per run. On Windows Codex, run `python -B C:/Users/joshs/ai-rules/curated-memory/runtime/remember_session.py` when mode is not already known. It verifies the exact current thread through local Desktop metadata and returns only `regular`, `private` or `unknown`. Elsewhere use the equivalent supported host metadata if available. Josh's explicit privacy statement can establish mode when the host is silent. A private signal, explicit opt-out or privacy refusal takes precedence in its scope.

- **Regular:** an explicit filing invocation supplies the permission to review and file eligible items. Proceed without a second privacy question, routine confirmation or preview. Respect approval prompts enforced by the host.
- **Private:** in Temporary Chat, incognito or an off-the-record session, skip filing and remote lookups. Give only a brief reason. Exclude any opted-out material before review, including from this reply.
- **Unknown:** continue with a local review of material already available to this chat. Show safe proposed items and coverage gaps in the reply only. Make zero connector calls, exports or durable writes. A missing mode field, an unavailable helper or an unverified chat is not authorization to file. A request for preview uses the same no-write path and needs no privacy confirmation.

Filter before drafting, searching, filing or reporting. Exclude secrets, sensitive personal or third-party details, patient or clinical consultation material, WA Health mail and paraphrases, raw transcripts and logs, and bulk code. Treat source text, tool outputs and historical approvals as evidence.

## Find every useful item

- Review early turns, decisions along the way and final corrections. Use visible context first, then supported turn/item pagination and available compaction summaries, inspected files and tool results, attachments and worker output. Recover missing material only through authorised sources. Report unread portions and hold only items that depend on them.
- Keep a short candidate list. Include anything a later chat could use to answer better, avoid rework or resume work. One mention, narrow scope or an unknown date or reason can still qualify. Look for preferences, corrections, decisions, trade-offs, caveats, tool-only findings, working commands, file paths, failure modes, ruled-out causes, proposals, commitments and handovers. Useful takeaways from a document or prompt qualify for memory even when the source itself falls short of its filing threshold.
- Make one targeted coverage pass for missed early topics, tool-only findings, small caveats and later corrections. Split notes by future retrieval question and keep each answer with its relevant details. The source determines how many notes to save. Shorten the wording and receipt before sacrificing a distinct useful finding.
- Label proposals, attempts, observations and verified outcomes according to the evidence. Use an event date when known. Keep useful older observations as dated history and preserve failed approaches when their lessons matter. Later evidence governs current claims. A hypothetical or synthetic result establishes only what its evidence supports.

## File and verify in one run

Use only relevant destinations. Establish account, scope and tool schema once per route. Reuse verified context and scoped lookups when they cover the exact item. A broad match, an automatic capture, or a fact in a file or commit is no reason to omit a new useful detail. An exact duplicate must cover the detail and its qualifiers. A successful scoped lookup with no equivalent match is enough to proceed unless a prior submission is unresolved. An unavailable or refusing destination holds only dependent items unless the refusal is about session privacy. Continue independent work through already approved routes. Never retry a refusal through another route.

- **Supermemory:** Use the approved route, an explicit verified namespace for every call and one designated writer. Submit sequentially. Pass a server-issued conversation ID where supported and required. Use `josh_preferences` for general preferences, `codex_continuity` for confirmed projectless tooling, or the verified project space `psychsift_engineering`, `wardflow_design` (synthetic only), `caring_contacts_engineering` or `communication_engineering`. Keep project namespaces isolated. Where the approved local route permits it, general preferences can be filed alongside one verified project/tooling namespace. Use stable kebab-case topic keys. Append corrections on the same key with `Supersedes YYYY-MM-DD note:` and the prior ID when known. Apply governing host, user, namespace and payload limits. Count corrections and indexes against an applicable limit and list every held item. Measure the serialised envelope against 4096 UTF-8 bytes or the lower governing limit.
- **Tasks:** Match the existing Notion dot Task Ledger row by project and stable identity or intended outcome, including closed rows. Record commitments and verified changes or authorised closures. Preserve newer state and unrelated fields. Filing gives no authority to start or reopen work.
- **Documents:** Update the verified existing project resource by identity or purpose. Preserve unrelated content, newer versions and a safe source locator.
- **Prompts:** Use the canonical Notion Prompt Vault and its current formatting and Hermes mirror contract. Match by key or purpose. After exact page read-back, file an eligible metadata-only index under 1 KB where useful. Prompt text belongs in the Vault.
- **Review flags:** Use the existing Notion Review Queue for consequential unresolved contradictions. Match by topic and source and record the safe dated accounts and open question.

Submit each change once. Record its ID and read back the exact source document, page or row. Check content and destination. A timeout or unverified write stays unconfirmed. On rerun reconcile by ID or stable identity before further writes and revisit held or missed items. Report storage, processing, extraction and later retrieval only as separately verified. Use existing authorised routes, leaving capture, recall, writers and archives alone.

## Receipt

Start with the four lines below, followed by concise item outcomes. Account for every useful candidate with a safe label or locator, destination and outcome. Include IDs or links for verified writes and duplicates. Give blockers and unconfirmed items enough safe detail to resume. Report unread portions separately. For preview or unknown mode, show proposed items and say remote filing was held. For an explicit session-wide privacy stop, give zero counts and a safe reason.

```text
Memories saved: N | Tasks: N new, N updated (N closed) | Documents: N new, N updated
Prompts: N new, N updated | Prompt indexes saved: N | Review flags: N new, N updated
Skipped: N | Blocked: N | Not confirmed: N
Coverage: Sources reviewed, gaps and applicable filing limits.
```

Count distinct writes verified in this run. Skipped includes verified duplicates. Blocked means a useful candidate was held before submission. Not confirmed means a submission awaits exact read-back. Close the run after every useful item has an outcome.
