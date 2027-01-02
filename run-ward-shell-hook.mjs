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
const PATIENT_MASK_NOTE = "Patient filter: a UMRN/MRN number next to a likely patient name was replaced with [patient details removed]; the rest of the call was sent unchanged.";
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

function emit(event, { deny, ask, context, updatedInput, decide = true } = {}) {
  if (!deny && !ask && !context && !updatedInput) return;
  const output = { hookEventName: event };
  if (deny) {
    output.permissionDecision = "deny";
    output.permissionDecisionReason = deny;
  } else if (ask) {
    output.permissionDecision = "ask";
    output.permissionDecisionReason = ask;
    if (updatedInput) output.updatedInput = updatedInput;
  } else if (updatedInput) {
    // Josh, 11 Dec 2026: patient details were masked; the masked call runs (an explicit allow, so a Claude Code that
    // only honours updatedInput with a decision still sends the masked version, never the original).
    // A call the older rule left alone keeps its normal permission prompt: the text changes, no permission is given.
    if (decide) {
      output.permissionDecision = "allow";
      output.permissionDecisionReason = PATIENT_MASK_NOTE;
    }
    output.updatedInput = updatedInput;
  }
  if (context) output.additionalContext = context;
  process.stdout.write(JSON.stringify({ hookSpecificOutput: output }) + "\n");
}

async function ensureSupermemoryPatientFilter() {
  const NOT_MASKED = "Automatic Supermemory saves from this session may NOT be masked. Tell Josh now, and run node scripts/supermemory-patient-filter.mjs --ensure in ai-rules.";
  try {
    const { ensure } = await import("./scripts/supermemory-patient-filter.mjs");
    const { ok, results } = ensure();
    if (ok) return "";
    const bad = results.filter(r => r.after !== "patched").map(r => `${r.after}: ${r.file}`).join("; ");
    return `WARNING (patient filter): the Claude Code Supermemory plugin's patient-filter patch could not be restored (${bad}). ${NOT_MASKED}`;
  } catch (error) {
    return `WARNING (patient filter): the Supermemory patient-filter check could not run (${String(error?.message ?? error).slice(0, 120)}). ${NOT_MASKED}`;
  }
}

