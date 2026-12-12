#!/usr/bin/env node
// Read-only check that each installed host runs shared-guard-adapter.mjs on every tool call, so ESTOP reaches all tools.
//   node scripts/hooks-estop-coverage.mjs [--home DIR]      exit 0 = covered, 1 = a host has a narrower matcher or no guard
// The adapter checks ESTOP first for every host mode; the gap is only ever the host's own matcher.
import { readFileSync, existsSync, readdirSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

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

export function main(argv = process.argv.slice(2)) {
  const i = argv.indexOf('--home');
  const home = i >= 0 ? argv[i + 1] : os.homedir();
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
  for (const g of gaps) console.log(`GAP  ${g}`);
  if (!gaps.length) console.log('OK   Antigravity and Grok CLI run the shared guard (and so the ESTOP check) on every tool.');
  return gaps.length ? 1 : 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) process.exitCode = main();
