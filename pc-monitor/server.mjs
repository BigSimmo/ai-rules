#!/usr/bin/env node
/**
 * pc-monitor MCP server. Spec: docs/pc-monitor-connector-spec.md.
 *
 *   node server.mjs            HTTP on 127.0.0.1:8752/mcp (PC_MONITOR_PORT), bearer token required
 *   node server.mjs --stdio    stdio, for a client that starts its own copy (no token: the client is this user)
 *
 * The HTTP token is made on first start, kept only as a DPAPI file (token.dpapi in the state folder) and in this
 * process's memory. It is never printed or logged. Local agents reach the server through the Codex hub
 * (http://127.0.0.1:8746/pc-monitor), which reads the token itself, so no agent config holds it.
 *
 * Callers: the hub and the gateway may send X-PC-Monitor-Caller (who asked) and X-PC-Monitor-Scope. Over HTTP the
 * default is readings and open only (Dot's scope); a caller gets close and restart only when the hub or gateway sends
 * X-PC-Monitor-Scope: full, so a route that forgets the header can never close anything. Close and restart still wait
 * for Josh's answer on a card. A stdio copy is started by Josh's own client and gets every tool.
 *
 * Port 8752: 8750 is Dot's PC door (dot-pc-door, merged first), so pc-monitor must not use it.
 */
import http from 'node:http';
import { execFileSync } from 'node:child_process';
import { randomBytes, timingSafeEqual } from 'node:crypto';
import { appendFileSync, existsSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import readline from 'node:readline';
import { pathToFileURL } from 'node:url';
import { redactPatientData } from '../patient-filter.mjs';
import { ensureDirs, paths } from './approvals.mjs';
import { createMonitor } from './core.mjs';

export const DEFAULT_PORT = 8752;
// 2026-07-28 is stateless MCP: tools/list, tools/call and ping need no session, and an unknown session id is ignored.
export const PROTOCOL_VERSIONS = ['2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05', '2026-07-28'];
// Unknown/newer client versions get this widely accepted fallback, never the newest one (clients reject versions they do not know).
export const FALLBACK_PROTOCOL_VERSION = '2025-06-18';
const SERVER_INFO = { name: 'pc-monitor', version: '1.0.0' };
const MASK = '[patient details removed]';

export function filterReply(obj) {
  const text = JSON.stringify(obj, null, 2);
  return redactPatientData(text, { tier: 'store_send', replacement: MASK }).text;
}

const CALLER_RE = /^[A-Za-z0-9 ._()-]{1,60}$/;

/** Handles one JSON-RPC message. Returns the response object, or null for a notification. */
export async function handleRpc(monitor, msg, ctx = {}) {
  const { id, method, params } = msg || {};
  const reply = result => ({ jsonrpc: '2.0', id, result });
  const fail = (code, message) => ({ jsonrpc: '2.0', id: id ?? null, error: { code, message } });
  if (!msg || msg.jsonrpc !== '2.0' || typeof method !== 'string') return fail(-32600, 'invalid request');
  if (id === undefined) return null;
  if (method === 'initialize') {
    if (params?.clientInfo?.name && CALLER_RE.test(params.clientInfo.name)) ctx.clientName = params.clientInfo.name;
    const asked = params?.protocolVersion;
    return reply({ protocolVersion: PROTOCOL_VERSIONS.includes(asked) ? asked : FALLBACK_PROTOCOL_VERSION, capabilities: { tools: { listChanged: false } }, serverInfo: SERVER_INFO });
  }
  if (method === 'ping') return reply({});
  if (method === 'tools/list') {
    const list = Object.entries(monitor.tools)
      .filter(([name]) => ctx.scope !== 'read-open' || !['pc_close_program', 'pc_restart_connector'].includes(name))
      .map(([name, t]) => ({ name, description: t.description, inputSchema: t.schema }));
    return reply({ tools: list });
  }
  if (method === 'tools/call') {
    const tool = typeof params?.name === 'string' && Object.hasOwn(monitor.tools, params.name) ? monitor.tools[params.name] : undefined;
    if (!tool) return fail(-32602, 'unknown tool');
    const args = params?.arguments && typeof params.arguments === 'object' ? params.arguments : {};
    const allowed = new Set(Object.keys(tool.schema.properties || {}));
    if (Object.keys(args).some(k => !allowed.has(k))) return reply({ content: [{ type: 'text', text: 'Refused: unexpected argument. Give only the documented fields.' }], isError: true });
    try {
      const caller = ctx.caller || ctx.clientName || 'unknown';
      const out = await tool.fn(args, { caller, scope: ctx.scope });
      return reply({ content: [{ type: 'text', text: filterReply(out) }], isError: out && out.ok === false });
    } catch {
      // Never pass e.message on: on Windows it can hold a file path with the user's name.
      return reply({ content: [{ type: 'text', text: filterReply({ ok: false, error: 'pc-monitor could not do that; see its log on the PC' }) }], isError: true });
    }
  }
  return fail(-32601, 'method not found');
}

// ---------------------------------------------------------------------------------------------------------------
// Token (DPAPI, current user). Read with the native Python DPAPI helper (no PowerShell); PowerShell is only the
// fallback if the helper or Python is missing or fails, and is still used to make a new token on first run.
// The value passes on stdin/stdout, never on a command line, and is never logged.
// ---------------------------------------------------------------------------------------------------------------

export function tokenPath(env = process.env) {
  return path.join(paths(env).base, 'token.dpapi');
}

export function credHelperPath(env = process.env) {
  return env.PC_MONITOR_CRED_HELPER || path.join(env.USERPROFILE || os.homedir(), '.codex', 'scripts', 'fast_cred_helper.py');
}

export function loadOrCreateToken(env = process.env, exec = execFileSync) {
  const file = tokenPath(env);
  const esc = file.replace(/'/g, "''");
  const opts = { encoding: 'utf8', windowsHide: true, timeout: 60_000 };
  if (existsSync(file)) {
    const helper = credHelperPath(env);
    if (existsSync(helper)) {
      try {
        const val = String(exec('python', ['-E', '-s', helper, '--dpapi-raw', file],
          { encoding: 'utf8', windowsHide: true, timeout: 15_000, stdio: ['ignore', 'pipe', 'ignore'] }) || '').trim();
        if (val) return val;
      } catch { /* fall through to PowerShell; never log the error (it can name the file) */ }
    }
  } else {
    ensureDirs(env);
    const fresh = randomBytes(32).toString('base64url');
    exec('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command',
      `Add-Type -AssemblyName System.Security; $t = [Console]::In.ReadToEnd().Trim(); $b = [System.Security.Cryptography.ProtectedData]::Protect([Text.Encoding]::UTF8.GetBytes($t), $null, 'CurrentUser'); [IO.File]::WriteAllBytes('${esc}', $b)`],
    { ...opts, input: fresh });
  }
  return exec('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command',
    `Add-Type -AssemblyName System.Security; $b = [IO.File]::ReadAllBytes('${esc}'); [Console]::Out.Write([Text.Encoding]::UTF8.GetString([System.Security.Cryptography.ProtectedData]::Unprotect($b, $null, 'CurrentUser')).Trim())`],
  { ...opts, input: '' }).trim();
}

