#!/usr/bin/env node
// Production switch: one plain on/off for ALL production. Josh runs this in his own terminal.
//
//   node scripts/prod.mjs on                  all production, 2 hours
//   node scripts/prod.mjs on --for 24h        all production, 24 hours (the maximum)
//   node scripts/prod.mjs off                 production off
//   node scripts/prod.mjs status              is production on or off?
//
// `on` lets agents make production writes for a limited time (default 2 h, longest 24 h). `open` and `close`
// are exact aliases of `on` and `off`. Advanced: `--scope supabase,railway,cloudflare` turns on only those
// services (the default scope is `all`). Database migrations STILL need their own signed per-migration
// approval, even when all production is on.
// `on` needs two environment variables in your terminal: HERMES_APPROVAL_HMAC_KEY (the signing key) and
// JOSH_APPROVER_ID (your id). It refuses, and never prompts, if either is missing. The key is never printed.
// Chat approval (Josh, 13 Dec 2026): after Josh says yes in the chat he is using, an agent runs
//   node scripts/prod.mjs approve-in-chat --quote "<Josh's exact words, or [card <id> <time AWST>] <question> -> <option>>" --where "<chat, time>" [--for 2h] [--scope ...]
// which switches production on for at most 2 hours, signed with the key file the guards use (the agent never sees
// the key, which is never printed) and logged with his words to %LOCALAPPDATA%\hermes\prod-chat-approvals.jsonl. Josh turns this route off by
// creating %LOCALAPPDATA%\hermes\prod-chat-approvals.off.
// Signed path (JOSA-1147, plan F2): `approve-in-chat --record <path|json>` takes a signed v2 owner approval record instead of --quote. Its scope
// targets must include "prod" (or each service in --scope) and its steps "prod-on"; the window lasts min(--for, record expiry, 2h). Keys come only
// from the file named by OWNER_APPROVAL_PUBKEYS_PATH. Expired, wrong-scope, wrong-key, tampered, owner-only, card-for-hard-line, negative-card and
// self-signed records are refused (exit 3) and nothing is written. The --quote route above is unchanged.
// Agents cannot run `on` or `open` (Josh, 13 Dec 2026: they may run `off`/`close` to end a window early): this script refuses when an agent marker is set, and the
// guards deny the command. `status` only reads the window file and is safe for anyone. Path:
// HERMES_PROD_OPEN_PATH, else %LOCALAPPDATA%\hermes\PROD_OPEN.json; override per call with --path.
import { randomBytes } from 'node:crypto';
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import {
  PROD_CHAT_MAX_MS, PROD_WINDOW_MAX_MS, closeProdWindow, defaultProdWindowPath, detectAgentCaller, openProdWindow, openProdWindowFromChat, readProdKeyFile, signApproval, verifyChatApprovalBinding, verifyProdWindowFile,
} from '../hardstops.mjs';
import { fmtAwstIso } from '../protect-ward-flow.mjs';
import { parseDuration } from './estop.mjs';
import { loadOwnerPublicKeys, verifyOwnerApprovalV2 } from './admin-broker/owner-record.mjs';

const DEFAULT_OPEN_MS = 2 * 3_600_000;
const APPROVAL_VALID_MS = 5 * 60_000;
const RECORD_VERIFIER = 'claude-cli'; // a label the verifier knows; who is running this is checked separately (self-signing)
const RECORD_QUESTION = 'Switch production on?'; // a card record must carry exactly this question
// Agent ids each env marker stands for; a record taken or signed under any of them is the caller's own.
const MARKER_AGENT_IDS = {
  CLAUDECODE: ['claude-cli', 'claude-code', 'claude'],
  CODEX_CI: ['codex'], CODEX_SANDBOX: ['codex'],
  HERMES_AGENT: ['hermes-local', 'hermes-cloud', 'hermes'], HERMES_AGENT_ID: ['hermes-local', 'hermes-cloud', 'hermes'],
  ANTIGRAVITY_AGENT: ['antigravity', 'agy'],
  OPENCLAW_AGENT: ['openclaw'],
  PAPERCLIP_RUN_ID: ['paperclip'], PAPERCLIP_WORKER_LEASE_ID: ['paperclip'], PAPERCLIP_AGENT_ID: ['paperclip'],
};
const agentIds = marker => (MARKER_AGENT_IDS[marker] ?? [marker]).map(v => String(v).trim().toLowerCase());

