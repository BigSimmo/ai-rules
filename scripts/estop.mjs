#!/usr/bin/env node
// Emergency stop (ESTOP) control: set a timed stop, release it, or show its state.
//
//   node scripts/estop.mjs set --for 2h --reason "why"     (or --until "2026-12-05 18:00 AWST")
//   node scripts/estop.mjs release                          one-line release; Josh runs it in his own terminal
//   node scripts/estop.mjs status
//   node scripts/estop.mjs check [--json]   exit 0 clear, 10 stopped, 3 corrupt (for Paperclip, OpenClaw and other non-hook callers)
//
// protect-ward-flow.mjs reads the ESTOP file this writes and refuses every agent tool call until it is
// released or expires. Without --for or --until it holds until Josh releases it; a timed stop lasts at most 7 days. Agents cannot run
// `release`; the guard denies it, as it does stop-all-agents.ps1 -Release. Path: HERMES_ESTOP_PATH, else
// %LOCALAPPDATA%\hermes\ESTOP; override per call with --path.
import { randomBytes } from 'node:crypto';
import { lstatSync, readFileSync, renameSync, rmSync, writeFileSync, mkdirSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import {
  ESTOP_MAX_TIMED_MS, computeEstopDigest, estopStateCandidates, estopStatus, fmtAwstIso, parseEstopContent, parseEstopTime,
} from '../protect-ward-flow.mjs';
import { checkAgentPause, defaultAgentPauseDir } from '../hardstops.mjs';

const UNIT_MS = { s: 1000, m: 60_000, h: 3_600_000, d: 86_400_000 };
export const AGENT_ENV_MARKERS = [
  'CLAUDECODE', 'CODEX_CI', 'CODEX_SANDBOX', 'ANTIGRAVITY_AGENT',
  'HERMES_AGENT', 'OPENCLAW_AGENT', 'PAPERCLIP_RUN_ID', 'PAPERCLIP_WORKER_LEASE_ID',
  'HERMES_AGENT_ID', 'PAPERCLIP_AGENT_ID', 'AGENT_ID',
];

export function detectAgentCaller(env = process.env) {
  for (const key of AGENT_ENV_MARKERS) {
    const val = String(env[key] ?? '').trim();
    if (val && !/^(?:0|false|no|off)$/i.test(val)) return key;
  }
  return null;
}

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
    if (key === 'json' && eq < 0) { out.flags.json = true; continue; }
    if (!['for', 'until', 'reason', 'path', 'agent'].includes(key)) throw new Error(`unknown option: --${key}`);
    const val = eq > 0 ? a.slice(eq + 1) : argv[++i];
    if (val === undefined || val === '') throw new Error(`--${key} needs a value`);
    out.flags[key] = val;
  }
  return out;
}

export function setStop({ estopPath, forMs, untilMs, reason, source = 'cli', setBy = 'josh:cli', now = Date.now() }) {
  if (forMs != null && untilMs != null) throw new Error('use either --for or --until, not both');
  const hardMaxMs = now + ESTOP_MAX_TIMED_MS; // required by the record format; no reader ends a stop by it
  let mode = 'until_cleared';
  let expiresAt = null;
  if (forMs != null || untilMs != null) {
    const expiresMs = untilMs ?? now + forMs;
    if (!(expiresMs > now)) throw new Error('the expiry must be in the future');
    if (expiresMs - now > ESTOP_MAX_TIMED_MS) throw new Error('a timed stop can last at most 7 days; leave out --for and --until to hold until released');
    mode = 'timed';
    expiresAt = fmtAwstIso(expiresMs);
  }
  const stamp = fmtAwstIso(now).slice(0, 19).replace(/[-:]/g, '').replace('T', '-');
  const body = {
    schema_version: 2,
    active: true,
    mode,
    stop_id: `estop-${stamp}-${randomBytes(3).toString('hex')}`,
    reason: (reason || 'Manual emergency stop').slice(0, 120),
    source,
    set_by: setBy,
    created_at: fmtAwstIso(now),
    expires_at: expiresAt,
    hard_max_at: fmtAwstIso(hardMaxMs),
    reminder_interval_hours: 12,
    last_reminded_at: null,
    released_at: null,
    released_by: null,
  };
  body.integrity = { alg: 'sha256', value: computeEstopDigest(body) };
  mkdirSync(path.dirname(estopPath), { recursive: true });
  const tmp = `${estopPath}.tmp-${process.pid}`;
  writeFileSync(tmp, `${JSON.stringify(body, null, 2)}\n`);
  renameSync(tmp, estopPath);
  return body;
}