function tokenMatches(header, token) {
  const m = /^Bearer\s+(.+)$/i.exec(String(header || ''));
  if (!m || !token) return false;
  const a = Buffer.from(m[1].trim());
  const b = Buffer.from(token);
  return a.length === b.length && timingSafeEqual(a, b);
}

// ---------------------------------------------------------------------------------------------------------------
// HTTP (Streamable HTTP, JSON responses) on loopback only.
// ---------------------------------------------------------------------------------------------------------------

export function createHttpServer(monitor, { token }) {
  const sessions = new Map();
  return http.createServer((req, res) => {
    req.on('error', () => {});
    handle(req, res).catch(() => {
      try { if (!res.headersSent) { res.writeHead(500, { 'Content-Type': 'application/json' }); res.end('{"error":"internal"}'); } else res.destroy(); } catch {}
    });
  });

  async function handle(req, res) {
    const send = (status, body, headers = {}) => {
      res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', ...headers });
      res.end(body === undefined ? '' : JSON.stringify(body));
    };
    const host = String(req.headers.host || '').split(':')[0];
    if (!['127.0.0.1', 'localhost'].includes(host)) return send(403, { error: 'loopback only' });
    if (req.headers.origin) return send(403, { error: 'browser requests are not accepted' });
    const url = new URL(req.url, 'http://127.0.0.1');
    if (url.pathname === '/health' && req.method === 'GET') return send(200, { ok: true, name: 'pc-monitor' });
    // /pc-monitor/mcp is the same door, for the cloud gateway's path on the existing Access-protected tunnel hostname
    // (cloudflared forwards the path unchanged and sets Host to 127.0.0.1). The token is still required.
    if (url.pathname !== '/mcp' && url.pathname !== '/pc-monitor/mcp') return send(404, { error: 'not found' });
    if (!tokenMatches(req.headers.authorization, token)) return send(401, { error: 'unauthorised' });
    if (req.method === 'DELETE') { sessions.delete(String(req.headers['mcp-session-id'] || '')); return send(200, { ok: true }); }
    if (req.method !== 'POST') return send(405, { error: 'POST only' }, { Allow: 'POST, DELETE' });
    let raw = '';
    for await (const chunk of req) { raw += chunk; if (raw.length > 256 * 1024) return send(413, { error: 'too large' }); }
    let body;
    try { body = JSON.parse(raw); } catch { return send(400, { jsonrpc: '2.0', id: null, error: { code: -32700, message: 'parse error' } }); }
    const msgs = Array.isArray(body) ? body : [body];
    // Stateless (MCP 2026-07-28): a known session id keeps the client name from initialize; an unknown or obsolete
    // one is ignored (never 400/404). A new session id is handed out only on initialize, for legacy clients.
    // Auth, scope and caller are decided per request either way.
    let sid = String(req.headers['mcp-session-id'] || '');
    let ctx = sid ? sessions.get(sid) : undefined;
    if (!ctx) {
      ctx = {};
      sid = '';
      if (msgs.some(m => m && m.method === 'initialize')) {
        sid = randomBytes(16).toString('hex');
        sessions.set(sid, ctx);
        if (sessions.size > 500) sessions.delete(sessions.keys().next().value);
      }
    }
    const sidHeader = sid ? { 'Mcp-Session-Id': sid } : {};
    const caller = String(req.headers['x-pc-monitor-caller'] || '');
    if (CALLER_RE.test(caller)) ctx.caller = caller;
    ctx.scope = req.headers['x-pc-monitor-scope'] === 'full' ? 'full' : 'read-open';
    const out = [];
    for (const m of msgs) { const r = await handleRpc(monitor, m, ctx); if (r) out.push(r); }
    if (!out.length) { res.writeHead(202, sidHeader); return res.end(); }
    return send(200, Array.isArray(body) ? out : out[0], sidHeader);
  }
}

