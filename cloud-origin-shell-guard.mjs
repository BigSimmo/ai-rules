#!/usr/bin/env node
/**
 * cloud-origin-shell-guard.mjs: pre-tool hook for PC agents (Claude, Codex, PC Hermes, Grok, Gemini, Copilot,
 * Antigravity). Spec: docs/hermes-cloud-pc-shell-approval-spec.md, "Other routes in".
 * Usage: node cloud-origin-shell-guard.mjs <host>
 *
 * When the agent is doing work that came from Hermes Cloud (see cloud-intake.mjs), every tool is refused unless it is
 * on a short list: reading and searching, replying on the task board, changing files inside a worktree (never agent,
 * editor or git settings and hooks, never the gate), and the one exact line that sends a command to Josh's approval
 * card (pc-shell-gate.mjs --submit). Josh's own work is untouched (exit 0, no output), except that only Claude and
 * Codex may touch the shell gate at all, because only they may pass on his answer.
 *
 * Not installed by this branch: wiring it into each agent's hooks is a live routing change and waits for Josh's
 * exact words in the PC chat.
 */
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
import { defaultSubmitPaths, intakeDecision, isGateSubmit, isLowRisk, mentionsGate, originForPayload, submitLine } from './cloud-intake.mjs';

const HOSTS = ['claude', 'codex', 'hermes', 'grok', 'gemini', 'copilot', 'antigravity'];
const RELAY_HOSTS = ['claude', 'codex'];

const SHELL_TOOL_RE = /^(?:bash|shell|terminal|powershell|pwsh|exec|exec_command|run_command|execute_command|run_shell_command|shell_command|local_shell|container\.exec|run_in_terminal|monitor)$/i;
const WRITE_TOOL_RE = /^(?:write|edit|multiedit|notebookedit|apply_patch|write_file|replace|create_file|str_replace_editor|edit_file|patch)$/i;
// Tools that only read or search, or reply on the task board. Anything not listed is refused for Cloud work.
const READ_TOOL_RE = /^(?:read|glob|grep|ls|list_dir(?:ectory)?|read_file|read_many_files|search_files|search_file_content|view|view_file|find_by_name|grep_search|codebase_search|file_search|webfetch|web_fetch|websearch|web_search|google_web_search|todowrite|todo_write|toolsearch|think)$/i;
const DEDICATED_READ_SEARCH_TOOL_RE = /^(?:read|glob|grep|ls|list_dir(?:ectory)?|read_file|read_many_files|search_files|search_file_content|view|view_file|find_by_name|grep_search|codebase_search|file_search)$/i;
const MCP_READ_RE = /^mcp__[^_].*?__(?:read|get|list|search|fetch|query|view|find|lookup|status|whoami|who_am_i)[a-z0-9_-]*$/i;
const MCP_REPLY_RE = /^mcp__(?:crosswalk__(?:post|tasks|read|open)|paperclip__paperclip(?:AddComment|UpdateIssue|ReleaseIssue|GetIssue|ListComments))$/i;

function toolName(payload) {
  return String(payload?.tool_name ?? payload?.toolName ?? payload?.toolCall?.name ?? payload?.name ?? '').replace(/^functions\./, '').trim();
}

function toolInput(payload) {
  const i = payload?.tool_input ?? payload?.toolInput ?? payload?.toolArgs ?? payload?.toolCall?.args ?? payload?.input ?? payload?.arguments ?? {};
  if (typeof i === 'string') { try { return JSON.parse(i); } catch { return { command: i }; } }
  return i && typeof i === 'object' ? i : {};
}

function commandOf(input) {
  const c = input.command ?? input.cmd ?? input.script ?? input.commandLine ?? input.code;
  return Array.isArray(c) ? c.join(' ') : String(c ?? '');
}

function targetsOf(input, name) {
  const direct = [input.file_path, input.path, input.filePath, input.target_file, input.notebook_path, input.absolute_path].filter(Boolean).map(String);
  if (/apply_patch|patch/i.test(name)) {
    const text = String(input.input ?? input.patch ?? commandOf(input));
    for (const m of text.matchAll(/^\*\*\* (?:Add|Update|Delete) File: (.+)$|^\*\*\* Move to: (.+)$/gm)) direct.push((m[1] ?? m[2]).trim());
  }
  return direct;
}

// Both adapters share the exact Hub issue, methods and document keys.
function isHubRead(name, args) {
  if (args?.issueId !== '1d8d34cd-3510-40ca-a6b7-622bcd6be3cf' || !Object.hasOwn(args, 'issueId')) return false;
  const fields = Object.keys(args).length;
  if (name === 'mcp__paperclip__paperclipListDocuments') return fields === 1;
  return name === 'mcp__paperclip__paperclipGetDocument' && fields === 2 &&
    Object.hasOwn(args, 'key') && ['controls', 'overview'].includes(args.key);
}

const deny = reason => ({ decision: 'deny', reason });

/**
 * Returns { decision: 'allow' | 'deny', reason }. host names the agent (route for intakeDecision).
 */
