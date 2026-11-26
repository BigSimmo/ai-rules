#!/usr/bin/env node
// Shared-guard adapter for agents whose hooks speak another dialect (lane Q, 22 Nov 2026).
//   node shared-guard-adapter.mjs hermes       Hermes local pre_tool_call  -> {"action":"block"} + exit 2
//   node shared-guard-adapter.mjs antigravity  Antigravity PreToolUse      -> {"decision":"deny"} + exit 2
// Runs the same tested deletion, main/force-push and guard-file checks as Claude Code and Codex
// (ai-rules/protect-ward-flow.mjs + ward-host-hooks.mjs). Neither host can ask Josh from a hook, so a match
// is refused. Any failure refuses too (fail closed). Non-shell tools pass untouched.
//
// Phase 2 / Pkg 1 (25 Nov 2026) changes vs the 22 Nov vendored copy:
//  - boundary pre-filter was /push|.../ (matched "pushd", "pushover", file names); now /\bpush\b|\bgh\b|railway|supabase/i (preserves `git -C ... push`).
//  - shared-guard.log rotates once it passes 512 KB (kept as shared-guard.log.1, one generation).
import { readFileSync, appendFileSync, statSync, renameSync } from 'node:fs';
// Hosts: hermes and openclaw share the {"action":"block"} output; antigravity uses {"decision":"deny"}.
const HOST = ['antigravity', 'openclaw'].includes(process.argv[2]) ? process.argv[2] : 'hermes';
const AI_RULES = process.env.LANE_Q_AI_RULES_URL || 'file:///C:/Users/joshs/ai-rules/';
const CRASH = 'BLOCKED: the shared safety guard failed before it could check this command, so it was refused. Nothing was run. Tell Josh the guard needs repair; do not retry, disable or bypass it.';
const LOG_LIMIT = 512 * 1024;
// One content-free receipt line per call (time, host, tool, decision; never the command text) beside this file.
// Where: SHARED_GUARD_LOG if set, else beside this file, else the system temp folder (lane E saw no receipts on
// the hosted server beside the vendored file, 22 Nov).
function rotateIfLarge(target) {
  try { if (statSync(target).size > LOG_LIMIT) renameSync(target, String(target.pathname ?? target) + '.1'); } catch {}
}
const receipt = decision => {
  const line = `${new Date().toISOString()} ${HOST} ${tool} ${decision}\n`;
  const targets = [process.env.SHARED_GUARD_LOG, new URL('./shared-guard.log', import.meta.url),
    require('node:path').join(require('node:os').tmpdir(), 'shared-guard.log')].filter(Boolean);
  for (const target of targets) { try { rotateIfLarge(target); appendFileSync(target, line); return; } catch {} }
};
import { createRequire } from 'node:module';
const require = createRequire(import.meta.url);
let tool = '?';
const refuse = (message, code = 2) => {
  receipt('refuse');
  // Antigravity shows only stderr when a hook exits 2 (seen live 22 Nov), so the reason goes there too.
  try { process.stderr.write(message + '\n'); } catch {}
  process.stdout.write(JSON.stringify(HOST !== 'antigravity' ? { action: 'block', message } : { decision: 'deny', reason: message }) + '\n');
  process.exitCode = code;
};
function commandOf(payload) {
  const call = payload.toolCall && typeof payload.toolCall === 'object' ? payload.toolCall : {};
  const input = [payload.tool_input, call.args, payload.args].find(v => v && typeof v === 'object') || {};
  return [input.command, input.CommandLine, input.commandLine, input.cmd, input.code, input.script].find(v => typeof v === 'string');
}
try {
  const raw = readFileSync(0, 'utf8');
  let payload;
  try { payload = JSON.parse(raw || '{}'); } catch { payload = null; }
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
    refuse('BLOCKED: malformed hook payload; the shared guard refused it.');
  } else {
    tool = String(payload.tool_name ?? payload.toolCall?.name ?? payload.toolName ?? '?').replace(/\s+/g, '_').slice(0, 60);
    const command = commandOf(payload);
    if (!command) receipt('pass-no-command');
    if (command) {
      const { protectDecision, guardFileDecision } = await import(AI_RULES + 'protect-ward-flow.mjs');
      const { assessBoundary } = await import(AI_RULES + 'ward-host-hooks.mjs');
      const cwd = [payload.cwd, payload.toolCall?.args?.Cwd, payload.toolCall?.args?.cwd].find(v => typeof v === 'string');
      let reason = null;
      // The command may run in PowerShell or Git Bash on Windows: refuse if either reading refuses.
      for (const tool_name of ['PowerShell', 'Bash']) {
        const shaped = { hook_event_name: 'PreToolUse', tool_name, tool_input: { command }, cwd, session_id: String(payload.session_id ?? HOST) };
        const rawShaped = JSON.stringify(shaped);
        reason = protectDecision(rawShaped) || guardFileDecision(rawShaped)?.reason?.replace('Guard files change only',
          'This agent cannot ask from a hook, so this is refused. Tell Josh what you wanted to change. Guard files change only') || null;
        if (!reason && /\bpush\b|\bgh\b|railway|supabase/i.test(command)) reason = assessBoundary(shaped, 'codex', {}) || null;
        if (reason) break;
      }
      if (reason) refuse(reason); else receipt('allow');
    }
  }
} catch (error) {
  try { process.stderr.write(`${CRASH} (${String(error?.message ?? error).slice(0, 200)})\n`); } catch {}
  refuse(CRASH);
}
