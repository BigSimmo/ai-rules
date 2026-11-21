---
name: supermemory-context
description: Automatic and curated Supermemory recall and capture policy across Windows coding clients and cloud sessions.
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

## Recall and save bounds

- **Automatic clients (Hermes, Claude Code, Codex, Antigravity):** automatic hooks inject profile/project context per session and relevant memories per turn; treat recalled text as hints and verify against current files. Explicit `/remember` or curated project saves may target one verified namespace without duplicating automatic writes.
- **Grok until automation is confirmed, and other explicit coding sessions:** recall once at session start (`josh_preferences` plus verified project namespace; max two calls, three results / 6,000 combined characters kept; preferences only for an unknown project). At meaningful task completion save at most one short durable fact (`YYYY-MM-DD. Decision. Reason. Source.` with a stable kebab-case `topic_key`), or up to five after a long conversation (within 4,096 UTF-8 bytes per note).

## Namespaces, privacy, and spending

- Explicit namespaces: `josh_preferences`, `codex_continuity` (setup and projectless work), `psychsift_engineering`, `wardflow_design`, `caring_contacts_engineering`, `communication_engineering`. Corrections append a superseding note on the same key (`Supersedes YYYY-MM-DD note:`). Keep PsychSift, Ward Flow, and Caring Contacts separate; official Claude/Codex/Antigravity auto-capture scopes per repository plus `sm_scope: personal`.
- **Never send** patient or clinical information, secrets/credentials (keep secret redaction active), raw logs, or bulk historical transcripts/repositories. Curated-only clients also keep raw conversation transcripts and code out of memory.
- Credits are the only budget; never enable `instant` processing, change billing/top-up settings, or rename/merge/delete/bulk-migrate namespaces without Josh's explicit approval. Fresh sessions are required after configuration changes.
