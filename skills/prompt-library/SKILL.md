---
name: prompt-library
description: "Use when storing, perfecting, updating, or recalling prompts in the prompt library (/store-prompt), including clinical/coding prompts, with secret stripping."
---

# Prompt Library

## Overview

**Canonical prompts live in Josh's Notion `Prompt Vault` under `Prompt Library`; Supermemory may hold only an optional, compact (< 1 KB) sanitized index card for cross-agent discovery.**

Every coding agent on this machine (Antigravity, Claude Code, Codex, Gemini CLI, Copilot CLI, Grok CLI, Grok Bot, Local Hermes) and Hermes Cloud (via `hermes-cloud-mirror`) follow this single pipeline so prompts are safe, polished, copy-ready, deduplicated, and discoverable everywhere.

**Violating the letter of these rules is violating their spirit.** Never improvise ad-hoc Notion pages, skip sanitization, skip the Perfection Pass, or rely on client-local auto-capture instead of explicit indexing.

## Modes (Select by User Request)

| Mode | Trigger Examples | Stages Run | Writes Allowed |
|---|---|---|---|
| **Capture / Store** | "store this prompt", "save prompt", `/store-prompt`, "add to prompt library" | Stages 1 to 5 (full pipeline) | Notion `Prompt Vault`, plus an optional card in 1 verified Supermemory namespace (Stage 5) |
| **Recall / Find** | "find saved prompt", "what was my prompt for..." | Stage 2 (read-only search across Notion + Supermemory) | None |
| **Refine-Only** | "perfect this prompt without saving", "rewrite this prompt only" | Stage 1 + Stage 4 only | None |

If the user asks to save a named prompt without pasting its body (e.g., *"Save my Ward Flow handover review prompt"*), inspect the current thread and local project rules/files first. Draft a structured prompt from verified repo conventions if absent, or ask Josh for the text if no context exists — never write `[PENDING USER INPUT]` placeholders or unresolved fetch-time template tokens into `Prompt Vault`.

## The 5-Stage Capture Pipeline

### Stage 1: Strip Secrets (Hard Gate)
1. Scan input for API keys, tokens, passwords and credentials. Clinical and patient content may be stored in his private Notion as Josh provides it, within the shared filter: never a UMRN/MRN beside a patient name, or a card, bank, TFN, Medicare or passport number, in archived drafts too. None of it goes in the Supermemory card.
2. Use `{{PLACEHOLDER}}` variables where they make the prompt reusable. Strip credentials completely (never leave real or sample keys inside stored prompts or comments).
3. If the user insists on storing live secrets, **refuse storage and stop**.
4. Run a final pre-write scan on both the Notion payload and Supermemory card before any write tool executes.

### Stage 2: Recall Notion + Supermemory
1. Query Notion `Prompt Vault` (`collection://4187889e-8a22-8105-9aed-000bae39807a`) exclusively for existing prompts with the same purpose or `Hermes Key`. *(Legacy `Hermes reusable prompts` is retired and must not be targeted.)*
2. Recall relevant durable style and domain constraints. For Recall / Find, search for the prompt's safe title or known topic key in the corresponding Stage 5 namespace using the host's approved, scoped Supermemory route. Use any card as a pointer and confirm the entry in Prompt Vault. If the route is unavailable, search Prompt Vault alone.

### Stage 3: Duplicate & Update Guard
- **Same purpose exists in `Prompt Vault`:** Update that existing page in place. Move the prior prompt text into `<toggle color="gray">Original Draft & Improvements Made</toggle>`, update `Last Refined` to today's ISO date, and, only if Stage 5 permits a card, replace the Supermemory card on the same `topic_key` using its replacement format.
- **Distinct specialization (clearly different inputs/outputs):** Create a new `Prompt Vault` entry, add a `<mention url="...">Related Prompt</mention>` cross-reference in `Usage, Best-Fit Mode & Guardrails`, and state the boundary for when to use each.

### Stage 4: Perfection + Compaction Pass
Read `references/perfection-rubric.md` and transform the draft before saving:
1. Structure into `ROLE & OBJECTIVE`, `INPUTS`, `RULES & GUARDRAILS`, `WORKFLOW` / `OUTPUT CONTRACT`, and `VERIFICATION`.
2. Replace vague adjectives ("make it good/aesthetic/smart") with observable criteria.
3. Parameterize variables with `{{UPPER_SNAKE_CASE}}` placeholders and a concrete `Inputs` table.
4. Enforce Australian English and domain guardrails (clinical boundary: draft aid only, clinician reviews every output; Ward Flow: synthetic data only).
5. Compact away filler without dropping original intent or explicit constraints (e.g., `"no semicolons"`).