// JOSA-1147 (plan F2): a signed v2 owner record (scripts/admin-broker/owner-record.mjs) in place of an agent-typed quote.
// Returns { ok: true, record, quote, where } or { ok: false, reason }. Nothing is written here.
function checkProdRecord(raw, scopes, { env, now }) {
  let record;
  try {
    const text = String(raw).trim();
    record = JSON.parse(text.startsWith('{') ? text : readFileSync(text, 'utf8').replace(/^\uFEFF/, ''));
  } catch { return { ok: false, reason: 'BLOCKED: --record is neither JSON nor a readable file of JSON.' }; }
  if (!env.OWNER_APPROVAL_PUBKEYS_PATH) return { ok: false, reason: 'BLOCKED: no owner public keys: set OWNER_APPROVAL_PUBKEYS_PATH to the key file.' };
  const publicKeys = loadOwnerPublicKeys({ env });
  // The record's targets must include "prod", or (for a named service scope) each service. "all" needs "prod".
  const lowered = scopes.map(s => s.toLowerCase());
  const named = lowered.filter(s => s !== 'all' && s !== '*');
  const wantAll = lowered.length === 0 || named.length !== lowered.length;
  const targetSets = [['prod'], ...(wantAll ? [] : [named])];
  let last = null;
  for (const targets of targetSets) {
    const results = targets.map(target => verifyOwnerApprovalV2(record, { target, step: 'prod-on', question: RECORD_QUESTION }, { publicKeys, agent: RECORD_VERIFIER, now }));
    last = results.find(r => !r.ok) ?? null;
    if (!last) break;
  }
  if (last) return { ok: false, reason: `BLOCKED: owner approval record refused: ${last.reason}` };
  const marker = detectAgentCaller(env);
  const mine = marker ? agentIds(marker) : [];
  if (mine.length && [record.taken_by, record.key_id].some(v => mine.includes(String(v ?? '').trim().toLowerCase()))) {
    return { ok: false, reason: 'BLOCKED: self-approval refused: the record was taken or signed by the agent running this command.' };
  }
  const said = record.kind === 'typed' ? String(record.words) : `${record.card.question} -> ${record.card.option}`;
  return {
    ok: true,
    record,
    quote: `[signed record ${String(record.id).slice(0, 64)}] ${said}`.slice(0, 2000),
    where: `signed owner record, ${String(record.claude_msg_id || record.msg_ref).slice(0, 80)}, key ${String(record.key_id).slice(0, 60)}`.slice(0, 300),
  };
}

