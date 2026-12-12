#!/usr/bin/env node
/**
 * cloud-origin-shell-guard.mjs: pre-tool hook for PC agents (Claude, Codex, PC Hermes, Grok, Gemini, Copilot,
 * Antigravity). When the agent is doing work that came from Hermes Cloud (see cloud-intake.mjs), a shell command may
 * only be sent to Josh's approval card with pc-shell-gate.mjs --submit; anything else that would run, change the
 * gate or relay an answer is refused. Work that did not come from Hermes Cloud is untouched (exit 0, no output).
 * Spec: docs/hermes-cloud-pc-shell-approval-spec.md, "Other routes in". Usage: node cloud-origin-shell-guard.mjs <host>
 *
 * Not installed by this branch: wiring it into each agent's hooks is a live routing change and waits for Josh's
 * exact words in the PC chat.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';
import { intakeDecision, isGateSubmit, mentionsGate, originForPayload, submitLine } from './cloud-intake.mjs';

const HOSTS = ['claude', 'codex', 'hermes', 'grok', 'gemini', 'copilot', 'antigravity'];

const SHELL_TOOL_RE = /^(?:bash|shell|terminal|powershell|pwsh|exec|exec_command|run_command|execute_command|run_shell_command|shell_command|local_shell|container\.exec|run_in_terminal)$/i;
const SHELL_MCP_RE = /(?:run_in_terminal|terminal|powershell|shell|exec|computer[-_]use|desktop|windows[-_]mcp|ssh|sprites|pc[-_]tools|agent-bash)/i;
const WRITE_TOOL_RE = /^(?:write|edit|multiedit|notebookedit|apply_patch|write_file|replace|create_file|str_replace_editor|edit_file)$/i;

function toolName(payload) {
  return String(payload?.tool_name ?? payload?.toolName ?? payload?.toolCall?.name ?? payload?.name ?? '').replace(/^functions\./, '').trim();
}

function toolInput(payload) {
  const i = payload?.tool_input ?? payload?.toolInput ?? payload?.input ?? payload?.arguments ?? {};
  if (typeof i === 'string') { try { return JSON.parse(i); } catch { return { command: i }; } }
  return i && typeof i === 'object' ? i : {};
}

function commandOf(input) {
  const c = input.command ?? input.cmd ?? input.script ?? input.commandLine ?? input.code;
  return Array.isArray(c) ? c.join(' ') : String(c ?? '');
}

function targetOf(input) {
  return String(input.file_path ?? input.path ?? input.filePath ?? input.target_file ?? input.notebook_path ?? '');
}

/**
 * Returns { decision: 'allow' | 'deny', reason }. host names the agent (route for intakeDecision).
 */
export function guardDecision(payload, { host = 'claude', env = process.env } = {}) {
  const origin = originForPayload(payload, env);
  if (!origin.cloud) return { decision: 'allow' };
  const name = toolName(payload);
  const input = toolInput(payload);
  const route = host === 'hermes' ? 'hermes-local' : host;
  const isShell = SHELL_TOOL_RE.test(name) || (name.startsWith('mcp__') && SHELL_MCP_RE.test(name));
  if (isShell) {
    const command = commandOf(input);
    if (isGateSubmit(command)) return { decision: 'allow' };
    if (mentionsGate(command) || /(?:^|[\s\\/])pc-shell-gate\b/i.test(command)) {
      return { decision: 'deny', reason: "This work came from Hermes Cloud, so it cannot touch the PC shell gate, pass on Josh's answer or switch the shell on." };
    }
    const d = intakeDecision({ origin, route, action: 'shell' });
    if (d === 'allow') return { decision: 'allow' };
    if (d === 'gate' && command.trim()) {
      return {
        decision: 'deny',
        reason: `This work came from Hermes Cloud (${origin.signal ?? 'marked'}), so the command needs Josh's approval card. Run this instead and wait for his answer: ${submitLine(command, viaFor(origin, host), { node: 'node', gate: gatePath() })}`,
      };
    }
    return { decision: 'deny', reason: 'This work came from Hermes Cloud and this tool cannot show Josh an approval card, so it is refused.' };
  }
  if (WRITE_TOOL_RE.test(name)) {
    const target = targetOf(input);
    if (intakeDecision({ origin, route, action: 'write', target }) === 'allow') return { decision: 'allow' };
    return { decision: 'deny', reason: 'This work came from Hermes Cloud: it may only change files inside a worktree under D:\\Worktrees, and never the shell gate.' };
  }
  if (name.startsWith('mcp__') && /pc-shell-gate|cloud-intake/i.test(JSON.stringify(input))) {
    return { decision: 'deny', reason: 'This work came from Hermes Cloud, so it cannot touch the PC shell gate.' };
  }
  return { decision: 'allow' };
}

function viaFor(origin, host) {
  const v = String(origin.via ?? '').toLowerCase();
  if (['paperclip', 'crosswalk', 'hermes-local', 'hermes-bridge', 'handoff', 'git'].includes(v)) return v;
  return host === 'hermes' ? 'hermes-local' : 'agent';
}

function gatePath() {
  // Forward slashes work in PowerShell, cmd and bash alike (a backslash path is mangled by bash).
  return path.join(path.dirname(fileURLToPath(import.meta.url)), 'pc-shell-gate.mjs').replace(/\\/g, '/');
}

function emit(host, result) {
  if (result.decision === 'allow') {
    if (host === 'gemini') process.stdout.write(JSON.stringify({ decision: 'allow' }) + '\n');
    return 0;
  }
  try { process.stderr.write(result.reason + '\n'); } catch {}
  if (host === 'copilot') { process.stdout.write(JSON.stringify({ permissionDecision: 'deny', permissionDecisionReason: result.reason }) + '\n'); return 0; }
  if (['antigravity', 'grok', 'gemini'].includes(host)) {
    process.stdout.write(JSON.stringify({ decision: 'deny', reason: result.reason }) + '\n');
    return host === 'antigravity' ? 0 : 2; // Antigravity fails open on a non-zero exit; only the stdout deny blocks.
  }
  process.stdout.write(JSON.stringify({ action: 'block', message: result.reason }) + '\n');
  return 2;
}

if (process.argv[1] && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url) {
  const host = HOSTS.includes(process.argv[2]) ? process.argv[2] : 'claude';
  let code;
  try {
    const raw = readFileSync(0, 'utf8');
    const payload = raw.trim() ? JSON.parse(raw) : {};
    code = emit(host, guardDecision(payload, { host }));
  } catch {
    // Unreadable input: refuse only when the process is marked as Hermes Cloud's work; otherwise stay out of the way.
    code = originForPayload({}, process.env).cloud ? emit(host, { decision: 'deny', reason: 'The Hermes Cloud work guard could not read this tool call, so it is refused.' }) : 0;
  }
  process.exitCode = code;
}
