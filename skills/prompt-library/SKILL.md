---
name: prompt-library
description: Use when the user asks to store a prompt, save a prompt, add to prompt library, perfect and save a prompt, update a saved prompt, find or recall a saved prompt, or invokes /store-prompt, including messy clinical, coding, or cross-agent prompts, or when tempted to save prompts to ad-hoc pages or skip sanitization.
---

# Prompt Library

## Overview

**Canonical prompts live in Josh's Notion `Prompt Vault` under `Prompt Library`; Supermemory holds only a compact (< 1 KB) sanitized index card for cross-agent discovery.**

Every coding agent on this machine (Antigravity, Claude Code, Codex, Gemini CLI, Cursor, OpenCode, Copilot CLI, Grok CLI, Grok Bot, Trae, CommandCode, Local Hermes) and Hermes Cloud (via `hermes-cloud-mirror`) follow this single pipeline so prompts are safe, polished, copy-ready, deduplicated, and discoverable everywhere.

**Violating the letter of these rules is violating their spirit.** Never improvise ad-hoc Notion pages, skip sanitization, skip the Perfection Pass, or rely on client-local auto-capture instead of explicit indexing.

## Modes (Select by User Request)

| Mode | Trigger Examples | Stages Run | Writes Allowed |
|---|---|---|---|
| **Capture / Store** | "store this prompt", "save prompt", `/store-prompt`, "add to prompt library" | Stages 1 to 5 (full pipeline) | Notion `Prompt Vault` + 1 verified Supermemory namespace |
| **Recall / Find** | "find saved prompt", "what was my prompt for..." | Stage 2 (read-only search across Notion + Supermemory) | None |
| **Refine-Only** | "perfect this prompt without saving", "rewrite this prompt only" | Stage 1 + Stage 4 only | None |

If the user asks to save a named prompt without pasting its body (e.g., *"Save my Ward Flow handover review prompt"*), inspect the current thread and local project rules/files first. Draft a structured prompt from verified repo conventions if absent, or ask Josh for the text if no context exists — never write `[PENDING USER INPUT]` placeholders or unresolved fetch-time template tokens into `Prompt Vault`.

## The 5-Stage Capture Pipeline

### Stage 1: Sanitize PHI & Secrets (Hard Gate)
1. Scan input for patient identifiers (names, UMRNs, DOBs, addresses, patient-linked hospital sites), API keys, tokens, passwords, and private URLs/credentials.
2. Replace clinical/private specifics with explicit `{{PLACEHOLDER}}` variables or synthetic examples. Strip credentials completely (never leave real or sample keys inside stored prompts or comments).
3. If the user insists on storing unredacted PHI or live secrets, **refuse storage and stop**.
4. Run a final pre-write scan on both the Notion payload and Supermemory card before any write tool executes.

### Stage 2: Recall Notion + Supermemory
1. Query Notion `Prompt Vault` (`collection://4187889e-8a22-8105-9aed-000bae39807a`) and `Hermes reusable prompts` (`4187889e8a22818e8918cad746a49dae`) for existing prompts with the same purpose or `Hermes Key`.
2. Recall Supermemory `josh_preferences` (plus the single verified project namespace if project-scoped) for durable style and domain constraints (Australian English, any active punctuation preferences such as zero semicolons/em dashes when requested, synthetic-only Ward Flow rules).

### Stage 3: Duplicate & Update Guard
- **Same purpose exists in `Prompt Vault`:** Update that existing page in place. Move the prior prompt text into `<toggle color="gray">Original Draft & Improvements Made</toggle>`, update `Last Refined` to today's ISO date, and post an updated Supermemory card on the same `topic_key` starting with `Supersedes YYYY-MM-DD note:`.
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
2. **Write Supermemory (Metadata Index Only):** Save one compact card (`< 1 KB`, never full prompt body or raw code snippets) to the single verified namespace:
   - `josh_preferences` — general, clinical-template, or writing-style prompts
   - `codex_continuity` — general coding, agent, or meta-prompting workflows
   - `psychsift_engineering` / `wardflow_design` / `caring_contacts_engineering` / `communication_engineering` — project-scoped prompts (keep strictly isolated)
   - Required format:
     `YYYY-MM-DD. Prompt: <Title>. Purpose: <1-line>. Category: <Category>. Triggers: <triggers>. Placeholders: <list or none>. Hermes Key: <key or none>. Notion: <URL>.`
