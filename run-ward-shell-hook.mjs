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
//
// Fail closed (Stage 1, lane D): Claude Code treats any exit code other than 2 as "allow", so a guard
// that crashed used to let the tool call through. The `guard` and `protect-ward-flow` targets now turn
// any failure (a broken import, an exception, unreadable input) into a deny: a JSON deny on stdout,
// the reason on stderr and exit code 2. The deletion guard is imported inside that protection for the
// same reason. `session` and the other advisory targets keep their old fail-open behaviour.
import { readFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";

const GUARD_TARGETS = ["guard", "protect-ward-flow"];
const CRASH_REASON = "BLOCKED: the safety guard hook failed before it could check this tool call, so the call was refused. Nothing was run. Tell the user the guard needs repair (run the hook's tests in C:/Users/joshs/ai-rules); do not retry, disable or bypass the guard.";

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

function emit(event, { deny, ask, context } = {}) {
  if (!deny && !ask && !context) return;
  const output = { hookEventName: event };
  if (deny) {
    output.permissionDecision = "deny";
    output.permissionDecisionReason = deny;
  } else if (ask) {
    output.permissionDecision = "ask";
    output.permissionDecisionReason = ask;
  }
  if (context) output.additionalContext = context;
  process.stdout.write(JSON.stringify({ hookSpecificOutput: output }) + "\n");
}

async function main() {
  const [target, hostArg] = process.argv.slice(2);
  // A leading byte-order mark would make the input unreadable, and the mail check would be skipped (lane B, 22 Nov).
  const raw = readFileSync(0, "utf8").replace(/^﻿/, "");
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
    // 17 Nov 2026: the merged-branch clean-up exception (ward-merged-branch-cleanup.mjs) was retired.
    // The deletion guard now allows any remote branch delete whose live tip is held by another branch,
    // and the boundary allows git fetch/ls-remote everywhere, so the exception had nothing left to do.
    const { protectDecision, guardFileDecision, estopDecision, isEstopProtectedPath, executionCommandInput, DESKTOP_PROCESS_INPUT } = await import("./protect-ward-flow.mjs");
    const estopDeny = estopDecision(payload ?? raw);
    if (estopDeny) return emit("PreToolUse", { deny: estopDeny });
    // Stage 1.7 (21 Nov 2026, Josh approved the guard list): a change to a guard file, or a whole-file
    // overwrite inside Backups, asks Josh in Claude Code; Codex cannot ask, so it is refused there.
    // Bypass-permissions mode skips "ask" answers (seen live, 21 Nov 2026), so there the gate refuses instead.
    const bypass = /^(?:bypassPermissions|dontAsk)$/.test(String(payload?.permission_mode ?? ""));
    const overrideMode = hostName === "claude" && !bypass ? "ask" : "deny";
    const verdictOf = res => (!res ? null : typeof res === "string" ? { deny: res } : { [res.decision === "ask" ? "ask" : "deny"]: res.reason });
    const gate = reason => (hostName === "claude" && !bypass ? { ask: reason }
      : { deny: reason + (bypass ? " This session is in bypass-permissions mode, which skips approval prompts, so it is refused. Switch the session out of bypass mode and ask Josh." : "") });
    // RG58 (8 Dec 2026): assessModel retired; Agent calls pass through without model-omission denial.
    if (String(payload?.tool_name ?? "") === "Agent") return;
    const toolName = String(payload?.tool_name ?? "");
    const cmdInput = payload?.tool_input ?? payload?.toolInput;
    let shellCmd = "";
    if (cmdInput && typeof cmdInput === "object" && !Array.isArray(cmdInput)) {
      const selected = executionCommandInput(cmdInput, { processInput: DESKTOP_PROCESS_INPUT.test(toolName) });
      shellCmd = typeof selected.command === "string" && selected.command
        ? selected.command
        : (["command", "CommandLine", "commandLine", "script", "cmd", "code", "powershell", "input"].map(k => cmdInput[k]).find(v => typeof v === "string") ?? "");
    }
    const { evaluateHardstops } = await import("./hardstops.mjs");
    const { normalizeCommandVariants, inferProdOperation } = await import("./shared-guard-adapter.mjs");
    const cmdVariants = shellCmd ? normalizeCommandVariants(shellCmd, cmdInput?.shell) : [""];
    const hsOpts = {
      estopPath: process.env.HERMES_ESTOP_PATH || undefined,
      prodWindowPath: process.env.HERMES_PROD_OPEN_PATH || undefined,
      prodLogPath: process.env.HERMES_PROD_LOG_PATH || undefined,
      godmodeLockPath: process.env.HERMES_GODMODE_LOCK_PATH || path.join(os.homedir(), ".hermes", "godmode.lock.json"),
      secretKey: process.env.HERMES_APPROVAL_HMAC_KEY || undefined,
      joshTelegramId: process.env.JOSH_TELEGRAM_ID || undefined,
      hostId: process.env.HERMES_HOST_ID || hostName,
      installedHosts: String(process.env.HERMES_GODMODE_HOSTS || "").split(",").map(s => s.trim()).filter(Boolean),
      env: process.env,
    };
    const isMcpTool = /^mcp__/.test(toolName);
    for (const cmdVar of cmdVariants) {
      const hsReq = {
        command: cmdVar,
        toolName,
        toolInput: cmdInput && typeof cmdInput === "object" ? cmdInput : {},
      };
      if (typeof payload?.action === "string" && payload.action.trim()) hsReq.action = payload.action.trim();
      for (const k of ["tainted", "source", "provenance", "scope", "isMigration", "migrationId", "migration_id", "sqlSha256", "sql_sha256", "dbTarget", "db_target", "draftId", "draft_id", "contentSha256", "content_sha256", "r52Receipt", "approval", "migrationApproval"]) {
        if (payload?.[k] !== undefined) hsReq[k] = payload[k];
      }
      if (!hsReq.action && cmdVar) {
        const inferred = inferProdOperation(cmdVar);
        if (inferred) {
          hsReq.action = inferred.action;
          if (!hsReq.scope && inferred.scope) hsReq.scope = inferred.scope;
        }
      }
      if (isMcpTool && !hsReq.command) hsReq.command = "";
      const hsVerdict = evaluateHardstops(hsReq, hsOpts);
      const allowInteractiveDeleteOverride = hsVerdict.code === "PROTECTED_DELETE_BLOCKED"
        && hostName === "claude"
        && !bypass
        && /^\s*(?:CLAUDE_ALLOW_PROTECTED_DELETE=1\s|\$env:CLAUDE_ALLOW_PROTECTED_DELETE\s*=\s*["']?1["']?\s*;)/.test(shellCmd);
      if (!hsVerdict.allowed && !allowInteractiveDeleteOverride) {
        return emit("PreToolUse", { deny: hsVerdict.reason });
      }
    }
    const hookToolName = toolName;
    const hookToolSuffix = hookToolName.startsWith("mcp__") ? hookToolName.split("__").at(-1) : hookToolName;
    if (/^(?:Write|Edit|MultiEdit|NotebookEdit|write_file|edit_file|replace|replace_file_content|multi_replace_file_content|write_to_file|write|create_file|search_replace|hashline_edit|str_replace_editor)$/i.test(hookToolSuffix)) {
      const input = payload?.tool_input ?? payload?.toolInput ?? {};
      const target = [input.TargetFile, input.target_file, input.Path, input.path, input.file_path, input.filePath, input.notebook_path, input.file]
        .find(v => typeof v === "string" && v.trim());
      if (target) {
        let p = target.trim().replace(/^(?:~|\$HOME|\$env:USERPROFILE|%USERPROFILE%)(?=[\\/]|$)/i, os.homedir());
        p = p.replace(/^(?:\$env:LOCALAPPDATA|%LOCALAPPDATA%)(?=[\\/]|$)/i, `${os.homedir()}/AppData/Local`).replaceAll("\\", "/");
        const mount = /^\/(?:mnt\/)?([a-zA-Z])(?:\/|$)(.*)$/.exec(p);
        if (mount) p = `${mount[1].toUpperCase()}:/${mount[2]}`;
        const base = typeof payload?.cwd === "string" && payload.cwd.trim() ? payload.cwd.trim() : process.cwd();
        const abs = (/^[A-Za-z]:\//.test(p) ? path.win32.resolve(p) : path.win32.resolve(base, p)).replaceAll("\\", "/");
        if (/\/hermes\/healthwa\/permissions\.md$/i.test(abs)) {
          return emit("PreToolUse", { deny: `BLOCKED: ${abs} is Josh's canonical WA Health permissions boundary and must not be modified by an agent.` });
        }
        if (isEstopProtectedPath(abs)) {
          return emit("PreToolUse", { deny: `BLOCKED: ${abs} is a protected ESTOP/state file and must not be modified by an agent.` });
        }
      }
      const guarded = guardFileDecision(raw);
      return guarded ? emit("PreToolUse", gate(guarded.reason)) : undefined;
    }
    // Lane Q, 22 Nov 2026: the shared mail guard runs here, in the same fail-closed process, for both hosts.
    // Claude Code asks Josh (refuses in bypass mode); Codex cannot ask, so it refuses. Hard lines H1/H2.
    // The deletion guard runs first, so a call that is both a protected delete and a mail send is refused, not asked.
    const pendingAsks = new Set();
    const check = verdict => {
      if (!verdict) return false;
      if (verdict.deny) {
        emit("PreToolUse", verdict);
        return true;
      }
      if (verdict.ask) pendingAsks.add(verdict.ask);
      return false;
    };
    const finish = () => {
      if (pendingAsks.size > 1) {
        return emit("PreToolUse", { deny: "BLOCKED: separate independently gated actions into individual requests for approval." });
      }
      if (pendingAsks.size) return emit("PreToolUse", { ask: [...pendingAsks][0] });
    };
    if (check(verdictOf(protectDecision(raw, { overrideMode })))) return;
    // Decision 25 (Josh, 22 Nov 2026): the Hermes local gateway restarts only through its safe script.
    const { gatewayDecision } = await import("./gateway-guard.mjs");
    const gatewayVerdict = verdictOf(gatewayDecision(raw, { overrideMode }));
    if (check(gatewayVerdict)) return;
    // Phase 2 Bucket B8 (30 Nov 2026): block CDP :9222, personal Chrome/Edge profiles, op secret CLI, sensitive origins, and 1Password MCP.
    const { browserGuardDecision } = await import("./browser-secret-guard.mjs");
    const browserHit = browserGuardDecision(payload ?? raw, { canAsk: hostName === "claude" && !bypass, allowNonPersonalVaultMcp: hostName === "codex" });
    if (check(verdictOf(browserHit))) return;
    if (/^mcp__/.test(toolName)) {
      const { mailDecision } = await import("./mail-guard.mjs");
      const mail = mailDecision(payload, { refused: hostName !== "claude" || bypass });
      // A WA Health send (mail.hard) is refused even where Claude Code could ask: no approval may allow it.
      if (mail && check(hostName === "claude" && !bypass && !mail.hard ? { ask: mail.message } : { deny: mail.message })) return;
      // Decision 26 (Josh, 22 Nov 2026): deleting from a memory store asks (refused where the host cannot ask).
      const { memoryDecision } = await import("./memory-guard.mjs");
      const memory = memoryDecision(payload, { refused: hostName !== "claude" || bypass });
      if (memory && check(hostName === "claude" && !bypass && !memory.hard ? { ask: memory.message } : { deny: memory.message })) return;
      // WAVE2-ANCHOR: patient-filter.mjs hook insertion point (do not remove)
      // Phase A4 (S1a-calibrated): block store_send-tier patient data on mutating external MCP calls.
      const mcpParts = toolName.split("__");
      const mcpServer = (mcpParts.length > 2 ? mcpParts[1] : "").toLowerCase();
      const mcpBase = (mcpParts.at(-1) ?? "").toLowerCase();
      const isExternalStoreMcp = /(?:supermemory|crosswalk|notion|github|paperclip|colab|cloudflare|edge[-_]?hub)/i.test(mcpServer || mcpBase);
      const isReadOnlyMcpAction =
        /^(?:get|list|read|search|fetch|query|find|show|inspect|status|health|describe|view)[-_]?/i.test(mcpBase) ||
        (mcpServer === "paperclip" && mcpBase === "paperclipapirequest" && String(cmdInput?.method ?? "").trim().toUpperCase() === "GET") ||
        (mcpServer.includes("crosswalk") && mcpBase === "mail" && /^(?:list|read|get|search|inbox|status)$/i.test(String(cmdInput?.action ?? "").trim()));
      const isMutatingMcpAction =
        !isReadOnlyMcpAction ||
        /(?:write|create|update|upsert|save|add|store|post|comment|upload|run|execute|push|append|insert|put|send|reply|forward|mutate|edit|patch|set)/i.test(mcpBase);
      if (isExternalStoreMcp && isMutatingMcpAction) {
        const { checkObjectPatientData } = await import("./patient-filter.mjs");
        const phi = checkObjectPatientData(cmdInput, { tier: "store_send" });
        if (phi.blocked && check({
          deny: `BLOCKED (Phase A4 patient filter): refused mutating ${mcpServer || toolName} call containing store_send-tier patient data (${phi.reasons.join(", ")}).`,
        })) return;
      }
    }
    if (shellCmd) {
      const { shellMailDecision } = await import("./mail-guard.mjs");
      for (const cmdVar of cmdVariants) {
        const shellMail = shellMailDecision(cmdVar);
        if (shellMail && check({ deny: shellMail.message })) return;
      }
    }
    const guarded = guardFileDecision(raw);
    if (guarded && check(gate(guarded.reason))) return;
    if (target === "protect-ward-flow") return finish();
    const boundaryHit = /12005555-6729-45da-92ca-8f263eb3efc8|\\u(?:[0-9a-f]{4}|\{[0-9a-f]+\})|\^|`|powershell|pwsh/i.test(raw)
      || cmdVariants.some(v => /push|\bgh\b|railway|supabase|\bfetch\b|\bpull\b|\bclone\b|ls-remote|\bremote\b|\bsubmodule\b|\bgit\b/i.test(v));
    if (!boundaryHit) return finish();
    const permits = hostName === "codex" ? await codexPermits() : {};
    const { assessBoundary } = await host();
    for (const cmdVar of cmdVariants) {
      const checkPayload = (cmdVar && cmdVar !== shellCmd && cmdInput && typeof cmdInput === "object")
        ? { ...payload, tool_input: { ...cmdInput, command: cmdVar } }
        : payload;
      const boundaryVerdict = verdictOf(assessBoundary(checkPayload, hostName, { ...permits, overrideMode }));
      if (check(boundaryVerdict)) return;
    }
    return finish();
  }
  const { ownershipContext, wardContext } = await host();
  if (target === "session") {
    const context = [ownershipContext(payload), wardContext(payload)].filter(Boolean).join("\n\n");
    return emit("SessionStart", { context });
  }
  if (target === "session-start-ownership") return emit("SessionStart", { context: ownershipContext(payload) });
  if (target === "ward-fold-debt") return emit("SessionStart", { context: wardContext(payload) });
  if (target === "require-subagent-model") {
    // RG58 (8 Dec 2026): retired; clean no-op exit 0 for legacy hook registrations.
    return;
  }
  process.stderr.write("Unknown Ward hook bridge target\n");
  process.exit(2);
}

const direct = process.argv[1] && /run-ward-shell-hook\.mjs$/i.test(process.argv[1].replaceAll("\\", "/"));
// Exported for the lane D tests, which inject a failing step to prove the guard fails closed.
export async function runGuarded(run, target = process.argv[2]) {
  try {
    await run();
  } catch (error) {
    if (!GUARD_TARGETS.includes(target)) throw error;
    try { process.stdout.write(JSON.stringify({ hookSpecificOutput: { hookEventName: "PreToolUse",
      permissionDecision: "deny", permissionDecisionReason: CRASH_REASON } }) + "\n"); } catch {}
    try { process.stderr.write(`${CRASH_REASON} (${String(error?.message ?? error).slice(0, 200)})\n`); } catch {}
    process.exitCode = 2;
  }
}
if (direct) await runGuarded(main);
