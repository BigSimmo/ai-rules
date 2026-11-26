# Batch & Export Runner Notes for `/remember`

Load this reference whenever `/remember` is run against a ChatGPT export, transcript bundle, or multi-conversation archive rather than a single live thread.

**Work mail first:** if an export or transcript contains work-mailbox (WA Health) mail or patient content, the work-mail clause in `SKILL.md` governs every step here: never save that content, its attachments or a paraphrase of it to any destination; "when in doubt, save it" and attachment extraction never apply to it.

**Standing limits govern every batch.** Apply the host and namespace limits in `SKILL.md` to each conversation's run. Enumerate every distinct eligible candidate, file each that fits the verified limits, and list every eligible candidate held by a limit as `pending` with its reason. Count candidates by the content you reviewed.

## 1. Indexing, Chronology, and Resuming
- Index the supplied export once, **read-only**, using per-line fault-tolerant JSONL parsing (`try/except` per line) so a single malformed line in a transcript never aborts the file. Count the unique conversations actually found.
- **Extract and sort by conversation event timestamps (`create_time` / `update_time`)**: knowing the chronological order across the archive prevents older chats from overwriting or polluting newer decisions.
- Prefer processing conversations **chronologically — or resolving the archive's latest decision on a topic before committing an older chat's claim** — so contradicted historical states are caught immediately and either skipped (`stale — skipped`) or saved as dated historical lessons (`Historical lesson (YYYY-MM-DD): ...`) when still useful.
- For a damaged or partial archive, process the available validated conversation parts and record missing or unverified material explicitly.
- Resume from an existing review inventory only when source, version, boundary, and prior work match. Never trust an earlier run's failed or `pending` receipt as completed coverage.
- A prior content review proves only what it covered. Track write receipts and exact read-back separately. On rerun, match each useful item to its earlier outcome and reconcile uncertain submissions before writing.

## 2. Generous Atomic Decomposition, Child-Agent Harvesting, Batching, and Chunking
- **Default to saving & decompose atomically (`1 distinct theme = 1 dedicated note`):** when in doubt between saving and skipping a non-contradicted detail, **save it** (anchored to its `YYYY-MM-DD` date). Never compress a 30-turn multi-topic conversation into 1–2 omnibus summary notes, and never treat a vague/partial existing match as `already covered` if the conversation adds concrete reasons, commands, file paths, steps, or caveats.
- **Check all 7 high-yield categories per conversation:** (1) `josh_preferences`, (2) all verified explanations/guides (including early turns before a topic pivot), (3) negative knowledge / ruled-out hypotheses / edit hazards, (4) reusable commands / script paths / UI maps, (5) verified root-cause fixes & handover continuity state, (6) salvaged child-subagent / swarm / background-task findings, and (7) genuinely reusable prompts routed through `prompt-library` into Notion `Prompt Vault` / Hermes Prompt Library (with `< 1 KB` sequential Supermemory index cards + `notion-fetch` & `get_document` verification).
- **Harvest child-agent & task outputs:** when reviewing local agent transcripts that spawned subagents (`invoke_subagent`), swarm workers, or background tasks, follow their child conversation IDs, task logs, and `scratch/` or artifact directories so partial or unmerged worker progress is never lost.
- Batch short conversations to fit both **input and output** capacity.
- Keep source IDs, event dates, speakers, and permissions strictly isolated per conversation inside every batch.
- Chunk long conversations at clean message boundaries and carry open candidates, mid-thread corrections, and unresolved references forward across chunks so early turns are never saved before final-turn overrides are read.
- Reuse attachment extractions by content version within the same access scope. Before filing a chunked conversation, compare its combined list with the early, middle and final source sections. Recover tool-only findings and reconsider useful takeaways that did not qualify for a document, task or prompt.
- On reruns, retry only incomplete work (never re-run deterministic schema errors without a fix).

## 3. Caching, Concurrency, and Staleness Guardrails
- Cache read lookups by `(destination, space, topic)` alongside the latest known `effective_date` / `Supersedes` chain, and invalidate immediately on new evidence or another write.
- Before writing any candidate from an older conversation, compare its event date against the cached latest date for that `(space, topic)` plus current canonical files, live config/runtime commands (when accessible), and task ledger state. Skip a claim as `stale — skipped` **only** when it is actively contradicted/superseded; if an older claim simply cannot be live-checked right now, save it anchored to its event date (`As of YYYY-MM-DD: ...`).
- Strip meaningless volatile identifiers (ephemeral PIDs, unconfirmed 10-minute timer hashes, raw progress percentages) before saving, while preserving durable root causes, decisions, verified fixes, and meaningful handover state.
- Serialise competing writes to the same topic, including concurrent first creates, to prevent duplicates.
- **MCP concurrency & write serialisation:** establish `supermemory`'s server-issued `conversation_id` on the first single call, then keep read-only `search_memory` / `get_document` batches to **3–4 parallel calls** per step (using focused, single-topic queries in crowded spaces like `codex_continuity`), while running **`add_memory` strictly sequentially (1 at a time per namespace, preferably 1 at a time overall)** so Supermemory's backend summarizer never cross-wires `## Summary` across concurrent writes. Verify **every** newly created `add_memory` document ID via `get_document` (or report `accepted (not read back)` honestly) rather than polling `search_memory` while background extraction is still `in progress`.
- In **preview** mode, keep checkpoints, staleness exclusions, and proposed writes in the response (or approved preview output) with zero mutations to live destinations.

## 4. Calibration Batch (First Mixed Production Run)
- Count the first mixed production batch towards completion — do not throw away good work.
- Spot-check a few skips (especially `stale — skipped` and `already covered` items) and multi-topic saves directly against their originals and current live state to confirm:
  1. **Not too strict:** no useful preference, explanation, caveat, command, proposal, or handover detail was dropped or falsely marked `already covered`.
  2. **Zero contradicted staleness:** no disproved or superseded claim was saved as current truth.
  3. **Atomic granularity:** distinct themes were split into atomic notes rather than collapsed into an omnibus dump.
- Ensure the calibration mix includes: a one-line correction, a later closure of an earlier request/issue, a useful unadopted resource or proposal, an unresolved decision, and a resolved decision.
- If useful current content was missed — or if any contradicted stale claim slipped through — adjust the threshold and revisit affected reviews.
- Estimate remaining run time from measured throughput and actual destination delays rather than guesses.

## 5. Final Reconciliation and Shortlist
- Reconcile the final unique-conversation count so `unique total = full + partial + unread`.
- If later conversations in the export introduce newer evidence that makes an earlier write from the same run stale, recheck **only the affected topics** and issue an authorised `Supersedes YYYY-MM-DD note:` update (or ledger status update) through the canonical destination, retaining the updated receipt.
- Group qualifying flagged chats by **decision** in Josh's manual-review shortlist.
- Collect any obviously obsolete competing memory IDs observed during the batch into an **Optional Prune Shortlist** (`memory_id` / `doc_id`, namespace, reason) for Josh's explicit approval (never calling `forget_memory` silently).
- Account for each useful candidate with its safe label, destination, and verified result, specific blocker, or unconfirmed submission. Report unread or truncated source portions separately. A conversation with zero saves can still have material open items.
