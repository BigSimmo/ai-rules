# Prompt Perfection & Compaction Rubric

Apply this rubric during **Stage 4** to convert rough, messy, or ambiguous drafts into crisp, copy-ready prompts without bloating them.

## 1. Structural Skeleton (Operational Order)

Organize every non-trivial prompt into explicit, scannable sections (omit sections that genuinely add zero value for ultra-short rewrites):

1. `ROLE & OBJECTIVE`: One sentence defining the persona/capability and single clear outcome.
2. `INPUTS`: Explicit `{{UPPER_SNAKE_CASE}}` placeholders with expected type or valid options.
3. `RULES & GUARDRAILS`: Separate instructions from data and state the hard constraints. For rewrites and extraction, use the provided input only unless the task says otherwise. For research, coding or creative work, use relevant knowledge and sources already authorised for the task. Distinguish evidence from assumptions. Mark missing supplied details as `[Not provided]`. Never invent a result or claim a check ran without evidence. Stricter domain limits still apply.
4. `WORKFLOW` or `STRUCTURE`: Numbered execution steps or ordered output sections.
5. `OUTPUT CONTRACT`: Exact format, tone, length target, and formatting bans (e.g., no semicolons, JSON-only).
6. `VERIFICATION`: Concrete self-check criteria before returning the result.

## 2. Translation Rules (Rough Draft -> High-Signal Prompt)

| Rough Pattern | Perfected Form |
|---|---|
| Patient name, UMRN, DOB, site | Parameterize as `{{PATIENT_NAME}}`, `{{UMRN}}`, `{{HOSPITAL_OR_SERVICE}}` when the prompt is meant to be reusable; keep as given if Josh wants it stored as is, but never a UMRN beside a name (synthetic fixture for Ward Flow). |
| API key, password, token, secret URL | Remove completely; note runtime env/secret store outside prompt text. |
| `"make it good"` / `"be smart"` | Specify observable criteria: structure, audience, precision, max length, verification step. |
| `"be concise"` | State concrete shape: bulleted sections, 1-2 sentences per item, zero filler preamble. |
| `"no semicolons"` / `"no em dashes"` | Make it an explicit negative formatting constraint in `OUTPUT CONTRACT` AND ensure the prompt text itself obeys it. |
| Conflicting wishes | Resolve into an explicit priority order (e.g., `1. Clinical accuracy, 2. Conciseness, 3. Tone`). |
| Unspecified language/locale | Default to **Australian English** spelling and WA/Australian clinical terminology for clinical or general writing prompts. |

## 3. Domain-Specific Guardrails

- **Clinical & Psychiatry:** Explicitly state `"Drafting aid only; clinician reviews and signs off every output. Do not invent doses, dates, risks, or follow-up plans absent from {{CLINICAL_NOTES}}."`
- **Ward Flow:** State `"Synthetic data only; never connect to PsychSift data or live patient records."`
- **Coding & Agents:** Require read-before-edit, file/symbol verification, and post-edit check execution; avoid speculative claims.
- **Writing & Communication:** Enforce positive output structure, plain Australian English, and Josh's explicit punctuation constraints (e.g., no semicolons or em dashes when requested).

## 4. Compaction Pass (Mandatory Before Saving)

After drafting the structured prompt:
1. Delete redundant restatements across `ROLE`, `RULES`, and `OUTPUT CONTRACT`.
2. Replace wordy prose explanations with tight bullets or pipe lists (`Option A | Option B | Option C`).
3. Prefer positive shape specs (`"Return 5 numbered sections: ..."`) over long `"don't..."` lists, keeping prohibitions only for hard constraints (`"Use zero semicolons"`).
4. Verify every original user constraint (such as `"concise"` or `"no semicolons"`) survived compaction intact.
5. Confirm every `{{PLACEHOLDER}}` referenced in the prompt appears in the Notion `Placeholders` property and `Inputs` table.
