# Notion Schema & Format Reference (`Prompt Library` / `Prompt Vault`)

## Canonical Targets

| Target | ID / URL | Notes |
|---|---|---|
| Parent Workspace Hub (`⭐ Important`) | `2667889e8a2280e9b904fa9d98dab59c` | Existing pinned parent page |
| `🗂️ Prompt Library` (Hub Page) | `4187889e8a22817d843dfe25cdd44bf4` | Inline host for `Prompt Vault` + collapsed Legacy toggle |
| `Prompt Vault` (Database ID) | `4187889e8a22814c9bceddb660d9017a` | Inline database inside `Prompt Library` |
| `Prompt Vault` (Data Source URL) | `collection://4187889e-8a22-8105-9aed-000bae39807a` | Target for `notion-query-data-sources` & `notion-create-pages` (`parent.data_source_id`) |
| `💬 Prompts` (Legacy Pinned Page) | `3357889e8a2280559e98c7f8680bb878` | Preserve untouched; top callout links to `Prompt Library` |
| `Hermes reusable prompts` | `4187889e8a22818e8918cad746a49dae` | Read-only duplicate check & optional JSON mirror target |

> Verified canonical IDs are populated above; if any page is ever moved or unmounted, fetch `2667889e8a2280e9b904fa9d98dab59c` (`⭐ Important`) or search Notion for `"Prompt Library"` and `"Prompt Vault"` before writing, and never invent IDs.

---

## `Prompt Vault` Database Schema (10 Properties)

```sql
CREATE TABLE (
  "Prompt" TITLE,
  "Category" SELECT(
    'Coding & Agents':blue,
    'Clinical & Psychiatry':green,
    'Writing & Communication':purple,
    'Analysis & Review':orange,
    'Workflows & Automation':yellow,
    'Meta-Prompting':pink,
    'Personal & Reflection':gray
  ),
  "Project" SELECT(
    'Global':default,
    'PsychSift':blue,
    'Ward Flow':green,
    'Caring Contacts':purple,
    'Communication':orange,
    'Notion & Ops':brown
  ),
  "Pattern" SELECT(
    'Agent Workflow':blue,
    'Structured Output':purple,
    'Plan-First':yellow,
    'Audit & Review':orange,
    'Rewrite & Polish':pink,
    'Clinical Template':green,
    'Meta-Prompt':gray
  ),
  "Status" STATUS('Draft':gray:to_do, 'Active':green:complete, 'Archived':brown:complete),
  "Triggers" RICH_TEXT,
  "Placeholders" RICH_TEXT,
  "Hermes Key" RICH_TEXT,
  "Tags" MULTI_SELECT(
    'copy-ready':green,
    'hermes-ready':blue,
    'sanitized':gray,
    'supermemory-indexed':purple,
    'high-yield':orange
  ),
  "Last Refined" DATE
)
```

### Notion MCP Property Formatting Rules
- `Prompt`, `Category`, `Project`, `Pattern`, `Status`, `Triggers`, `Placeholders`, `Hermes Key`: plain JSON strings matching exact option spelling.
- `Tags`: JSON array of exact option strings (e.g., `["copy-ready", "sanitized", "supermemory-indexed"]`). Include `"hermes-ready"` only when general/coding-safe and paired with `Hermes Key`.
- `Last Refined`: split date keys `"date:Last Refined:start": "YYYY-MM-DD"` and `"date:Last Refined:is_datetime": 0`.
- Omit empty optional fields rather than writing empty strings.

---

## Notion-Flavored Markdown Page Template

Set the title via the `"Prompt"` property; never duplicate it as `# Title` at the top of `content`.

### Fence Escaping Rule (Critical)
- If the perfected prompt contains **no** triple backticks (` ``` `), wrap it in a standard ` ```txt ` block.
- If the perfected prompt **contains** any triple backticks (e.g., nested ` ```python ` or ` ```json ` blocks), wrap the outer copy box in **4 backticks** (` ````txt ` ... ` ```` `) so Notion's parser keeps the entire prompt inside one copyable code block.
- Always fetch the saved page back with `notion-fetch` to confirm the nested code block did not split the copy box.

### Exact Body Template

````markdown
<callout icon="🎯" color="blue_bg">
{{ONE_TO_TWO_SENTENCE_PURPOSE_AND_WHEN_TO_USE}}
</callout>

#### Prompt

````txt
{{SANITIZED_PERFECTED_PROMPT_TEXT}}
````

| Placeholder | Meaning | Example |
| --- | --- | --- |
| `{{PLACEHOLDER_ONE}}` | {{MEANING}} | `{{SYNTHETIC_EXAMPLE}}` |

<toggle color="gray">
**Usage, Best-Fit Mode & Guardrails**

- **Best-fit mode / model:** {{RECOMMENDED_MODE_AND_CLIENT_SCOPE}}
- **Safety & data boundaries:** {{PHI_SECRET_AND_PROJECT_ISOLATION_RULES}}
- **Related entries:** {{OPTIONAL_NATIVE_MENTION_LINKS}}
</toggle>

<toggle color="gray">
**Original Draft & Improvements Made**

**Original Draft (Sanitized):**
> {{SANITIZED_ORIGINAL_DRAFT_OR_INTENT_SUMMARY}}

**Improvements Made:**
- {{CONCRETE_IMPROVEMENT_1}}
- {{CONCRETE_IMPROVEMENT_2}}
</toggle>

<toggle color="gray">
**Hermes JSON Mirror**

```json
{
  "key": "{{HERMES_KEY}}",
  "title": "{{PROMPT_TITLE}}",
  "category": "{{CATEGORY}}",
  "project": "{{PROJECT}}",
  "triggers": ["{{TRIGGER_1}}", "{{TRIGGER_2}}"],
  "placeholders": ["{{PLACEHOLDER_ONE}}"],
  "status": "Active"
}
```
</toggle>
````

*(Omit the `Placeholder | Meaning | Example` table if the prompt has zero `{{placeholders}}`. Omit the `Hermes JSON Mirror` toggle for clinical-only or non-Hermes prompts.)*

---

## Duplicate Query & Update Workflow

1. Search `Prompt Vault` via `notion-query-data-sources` (`mode: "sql"`, table `"collection://4187889e-8a22-8105-9aed-000bae39807a"` with parameterized `?` bindings) and `notion-search` against `Hermes reusable prompts` (`4187889e8a22818e8918cad746a49dae`).
2. If updating an existing `Prompt Vault` entry:
   - Fetch the existing page first (`notion-fetch`).
   - Update only changed properties (`notion-update-page`, `command: "update_properties"`, refreshing `date:Last Refined:start`).
   - Update the body via `update_content` (or `replace_content` only when rewriting the whole prompt page after archiving the old prompt text inside `Original Draft & Improvements Made`).
   - Re-fetch to verify properties, body, and zero lost sections.
