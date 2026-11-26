#!/usr/bin/env node
// Canonical shared-guard adapter for agents whose hooks speak another dialect.
//   node shared-guard-adapter.mjs hermes       Hermes local pre_tool_call  -> {"action":"block"} + exit 2
//   node shared-guard-adapter.mjs antigravity  Antigravity PreToolUse      -> {"decision":"deny"} + exit 2 (or "ask" + exit 0 for soft guard-file edits)
//   node shared-guard-adapter.mjs openclaw     OpenClaw pre_tool_call      -> {"action":"block"} + exit 2
// Runs protect-ward-flow.mjs + gateway-guard.mjs + ward-host-hooks.mjs in-process, failing closed on error.
import { readFileSync, appendFileSync, statSync, renameSync, mkdirSync } from 'node:fs';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const path = require('node:path');
const os = require('node:os');

const HOST = ['antigravity', 'openclaw'].includes(process.argv[2]) ? process.argv[2] : 'hermes';
const AI_RULES = process.env.LANE_Q_AI_RULES_URL || new URL('./', import.meta.url).href;
const CRASH = 'BLOCKED: the shared safety guard failed before it could check this command, so it was refused. Nothing was run. Tell Josh the guard needs repair; do not retry, disable or bypass it.';
const LOG_LIMIT = 512 * 1024;
const TRIPWIRE_CONTROL_RE = /tripwire baseline or pause|guard-tripwire\.ps1\s+-(?:Accept|Init|PauseHours)/i;

function defaultLogTargets() {
  const home = os.homedir();
  const hostDefault = HOST === 'antigravity'
    ? path.join(home, '.gemini', 'config', 'hooks', 'shared-guard.log')
    : HOST === 'hermes'
      ? path.join(home, 'AppData', 'Local', 'hermes', 'agent-hooks', 'shared-guard.log')
      : null;
  return [process.env.SHARED_GUARD_LOG, hostDefault, path.join(os.tmpdir(), 'shared-guard.log')].filter(Boolean);
}

function rotateIfLarge(target) {
  try {
    if (statSync(target).size > LOG_LIMIT) renameSync(target, String(target) + '.1');
  } catch {}
}

let tool = '?';
const receipt = decision => {
  const line = `${new Date().toISOString()} ${HOST} ${tool} ${decision}\n`;
  for (const target of defaultLogTargets()) {
    try {
      mkdirSync(path.dirname(target), { recursive: true });
      rotateIfLarge(target);
      appendFileSync(target, line);
      return;
    } catch {}
  }
};

const refuse = (message, code = 2) => {
  receipt('refuse');
  try { process.stderr.write(message + '\n'); } catch {}
  process.stdout.write(JSON.stringify(HOST !== 'antigravity' ? { action: 'block', message } : { decision: 'deny', reason: message }) + '\n');
  process.exitCode = code;
};

const askAntigravity = reason => {
  receipt('ask');
  process.stdout.write(JSON.stringify({ decision: 'ask', reason }) + '\n');
  process.exitCode = 0;
};

function commandOf(payload) {
  const call = payload.toolCall && typeof payload.toolCall === 'object' ? payload.toolCall : {};
  const input = [payload.tool_input, call.args, payload.args].find(v => v && typeof v === 'object') || {};
  return [input.command, input.CommandLine, input.commandLine, input.cmd, input.code, input.script].find(v => typeof v === 'string');
}

try {
  const raw = readFileSync(0, 'utf8').replace(/^\uFEFF/, '');
  let payload;
  try { payload = JSON.parse(raw || '{}'); } catch { payload = null; }
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
    refuse('BLOCKED: malformed hook payload; the shared guard refused it.');
  } else {
    tool = String(payload.tool_name ?? payload.toolCall?.name ?? payload.toolName ?? '?').replace(/\s+/g, '_').slice(0, 60);
    const command = commandOf(payload);
    if (!command) receipt('pass-no-command');
    if (command) {
      const [{ protectDecision, guardFileDecision }, { gatewayDecision }, { assessBoundary }] = await Promise.all([
        import(AI_RULES + 'protect-ward-flow.mjs'),
        import(AI_RULES + 'gateway-guard.mjs'),
        import(AI_RULES + 'ward-host-hooks.mjs'),
      ]);
      const cwd = [payload.cwd, payload.toolCall?.args?.Cwd, payload.toolCall?.args?.cwd].find(v => typeof v === 'string');
      let denyReason = null;
      let askReason = null;
      // The command may run in PowerShell or Git Bash on Windows: check both grammars.
      for (const tool_name of ['PowerShell', 'Bash']) {
        const shaped = { hook_event_name: 'PreToolUse', tool_name, tool_input: { command }, cwd, session_id: String(payload.session_id ?? HOST) };
        const rawShaped = JSON.stringify(shaped);
        denyReason = protectDecision(rawShaped) || gatewayDecision(rawShaped) || null;
        if (denyReason) break;
        const gf = guardFileDecision(rawShaped);
        if (gf?.reason) {
          if (TRIPWIRE_CONTROL_RE.test(gf.reason) || HOST !== 'antigravity') {
            denyReason = gf.reason.replace(
              'Guard files change only',
              'This agent cannot ask from a hook, so this is refused. Tell Josh what you wanted to change. Guard files change only',
            );
            break;
          }
          askReason ??= gf.reason;
        }
        if (/\bpush\b|\bgh\b|railway|supabase/i.test(command)) {
          denyReason = assessBoundary(shaped, 'codex', {}) || null;
          if (denyReason) break;
        }
      }
      if (denyReason) refuse(denyReason);
      else if (askReason) askAntigravity(askReason);
      else receipt('allow');
    }
  }
} catch (error) {
  try { process.stderr.write(`${CRASH} (${String(error?.message ?? error).slice(0, 200)})\n`); } catch {}
  refuse(CRASH);
}