3. **Return:** Notion page link, Supermemory namespace/status, the ready-to-copy Perfected Prompt, and key refinements made.

## Notion Page-Shape Recipe (Required Order)

Set the page title in the `Prompt` database property; do not repeat `# Title` inside the body. Body blocks MUST appear in this exact order:

1. **Purpose Callout:** `<callout icon="🎯" color="blue_bg">` with 1–2 sentences stating what the prompt achieves and when to use it.
2. **Copy-Ready Prompt Box:** `#### Prompt` followed immediately by one fenced code block (` ```txt ` normally, or **4-backtick outer fence** ` ````txt ` whenever the prompt itself contains triple backticks) so Notion's native Copy button grabs the entire prompt in one click.
3. **Inputs Table** *(include when `{{placeholders}}` exist; omit if none)*: 3-column pipe table `Placeholder | Meaning | Example`.
4. **Collapsed Reference Toggles** *(Notion `<toggle color="gray">`, never HTML `<details>`)*:
   - `Usage, Best-Fit Mode & Guardrails`
   - `Original Draft & Improvements Made` (sanitized original intent/draft + bulleted refinements)
   - `Hermes JSON Mirror` *(include only when sanitized and general/coding-safe)*

## Rationalizations That Break This Workflow

| Excuse | Reality |
|---|---|
| "Auto-capture in Antigravity/Claude/Codex/Hermes is enough; skip explicit Supermemory save" | Each client writes auto-capture to its own container (`hermes` vs repo+personal). Cross-agent recall fails without an explicit `< 1 KB` index card in the shared verified namespace. |
| "I don't know the Notion IDs, so search and improvise a subpage under Prompts" | Improvising subpages fragments prompts and drops `Prompt Vault` filters. Use `references/notion-schema-and-format.md`. |
| "The user only gave a rough fragment or named a prompt, so save `[Insert prompt here]` as a Draft" | Draft placeholders pollute `Prompt Vault`. Inspect thread/repo context, run the Perfection Pass, or gather the text before writing. |
| "Put a status/metadata callout and Purpose heading above the copy box" | Buries the Copy button below the fold. Put only the 1-line `🎯` callout above `#### Prompt`, and put metadata in properties and collapsed toggles. |
| "Use HTML `<details><summary>` or triple backticks around nested code" | HTML `<details>` is not Notion-flavored Markdown, and triple backticks prematurely close nested ` ``` ` blocks. Use `<toggle color="gray">` and ` ````txt `. |
| "Ask the user whether to duplicate or merge an overlapping prompt first" | Same purpose updates the existing `Prompt Vault` page in place with the prior version archived in its toggle; only distinct scopes get a second linked page. |
| "Skip slash-workflow sync because `.claude/commands` or `.codex/prompts` doesn't exist yet" | `scripts/sync_prompt_skill.py` creates missing target directories safely after checking for broken symlinks/junctions. |

## Red Flags — STOP and Fix Before Writing

- Real patient name, UMRN, DOB, address, or API key (`sk-...`, token) anywhere in the payload
- Full prompt text or code snippet inside the Supermemory payload
- Triple-backtick outer fence wrapping a prompt that contains ` ``` `
- HTML `<details>` or `# Title` heading inside the Notion page body
- Creating a second `Prompt Vault` page when an entry with the same purpose already exists
- Returning without fetching the saved Notion page back to verify rendering

## References & Sync Verification

- Notion IDs, 10-property SQL DDL, and Markdown templates: `references/notion-schema-and-format.md`
- Prompt restructuring and compaction rules: `references/perfection-rubric.md`
- Slash-workflow definition: `workflows/store-prompt.md`
- Cross-agent parity check (do not bypass): `python scripts/sync_prompt_skill.py --check`
