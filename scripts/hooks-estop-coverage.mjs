#!/usr/bin/env node
// Read-only check that each installed host runs shared-guard-adapter.mjs on every tool call, so ESTOP reaches all tools.
//   node scripts/hooks-estop-coverage.mjs [--home DIR]      exit 0 = covered, 1 = a host has a narrower matcher or no guard
// Claude Code and Hermes Local use tool-name matchers, so they are checked against REQUIRED_CLAUDE_TOOLS / REQUIRED_HERMES_TOOLS.
// The adapter checks ESTOP first for every host mode; the gap is only ever the host's own matcher.
import { spawnSync } from 'node:child_process';
import { readFileSync, existsSync, readdirSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const VERIFY_OPENCLAW = path.resolve(SCRIPT_DIR, '../openclaw/estop-guard-plugin/verify-loaded.mjs');
const CLOUD_HOSTS = ['Nous (Hermes Cloud)', 'Hostinger (OpenClaw Cloud)', 'Paperclip VM'];

// Representative tool names across Antigravity, Grok, OpenClaw and MCP servers.
export const PROBE_TOOLS = ['run_command', 'write_to_file', 'replace_file_content', 'view_file', 'read_file', 'Bash', 'bash', 'shell', 'exec', 'edit', 'mcp__server__tool', 'mcp_server_tool'];

// Only an unrestricted matcher counts: a list that happens to name every probe tool would still miss a new tool
// (cubic review, PR 283). The probes stay as a readable report of what a narrower matcher misses.
export function matcherUnrestricted(matcher) {
  return matcher === undefined || matcher === null || matcher === '' || matcher === '*' || matcher === '.*' || matcher === '^.*$';
}

export function matcherCovers(matcher, tool) {
  if (matcherUnrestricted(matcher)) return true;
  try { return new RegExp(`^(?:${matcher})$`).test(tool); } catch { return false; }
}

// Collect {event, matcher, command} for every handler that runs the shared guard adapter, in any of the hosts' JSON layouts.
export function guardRegistrations(node, event = '', matcher, out = []) {
  if (Array.isArray(node)) { for (const item of node) guardRegistrations(item, event, matcher, out); return out; }
  if (!node || typeof node !== 'object') return out;
  const here = Object.hasOwn(node, 'matcher') ? node.matcher : matcher;
  // Grok's installed hooks split the call into command + args (node.exe, [adapter path, 'grok']), so read both.
  const full = typeof node.command === 'string'
    ? [node.command, ...(Array.isArray(node.args) ? node.args.map(String) : [])].join(' ')
    : '';
  if (/shared-guard-adapter\.mjs/.test(full)) out.push({ event, matcher: here, command: full });
  for (const [k, v] of Object.entries(node)) {
    if (k === 'command' || k === 'matcher') continue;
    guardRegistrations(v, /^(?:PreToolUse|BeforeTool|PreInvocation|PostToolUse)$/.test(k) ? k : event, /^(?:PreToolUse|BeforeTool)$/.test(k) ? undefined : here, out);
  }
  return out;
}

export function coverageGaps(label, json) {
  const regs = guardRegistrations(json).filter(r => /^(?:PreToolUse|BeforeTool)$/.test(r.event));
  if (!regs.length) return [`${label}: shared-guard-adapter.mjs is not registered on PreToolUse`];
  if (regs.some(r => matcherUnrestricted(r.matcher))) return [];
  const uncovered = PROBE_TOOLS.filter(t => !regs.some(r => matcherCovers(r.matcher, t)));
  const missed = uncovered.length ? `misses ${uncovered.join(', ')}` : 'is a fixed list, so a new tool would skip it';
  return [`${label}: guard matcher ${missed} (use ".*" so ESTOP reaches every tool)`];
}

// Claude Code and Hermes Local register the guard on a tool-name matcher (not ".*"), so each tool below must be named.
// The adapter/hook checks ESTOP before anything else, so a tool the matcher skips is a tool ESTOP does not stop.
export const REQUIRED_CLAUDE_TOOLS = ['Bash', 'PowerShell', 'ExitWorktree', 'Edit', 'Write', 'MultiEdit', 'NotebookEdit', 'Agent', 'WebFetch', 'WebSearch', 'Skill', 'mcp__server__tool'];
export const REQUIRED_HERMES_TOOLS = ['terminal', 'execute_code', 'process', 'process_manage', 'cronjob_manage', 'write_file', 'patch', 'delegate_task', 'browser_vault_unlock', 'browser_vault_fill', 'mcp__cloudflare__delete', 'mcp__railway__deploy', 'mcp__notion__update_page'];

function requiredGaps(label, regs, required) {
  if (!regs.length) return [`${label}: guard is not registered on PreToolUse`];
  if (regs.some(r => matcherUnrestricted(r.matcher))) return [];
  const missed = required.filter(t => !regs.some(r => matcherCovers(r.matcher, t)));
  return missed.length ? [`${label}: guard matcher misses ${missed.join(', ')} (add them so ESTOP reaches those tools)`] : [];
}

// Claude Code settings.json: hooks.PreToolUse entries running run-ward-shell-hook.mjs guard.
export function claudeGaps(json) {
  const regs = [];
  for (const entry of json?.hooks?.PreToolUse ?? []) {
    for (const h of entry?.hooks ?? []) {
      if (typeof h?.command === 'string' && /run-ward-shell-hook\.mjs"?\s+guard\b/.test(h.command)) regs.push({ matcher: entry.matcher });
    }
  }
  return requiredGaps('Claude Code', regs, REQUIRED_CLAUDE_TOOLS);
}

// Only the lines under the `pre_tool_call:` key count; registrations under other events
// (post_tool_call, on_session_start, ...) do not check the stop before a tool runs.
export function preToolCallBlock(yamlText) {
  const lines = String(yamlText).replace(/\r/g, '').split('\n');
  const out = [];
  for (let i = 0; i < lines.length; i++) {
    const m = /^(\s*)pre_tool_call:\s*(#.*)?$/.exec(lines[i]);
    if (!m) continue;
    const base = m[1].length;
    for (let j = i + 1; j < lines.length; j++) {
      const line = lines[j];
      if (!line.trim() || /^\s*#/.test(line)) { out.push(line); continue; }
      const indent = line.length - line.trimStart().length;
      if (indent < base || (indent === base && !line.trimStart().startsWith('-'))) break;
      out.push(line);
    }
  }
  return out.join('\n');
}

// Unwrap a single outer YAML scalar quote pair (and ignore any comment after it) without mangling unquoted multi-token commands like `"node" "adapter.mjs" "openclaw"`.
function unwrapYamlScalar(raw) {
  const s = String(raw).trim();
  if (/^'(?:[^']|'')*'(?:\s+#.*)?$/.test(s)) {
    let i = 1;
    while (i < s.length) {
      if (s[i] === "'") {
        if (s[i + 1] === "'") { i += 2; continue; }
        return s.slice(1, i).replace(/''/g, "'");
      }
      i++;
    }
  }
  if (/^"(?:[^"\\]|\\.)*"(?:\s+#.*)?$/.test(s)) {
    let i = 1;
    while (i < s.length) {
      if (s[i] === '\\') { i += 2; continue; }
      if (s[i] === '"') return s.slice(1, i).replace(/\\(["\\])/g, '$1');
      i++;
    }
  }
  return s;
}

// Match only a direct node invocation of shared-guard-adapter.mjs targeting the hermes host (linear, no nested ambiguous quantifiers).
const HERMES_ADAPTER_CMD_RE = /^(?:"(?:[^"/\\]*[/\\])*node(?:\.exe)?"|'(?:[^'/\\]*[/\\])*node(?:\.exe)?'|(?:[^\s"'/\\]*[/\\])*node(?:\.exe)?)\s+(?:"(?:[^"/\\]*[/\\])*shared-guard-adapter\.mjs"|'(?:[^'/\\]*[/\\])*shared-guard-adapter\.mjs'|(?:[^\s"'/\\]*[/\\])*shared-guard-adapter\.mjs)\s+(?:--host(?:=|\s+))?(?:"hermes"|'hermes'|hermes)(?:\s+-{1,2}[A-Za-z0-9][A-Za-z0-9_-]*(?:=(?:"[^"]*"|'[^']*'|[^\s#]*))?)*(?:\s+#.*)?$/i;

// Hermes config.yaml: hooks.pre_tool_call list items of `matcher:` + `command:` running shared-guard-adapter.mjs hermes.
export function hermesGaps(label, yamlText) {
  const regs = [];
  const items = preToolCallBlock(yamlText).split(/^\s*-\s+(?=matcher:)/m).slice(1);
  for (const item of items) {
    const command = unwrapYamlScalar(/^\s*command:\s*(.+)$/m.exec(item)?.[1] ?? '');
    if (!HERMES_ADAPTER_CMD_RE.test(command)) continue;
    const raw = /^\s*matcher:\s*(.+)$/m.exec(item)?.[1]?.trim() ?? '';
    regs.push({ matcher: raw.replace(/^(["'])(.*)\1$/, '$2') });
  }
  return requiredGaps(label, regs, REQUIRED_HERMES_TOOLS);
}

export function resolveHermesBase(home, env = process.env) {
  if (env.HERMES_HOME) return env.HERMES_HOME;
  const winBase = path.join(home, 'AppData/Local/hermes');
  if (existsSync(winBase)) return winBase;
  return path.join(home, '.hermes');
}

export function main(argv = process.argv.slice(2)) {
  const i = argv.indexOf('--home');
  const home = i >= 0 ? argv[i + 1] : os.homedir();
  const ocIdx = argv.indexOf('--openclaw-config');
  const openclawConfig = ocIdx >= 0 ? argv[ocIdx + 1] : null;
  const files = [['Antigravity', path.join(home, '.gemini/config/hooks.json')]];
  const grokDir = path.join(home, '.grok/hooks');
  const grok = [path.join(home, '.grok/hooks.json'), ...(existsSync(grokDir) ? readdirSync(grokDir).filter(f => f.endsWith('.json')).map(f => path.join(grokDir, f)) : [])];
  const gaps = [];
  for (const [label, file] of files) {
    if (!existsSync(file)) { gaps.push(`${label}: ${file} not found`); continue; }
    try { gaps.push(...coverageGaps(label, JSON.parse(readFileSync(file, 'utf8').replace(/^\uFEFF/, '')))); } catch (e) { gaps.push(`${label}: cannot read ${file} (${e.message})`); }
  }
  const grokRegs = [];
  for (const file of grok.filter(existsSync)) {
    try { grokRegs.push(...guardRegistrations(JSON.parse(readFileSync(file, 'utf8').replace(/^\uFEFF/, ''))).filter(r => r.event === 'PreToolUse')); } catch {}
  }
  gaps.push(...coverageGaps('Grok CLI', { hooks: { PreToolUse: grokRegs.map(r => ({ matcher: r.matcher, hooks: [{ command: r.command }] })) } }));
  const claudeFile = path.join(home, '.claude/settings.json');
  if (!existsSync(claudeFile)) gaps.push(`Claude Code: ${claudeFile} not found`);
  else try { gaps.push(...claudeGaps(JSON.parse(readFileSync(claudeFile, 'utf8').replace(/^\uFEFF/, '')))); } catch (e) { gaps.push(`Claude Code: cannot read ${claudeFile} (${e.message})`); }
  const hermesBase = resolveHermesBase(home);
  for (const [label, file] of [['Hermes Local', path.join(hermesBase, 'config.yaml')], ['Hermes Local (joshmail)', path.join(hermesBase, 'profiles/joshmail/config.yaml')]]) {
    if (!existsSync(file)) { if (label === 'Hermes Local') gaps.push(`${label}: ${file} not found`); continue; }
    try { gaps.push(...hermesGaps(label, readFileSync(file, 'utf8'))); } catch (e) { gaps.push(`${label}: cannot read ${file} (${e.message})`); }
  }
  if (openclawConfig) {
    const res = spawnSync(process.execPath, [VERIFY_OPENCLAW, openclawConfig], { encoding: 'utf8' });
    if (res.status !== 0) {
      const detail = (res.stderr || res.stdout || `exit ${res.status}`).trim().split(/\r?\n/)[0];
      gaps.push(`OpenClaw Cloud (${openclawConfig}): ${detail}`);
    }
  }
  for (const g of gaps) console.log(`GAP  ${g}`);
  for (const host of CLOUD_HOSTS) {
    if (openclawConfig && host === 'Hostinger (OpenClaw Cloud)') continue;
    console.log(`UNVERIFIED  ${host}: not checked from this local host (inspect live config/logs separately)`);
  }
  if (!gaps.length) console.log('OK   Checked local hosts run ESTOP guards on every required tool; cloud hosts marked UNVERIFIED above are not proven by this script.');
  return gaps.length ? 1 : 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) process.exitCode = main();
