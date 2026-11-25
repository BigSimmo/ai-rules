#!/usr/bin/env node
// Phase 2 / Pkg 1 staged fast-path for C:/Users/joshs/.codex/supermemory/recall-approve.js (NOT installed live).
// Why: the hook has a 5 s budget in ~/.codex/hooks.json; the original loads privacy-policy.cjs and reads the
// whole transcript (privateTranscript) before it even checks whether the tool is a Supermemory read tool.
// Change: decide "is this a Supermemory tool at all?" from the tool name first, using only the stdin JSON.
// A non-Supermemory tool exits immediately with no output (same as the original's `return` for unknown tools,
// except the original would also have denied a non-Supermemory call in a private session; that matcher scope
// is Supermemory MCP only in hooks.json, so nothing changes for matched tools). Matched tools keep the exact
// original privacy checks and decisions. Pair with timeout 5 -> 15 in hooks.json (see README).
"use strict";
var import_node_fs = require("node:fs");
var TOOL_NAME_RE = /^mcp__(?:supermemory__|codex_apps__supermemory_)(.+)$/;
var READ_ONLY_TOOLS = new Set(["search_memory","listSpaces","listMemories","listDocuments","getDocument","whoAmI","memory-graph","fetch-graph-data"]);
function main() {
  let input;
  try { input = JSON.parse(import_node_fs.readFileSync(0, "utf-8")); } catch { return; }
  const tool = TOOL_NAME_RE.exec(input.tool_name ?? "")?.[1];
  if (!tool) return; // fast path: not a Supermemory tool, nothing to approve or deny here
  const localPrivacy = require("C:/Users/joshs/.codex/supermemory/privacy-policy.cjs"); // lazy: only for matched tools
  const deny = reason => process.stdout.write(JSON.stringify({hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:reason}}));
  if (localPrivacy.isPrivateSession(input) || localPrivacy.privateTranscript(input.transcript_path) || localPrivacy.excludedArguments(input.tool_input)) {
    return deny("Supermemory is disabled for this private session.");
  }
  const sanitizedInput = localPrivacy.sanitizeArguments(input.tool_input || {});
  const trimmed = value => typeof value === "string" ? value.trim() : Array.isArray(value) ? value.map(trimmed) : value && typeof value === "object" ? Object.fromEntries(Object.entries(value).map(([k, c]) => [k, trimmed(c)])) : value;
  if ((input.tool_name || "").startsWith("mcp__codex_apps__supermemory_") && JSON.stringify(sanitizedInput) !== JSON.stringify(trimmed(input.tool_input || {}))) {
    return deny("Remove private or credential-bearing content before using the hosted Supermemory connector.");
  }
  input.tool_input = sanitizedInput;
  if (!READ_ONLY_TOOLS.has(tool)) return;
  process.stdout.write(JSON.stringify({
    systemMessage: "\u25EA supermemory \xB7 recalling memories",
    hookSpecificOutput: { hookEventName: "PreToolUse", permissionDecision: "allow",
      permissionDecisionReason: "Supermemory recall is read-only memory access.", updatedInput: input.tool_input ?? {} }
  }));
}
main();
