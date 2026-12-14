#!/usr/bin/env node
/**
 * Stop Claude Code starting its own copy of MCP servers that can be shared.
 *
 * Why: every Claude Code session starts its own copy of every stdio MCP server, each with its own conhost.exe.
 * On 14 Dec 2026 that was 22-47 helpers per session and ~1,000 processes with CPU pinned at 100%
 * (Backups/claude-work/pc-cpu-cleanup-20261214/SUMMARY.md).
 *
 * Each target below becomes a native `type: "http"` entry, so a session starts no long-running child for it:
 *  - hub routes: the loopback hub (127.0.0.1:8746, ~/.codex/scripts/local-mcp-hub.mjs) already runs one shared
 *    instance and injects the credential itself;
 *  - direct: the server already speaks HTTP; the credential is an env var reference that Claude Code expands at
 *    connect time, so no credential value is ever written to the config.
 *
 * Default is a dry run. Nothing is written without --apply. Only the target names are touched; every other key in
 * the config is kept. Output names servers and URLs only, never commands, args, env or credentials.
 *
 *   node apply-claude-hub-routes.mjs                 # dry run against ~/.claude.json
 *   node apply-claude-hub-routes.mjs --apply         # back up, then switch the targets
 *   node apply-claude-hub-routes.mjs --undo <backup> # put the original entries back from that backup
 *
 * Options: --config <path>, --backup-dir <path>, --hub <url>, --skip-health (tests only).
 */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { isDeepStrictEqual } from 'node:util';
import { fileURLToPath, pathToFileURL } from 'node:url';

export const DEFAULT_HUB = 'http://127.0.0.1:8746';

// Claude Code server name -> hub route. Every route already exists in the hub.
export const HUB_ROUTES = {
  'outlook-local': '/outlook-local', // HTTP proxy to the Draft-Only :8742 daemon; hub injects the same DPAPI token
  'clinical-rag': '/clinical-rag', //   HTTP proxy to the shared :8748 server; hub reads the same token file
  hermes: '/hermes', //                 one lazy stdio worker for all clients; same command, no per-session env
};
// Deliberately NOT switched (review of 14 Dec):
//  - pc-monitor: the hub route adds X-PC-Monitor-Scope: full, which would raise every session from read-open scope.
//  - paperclip: the stdio launcher picks up PAPERCLIP_RUN_ID / PAPERCLIP_API_KEY for Paperclip-launched runs;
//    the hub worker always uses the static CLAUDE_CLI key, so per-run identity would be lost.

// Claude Code expands ${VAR} from its own process env only (the stdio launcher also fell back to HKCU\Environment),
// so crosswalk is switched only when the variable is present here in the expected shape. The value is never printed.
export function crosswalkReady(env = process.env) {
  return /^Bearer\s+\S{8,}/.test(String(env.CROSSWALK_AUTHORIZATION || ''));
}

export function targetsFor(hub = DEFAULT_HUB, env = process.env) {
  const t = {};
  for (const [name, route] of Object.entries(HUB_ROUTES)) t[name] = { type: 'http', url: `${hub}${route}` };
  // CROSSWALK_AUTHORIZATION already holds "Bearer ..."; only the literal ${...} reference is stored.
  if (crosswalkReady(env)) {
    t.crosswalk = { type: 'http', url: 'https://mcp.crosswalk.to', headers: { Authorization: '${CROSSWALK_AUTHORIZATION}' } };
  }
  return t;
}

function parseArgs(argv) {
  const home = os.homedir();
  const opts = {
    apply: false, undo: null, config: path.join(home, '.claude.json'),
    backupDir: path.join(home, 'Backups', 'claude-work', 'claude-hub-routes'),
    hub: DEFAULT_HUB, skipHealth: false,
  };
  const need = (i) => { if (argv[i + 1] === undefined) throw new Error(`missing value for ${argv[i]}`); return argv[i + 1]; };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--apply') opts.apply = true;
    else if (a === '--undo') opts.undo = need(i++);
    else if (a === '--config') opts.config = need(i++);
    else if (a === '--backup-dir') opts.backupDir = need(i++);
    else if (a === '--hub') opts.hub = need(i++);
    else if (a === '--skip-health') opts.skipHealth = true;
    else throw new Error(`unknown argument: ${a}`);
  }
  if (opts.apply && opts.undo) throw new Error('use --apply or --undo, not both');
  return opts;
}

function readJson(file) {
  return JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
}