### Stage 5: Save Notion + Index Compact Metadata in Supermemory
Read `references/notion-schema-and-format.md` for exact IDs, properties, and syntax.
1. **Write Notion (`Prompt Vault`):** Create or update the page using the exact Page-Shape Recipe below, then **fetch the page back** with `notion-fetch` to confirm properties, intact toggles, and intact code-fence rendering.
2. **Write Supermemory (Metadata Index Only)** If the host's current memory rules permit an explicit save, use its approved writer. Save at most one compact card (`< 1 KB`) to the single verified namespace. Keep the prompt body and raw code in Notion. If the approved writer is unavailable or refuses, report the Notion result and skip the card.
   - `josh_preferences` — general, clinical-template, or writing-style prompts
   - `codex_continuity` — general coding, agent, or meta-prompting workflows
   - `psychsift_engineering` / `wardflow_design` / `caring_contacts_engineering` / `communication_engineering` — project-scoped prompts (keep strictly isolated)
   - For clinical templates, use a general, filter-safe title, purpose, category and triggers. Omit clinical terminology, placeholder labels for patient data, patient details and all sample values. Skip the card if the remaining metadata cannot pass the filter or identify the page safely.
   - New card
     `YYYY-MM-DD. Prompt: <Title>. Purpose: <1-line>. Category: <Category>. Triggers: <triggers>. Placeholders: <list or none>. Hermes Key: <key or none>. Notion: <URL>.`
   - Replacement card
     `YYYY-MM-DD. Supersedes <previous ISO date> note. Prompt: <Title>. Purpose: <1-line>. Category: <Category>. Triggers: <triggers>. Placeholders: <list or none>. Hermes Key: <key or none>. Notion: <URL>.`
3. **Return:** Notion page link, Supermemory namespace/status, the ready-to-copy Perfected Prompt, and key refinements made.

## Notion Page-Shape Recipe (Required Order)

Set the page title in the `Prompt` database property; do not repeat `# Title` inside the body. Body blocks MUST appear in this exact order:

1. **Purpose Callout:** `<callout icon="🎯" color="blue_bg">` with 1–2 sentences stating what the prompt achieves and when to use it.
2. **Copy-Ready Prompt Box:** `#### Prompt` followed immediately by one fenced `txt` block. Use matching fences of three backticks or one more than the longest backtick run in the prompt, whichever is greater. This keeps the entire prompt in one copyable block.
3. **Inputs Table** *(include when `{{placeholders}}` exist; omit if none)*: 3-column pipe table `Placeholder | Meaning | Example`.
4. **Collapsed Reference Toggles** *(Notion `<toggle color="gray">`, never HTML `<details>`)*:
   - `Usage, Best-Fit Mode & Guardrails`
   - `Original Draft & Improvements Made` (sanitized original intent/draft + bulleted refinements)
   - `Hermes JSON Mirror` *(include only when sanitized and general/coding-safe)*

## Rationalizations That Break This Workflow

| Excuse | Reality |
|---|---|
| "I don't know the Notion IDs, so search and improvise a subpage under Prompts" | Improvising subpages fragments prompts and drops `Prompt Vault` filters. Use `references/notion-schema-and-format.md`. |
| "The user only gave a rough fragment or named a prompt, so save `[Insert prompt here]` as a Draft" | Draft placeholders pollute `Prompt Vault`. Inspect thread/repo context, run the Perfection Pass, or gather the text before writing. |
| "Put a status/metadata callout and Purpose heading above the copy box" | Buries the Copy button below the fold. Put only the 1-line `🎯` callout above `#### Prompt`, and put metadata in properties and collapsed toggles. |
| "Use HTML `<details><summary>` or triple backticks around nested code" | HTML `<details>` is not Notion-flavored Markdown, and a nested backtick run can close the copy box early. Use `<toggle color="gray">` and the fence length from the Page-Shape Recipe. |
| "Ask the user whether to duplicate or merge an overlapping prompt first" | Same purpose updates the existing `Prompt Vault` page in place with the prior version archived in its toggle; only distinct scopes get a second linked page. |
| "Skip slash-workflow sync because `.claude/commands` or `.codex/prompts` doesn't exist yet" | `scripts/sync_prompt_skill.py` creates missing target directories safely after checking for broken symlinks/junctions. |

## Red Flags — STOP and Fix Before Writing

- An API key (`sk-...`) or token anywhere in the payload
- Full prompt text or code snippet inside the Supermemory payload
- A copy-box fence at most as long as a backtick run inside the prompt
- HTML `<details>` or `# Title` heading inside the Notion page body
- Creating a second `Prompt Vault` page when an entry with the same purpose already exists
- Returning without fetching the saved Notion page back to verify rendering

## References & Sync Verification

- Notion IDs, 10-property SQL DDL, and Markdown templates: `references/notion-schema-and-format.md`
- Prompt restructuring and compaction rules: `references/perfection-rubric.md`
- Slash-workflow definition: `workflows/store-prompt.md`
- Cross-agent parity check (do not bypass): `python scripts/sync_prompt_skill.py --check`
