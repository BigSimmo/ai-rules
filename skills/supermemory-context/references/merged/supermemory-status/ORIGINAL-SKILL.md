---
name: supermemory-status
description: Show Supermemory and local coding-memory connection status across Codex, Claude Code, and Antigravity. Use when the user asks whether Supermemory is connected, which account or space is active, memory hook health, or local 4-store status.
---


# Supermemory Status

## Local 4-Store & Supermemory Runtime Check

For instant local coding-memory and Supermemory policy status across all 4 repositories (`psychsift`, `ward-flow`, `caring-contacts`, `communication`), run:

    node "C:/Users/joshs/LocalNotes/BasicMemory/coding-runtime/memory-status.mjs"

## OAuth MCP status

Discover the tools actually exposed by the current host before invoking them. The
configured protocol names are `who_am_i` and `list_spaces` (exposed on `https://mcp.supermemory.ai/mcp`). This host may expose the
wrappers `mcp__codex_apps__supermemory_whoami` / `mcp__codex_apps__supermemory_listspaces` (Codex) or `mcp_supermemory_who_am_i` / `mcp_supermemory_list_spaces` (Antigravity/Claude). Use the returned callable and schema,
not an invented spelling or namespace.

Under applicable action-time authority, inspect account identity and the intended
accessible space with those tools (`josh_preferences`, `codex_continuity`, `psychsift_engineering`, `wardflow_design`, `caring_contacts_engineering`, `communication_engineering`). Skip hosted calls when the current scope holds
them or another owner is checking that account. Do not infer a grant from setup,
tool availability or these instructions.

Report separately: configured route, exposed tools, authenticated account,
confirmed accessible/writable space, and returned read/save evidence. File checks
and tool-name checks are not runtime connectivity or persistence proof.

If a wrapper cannot expose or invoke the supported identity/space operation,
report the exact upstream connector boundary. A prose correction does not repair
the wrapper; a working direct API probe does not prove the OAuth MCP path works.
Keep API reachability and MCP reachability separate.

## Optional legacy developer-API diagnostic

Only when that exact credential-reading and hosted-probe route is authorized:

    node ~/.codex/supermemory/status.js

This installed script uses its developer-API credential sources and performs
API/account probes; it does not invoke the current OAuth MCP status tools. Do not
run it merely to inspect OAuth configuration. Never print a full key; preserve
the script's masking. Do not create, copy, scrape or alter credentials.

Its static automatic-capture label or badge does not prove hook registration or
saving. Inspect only approved hook/source metadata and safe returned diagnostics
for that question; never read/upload transcripts or enable capture as a status check.

## Windows sandbox

For a separately authorized legacy diagnostic, use the host's normal scoped
approval route if its required selected files are blocked. Identify the exact
command and credential/probe purpose; preserve refusals and current holds.
Do not change sandbox, approval, access, provider or plugin settings.

Offline name check: 7 October 2026, selected Codex configuration and this host's
exposed tool metadata. No hosted call or client launch was made by that check.