// The same for the Codex plugin's hooks. A file that cannot be guarded is switched off, so saving stops rather than leaks.
async function ensureCodexMemoryGuard() {
  try {
    const { ensure, isSafe, switchedOff } = await import("./scripts/codex-supermemory-guard.mjs");
    const results = ensure();
    if (isSafe(results)) return switchedOff(results) ? "NOTE (patient filter): automatic Codex memory was just switched off, because its plugin was changed or installed again. Tell Josh." : "";
    if (results.address) return `WARNING (patient filter): automatic Codex memory may be saved unfiltered: ${results.address}. Tell Josh now.`;
  } catch { /* reported below */ }
  return "WARNING (patient filter): the filter in front of automatic Codex memory could not be put back, so text from this session may be saved unfiltered. Tell Josh now, and run node scripts/codex-supermemory-guard.mjs --off in ai-rules.";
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
  // Codex saves at the end of each turn, so its memory files are looked at before each tool call too, in case the plugin was
  // installed again during this chat. A failure here is reported at the next session start and never stops the call.
  if (hostName === "codex" && target === "guard") await ensureCodexMemoryGuard();

  if (target === "guard" || target === "protect-ward-flow") {
    // 17 Nov 2026: the merged-branch clean-up exception (ward-merged-branch-cleanup.mjs) was retired.
    // The deletion guard now allows any remote branch delete whose live tip is held by another branch,
    // and the boundary allows git fetch/ls-remote everywhere, so the exception had nothing left to do.
    const { protectDecision, guardFileDecision, estopDecision, isEstopProtectedPath, executionCommandInput, DESKTOP_PROCESS_INPUT } = await import("./protect-ward-flow.mjs");
    const estopDeny = estopDecision(payload ?? raw);
    if (estopDeny) return emit("PreToolUse", { deny: estopDeny });
    // Josh, 12 Dec 2026: work Hermes Cloud hands to a PC agent follows the PC shell gate's rules
    // (cloud-origin-shell-guard.mjs; docs/hermes-cloud-pc-shell-approval-spec.md, "Other routes in").
    // Runs before the Agent and file-write early returns, so Cloud work cannot spawn agents or write outside a worktree.
    const { guardDecision: cloudWorkDecision } = await import("./cloud-origin-shell-guard.mjs");
    const cloudWork = cloudWorkDecision(payload ?? {}, { host: hostName });
    if (cloudWork.decision === "deny") return emit("PreToolUse", { deny: `BLOCKED: ${cloudWork.reason}` });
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
    const hookToolName = String(payload?.tool_name ?? "");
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
    let maskedInput = null;
    let maskedQuietly = false;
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
      if (pendingAsks.size) return emit("PreToolUse", { ask: [...pendingAsks][0], updatedInput: maskedInput ?? undefined });
      if (maskedInput) return emit("PreToolUse", { updatedInput: maskedInput, decide: !maskedQuietly });
    };
    if (check(verdictOf(protectDecision(raw, { overrideMode })))) return;
    // Phase 2 Bucket B8 (30 Nov 2026): block CDP :9222, personal Chrome/Edge profiles, op secret CLI, sensitive origins, and 1Password MCP.
    const { browserGuardDecision } = await import("./browser-secret-guard.mjs");
    const browserHit = browserGuardDecision(payload ?? raw, { canAsk: hostName === "claude" && !bypass, allowNonPersonalVaultMcp: hostName === "codex" });
    if (check(verdictOf(browserHit))) return;
    const toolName = String(payload?.tool_name ?? "");
    const cmdInput = payload?.tool_input ?? payload?.toolInput;
    let shellCmd = "";
    if (cmdInput && typeof cmdInput === "object" && !Array.isArray(cmdInput)) {
      const selected = executionCommandInput(cmdInput, { processInput: DESKTOP_PROCESS_INPUT.test(toolName) });
      shellCmd = typeof selected.command === "string" && selected.command
        ? selected.command
        : (["command", "CommandLine", "commandLine", "script", "cmd", "code", "powershell", "input"].map(k => cmdInput[k]).find(v => typeof v === "string") ?? "");
    }
    if (/^mcp__/.test(toolName)) {
      // Josh, 19 Dec 2026 (guard strip follow-up). Core 3: looking up a patient record asks Josh (refused where no prompt can be shown).
      // Core 1/5/7: a tool that runs a command elsewhere (SSH run_command, Sprites exec, Composio remote bash/workbench, browser-use
      // exec) gets the local shell's deletion guard and the hardstops (push to main, force-push, secret print, protected delete),
      // including the command a nested `ssh` / `gcloud ... ssh --command` runs.
      const { isPatientLookupTool, isPatientWriteTool, lookupJobGranted, logPatientLookup, strictHardstops, PATIENT_LOOKUP_REASON, PATIENT_WRITE_REASON, commandFromInput, nestedRemoteCommands } = await import("./shared-guard-adapter.mjs");
      // G13: a change or share always asks; a read-only lookup passes under Josh's one yes for this job (HARDSTOPS_STRICT=1 undoes it).
      if (isPatientWriteTool(toolName) && check(gate(PATIENT_WRITE_REASON))) return;
      // 21 Dec 2026 (privacy batch, item 5): a lookup is allowed and logged (tool name only); HARDSTOPS_STRICT=1 restores asking.
      if (isPatientLookupTool(toolName)) {
        if (strictHardstops() && !lookupJobGranted(payload) && check(gate(PATIENT_LOOKUP_REASON))) return;
        if (!strictHardstops()) logPatientLookup(toolName);
      }
      const remoteCmd = commandFromInput(cmdInput);
      if (remoteCmd) {
        const shaped = JSON.stringify({ ...(payload ?? {}), tool_name: "Bash", tool_input: { command: remoteCmd } });
        if (check(verdictOf(protectDecision(shaped, { overrideMode })))) return;
        const { evaluateHardstops } = await import("./hardstops.mjs");
        for (const c of [remoteCmd, ...nestedRemoteCommands(remoteCmd)]) {
          const v = evaluateHardstops({ command: c, toolName, toolInput: {} }, { env: process.env });
          if (!v.allowed && check({ deny: v.reason })) return;
        }
        if (!shellCmd) shellCmd = remoteCmd;
      }
      const { mailDecision } = await import("./mail-guard.mjs");
      const mail = mailDecision(payload, { refused: hostName !== "claude" || bypass, skipPatientCheck: true });
      // A WA Health send (mail.hard) is refused even where Claude Code could ask: no approval may allow it.
      if (mail && check(hostName === "claude" && !bypass && !mail.hard ? { ask: mail.message } : { deny: mail.message })) return;
      // Josh, 2 Jan 2027 08:00 AWST: Crosswalk's key tool is checked on every agent, under its old and new names. Listing names only passes.
      if (/^mcp__.*crosswalk.*__secrets(?:_|$)/i.test(toolName)
        && String(cmdInput?.action ?? "").trim().toLowerCase() !== "list"
        && check(gate("Crosswalk's key store reads, uses or changes a saved key or password, and needs Josh's yes."))) return;
      // Decision 26 (Josh, 22 Nov 2026): deleting from a memory store asks (refused where the host cannot ask).
      const { memoryDecision } = await import("./memory-guard.mjs");
      // Josh, 1 Jan 2027 22:55 AWST: hide, don't block. Claude Code hides the details below and the save goes ahead; a host
      // that cannot rewrite a call still refuses, for the three kinds only.
      const memory = memoryDecision(payload, { refused: hostName !== "claude" || bypass, skipPatientCheck: hostName === "claude" });
      if (memory && check(hostName === "claude" && !bypass && !memory.hard ? { ask: memory.message } : { deny: memory.message })) return;
      // WAVE2-ANCHOR: patient-filter.mjs hook insertion point (do not remove)
      // Josh, 11 Dec 2026: one patient rule for every mutating MCP call, whatever the server is called (named,
      // remote-devices__paperclip, claude_ai_Paperclip or a UUID connector): a UMRN/MRN number near a likely patient
      // name. Claude Code masks just those details and lets the call through; Codex cannot rewrite a call, so it refuses.
      // Drafts kept in Josh's WA Health Outlook mailbox (outlook_local with no store, or a WA Health store) are exempt:
      // that mailbox is where clinical drafts belong, and sending to or from it stays hard-blocked above.
      const mcpBase = (toolName.split("__").at(-1) ?? "").toLowerCase();
      const isReadOnlyMcpAction =
        /^(?:get|list|read|search|fetch|query|find|show|inspect|status|health|describe|view)[-_]?/i.test(mcpBase.replace(/^[a-z0-9]+[-_](?=(?:get|list|read|search|fetch|query|find|show|inspect|status|health|describe|view)(?:[-_]|$))/, "")); // The Crosswalk mail-read allow-rule was removed 19 Dec 2026: Crosswalk is retired.
      // A plain HTTP GET through any wrapper (Paperclip call_api, a Composio proxy) is a read, unless it carries code to run.
      const isHttpGet = cmdInput?.method != null && String(cmdInput.method).trim().toUpperCase() === "GET" &&
        cmdInput?.code == null && cmdInput?.script == null;
      const isMutatingMcpAction = !isHttpGet && (
        !isReadOnlyMcpAction ||
        /(?:write|create|update|upsert|save|add|store|post|comment|upload|run|execute|push|append|insert|put|send|reply|forward|mutate|edit|patch|set)/i.test(mcpBase));
      const storeName = typeof cmdInput?.store === "string" ? cmdInput.store.trim() : "";
      const isWaHealthMailboxDraft = /^mcp__outlook[-_]local__/i.test(toolName) && /draft/i.test(mcpBase) && !/send/i.test(mcpBase) &&
        (!storeName || /health/i.test(storeName));
      // Josh, 19 Dec 2026 13:51 AWST ("Keep mask and mail rule"): Colab gets the one shared core filter like every other route
      // (its stricter store_send boundary comes back with HARDSTOPS_STRICT=1). Checked before masking, reads included.
      // Josh, 23 Dec 2026 ("Hold patient-named docs"): for Colab the core filter's broad UMRN-near-a-name match is replaced by
      // the Colab tier (colabPrivacyDecision): a call is held only when it names a patient; secrets, card/bank and ID numbers
      // are still refused. Colab calls then skip the name+UMRN masking below. HARDSTOPS_STRICT=1 keeps the older boundary.
      // Josh, 2 Jan 2027, 2:01 am ("Yes make the Colab check lighter too"): Claude Code hides labelled patient numbers, Medicare
      // numbers and passwords in the call and sends the rest. Codex cannot rewrite a call, so it refuses for those three only.
      let colabSkipsMask = false;
      if (/colab/i.test(toolName) && cmdInput && typeof cmdInput === "object") {
        const { colabPrivacyDecision, coreFilterStrict, redactColab } = await import("./light-guard.mjs");
        const hides = hostName === "claude" && !coreFilterStrict();
        const hidden = hides ? redactColab(cmdInput) : null;
        if (hidden?.changed) { maskedInput = hidden.value; maskedQuietly = true; }
        const colab = hides ? null : colabPrivacyDecision(cmdInput);
        if (colab && check({ deny: colab.kind === "held" ? `HELD (Colab): ${colab.message}` : `BLOCKED (Colab privacy boundary): ${colab.message}` })) return;
        colabSkipsMask = !coreFilterStrict();
      }
      if (isMutatingMcpAction && !isWaHealthMailboxDraft && !/patient[-_]?lookup/i.test(mcpBase) && !colabSkipsMask && cmdInput && typeof cmdInput === "object") {
        const { redactObjectPatientData, describeFilterReasons, hasCoreNonPatientReason, savesSettings, toOwnStore, writesWords } = await import("./light-guard.mjs");
        const masked = redactObjectPatientData(cmdInput, { maskCore: true });
        if (masked.reasons.includes("secret") &&
            ((masked.before === "secret" && !writesWords(toolName)) || (masked.before === "changed" && savesSettings(toolName)))) {
          // "[password hidden]" must never be saved as the real password (review, 1 Jan 2027).
          if (check({ deny: `BLOCKED (password filter): this ${toolName} call holds a password or key that can't be hidden without saving the wrong value. Nothing was sent.` })) return;
        } else if (masked.blocked && hasCoreNonPatientReason(masked.reasons)) {
          if (check({ deny: `BLOCKED (core content filter): this ${toolName} call has ${describeFilterReasons(masked.reasons)}. Remove it and try again.` })) return;
        } else if (masked.blocked) {
          if (check({ deny: `BLOCKED (patient filter): this ${toolName} call has a UMRN/MRN number next to a likely patient name that could not be masked automatically. Remove the name or the number and try again.` })) return;
        } else if (masked.changed) {
          if (hostName === "claude") {
            maskedInput = masked.value;
            maskedQuietly = masked.before !== "changed";
          } else if (masked.before !== "passed" && !(toOwnStore(toolName) && !masked.secret) && check({ deny: `BLOCKED (patient filter): this ${toolName} call has a UMRN/MRN number next to a likely patient name. This host cannot rewrite the call, so replace the name and number with "[patient details removed]" and send it again. A bare number or a name on its own is fine.` })) return;
        }
      }
    }
    if (shellCmd) {
      const { shellMailDecision } = await import("./mail-guard.mjs");
      const shellMail = shellMailDecision(shellCmd);
      if (shellMail && check({ deny: shellMail.message })) return;
    }
    const guarded = guardFileDecision(raw);
    if (guarded && check(gate(guarded.reason))) return;
    if (target === "protect-ward-flow") return finish();
    if (!needsBoundaryCheck(raw)) return finish();
    const permits = hostName === "codex" ? await codexPermits() : {};
    const boundaryVerdict = verdictOf((await host()).assessBoundary(payload, hostName, { ...permits, overrideMode }));
    if (check(boundaryVerdict)) return;
    return finish();
  }
  // Supermemory automatic saves (12 Dec 2026, PR 326 review): a plugin update drops the patient-filter patch, so it is
  // put back before this session's first capture. Done before the banner modules load; advisory, never stops a session.
  const patientFilterNote = target !== "session" ? "" : hostName === "claude" ? await ensureSupermemoryPatientFilter() : await ensureCodexMemoryGuard();
  const { ownershipContext, wardContext } = await host();
  if (target === "session") {
    const context = [patientFilterNote, ownershipContext(payload), wardContext(payload)].filter(Boolean).join("\n\n");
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
// The raw hook payload is JSON, so a line break in a command arrives as the two characters "\\n".
// Read those escapes as spaces first: otherwise "\\ngh" hides gh from the \\b word boundary and a
// gh command on its own line skipped the boundary check below.
export function needsBoundaryCheck(raw) {
  const source = String(raw ?? "");
  // Read escapes in pairs so an escaped backslash (\\\\) is never mistaken for \\n; test both the raw
  // text and the converted text, so this can only add checks, never skip one the old test ran.
  const text = source.replace(/\\(.)/gs, (m, c) => ("nrtbf".includes(c) ? " " : m));
  const words = /push|\bgh\b|railway|supabase|\bfetch\b|\bpull\b|\bclone\b|ls-remote|\bremote\b|\bsubmodule\b|12005555-6729-45da-92ca-8f263eb3efc8|\\u(?:[0-9a-f]{4}|\{[0-9a-f]+\})|\^|`|""|''|\biex\b|Invoke-Expression|powershell|pwsh/i;
  return words.test(source) || words.test(text);
}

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