export function releaseStop({ estopPath, env = process.env, allowAgent = false }) {
  if (!allowAgent) {
    const marker = detectAgentCaller(env);
    if (marker) {
      const e = new Error(`BLOCKED: agent_release_denied (${marker} set). Only Josh may release an emergency stop.`);
      e.code = 'AGENT_RELEASE_DENIED';
      throw e;
    }
  }
  const removed = [];
  const { all, edgeCache } = estopStateCandidates({ estopPath });
  // timed_resume.json is a resume timer, not a stop; leave it. Remove the ESTOP file and any stop-all-agents.json.
  for (const f of [estopPath, ...all.filter(p => path.basename(p) === 'stop-all-agents.json')]) {
    try { lstatSync(f); } catch { continue; }
    rmSync(f, { force: true });
    removed.push(f);
  }
  let edgeActiveWarning = null;
  try {
    const raw = readFileSync(edgeCache, 'utf8').replace(/^\uFEFF/, '');
    const cache = JSON.parse(raw);
    if (cache?.estop?.active === true) {
      edgeActiveWarning = `WARNING: Edge Hub ESTOP cache (${edgeCache}) still shows active=true. Send /go in Telegram DM to clear the remote stop.`;
    }
  } catch {}
  return { removed, edgeActiveWarning };
}

export function main(argv, { now = Date.now(), env = process.env, log = console.log, err = console.error } = {}) {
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
        const expDesc = body.mode === 'until_cleared'
          ? 'until released'
          : `expires ${body.expires_at}`;
        log(`ESTOP set at ${estopPath}: ${expDesc}. Release: node scripts/estop.mjs release`);
        return 0;
      } catch (e) { err(e.message); return 2; }
    }
    case 'release': {
      try {
        const { removed, edgeActiveWarning } = releaseStop({ estopPath, env });
        log(removed.length ? `ESTOP released; removed ${removed.length} file(s): ${removed.join(', ')}` : `No ESTOP or stop-all-agents.json found at ${estopPath}; nothing to release.`);
        if (edgeActiveWarning) err(edgeActiveWarning);
        return 0;
      } catch (e) {
        err(e.message);
        return e.code === 'AGENT_RELEASE_DENIED' ? 3 : 2;
      }
    }
    case 'status': {
      const st = estopStatus({ estopPath, now });
      let detail = '';
      let corrupt = false;
      try {
        const info = parseEstopContent(readFileSync(estopPath, 'utf8'));
        detail = ` file=${info.kind}${info.active === undefined ? '' : ` active=${info.active}`}`;
        if (info.kind === 'corrupt') corrupt = true;
      } catch {}
      if (corrupt || st.corrupt) {
        log(`CORRUPT/TAMPERED (STOP): ${st.reason}${detail ? `\n${detail.trim()}` : ''}`);
        return 3;
      }
      log(st.blocked ? `${st.reason}${detail ? `\n${detail.trim()}` : ''}` : `No active emergency stop (${estopPath}).`);
      return 0;
    }
    case 'check': {
      // For callers that are not hooked agents (Paperclip's work hand-out, OpenClaw, schedulers): same expiry logic as the hooks.
      // Exit 0 = no active stop (a lapsed or expired stop counts as none), 10 = stopped, 3 = corrupt or tampered (also a stop).
      const st = estopStatus({ estopPath, now });
      // JOSA-979: --agent <name> also reports that one agent's pause (exit 10 paused, 3 unreadable). Without --agent nothing changes.
      if (!st.blocked && args.flags.agent) {
        const pause = checkAgentPause({ agentId: args.flags.agent, pauseDir: defaultAgentPauseDir(env), now });
        if (pause.blocked) {
          const unreadable = /unreadable|malformed|corrupt/.test(pause.reason);
          if (args.flags.json) log(JSON.stringify({ blocked: true, corrupt: unreadable, reason: pause.reason }));
          else log(pause.reason);
          return unreadable ? 3 : 10;
        }
      }
      if (args.flags.json) log(JSON.stringify({ blocked: st.blocked, corrupt: Boolean(st.corrupt), reason: st.reason || null }));
      else log(st.blocked ? st.reason : `No active emergency stop (${estopPath}).`);
      return !st.blocked ? 0 : st.corrupt ? 3 : 10;
    }
    default:
      err('usage: node scripts/estop.mjs set [--for 2h | --until "2026-12-05 18:00 AWST"] [--reason "..."] | release | status | check [--json]   [--path FILE]');
      return 2;
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  process.exitCode = main(process.argv.slice(2));
}
