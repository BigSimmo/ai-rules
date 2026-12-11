---
name: clinical-rag
description: Query Josh's unified 4,000+ doc clinical OCR + RAG library (WA Health SOPs, MHA 2014 forms, dosing tables, flowcharts) via clinical-rag MCP before answering clinical protocol or prescribing questions.
---

# Clinical OCR & RAG Library (`clinical-rag`)

Use the `clinical-rag` MCP server as the source of truth for Josh's unified clinical guidelines, WA Health SOPs, dosing/monitoring tables, Mental Health Act 2014 (WA) forms/procedures, and treatment flowcharts. All 4,000+ active non-patient documents are unified under `BUCKET_1_PUBLIC_LITERATURE_COLAB_OK` across local (`127.0.0.1:8748` via `clinical_rag_mcp_shim.py`; Codex hub `:8746`) and authenticated cloud endpoints (`https://mcp.joshsimpson.me/rag/mcp`, `/rag-private/mcp`, `/mcp`; 24/7 `public_rag_search` / `public_rag_answer` edge fallback when PC is offline).

## Tool Workflow (Progressive Disclosure)
1. **Search first:** Call `search_clinical_library` with focused clinical keywords (`query`), using `tables_only: true` for doses, titration schedules, or lab monitoring thresholds, plus optional `topic` or `population`.
2. **Inspect exact structure:** Call `get_document_map` for a hit's `doc_id` to see sections, tables, and figures.
3. **Read verbatim source:** Call `get_section_or_table` for the exact `section_id` or `table_id` before summarizing doses, rules, or criteria.
4. **Flowcharts & diagrams:** Locally, call `search_flowcharts` for algorithms, Mermaid diagrams, and 300 DPI PNG crop paths.
5. **Grounded synthesis / status:** Use `answer_clinical_question` for verified extractive synthesis (dose & lab-unit checked) and, locally, `list_library_status` for inventory, topics, overdue alerts, and sanitized `rag_gaps.jsonl`.

## Mandatory Clinical Safety & Citation Rules
- **Obey `agent_safety.banner_code` on every response:**
  - `OVERDUE_GUIDELINE_VERIFY_INTRANET`: Surface a prominent warning that the matched guideline's review date has passed and must be verified on the live WA Health intranet before clinical use (see `docs/OVERDUE_GUIDELINES_LEDGER.md` in the clinical OCR repo — overdue docs are retained and flagged, never silently dropped).
  - `NO_LOCAL_GUIDELINE_FOUND`: Stop and state plainly that no local guideline covers the query. Never guess or fill clinical gaps from memory.
- **Heed OCR Review Flags (`agent_safety.has_ocr_review_flags` / `review_flags_count > 0`):** When any hit reports `review_flags_count > 0` (`ocr_flagged_doc_ids`), prominently caution the reader and verify critical doses, lab thresholds, or form fields against the source PDF or live WA Health intranet.
- **Verbatim accuracy & citations:** Cite exact sources as `[doc_id | p.X | Section]`. Never alter doses, schedules, lab thresholds, or units (`cells/mm³`, `×10⁹/L`, `mg/day`, `mg/L`).
- **Privacy hard line:** Never send identifiable patient data (UMRNs, patient names + DOB/clinical details) or `phi_flags != 0` records to external LLMs, emails, Google Drive, or Supermemory.

## Two-Brain Rule (Clinical RAG vs. Supermemory)
- **Do NOT** copy raw OCR chunks, tables, or WA Health SOP text into Supermemory. Keep full-text lookup, tables, figures, and citations inside `clinical-rag`.
- Reserve **Supermemory** strictly for high-level dated inventory/decision cards (`codex_continuity`), explicitly distilled non-PHI clinical pearls, and periodic missing-guideline queues (`rag_gaps.jsonl`).