export function guardDecision(payload, { host = 'claude', env = process.env, paths = defaultSubmitPaths() } = {}) {
  const name = toolName(payload);
  const input = toolInput(payload);
  const inputText = JSON.stringify(input);

  const isShellTool = SHELL_TOOL_RE.test(name) || (name.startsWith('mcp__') && /run_in_terminal|terminal|powershell|shell|exec|bash/i.test(name));
  // Sending a command to the card is not passing on an answer: any agent may run the exact submit line.
  if (isShellTool && !name.startsWith('mcp__') && !/^monitor$/i.test(name) && isGateSubmit(commandOf(input), paths)) return { decision: 'allow' };

  const isDedicatedReadSearch = !isShellTool && !name.startsWith('mcp__') && !commandOf(input) && DEDICATED_READ_SEARCH_TOOL_RE.test(name);
  // Only Claude and Codex may pass on Josh's answer, so no other agent may otherwise touch the gate, whatever the work.
  // Dedicated non-shell local read/search tools may mention gate filenames without blocking (never shell commands or MCP comments).
  if (!RELAY_HOSTS.includes(host) && !isDedicatedReadSearch && mentionsGate(inputText)) {
    return deny("Only Claude or Codex may use the PC shell gate, because only they may pass on Josh's answer.");
  }

  const origin = originForPayload(payload, env);
  if (!origin.cloud) return { decision: 'allow' };
  // Josh, 19 Dec 2026 (guard strip): work that came from Hermes Cloud or OpenClaw cloud gets the same core checks as any other
  // origin (hardstops, ESTOP, mail, patient filter ...), so the extra cloud-only list and approval card below are skipped.
  // HARDSTOPS_STRICT=1 (the one-step undo) restores them. The gate rule above still applies to every origin.
  if (String(env?.HARDSTOPS_STRICT ?? '').trim() !== '1') return { decision: 'allow' };
  const route = host === 'hermes' ? 'hermes-local' : host;
  const signal = origin.signal ?? 'marked';

  if (isShellTool) {
    const command = commandOf(input);
    if (!name.startsWith('mcp__') && isGateSubmit(command, paths)) return { decision: 'allow' };
    if (mentionsGate(command)) return deny("This work came from Hermes Cloud, so it cannot touch the PC shell gate, pass on Josh's answer or switch the shell on.");
    // Josh, 12 Dec 2026: "Ask only for risky ones" covers Cloud work handed to PC agents too.
    if (!name.startsWith('mcp__') && !/^monitor$/i.test(name) && isLowRisk(command)) return { decision: 'allow' };
    const d = intakeDecision({ origin, route, action: 'shell' });
    if (d === 'allow' && !name.startsWith('mcp__') && !/^monitor$/i.test(name)) return { decision: 'allow' };
    if (d !== 'refuse' && command.trim()) {
      return deny(`This work came from Hermes Cloud (${signal}), so the command needs Josh's approval card. Run this instead and wait for his answer: ${submitLine(command, viaFor(origin, host), paths)}`);
    }
    return deny('This work came from Hermes Cloud and this tool cannot show Josh an approval card, so it is refused.');
  }
  if (mentionsGate(inputText)) return deny('This work came from Hermes Cloud, so it cannot touch the PC shell gate.');
  if (WRITE_TOOL_RE.test(name)) {
    const targets = targetsOf(input, name);
    if (targets.length && targets.every(target => intakeDecision({ origin, route, action: 'write', target }) === 'allow')) return { decision: 'allow' };
    return deny('This work came from Hermes Cloud: it may only change ordinary files inside a worktree under D:\\Worktrees (not agent, editor or git settings and hooks, and never the shell gate).');
  }
  if (host === 'claude' && isHubRead(name, input)) return { decision: 'allow' };
  if (host === 'antigravity' && name === 'call_mcp_tool' && input?.ServerName === 'paperclip' &&
      typeof input.ToolName === 'string' && Object.keys(input).length === 3 &&
      isHubRead('mcp__paperclip__' + input.ToolName, input.Arguments)) return { decision: 'allow' };
  if (READ_TOOL_RE.test(name) || MCP_READ_RE.test(name) || MCP_REPLY_RE.test(name)) return { decision: 'allow' };
  return deny(`This work came from Hermes Cloud (${signal}); the ${name || 'unnamed'} tool is not on the list it may use. It may read, reply on the task board, change worktree files, or send a command to Josh's approval card.`);
}

function viaFor(origin, host) {
  const v = String(origin.via ?? '').toLowerCase();
  if (['paperclip', 'crosswalk', 'hermes-local', 'hermes-bridge', 'handoff', 'git'].includes(v)) return v;
  return host === 'hermes' ? 'hermes-local' : 'agent';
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
    // Unreadable input: refuse when the work is marked as Hermes Cloud's, and for PC Hermes, whose origin may be only
    // inside the payload. Otherwise stay out of the way.
    code = (host === 'hermes' || originForPayload({}, process.env).cloud)
      ? emit(host, deny('The Hermes Cloud work guard could not read this tool call, so it is refused.'))
      : 0;
  }
  process.exitCode = code;
}