async function main() {
  const { windowsSystem } = await import('./system.mjs');
  const monitor = createMonitor({ sys: windowsSystem() });
  monitor.sampleCpu();
  setInterval(() => { monitor.sampleCpu(); }, 30_000).unref();
  if (process.argv.includes('--stdio')) {
    // A stdio copy makes cards but never carries out an answered card: the one HTTP server (logon task) is the only executor
    // of answers, so two copies can never act on the same answer. Under full autonomy (19 Dec 2026, no card) a close or restart
    // runs at once in whichever copy was called; the HTTP server's tick follows up a graceful close.
    const ctx = { caller: 'stdio', scope: 'full' };
    const rl = readline.createInterface({ input: process.stdin });
    rl.on('line', async line => {
      if (!line.trim()) return;
      let msg;
      try { msg = JSON.parse(line); } catch { process.stdout.write(JSON.stringify({ jsonrpc: '2.0', id: null, error: { code: -32700, message: 'parse error' } }) + '\n'); return; }
      const r = await handleRpc(monitor, msg, ctx);
      if (r) process.stdout.write(JSON.stringify(r) + '\n');
    });
    rl.on('close', () => process.exit(0));
    return;
  }
  // One tick at a time: the next starts a second after the last one ends, so a slow close or restart is never
  // read, declined or carried out twice.
  const loop = () => { monitor.tick().catch(() => {}).finally(() => setTimeout(loop, 1000)); };
  loop();
  // DPAPI (Python helper, or the PowerShell fallback) can stall for minutes on an overloaded PC (e.g. after a restart, when every
  // agent session starts its helpers at once). Keep trying for about 20 minutes before giving up.
  let token;
  for (let attempt = 1; ; attempt++) {
    try { token = loadOrCreateToken(); break; } catch (e) {
      if (attempt >= 15) throw e;
      console.error(`${new Date().toISOString()} pc-monitor token read try ${attempt} failed (${e.code || 'error'}); retrying in 20 s`);
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 20_000);
    }
  }
  const port = Number(process.env.PC_MONITOR_PORT || DEFAULT_PORT);
  const server = createHttpServer(monitor, { token });
  server.on('error', e => { try { appendFileSync(path.join(paths().base, 'server-errors.log'), `${new Date().toISOString()} ${e.code || e.message}\n`); } catch {} process.exit(1); });
  server.listen(port, '127.0.0.1', () => process.stderr.write(`pc-monitor listening on 127.0.0.1:${port}\n`));
}

if (process.argv[1] && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url) {
  main().catch(e => {
    const line = `${new Date().toISOString()} pc-monitor failed to start: ${String(e?.message || e).slice(0, 300)}\n`;
    process.stderr.write(line);
    try { ensureDirs(); appendFileSync(path.join(paths().base, 'server-errors.log'), line); } catch {}
    process.exit(1);
  });
}
