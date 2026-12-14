#!/usr/bin/env node
/**
 * Point Claude Code's duplicated stdio MCP servers at the shared loopback hub (127.0.0.1:8746).
 *
 * Why: every Claude Code session starts its own copy of every stdio MCP server, each with its own
 * conhost.exe. On 14 Dec 2026 that was 22-47 helpers per session and ~1,000 processes with CPU pinned at 100%
 * (Backups/claude-work/pc-cpu-cleanup-20261214/SUMMARY.md). The Codex hub already serves these servers as one
 * shared instance each (HTTP proxy routes, or one lazy stdio worker per route), so Claude can use them as
 * `type: "http"` entries and start no child process at all.
 *
 * Default is a dry run. Nothing is written without --apply. Only the mapped names are touched; every other key
 * in the config is kept byte-for-byte in meaning. Prints names and hub URLs only, never commands, args or env.
 *
 *   node apply-claude-hub-routes.mjs                 # dry run against ~/.claude.json
 *   node apply-claude-hub-routes.mjs --apply         # back up, then switch the mapped entries
 *   node apply-claude-hub-routes.mjs --undo <backup> # put the original entries back from that backup
 *
 * Options: --config <path>, --backup-dir <path>, --hub <url>, --skip-health (tests only).
 */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

export const DEFAULT_HUB = 'http://127.0.0.1:8746';

// Claude Code server name -> hub route. Every route already exists in ~/.codex/scripts/local-mcp-hub.mjs.
export const ROUTE_MAP = {
  'outlook-local': '/outlook-local', // HTTP proxy, DPAPI token injected by the hub; Draft-Only daemon unchanged
  'pc-monitor': '/pc-monitor', //       HTTP proxy, DPAPI token injected by the hub
  'clinical-rag': '/clinical-rag', //   HTTP proxy to the shared :8748 server; token file read only by the hub
  hermes: '/hermes', //                 one lazy stdio worker for all clients
  paperclip: '/paperclip/claude', //    one lazy stdio worker, same PAPERCLIP_AGENT_KEY_CLAUDE_CLI identity
};

function parseArgs(argv) {
  const opts = { apply: false, undo: null, config: path.join(os.homedir(), '.claude.json'), backupDir: null, hub: DEFAULT_HUB, skipHealth: false };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--apply') opts.apply = true;
    else if (a === '--undo') opts.undo = argv[++i];
    else if (a === '--config') opts.config = argv[++i];
    else if (a === '--backup-dir') opts.backupDir = argv[++i];
    else if (a === '--hub') opts.hub = argv[++i];
    else if (a === '--skip-health') opts.skipHealth = true;
    else throw new Error(`unknown argument: ${a}`);
  }
  if (opts.apply && opts.undo) throw new Error('use --apply or --undo, not both');
  if (!opts.backupDir) opts.backupDir = path.join(os.homedir(), 'Backups', 'claude-work', 'claude-hub-routes');
  return opts;
}

function readJson(file) {
  return JSON.parse(fs.readFileSync(file, 'utf8').replace(/^﻿/, ''));
}

// Write to a temp file beside the target, then rename, so a crash never leaves a half-written config.
function writeJsonAtomic(file, data) {
  const tmp = `${file}.hubroutes-${process.pid}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(data, null, 2), 'utf8');
  fs.renameSync(tmp, file);
}

export function planChanges(config, hub = DEFAULT_HUB) {
  const servers = config.mcpServers || {};
  const plan = [];
  for (const [name, route] of Object.entries(ROUTE_MAP)) {
    const url = `${hub}${route}`;
    const cur = servers[name];
    if (!cur) plan.push({ name, action: 'absent', url });
    else if (cur.type === 'http' && cur.url === url) plan.push({ name, action: 'already-hub', url });
    else plan.push({ name, action: 'switch', url });
  }
  return plan;
}

export function applyPlan(config, plan) {
  const next = structuredClone(config);
  for (const step of plan) {
    if (step.action === 'switch') next.mcpServers[step.name] = { type: 'http', url: step.url };
  }
  return next;
}

export function undoFromBackup(config, backup) {
  const next = structuredClone(config);
  next.mcpServers = next.mcpServers || {};
  const restored = [];
  for (const name of Object.keys(ROUTE_MAP)) {
    const orig = backup.mcpServers?.[name];
    if (orig) {
      next.mcpServers[name] = orig;
      restored.push(name);
    }
  }
  return { next, restored };
}

async function hubHealthy(hub) {
  try {
    const r = await fetch(`${hub}/health`, { signal: AbortSignal.timeout(5000) });
    if (!r.ok) return false;
    const j = await r.json();
    return j.ok === true;
  } catch {
    return false;
  }
}

export async function main(argv = process.argv.slice(2), log = console.log) {
  const opts = parseArgs(argv);
  const config = readJson(opts.config);

  if (opts.undo) {
    const { next, restored } = undoFromBackup(config, readJson(opts.undo));
    writeJsonAtomic(opts.config, next);
    log(`restored ${restored.length} entries from backup: ${restored.join(', ') || '(none)'}`);
    log('restart Claude Code sessions to pick up the change');
    return 0;
  }

  const plan = planChanges(config, opts.hub);
  for (const s of plan) log(`${s.action.padEnd(12)} ${s.name} -> ${s.url}`);
  const todo = plan.filter((s) => s.action === 'switch');
  if (!opts.apply) {
    log(`dry run: ${todo.length} entr${todo.length === 1 ? 'y' : 'ies'} would switch; re-run with --apply`);
    return 0;
  }
  if (!todo.length) {
    log('nothing to change');
    return 0;
  }
  if (!opts.skipHealth && !(await hubHealthy(opts.hub))) {
    log(`hub not healthy at ${opts.hub}/health; nothing written`);
    return 2;
  }
  fs.mkdirSync(opts.backupDir, { recursive: true });
  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  const backupFile = path.join(opts.backupDir, `claude.json.${stamp}.bak`);
  fs.copyFileSync(opts.config, backupFile);
  // Re-read just before writing: running Claude sessions rewrite this file often.
  const fresh = readJson(opts.config);
  writeJsonAtomic(opts.config, applyPlan(fresh, planChanges(fresh, opts.hub)));
  log(`switched ${todo.length} entries; backup: ${backupFile}`);
  log(`undo: node ${path.basename(process.argv[1] || 'apply-claude-hub-routes.mjs')} --undo "${backupFile}"`);
  log('new Claude Code sessions use the hub; running sessions keep their old helpers until restarted');
  return 0;
}

if (import.meta.url === pathToFileURL(process.argv[1] || '').href) {
  main().then((code) => process.exit(code), (err) => {
    console.error(String(err?.message || err));
    process.exit(1);
  });
}
