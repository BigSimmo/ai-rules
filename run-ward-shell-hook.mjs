#!/usr/bin/env node
// One Node process per hook event for Claude Code and Codex on Windows.
// Input remains data. No payload command is evaluated and no new permission is granted.
//
//   node run-ward-shell-hook.mjs guard   <claude|codex>   PreToolUse: deletion guard + Ward boundary
//   node run-ward-shell-hook.mjs session <claude|codex>   SessionStart: ownership + Ward context
//   node run-ward-shell-hook.mjs <legacy-target>          Codex targets kept for compatibility
//
// The deletion guard runs in-process (protect-ward-flow.mjs, ~1 ms). Its Bash reference copy,
// ~/.claude/hooks/protect-ward-flow.sh, is no longer spawned: it took 2-7 s per checked command,
// and bare `bash` on this PC is WSL's bash, which cannot read C:/ paths (a bare call fails open).
import { readFileSync } from "node:fs";
import { protectDecision } from "./protect-ward-flow.mjs";

// Loaded on demand, so a fault in the boundary module cannot take the deletion guard down with it.
let hostHooks;
async function host() {
  hostHooks ??= await import("./ward-host-hooks.mjs");
  return hostHooks;
}
const parsePayload = raw => {
  try {
    const value = JSON.parse(raw || "{}");
    return value && typeof value === "object" && !Array.isArray(value) ? value : null;
  } catch {
    return null;
  }
};

async function codexPermits() {
  try {
    const mod = await import("file:///C:/Users/joshs/.codex/hooks/ward-boundary.mjs");
    await mod.ensureScopeModules?.();
    return { permitsRailway: mod.scopedRailway, permitsSupabase: mod.scopedSupabase,
      permitsProviderRead: mod.scopedProviderRead };
  } catch {
    return {}; // No grant file or module: the conservative boundary applies.
  }
}

function emit(event, { deny, context } = {}) {
  if (!deny && !context) return;
  const output = { hookEventName: event };
  if (deny) {
    output.permissionDecision = "deny";
    output.permissionDecisionReason = deny;
  }
  if (context) output.additionalContext = context;
  process.stdout.write(JSON.stringify({ hookSpecificOutput: output }) + "\n");
}

async function main() {
  const [target, hostArg] = process.argv.slice(2);
  const raw = readFileSync(0, "utf8");
  // Guard decisions inspect executable source rather than infer safety from whole-payload size.
  // Literal file content may be large; an oversized executable request must not skip inspection.
  if (!["guard", "protect-ward-flow"].includes(target) && Buffer.byteLength(raw) > 32 * 1024 * 1024) return;
  const hostName = hostArg ?? "codex";
  if (!["claude", "codex"].includes(hostName)) {
    process.stderr.write("Unknown Ward hook host\n");
    process.exit(2);
  }
  const payload = parsePayload(raw);

  if (target === "guard" || target === "protect-ward-flow") {
    // Narrow exception (10 Nov 2026, Josh): already-merged Ward-Flow remote branch clean-up.
    // True only when the WHOLE request is allowed fetch/ls-remote/push --delete; else both guards run unchanged.
    if (target === "guard" && hostName === "claude" && payload && /\bgit\b/.test(raw) && /fetch|ls-remote|--delete/.test(raw)) {
      try {
        const { mergedBranchCleanupAllowed } = await import("./ward-merged-branch-cleanup.mjs");
        if (mergedBranchCleanupAllowed(payload)) return;
      } catch {}
    }
    const protectDeny = protectDecision(raw);
    if (protectDeny) return emit("PreToolUse", { deny: protectDeny });
    if (target === "protect-ward-flow") return;
    if (!/push|\bgh\b|railway|supabase|\bfetch\b|\bpull\b|\bclone\b|ls-remote|\bremote\b|\bsubmodule\b|12005555-6729-45da-92ca-8f263eb3efc8|\\u(?:[0-9a-f]{4}|\{[0-9a-f]+\})/i.test(raw)) return;
    const permits = hostName === "codex" ? await codexPermits() : {};
    return emit("PreToolUse", { deny: (await host()).assessBoundary(payload, hostName, permits) });
  }
  const { assessModel, ownershipContext, wardContext } = await host();
  if (target === "session") {
    const context = [ownershipContext(payload), wardContext(payload)].filter(Boolean).join("\n\n");
    return emit("SessionStart", { context });
  }
  if (target === "session-start-ownership") return emit("SessionStart", { context: ownershipContext(payload) });
  if (target === "ward-fold-debt") return emit("SessionStart", { context: wardContext(payload) });
  if (target === "require-subagent-model") {
    return emit("PreToolUse", assessModel(payload, hostName, process.env.CLAUDE_ALLOW_INHERITED_MODEL === "1") || {});
  }
  process.stderr.write("Unknown Ward hook bridge target\n");
  process.exit(2);
}

const direct = process.argv[1] && /run-ward-shell-hook\.mjs$/i.test(process.argv[1].replaceAll("\\", "/"));
if (direct) await main();
