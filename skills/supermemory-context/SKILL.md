---
name: supermemory-context
description: Automatic and curated Supermemory recall, capture, pilot lookup, and Hermes handover policy.
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
---

# Supermemory workflow

Apply this policy automatically in every coding-agent chat, including fresh chats, new projects, and projectless work; no user reminder is needed. Read `C:/Users/joshs/ai-rules/curated-supermemory-saving.md` for the current canonical rules.

## Routes (one active automatic writer per client)

- **Hermes (Windows & Cloud):** native `supermemory` memory provider plugin (`auto_recall` and `auto_capture` on its primary container `hermes`, plus explicit `supermemory_*` tools).
- **Claude Code (`~/.claude`):** official `supermemory@supermemory-plugins` plugin (`supermemoryai/claude-supermemory`: `SessionStart`, `UserPromptSubmit`, `PreToolUse`, `Stop` automatic recall/capture with `redactSecrets` + hosted `supermemory` MCP proxy). Legacy `lifecycle.py` hooks are retired; `curated-save-only` stays read-only/inactive as a writer.
- **Codex (`~/.codex`):** official `codex-supermemory` default hooks (`session-start.js`, `recall.js`, `flush.js`, `recall-approve.js`), default `supermemory.json` auto-recall/auto-capture (`recallMode: "direct"`, `injectProfile: true`, `captureEveryNTurns: 0`), and full `supermemory` MCP read/write tools. Legacy `lifecycle.py` hooks are retired; `curated-save-only` stays read-only/inactive as a writer. Verify the installed capture revision and its synthetic redaction evidence before relying on message-body filtering; never expose raw credentials or clinical data in prompts or replies.
- **Antigravity (`~/.gemini/config`):** hosted Supermemory MCP (`https://mcp.supermemory.ai/mcp`) plus automatic `SessionStart`, `PreInvocation`, `PreToolUse` (local privacy/secret guard scoped to `supermemory` MCP calls), and `Stop` hooks (`C:/Users/joshs/.gemini/config/hooks/supermemory_hook.py` with secret redaction and PHI/credentials/log exclusion). Legacy `supermemory-summary-policy` (`lifecycle.py`) is retired and `curated-save-only` is read-only/retired as a writer.
- **Grok CLI (Windows):** hosted authenticated Supermemory MCP; `curated-save-only` is retired. Until automatic recall/capture is verified, use the explicit cloud/dot recall/save bounds below. Cloud Grok Bot is a separate runtime and follows its verified scoped route; do not infer its setup from the CLI.
- **Cloud/dot and other clients:** use the currently supported authenticated Supermemory route with an explicit verified namespace; preserve one automatic writer and never reinstate a retired route from an old client example.

## Recall, Lookup, and Save Bounds

- **Automatic clients (Hermes, Claude Code, Codex, Antigravity):** automatic hooks inject profile/project context per session and relevant memories per turn; treat recalled text as hints and verify against current files, git state, Paperclip (every task and agent request; Crosswalk only for Josh's inbox and mail, reaching Grok Bot and Dot (post naming the JOSA issue) and the map; deferred and lessons are Paperclip projects; never tasks; Notion is Docs-only plus read-only Rules Register mirror), and canonical rule files. Explicit `/remember` or curated project saves may target one verified project or tooling namespace (plus `josh_preferences` on approved local routes) without duplicating automatic writes.
- **Grok until automation is confirmed, and other explicit coding sessions:** recall once at session start (`josh_preferences` plus verified project namespace; max two calls, three results / 6,000 combined characters kept; preferences only for an unknown project). At meaningful task completion save at most one short durable fact (`YYYY-MM-DD. Decision. Reason. Source.` with a stable kebab-case `topic_key`), or up to five after a long conversation (within 4,096 UTF-8 bytes per note).
- **Pilot Lookup (`josh_preferences` 12-doc index, regular chats only):** For questions on the OpenClaw repair archive, cross-agent workflow pilot, Grok save connectivity, Hermes prompt-library selection, communication models, or disagreement frameworks:
  - In Windows Codex: run `python C:/Users/joshs/.codex/scripts/supermemory-pilot-search.py --help` (or use bundled Python from `load_workspace_dependencies`), select the matching lookup, and verify its source ID and status.
  - Otherwise locally (no private/uncertain session): select eligible source IDs via `C:/Users/joshs/Documents/Codex/2026-11-21/can/outputs/supermemory-pilot-catalogue.json`, `supermemory-topic-index.html`, and `supermemory-label-trial-results.md` (re-check the folder exists before use), the private Notion skill `"Retrieve a Supermemory pilot source"`, or Crosswalk `files.get` on `joshagentshq` path `memory/pilot-retrieval.md`. Reopen the selected source via scoped access only in a confirmed regular session, and report local selection and live check separately.
  - Current vs. superseded OpenClaw archive pilot doc: current is `mYDb3L9vJWL4pR2P64iTVu`; predecessor is `MrrACAFQpfkKkVwB6QWqWc`. Verify the owning source before treating dated index entries as current.
- **Long Chats (Windows Hermes):** On a long-session signal, observed compaction, ~20 substantive exchanges, or repeated context recovery, load `long-session-handover` (fallback: `C:/Users/joshs/AppData/Local/hermes/skills/josh-ops/long-session-handover/SKILL.md`). Keep automatic compaction and the single native `supermemory` provider active, write a task-owned handover (no secrets), and recommend `/new` rather than auto-resetting or restarting the gateway.

## Namespaces, Privacy, and Spending

- Explicit namespaces: `josh_preferences`, `codex_continuity` (setup and projectless work), `psychsift_engineering`, `wardflow_design`, `caring_contacts_engineering`, `communication_engineering`. Corrections append a superseding note on the same key (`Supersedes YYYY-MM-DD note:`). Keep PsychSift, Ward Flow, and Caring Contacts separate; official Claude/Codex/Antigravity auto-capture scopes per repository plus `sm_scope: personal`.
- **Never send** identifiable patient/clinical consultation records (UMRN, identifiable patient names, identifiable patient mail), secrets/credentials (keep secret redaction active), raw logs, or bulk historical transcripts/repositories. Non-patient WA Health guidelines, SOPs, hospital workflows, and operational/tooling notes are allowed. Curated-only clients also keep raw conversation transcripts and code out of memory.
- Supermemory Pro is active; never enable `instant` processing, change billing/top-up settings, or rename/merge/delete/bulk-migrate namespaces without Josh's explicit approval. Fresh sessions are required after configuration changes.
