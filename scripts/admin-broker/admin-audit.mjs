// Admin audit trail (JOSA-1083): one record per elevated command, posted to the Edge Hub admin-audit endpoint.
// The record carries who/what/when and a sha256 of the arguments, never the arguments or the environment.
// A failed or slow post never blocks or delays the command: it is made after the outcome is known, is capped by a
// short timeout, and on any failure the same record is appended to a private local JSONL file (mode 600).
// Config comes from the environment (repo/test copy) or from admin-audit.json next to the installed copy (installed
// copy only, so a user-level variable cannot redirect the bearer token). Unset or non-https (non-loopback) URL means
// local JSONL only. The installed copy needs admin-audit.json ({"url":"https://...","token_file":"..."}) created at
// install time by the operator; without it, records stay local.
import { createHash } from 'node:crypto';
import { appendFileSync, chmodSync, existsSync, mkdirSync, readFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

export const AUDIT_TIMEOUT_MS = 3000;
const sha = s => createHash('sha256').update(String(s), 'utf8').digest('hex');
const pending = new Set();

// Command name is the first token only when it looks like a plain command/cmdlet name; anything else (e.g. a
// leading `$p='...';` assignment) is sent as "unparsed". args_sha256 always covers everything after the first token.
const NAME_OK = /^[A-Za-z][\w.-]{0,119}$/;
export function splitCommand(command) {
  const m = /^\s*(\S+)([\s\S]*)$/.exec(String(command ?? ''));
  const first = m?.[1] ?? '';
  const full = String(command ?? '').trim();
  return { name: NAME_OK.test(first) ? first : 'unparsed', args: NAME_OK.test(first) ? (m?.[2] ?? '').trim() : full };
}

export function buildRecord({ req, approval, outcome, now = Date.now(), host = os.hostname() }) {
  const { name, args } = splitCommand(req.command);
  const tier = String(approval?.kind ?? 'signed');
  const approver = String(approval?.by ?? (tier === 'auto' ? 'auto' : tier === 'chat' ? 'josh-chat' : '')).slice(0, 80);
  return { ts: new Date(now).toISOString(), host: String(host).slice(0, 120), agent: String(req.by ?? 'agent').slice(0, 80),
    command: name, tier, requester: String(req.by ?? 'agent').slice(0, 80), approver, outcome: String(outcome).slice(0, 80),
    args_sha256: sha(args) };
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
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), AUDIT_TIMEOUT_MS);
    timer.unref?.();
    try {
      const res = await fetchImpl(url, { method: 'POST', signal: ctl.signal,
        headers: { 'content-type': 'application/json', ...(token ? { authorization: `Bearer ${token}` } : {}) },
        body: JSON.stringify(record) });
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
