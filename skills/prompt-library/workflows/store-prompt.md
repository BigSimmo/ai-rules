---
description: Sanitize, perfect, deduplicate, and store a prompt in Notion Prompt Library with a compact Supermemory index card
---

# `/store-prompt` Workflow

Follow the **`prompt-library`** skill strictly for every `/store-prompt` invocation.

## Invocation Arguments
- If text follows `/store-prompt` (e.g., `/store-prompt <raw prompt or topic>`), treat it as `{{RAW_PROMPT}}`.
- If `/store-prompt` is invoked with no text, extract the most recent prompt or workflow drafted in this conversation; if none exists, ask Josh for the prompt text before writing.

## Required Execution Sequence
1. **Strip Secrets (Hard Gate):** Strip credentials, keys and tokens into `{{PLACEHOLDER}}` variables. Clinical and patient content may be stored as Josh provides it.
2. **Recall Context:** Query Notion `Prompt Vault` and `Hermes reusable prompts` for existing matches, and recall `josh_preferences` (plus verified project namespace if project-scoped) in Supermemory.
3. **Duplicate / Update Check:** Update an existing matching `Prompt Vault` page in place (archiving the prior version in its collapsed toggle and updating `Last Refined`) rather than creating a duplicate.
4. **Perfection + Compaction Pass:** Apply `../references/perfection-rubric.md` (operational structure, `{{PLACEHOLDER}}` inputs, Australian English, zero filler, preserved intent).
5. **Save & Verify:**
   - Write/update the Notion `Prompt Vault` entry using the exact Page-Shape Recipe (`🎯` callout -> `#### Prompt` copy box with matching fences longer than any backtick run in the prompt -> `Inputs` table -> collapsed `<toggle color="gray">` sections), then fetch it back via `notion-fetch`.
   - Save one date-first `< 1 KB` metadata-only index card to the single verified Supermemory namespace. Use the new or replacement format in the skill’s Stage 5. Keep full prompt text and raw code in Notion.
6. **Report:** Return the Notion page URL, Supermemory namespace/status, the ready-to-copy Perfected Prompt, and key refinements made.