function parseArgs(argv) {
  const out = { cmd: argv[0], flags: {} };
  for (let i = 1; i < argv.length; i++) {
    const a = argv[i];
    if (!a.startsWith('--')) throw new Error(`unexpected argument: ${a}`);
    const eq = a.indexOf('=');
    const key = (eq > 0 ? a.slice(2, eq) : a.slice(2));
    if (!['for', 'scope', 'path', 'quote', 'where', 'record'].includes(key)) throw new Error(`unknown option: --${key}`);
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
    case 'on':
    case 'open': {
      const marker = detectAgentCaller(env);
      if (marker) { err(`BLOCKED: agent_prod_open_denied (${marker} set). Only Josh may turn production on.`); return 3; }
      const key = env.HERMES_APPROVAL_HMAC_KEY;
      const joshId = env.JOSH_APPROVER_ID;
      if (!key || !joshId) { err('Refusing to turn production on: set HERMES_APPROVAL_HMAC_KEY and JOSH_APPROVER_ID in your terminal first.'); return 2; }
      let durationMs = DEFAULT_OPEN_MS;
      if (args.flags.for !== undefined) {
        durationMs = parseDuration(args.flags.for);
        if (durationMs === null) { err(`cannot read --for "${args.flags.for}" (try 30m, 2h, 24h)`); return 2; }
      }
      if (durationMs > PROD_WINDOW_MAX_MS) { err('a production window can last at most 24h; use a shorter --for'); return 2; }
      const scopes = String(args.flags.scope ?? 'all').split(/[,\s]+/).map(s => s.trim().toLowerCase()).filter(Boolean).map(s => (s === '*' ? 'all' : s));
      if (scopes.length === 0) { err('--scope needs at least one scope (all, or e.g. supabase,railway,cloudflare)'); return 2; }
      const approval = signApproval({
        channel: 'josh_chat',
        sender_id: String(joshId),
        scope: 'prod_open',
        timestamp: new Date(now).toISOString(),
        nonce: `cli-${randomBytes(16).toString('hex')}`,
        expires_at: new Date(now + APPROVAL_VALID_MS).toISOString(),
        prod_scopes: scopes,
        max_duration_ms: durationMs,
      }, key);
      const res = openProdWindow({ windowPath, durationMs, scopes, approval, secretKey: key, joshApproverId: joshId, env, now });
      if (!res.ok) { err(res.reason); return res.code === 'AGENT_PROD_OPEN_DENIED' ? 3 : 2; }
      const allOn = res.window.scopes.includes('all');
      log(`${allOn ? 'Production is ON (all systems)' : `Production is ON for: ${res.window.scopes.join(', ')}`} until ${fmtAwstIso(Date.parse(res.window.expires_at))}. Turn off: node scripts/prod.mjs off`);
      if (allOn) log('Database migrations still need their own signed per-migration approval.');
      return 0;
    }
    case 'approve-in-chat': {
      let durationMs = PROD_CHAT_MAX_MS;
      if (args.flags.for !== undefined) {
        durationMs = parseDuration(args.flags.for);
        if (durationMs === null) { err(`cannot read --for "${args.flags.for}" (try 30m, 1h, 2h)`); return 2; }
      }
      const scopes = String(args.flags.scope ?? 'all').split(/[,\s]+/).map(s => s.trim()).filter(Boolean);
      const by = detectAgentCaller(env) ?? 'agent';
      let quote = args.flags.quote, where = args.flags.where;
      if (args.flags.record !== undefined) {
        if (quote !== undefined || where !== undefined) { err('use --record on its own, without --quote or --where'); return 2; }
        const chk = checkProdRecord(args.flags.record, scopes, { env, now });
        if (!chk.ok) { err(chk.reason); return 3; }
        // min(--for, record expiry, 2h): openProdWindowFromChat caps at 2h; the record's own expiry is the other bound.
        durationMs = Math.min(durationMs, Date.parse(String(chk.record.expires_at).trim().replace(' ', 'T').replace(/([+-]\d{2})(\d{2})$/, '$1:$2')) - now);
        ({ quote, where } = chk);
      }
      const res = openProdWindowFromChat({ windowPath, durationMs, scopes, quote, where, by, env, now });
      if (!res.ok) { err(res.reason); return 2; }
      const allOn = res.window.scopes.includes('all');
      log(`${allOn ? 'Production is ON (all systems)' : `Production is ON for: ${res.window.scopes.join(', ')}`} until ${fmtAwstIso(Date.parse(res.window.expires_at))}, on Josh's chat approval ("${res.window.approved_quote}", ${res.window.approved_where}).`);
      if (allOn) log('Database migrations still need their own signed per-migration approval.');
      return 0;
    }
    case 'off':
    case 'close': {
      const res = closeProdWindow({ windowPath, env });
      if (!res.ok) { err(res.reason); return res.code === 'AGENT_PROD_CLOSE_DENIED' ? 3 : 2; }
      log('Production is OFF.');
      return 0;
    }
    case 'status': {
      if (!existsSync(windowPath)) { log('Production is OFF.'); return 0; }
      let win;
      try { win = JSON.parse(readFileSync(windowPath, 'utf8').replace(/^﻿/, '')); } catch { log('Production window file is CORRUPT (treated as closed by the guard).'); return 3; }
      const expMs = Date.parse(win?.expires_at ?? '');
      const scopes = Array.isArray(win?.scopes) ? win.scopes.join(', ') : '(none)';
      if (!win || win.active !== true || !Number.isFinite(expMs) || expMs <= now) {
        log(`Production is OFF (the window ${Number.isFinite(expMs) && expMs <= now ? `expired ${fmtAwstIso(expMs)}` : 'is inactive'}).`);
        return 0;
      }
      const statusKey = readProdKeyFile(env) || env.HERMES_APPROVAL_HMAC_KEY; // same order as the guards
      let sig = statusKey ? (verifyProdWindowFile(win, statusKey) ? 'signature valid' : 'SIGNATURE INVALID (the guard will refuse it)') : 'signature not checked (no key in this shell)';
      if (String(win.nonce ?? '').startsWith('chat-') && !sig.startsWith('SIGNATURE INVALID')) {
        sig += verifyChatApprovalBinding(win) ? `; opened on Josh's chat approval ("${win.approved_quote}", ${win.approved_where})` : '; WARNING: the recorded chat approval words were changed after signing';
      }
      if (sig.startsWith('SIGNATURE INVALID')) { log('Production is OFF (the window file has an invalid signature, so the guards refuse it).'); return 3; }
      const allOn = Array.isArray(win.scopes) && win.scopes.includes('all');
      log(`${allOn ? 'Production is ON (all systems)' : `Production is ON for: ${scopes}`} until ${fmtAwstIso(expMs)}; ${sig}.`);
      return 0;
    }
    default:
      err('usage:\n  node scripts/prod.mjs on                (all production, 2 hours)\n  node scripts/prod.mjs on --for 24h      (all production, 24 hours, the maximum)\n  node scripts/prod.mjs off\n  node scripts/prod.mjs status\n  node scripts/prod.mjs approve-in-chat --quote "<Josh\'s words>" --where "<chat, time>"   (agents, after Josh says yes in chat; at most 2h)\n  node scripts/prod.mjs approve-in-chat --record <file|json>   (agents; a signed owner record scoped to "prod"/"prod-on"; keys from OWNER_APPROVAL_PUBKEYS_PATH)\nadvanced: on --scope supabase,railway,cloudflare (only those services); open/close are aliases of on/off; --path FILE');
      return 2;
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  process.exitCode = main(process.argv.slice(2));
}
