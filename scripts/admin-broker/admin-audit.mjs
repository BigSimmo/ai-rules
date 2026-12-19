// Admin audit trail (JOSA-1083): one record per elevated command, posted to the Edge Hub check-in endpoint
// (path /api/checkin) with the same check-in Bearer token; there is no separate audit path, so configure the check-in URL.
// The record has exactly these keys: kind ("admin-audit"), ts, host, agent, command, tier, requester, approver, outcome,
// args_sha256. It carries who/what/when and a sha256 of the arguments, never the arguments or the environment.
// A failed or slow post never blocks or delays the command: it is made after the outcome is known, is capped by a
// short timeout, and on any failure the same record is appended to a private local JSONL file (mode 600).
// Config comes from the environment (repo/test copy) or from admin-audit.json next to the installed copy (installed
// copy only, so a user-level variable cannot redirect the bearer token). Unset or non-https (non-loopback) URL means
// local JSONL only. The installed copy needs admin-audit.json ({"url":"<hub check-in URL>","token_file":"..."}) created at
// install time by the operator (url = the check-in endpoint, token = the check-in token); without it, records stay local.
import { createHash } from 'node:crypto';
import { appendFileSync, chmodSync, existsSync, mkdirSync, readFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

export const AUDIT_TIMEOUT_MS = 3000;
const sha = s => createHash('sha256').update(String(s), 'utf8').digest('hex');
const pending = new Set();

// Server schema limits. Every value is normalised so a record is never rejected: disallowed chars become "-", a
// non-alphanumeric first char gets an "x" prefix, values are truncated, empty becomes "unknown". Normalisation only ever
// sees metadata fields (never argument text).
const ID_RE = /^[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}$/;
const CMD_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$/;
function clean(v, max, allowAt = true) {
  let s = String(v ?? '').replace(allowAt ? /[^A-Za-z0-9_.@-]/g : /[^A-Za-z0-9_.-]/g, '-');
  if (!s) return 'unknown';
  if (!/^[A-Za-z0-9]/.test(s)) s = 'x' + s;
  return s.slice(0, max);
}
export const normId = v => clean(v, 128);
export const normCommand = v => clean(v, 80, false);

// Command name is the first token only when it looks like a plain command/cmdlet name; anything else (e.g. a
// leading `$p='...';` assignment) is sent as "unparsed". args_sha256 always covers everything after the first token.
export function splitCommand(command) {
  const m = /^\s*(\S+)([\s\S]*)$/.exec(String(command ?? ''));
  const first = m?.[1] ?? '';
  const full = String(command ?? '').trim();
  return { name: CMD_RE.test(first) ? first : 'unparsed', args: CMD_RE.test(first) ? (m?.[2] ?? '').trim() : full };
}

// Broker approval kinds -> server tiers: only "auto" (auto-approved low-risk command) is routine; chat, agent, signed
// and anything unknown are risky.
export function mapTier(kind) { return kind === 'auto' ? 'routine' : 'risky'; }

export const MAX_BODY_BYTES = 16 * 1024;
export function buildRecord({ req, approval, outcome, now = Date.now(), host = os.hostname() }) {
  const { name, args } = splitCommand(req?.command);
  const kind = String(approval?.kind ?? 'signed');
  const approverRaw = approval?.by ?? (kind === 'auto' ? 'auto' : kind === 'chat' ? 'josh-chat' : '');
  const approver = String(approverRaw ?? '').trim() === '' ? null : normId(approverRaw);
  let ts; try { ts = new Date(now).toISOString(); } catch { ts = new Date().toISOString(); }
  return { kind: 'admin-audit', ts, host: normId(host), agent: normId(req?.by ?? 'agent'), command: normCommand(name),
    tier: mapTier(kind), requester: normId(req?.by ?? 'agent'), approver, outcome: normId(outcome), args_sha256: sha(args) };
}

function config(env, installed, installRoot) {
  if (installed) {
    try { const c = JSON.parse(readFileSync(path.join(installRoot, 'admin-audit.json'), 'utf8')); return { url: c.url, tokenFile: c.token_file }; } catch { return {}; }
  }
  return { url: env.ADMIN_AUDIT_URL, tokenFile: env.ADMIN_AUDIT_TOKEN_FILE };
}

// Mode 600/700 has no effect on Windows; there the file inherits the state folder's ACL. That is acceptable
// because a record holds only metadata and an args hash, never args, env or tokens.
function writeLocal(dir, record) {
  try {
    mkdirSync(dir, { recursive: true, mode: 0o700 });
    const file = path.join(dir, 'admin-audit.jsonl');
    appendFileSync(file, JSON.stringify(record) + '\n', { mode: 0o600 });
    try { chmodSync(file, 0o600); } catch {}
  } catch {}
}

// Fire-and-forget: returns at once. flushAudit() lets a short-lived process wait (at most the timeout) before exit.
export function emitAudit(record, { env = process.env, installed = false, installRoot = '', localDir, fetchImpl = globalThis.fetch } = {}) {
  const dir = localDir;
  let cfg = {};
  try { cfg = config(env, installed, installRoot); } catch {}
  let url = '';
  try {
    const u = cfg.url ? new URL(String(cfg.url)) : null;
    // https only, except loopback; anything else is never posted (the bearer token must not travel in clear).
    if (u && (u.protocol === 'https:' || (u.protocol === 'http:' && ['127.0.0.1', '[::1]', 'localhost'].includes(u.hostname)))) url = u.href;
  } catch {}
  if (!url) { writeLocal(dir, record); return; }
  let token = '';
  try { token = cfg.tokenFile && existsSync(cfg.tokenFile) ? readFileSync(cfg.tokenFile, 'utf8').trim() : ''; } catch {}
  const p = (async () => {
    // Wait for a free event loop so the timer measures the post itself, not time spent in synchronous
    // commands run earlier in the same batch (runApproved).
    await new Promise(r => setImmediate(r));
    const body = JSON.stringify(record);
    if (Buffer.byteLength(body) > MAX_BODY_BYTES) { writeLocal(dir, record); return; }
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), AUDIT_TIMEOUT_MS);
    timer.unref?.();
    try {
      const res = await fetchImpl(url, { method: 'POST', signal: ctl.signal,
        headers: { 'content-type': 'application/json', ...(token ? { authorization: `Bearer ${token}` } : {}) },
        body });
      if (!res.ok) throw new Error(`status ${res.status}`);
    } catch { writeLocal(dir, record); } finally { clearTimeout(timer); }
  })();
  pending.add(p);
  p.finally(() => pending.delete(p));
}

export async function flushAudit(ms = AUDIT_TIMEOUT_MS + 500) {
  let t;
  await Promise.race([Promise.allSettled([...pending]), new Promise(r => { t = setTimeout(r, ms); t.unref?.(); })]);
  clearTimeout(t);
}
