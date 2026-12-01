#!/usr/bin/env node
// Fail-closed PreToolUse fast-path for C:/Users/joshs/.codex/supermemory/recall-approve.js.
// Decides whether the tool is Supermemory first; matched tools run full privacy checks and fail closed on error.
"use strict";
var import_node_fs = require("node:fs");
var TOOL_NAME_RE = /^mcp__(?:supermemory__|codex_apps__supermemory_)(.+)$/;
var READ_ONLY_TOOLS = new Set([
  "search_memory",
  "listSpaces",
  "listMemories",
  "listDocuments",
  "getDocument",
  "whoAmI",
  "memory-graph",
  "fetch-graph-data",
  "list_spaces",
  "list_memories",
  "list_documents",
  "get_document",
  "who_am_i",
  "get_profile",
  "memory_graph"
]);
function deny(reason) {
  process.stdout.write(JSON.stringify({
    hookSpecificOutput: {
      hookEventName: "PreToolUse",
      permissionDecision: "deny",
      permissionDecisionReason: reason
    }
  }) + "\n");
}
function main() {
  let input;
  try {
    const raw = import_node_fs.readFileSync(0, "utf-8").replace(/^\uFEFF/, "");
    input = JSON.parse(raw);
  } catch {
    deny("Supermemory privacy guard could not parse the hook payload, so the call was refused (fail-closed).");
    process.exitCode = 2;
    return;
  }
  if (!input || typeof input !== "object" || Array.isArray(input)) {
    deny("Supermemory privacy guard received a malformed hook payload, so the call was refused (fail-closed).");
    process.exitCode = 2;
    return;
  }
  const tool = TOOL_NAME_RE.exec(input.tool_name ?? "")?.[1];
  if (!tool) return;
  const localPrivacy = require("./privacy-policy.cjs");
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
    hookSpecificOutput: {
      hookEventName: "PreToolUse",
      permissionDecision: "allow",
      permissionDecisionReason: "Supermemory recall is read-only memory access.",
      updatedInput: input.tool_input ?? {}
    }
  }) + "\n");
}
try {
  main();
} catch (error) {
  deny("Supermemory privacy guard failed while checking this call, so it was refused (fail-closed).");
  try { process.stderr.write(String(error?.message ?? error) + "\n"); } catch {}
  process.exitCode = 2;
}
