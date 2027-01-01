---
description: Sanitize, perfect, deduplicate, and store a prompt in Notion Prompt Library with an optional compact Supermemory index card
---

# `/store-prompt` Workflow

Follow the **`prompt-library`** skill strictly for every `/store-prompt` invocation.

## Invocation Arguments
- Use supplied prompt text or the latest draft in this conversation. For a named prompt without a body, check the conversation and verified project rules or files as described in the skill. Ask for the text only if those sources give too little context to draft it.

## Required Execution Sequence
1. **Strip Secrets (Hard Gate)** Remove credentials, keys and tokens completely. Keep runtime secret handling outside the prompt. Apply Stage 1 of the skill to each destination.
2. **Recall Context** Follow Stage 2 of the skill to find existing matches in Notion `Prompt Vault` and search the relevant Supermemory namespace.
3. **Duplicate / Update Check:** Update an existing matching `Prompt Vault` page in place (archiving the prior version in its collapsed toggle and updating `Last Refined`) rather than creating a duplicate.
4. **Perfection + Compaction Pass:** Apply `../references/perfection-rubric.md` (operational structure, `{{PLACEHOLDER}}` inputs, Australian English, zero filler, preserved intent).
5. **Save & Verify:**
   - Follow the skill's Page-Shape Recipe, including the `Inputs` table only when placeholders exist. Use matching fences longer than any backtick run in the prompt, with a minimum of three backticks. Fetch the page back to verify the structure.
   - Follow the skill's Stage 5 for the optional metadata card and report whether the host's approved route saved it.
6. **Report:** Return the Notion page URL, Supermemory namespace/status, the ready-to-copy Perfected Prompt, and key refinements made.
