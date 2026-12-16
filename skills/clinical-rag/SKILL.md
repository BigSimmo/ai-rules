---
name: clinical-rag
description: Query Josh's clinical OCR + RAG library (public clinical guidelines, WA Health SOPs, MHA 2014 forms, dosing tables, flowcharts) via clinical-rag MCP before answering clinical protocol or prescribing questions.
metadata:
  owner: ai-rules
  version: "2.0.0"
  last-verified: "2026-12-16 antigravity: Track A3 unification (Decision 2A + JOSA-542 answer integrity)"
---

# Clinical OCR & RAG Library (`clinical-rag`)

Use the `clinical-rag` MCP server as the source of truth for Josh's clinical guidelines, WA Health SOPs, dosing/monitoring tables, Mental Health Act 2014 (WA) forms/procedures, and treatment flowcharts.

## Corpus Tiers & Access Boundaries (Decision 2A)
- **Local PC (`127.0.0.1:8748` via `clinical_rag_mcp_shim.py`; Codex hub `:8746/clinical-rag`):** Full **`B1 + B2 + B3`** corpus with read-tier safety checks.
- **Cloud Private (`/rag-private/mcp`, `https://mcp.joshsimpson.me/rag-private/mcp`, or Owner OAuth `/mcp`):** **`B1` (`1,297` public docs) + `B2` (`3,317` clean non-patient WA Health SOPs/guidelines, `phi_flags: 0`) only**, with `store_send` `patient_filter.py` screening active on every payload and Cloudflare private edge backup (`josh-private-rag`).
- **Cloud Public (`/rag/mcp`, `https://mcp.joshsimpson.me/rag/mcp`, & 24/7 Edge Fallback `public_rag_search` / `public_rag_answer`):** **`B1` (`1,297` public clinical literature/guideline docs) only**.
- **`BUCKET_3` (`67` sensitive/suspected/offline-only docs) and `phi_flags != 0` records:** **100% PC-only (`:8748` / `:8746`) — NEVER served in the cloud (`/rag-private/mcp` or `/rag/mcp`) and NEVER uploaded to Cloudflare R2/AI Search, Colab, or Google Drive.**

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
- **Answer integrity:** Treat abstention as no answer, never as verified evidence; do not expose incidental retrieval results as an answer. A missing or invalid review date is not evidence that a guideline is current. Check that cited passages address every part of a multi-part question, including population, timing and polarity: passage faithfulness alone does not establish completeness. Flag missing or conflicting facets and consult the original sources.
- **When changing answer-generation code:** Test complete, partial and refusal paths with synthetic evidence through each changed response wrapper. Assert unsupported or uncited claims and incidental hits are withheld while safety warnings remain visible; a safe core response can otherwise be undermined by its surrounding payload. For multi-clause and schedule parsing, test each citation independently, preserve baseline and recurrence as one schedule, and challenge omitted or altered timing, conflicting uncited evidence, and reordered or partial bundles; parser splits can silently change clinical meaning. Run relevant existing regressions and report the exact scope, stubs and untested live integrations; synthetic test success is not clinical sign-off.
- **Project advisories with evidence:** Derive answer-side review, authority, OCR and AI notices from evidence relevant to the published claims; do not copy arbitrary retrieval warnings or identifiers from incidental or withheld hits. On refusals, retain applicable safety cautions in generic form without exposing withheld material. Recompute dated status consistently across results, badges and banners, and treat missing or conflicting metadata conservatively.
- **Verify compatibility and relay boundaries:** Compare unchanged client responses case-by-case across the baseline and candidate, recording exact field deltas and genuine incompatibilities rather than treating an expected failure as a pass. Exercise each response wrapper and any mixed-version relay separately; a safe new core does not prove an older responder's raw payload is redacted.
- **Verbatim accuracy & citations:** Cite exact sources as `[doc_id | p.X | Section]`. Never alter doses, schedules, lab thresholds, or units (`cells/mm³`, `×10⁹/L`, `mg/day`, `mg/L`).
- **Privacy hard line:** Never send identifiable patient data (`UMRN+name`, `Patient documents`, Outlook patient mail, DOB/clinical details), quarantined `BUCKET_3` (`read_umrn_and_name` collisions), or `phi_flags != 0` records to external LLMs, cloud endpoints, Colab, emails, Google Drive, or Supermemory (and never send `BUCKET_2` to public `/rag/mcp`; verified `BUCKET_2` clean guidelines with `phi_flags == 0` are authorized for `/rag-private/mcp`, `josh-private-rag`, and Google Colab GPUs per Josh 16 Dec 2026).

## Two-Brain Rule (Clinical RAG vs. Supermemory)
- **Do NOT** copy raw OCR chunks, tables, or WA Health SOP text into Supermemory. Keep full-text lookup, tables, figures, and citations inside `clinical-rag`.
- Reserve **Supermemory** strictly for high-level dated inventory/decision cards (`codex_continuity`), explicitly distilled non-PHI clinical pearls, and periodic missing-guideline queues (`rag_gaps.jsonl`).
