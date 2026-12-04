#!/usr/bin/env node
// Emergency stop (ESTOP) control: set a timed stop, release it, or show its state.
//
//   node scripts/estop.mjs set --for 2h --reason "why"     (or --until "2026-12-05 18:00 AWST")
//   node scripts/estop.mjs release                          one-line release; Josh runs it in his own terminal
//   node scripts/estop.mjs status
//
// protect-ward-flow.mjs reads the ESTOP file this writes and refuses every agent tool call until it is
// released or expires. A stop always carries an expiry (default 2 h, longest 7 days). Agents cannot run
// `release`; the guard denies it, as it does stop-all-agents.ps1 -Release. Path: HERMES_ESTOP_PATH, else
// %LOCALAPPDATA%\hermes\ESTOP; override per call with --path.
import { lstatSync, readFileSync, renameSync, rmSync, writeFileSync, mkdirSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import {
  ESTOP_MAX_HOLD_MS, estopStateCandidates, estopStatus, parseEstopContent, parseEstopTime,
} from '../protect-ward-flow.mjs';

const DEFAULT_SET_MS = 2 * 3_600_000;
const UNIT_MS = { s: 1000, m: 60_000, h: 3_600_000, d: 86_400_000 };

/** "90m", "2h", "1d", "1h30m", "45s" -> milliseconds, or null. */
export function parseDuration(text) {
  if (typeof text !== 'string') return null;
  const s = text.trim().toLowerCase().replace(/\s+/g, '');
  if (!/^(?:\d+(?:\.\d+)?[smhd])+$/.test(s)) return null;
  let total = 0;
  for (const [, n, u] of s.matchAll(/(\d+(?:\.\d+)?)([smhd])/g)) total += Number(n) * UNIT_MS[u];
  return total > 0 ? Math.round(total) : null;
}

function parseArgs(argv) {
  const out = { cmd: argv[0], flags: {} };
  for (let i = 1; i < argv.length; i++) {
    const a = argv[i];
    if (!a.startsWith('--')) throw new Error(`unexpected argument: ${a}`);
    const eq = a.indexOf('=');
    const key = (eq > 0 ? a.slice(2, eq) : a.slice(2));
    if (!['for', 'until', 'reason', 'path'].includes(key)) throw new Error(`unknown option: --${key}`);
    const val = eq > 0 ? a.slice(eq + 1) : argv[++i];
    if (val === undefined || val === '') throw new Error(`--${key} needs a value`);
    out.flags[key] = val;
  }
  return out;
}

export function setStop({ estopPath, forMs, untilMs, reason, now = Date.now() }) {
  if (forMs != null && untilMs != null) throw new Error('use either --for or --until, not both');
  const expiresMs = untilMs ?? now + (forMs ?? DEFAULT_SET_MS);
  if (!(expiresMs > now)) throw new Error('the expiry must be in the future');
  if (expiresMs - now > ESTOP_MAX_HOLD_MS) throw new Error('a stop can last at most 7 days; use a shorter --for or --until');
  const body = {
    active: true,
    reason: (reason || 'emergency stop').slice(0, 120),
    created_at: new Date(now).toISOString(),
    expires_at: new Date(expiresMs).toISOString(),
    set_by: 'scripts/estop.mjs',
  };
  mkdirSync(path.dirname(estopPath), { recursive: true });
  const tmp = `${estopPath}.tmp-${process.pid}`;
  writeFileSync(tmp, `${JSON.stringify(body, null, 2)}\n`);
  renameSync(tmp, estopPath);
  return body;
}

export function releaseStop({ estopPath }) {
  const removed = [];
  const { all } = estopStateCandidates({ estopPath });
  // timed_resume.json is a resume timer, not a stop; leave it. Remove the ESTOP file and any stop-all-agents.json.
  for (const f of [estopPath, ...all.filter(p => path.basename(p) === 'stop-all-agents.json')]) {
    try { lstatSync(f); } catch { continue; }
    rmSync(f, { force: true });
    removed.push(f);
  }
  return removed;
}

export function main(argv, { now = Date.now(), log = console.log, err = console.error } = {}) {
  let args;
  try { args = parseArgs(argv); } catch (e) { err(e.message); return 2; }
  const estopPath = args.flags.path ?? estopStateCandidates().target;
  switch (args.cmd) {
    case 'set': {
      let forMs = null; let untilMs = null;
      if (args.flags.for !== undefined) { forMs = parseDuration(args.flags.for); if (forMs === null) { err(`cannot read --for "${args.flags.for}" (try 30m, 2h, 1d)`); return 2; } }
      if (args.flags.until !== undefined) { untilMs = parseEstopTime(args.flags.until); if (untilMs === null) { err(`cannot read --until "${args.flags.until}" (try "2026-12-05 18:00 AWST")`); return 2; } }
      try {
        const body = setStop({ estopPath, forMs, untilMs, reason: args.flags.reason, now });
        log(`ESTOP set at ${estopPath}: expires ${body.expires_at}. Release: node scripts/estop.mjs release`);
        return 0;
      } catch (e) { err(e.message); return 2; }
    }
    case 'release': {
      const removed = releaseStop({ estopPath });
      log(removed.length ? `ESTOP released; removed ${removed.length} file(s): ${removed.join(', ')}` : `No ESTOP or stop-all-agents.json found at ${estopPath}; nothing to release.`);
      return 0;
    }
    case 'status': {
      const st = estopStatus({ estopPath, now });
      let detail = '';
      try { const info = parseEstopContent(readFileSync(estopPath, 'utf8')); detail = ` file=${info.kind}${info.active === undefined ? '' : ` active=${info.active}`}`; } catch {}
      log(st.blocked ? `${st.reason}${detail ? `\n${detail.trim()}` : ''}` : `No active emergency stop (${estopPath}).`);
      return 0;
    }
    default:
      err('usage: node scripts/estop.mjs set [--for 2h | --until "2026-12-05 18:00 AWST"] [--reason "..."] | release | status   [--path FILE]');
      return 2;
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  process.exitCode = main(process.argv.slice(2));
}
