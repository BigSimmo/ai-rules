#!/usr/bin/env node
// Production write window control: open it, close it, or show its state. Josh runs this in his own terminal.
//
//   node scripts/prod.mjs open --for 24h [--scope all|supabase,railway,cloudflare]
//   node scripts/prod.mjs close
//   node scripts/prod.mjs status
//
// `open` lets agents make production writes for a limited time. Default scope is `all` (every service),
// default length 2 h, longest 24 h. Name services instead (for example `--scope supabase,railway`) to open
// only those. Database migrations STILL need their own signed per-migration approval, even inside `all`.
// `open` needs two environment variables in your terminal: HERMES_APPROVAL_HMAC_KEY (the signing key) and
// JOSH_TELEGRAM_ID (your id). It refuses, and never prompts, if either is missing. The key is never printed.
// Agents cannot run `open` or `close`: this script refuses when an agent marker is set, and the guards deny
// the command. `status` only reads the window file and is safe for anyone. Path: HERMES_PROD_OPEN_PATH,
// else %LOCALAPPDATA%\hermes\PROD_OPEN.json; override per call with --path.
import { randomBytes } from 'node:crypto';
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import {
  PROD_WINDOW_MAX_MS, closeProdWindow, defaultProdWindowPath, detectAgentCaller, openProdWindow, signApproval, verifyProdWindowFile,
} from '../hardstops.mjs';
import { fmtAwstIso } from '../protect-ward-flow.mjs';
import { parseDuration } from './estop.mjs';

const DEFAULT_OPEN_MS = 2 * 3_600_000;
const APPROVAL_VALID_MS = 5 * 60_000;

function parseArgs(argv) {
  const out = { cmd: argv[0], flags: {} };
  for (let i = 1; i < argv.length; i++) {
    const a = argv[i];
    if (!a.startsWith('--')) throw new Error(`unexpected argument: ${a}`);
    const eq = a.indexOf('=');
    const key = (eq > 0 ? a.slice(2, eq) : a.slice(2));
    if (!['for', 'scope', 'path'].includes(key)) throw new Error(`unknown option: --${key}`);
    const val = eq > 0 ? a.slice(eq + 1) : argv[++i];
    if (val === undefined || val === '') throw new Error(`--${key} needs a value`);
    out.flags[key] = val;
  }
  return out;
}

export function main(argv, { now = Date.now(), env = process.env, log = console.log, err = console.error } = {}) {
  let args;
  try { args = parseArgs(argv); } catch (e) { err(e.message); return 2; }
  const windowPath = args.flags.path ?? defaultProdWindowPath(env);
  switch (args.cmd) {
    case 'open': {
      const marker = detectAgentCaller(env);
      if (marker) { err(`BLOCKED: agent_prod_open_denied (${marker} set). Only Josh may open the production window.`); return 3; }
      const key = env.HERMES_APPROVAL_HMAC_KEY;
      const joshId = env.JOSH_TELEGRAM_ID;
      if (!key || !joshId) { err('Refusing to open: set HERMES_APPROVAL_HMAC_KEY and JOSH_TELEGRAM_ID in your terminal first.'); return 2; }
      let durationMs = DEFAULT_OPEN_MS;
      if (args.flags.for !== undefined) {
        durationMs = parseDuration(args.flags.for);
        if (durationMs === null) { err(`cannot read --for "${args.flags.for}" (try 30m, 2h, 24h)`); return 2; }
      }
      if (durationMs > PROD_WINDOW_MAX_MS) { err('a production window can last at most 24h; use a shorter --for'); return 2; }
      const scopes = String(args.flags.scope ?? 'all').split(/[,\s]+/).map(s => s.trim().toLowerCase()).filter(Boolean).map(s => (s === '*' ? 'all' : s));
      if (scopes.length === 0) { err('--scope needs at least one scope (all, or e.g. supabase,railway,cloudflare)'); return 2; }
      const approval = signApproval({
        channel: 'telegram_josh',
        sender_id: String(joshId),
        scope: 'prod_open',
        timestamp: new Date(now).toISOString(),
        nonce: `cli-${randomBytes(16).toString('hex')}`,
        expires_at: new Date(now + APPROVAL_VALID_MS).toISOString(),
        prod_scopes: scopes,
        max_duration_ms: durationMs,
      }, key);
      const res = openProdWindow({ windowPath, durationMs, scopes, approval, secretKey: key, joshTelegramId: joshId, env, now });
      if (!res.ok) { err(res.reason); return res.code === 'AGENT_PROD_OPEN_DENIED' ? 3 : 2; }
      log(`Production window OPEN at ${windowPath}: scopes ${res.window.scopes.join(', ')}; expires ${fmtAwstIso(Date.parse(res.window.expires_at))}. Close: node scripts/prod.mjs close`);
      if (res.window.scopes.includes('all')) log('Database migrations still need their own signed per-migration approval.');
      return 0;
    }
    case 'close': {
      const res = closeProdWindow({ windowPath, env });
      if (!res.ok) { err(res.reason); return res.code === 'AGENT_PROD_CLOSE_DENIED' ? 3 : 2; }
      log(`Production window closed (${windowPath}).`);
      return 0;
    }
    case 'status': {
      if (!existsSync(windowPath)) { log(`Production window CLOSED (${windowPath}).`); return 0; }
      let win;
      try { win = JSON.parse(readFileSync(windowPath, 'utf8').replace(/^﻿/, '')); } catch { log('Production window file is CORRUPT (treated as closed by the guard).'); return 3; }
      const expMs = Date.parse(win?.expires_at ?? '');
      const scopes = Array.isArray(win?.scopes) ? win.scopes.join(', ') : '(none)';
      if (!win || win.active !== true || !Number.isFinite(expMs) || expMs <= now) {
        log(`Production window CLOSED (inactive or expired${Number.isFinite(expMs) ? ` ${fmtAwstIso(expMs)}` : ''}).`);
        return 0;
      }
      const sig = env.HERMES_APPROVAL_HMAC_KEY ? (verifyProdWindowFile(win, env.HERMES_APPROVAL_HMAC_KEY) ? 'signature valid' : 'SIGNATURE INVALID (the guard will refuse it)') : 'signature not checked (no key in this shell)';
      log(`Production window OPEN: scopes ${scopes}; expires ${fmtAwstIso(expMs)}; ${sig}.`);
      return 0;
    }
    default:
      err('usage: node scripts/prod.mjs open [--for 2h] [--scope all|supabase,railway,cloudflare] | close | status   [--path FILE]');
      return 2;
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  process.exitCode = main(process.argv.slice(2));
}