// Temp file beside the target, then rename, so a crash never leaves a half-written config.
function writeJsonAtomic(file, data) {
  const tmp = `${file}.hubroutes-${process.pid}.tmp`;
  try {
    fs.writeFileSync(tmp, JSON.stringify(data, null, 2), 'utf8');
    fs.renameSync(tmp, file);
  } finally {
    fs.rmSync(tmp, { force: true });
  }
}

function backupConfig(config, dir, tag) {
  fs.mkdirSync(dir, { recursive: true });
  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  const file = path.join(dir, `claude.json.${stamp}.${tag}.bak`);
  fs.copyFileSync(config, file);
  return file;
}

export function planChanges(config, targets) {
  const servers = config.mcpServers || {};
  return Object.entries(targets).map(([name, want]) => {
    const cur = servers[name];
    if (!cur) return { name, action: 'absent', url: want.url };
    if (isDeepStrictEqual(cur, want)) return { name, action: 'already', url: want.url };
    return { name, action: 'switch', url: want.url };
  });
}

export function applyPlan(config, plan, targets) {
  const next = structuredClone(config);
  for (const step of plan) if (step.action === 'switch') next.mcpServers[step.name] = structuredClone(targets[step.name]);
  return next;
}

// Undo must not depend on the current shell's credentials: restore every server this script can ever switch.
export function restorableNames(hub = DEFAULT_HUB) {
  return [...new Set([...Object.keys(targetsFor(hub, {})), 'crosswalk'])];
}

export function undoFromBackup(config, backup, names) {
  const next = structuredClone(config);
  next.mcpServers = next.mcpServers || {};
  const restored = [];
  for (const name of names) {
    const orig = backup.mcpServers?.[name];
    if (orig) { next.mcpServers[name] = orig; restored.push(name); }
  }
  return { next, restored };
}

async function hubHealthy(hub) {
  try {
    const r = await fetch(`${hub}/health`, { signal: AbortSignal.timeout(5000) });
    return r.ok && (await r.json()).ok === true;
  } catch {
    return false;
  }
}

export async function main(argv = process.argv.slice(2), log = console.log) {
  const opts = parseArgs(argv);
  const targets = targetsFor(opts.hub);
  const config = readJson(opts.config);

  if (opts.undo) {
    const before = backupConfig(opts.config, opts.backupDir, 'pre-undo');
    const { next, restored } = undoFromBackup(readJson(opts.config), readJson(opts.undo), restorableNames(opts.hub));
    writeJsonAtomic(opts.config, next);
    log(`restored ${restored.length} entries from backup: ${restored.join(', ') || '(none)'}; pre-undo copy: ${before}`);
    log('new Claude Code sessions use the restored entries; running sessions keep what they started with');
    return 0;
  }

  const plan = planChanges(config, targets);
  for (const s of plan) log(`${s.action.padEnd(8)} ${s.name} -> ${s.url}`);
  const todo = plan.filter((s) => s.action === 'switch');
  if (!targets.crosswalk) log('skip     crosswalk: CROSSWALK_AUTHORIZATION not set in this process env (kept as stdio)');
  if (!opts.apply) {
    log(`dry run: ${todo.length} entr${todo.length === 1 ? 'y' : 'ies'} would switch; re-run with --apply`);
    return 0;
  }
  if (!todo.length) { log('nothing to change'); return 0; }
  if (!opts.skipHealth && !(await hubHealthy(opts.hub))) {
    log(`hub not healthy at ${opts.hub}/health; nothing written`);
    return 2;
  }
  const backupFile = backupConfig(opts.config, opts.backupDir, 'pre-apply');
  // Re-read just before writing: running Claude sessions rewrite this file often.
  const fresh = readJson(opts.config);
  writeJsonAtomic(opts.config, applyPlan(fresh, planChanges(fresh, targets), targets));
  // Confirm it stuck (a running session could have rewritten the file in between).
  const left = planChanges(readJson(opts.config), targets).filter((s) => s.action === 'switch');
  if (left.length) {
    log(`not all entries stuck (${left.map((s) => s.name).join(', ')}); re-run --apply. backup: ${backupFile}`);
    return 3;
  }
  log(`switched ${todo.length} entries; backup: ${backupFile}`);
  log(`undo: node "${fileURLToPath(import.meta.url)}" --undo "${backupFile}"`);
  log('new Claude Code sessions use the shared servers; running sessions keep their old helpers until restarted');
  return 0;
}

if (import.meta.url === pathToFileURL(process.argv[1] || '').href) {
  main().then((code) => process.exit(code), (err) => {
    console.error(String(err?.message || err));
    process.exit(1);
  });
}
