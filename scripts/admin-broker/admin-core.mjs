// Admin helper (Josh, 12 Dec 2026: "let agents run admin commands and just ask permission in the chat").
//
// Agents cannot get past Windows UAC safely, so Josh installs one elevated scheduled task once
// (install-admin-broker.ps1). After that:
//   1. An agent files a request:   node scripts/admin-broker/admin.mjs request "<PowerShell command>" --reason "why"
//      The command is checked first: no encoded/hidden commands, no download-and-run, and the vital hardstops
//      (push to main, force-push, protected deletes, secret printing, signing keys, ESTOP) still apply.
//   2. The agent Josh is talking to shows him the exact command in that same chat and asks once (Josh, 12 Dec 2026:
//      "No Telegram approvals"; approval comes from whatever agent he is talking to). Two ways his yes reaches the broker:
//      a. Relayed (no Telegram): the agent records his exact words, the chat, the time and a message reference with
//         `admin.mjs relay-approve`. The broker accepts it only when Josh has switched relayed approvals on at install
//         (relay-approvals.enabled in the admin-only install folder), the words name the request id and say yes, and the
//         words are under 15 minutes old. Residual risk Josh accepts by switching it on: nothing on the PC can check the
//         words against the real chat, so an agent that invented them could approve its own request.
//      b. Signed (only when Josh is already chatting with Hermes in Telegram, never a separate required step):
//         /admin yes <id> in his Hermes DM (plugins/hermes/admin-approve) signs {id, sha256(command), expiry} with
//         admin-approval.key, a file agents are refused (hardstops PROD_KEY_BLOCKED).
//   3. The elevated task (run-approved, every minute) runs each request whose signature verifies, whose command
//      hash still matches, that has not expired, and that has not run before (single use). Output goes to
//      results/<id>.json and every decision to admin-broker.log.jsonl.
import { createHash, createHmac, randomBytes, timingSafeEqual } from 'node:crypto';
import { appendFileSync, existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync, openSync, closeSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { evaluateHardstops } from '../../hardstops.mjs';

export const APPROVAL_TTL_MS = 15 * 60_000;
export const MAX_COMMAND_CHARS = 1500; // fits whole in one Telegram message, so Josh always sees the full command
export const AGENT_ENV_MARKERS = ['CLAUDECODE', 'CODEX_CI', 'CODEX_SANDBOX', 'ANTIGRAVITY_AGENT', 'HERMES_AGENT',
  'OPENCLAW_AGENT', 'PAPERCLIP_RUN_ID', 'PAPERCLIP_WORKER_LEASE_ID'];

// The installed copy sits in admin-only C:\ProgramData\AgentAdminBroker\scripts\admin-broker (install-admin-broker.ps1).
// There the elevated task takes its state folder and key from where this file sits, never from environment variables:
// user-level ProgramData / LOCALAPPDATA / SHARED_GUARD_TEST overrides could otherwise point it at an agent-made key or
// used\ folder (#313 review). Test overrides work only in the repo copy.
export const INSTALL_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
export const RUNNING_INSTALLED = path.basename(INSTALL_ROOT).toLowerCase() === 'agentadminbroker';
const testMode = env => !RUNNING_INSTALLED && String(env.SHARED_GUARD_TEST ?? '').trim() === '1';
// State lives under ProgramData, in a folder only Administrators/SYSTEM may change; Josh's account may only add files to
// requests\, approvals\ and denials\ (and cannot delete denials). used\ and results\ are admin-only (install-admin-broker.ps1).
export function brokerDir(env = process.env) {
  if (testMode(env) && env.HERMES_ADMIN_BROKER_DIR) return env.HERMES_ADMIN_BROKER_DIR;
  if (RUNNING_INSTALLED) return path.join(INSTALL_ROOT, 'state');
  // Repo copy (agents filing requests, the /admin plugin): unprivileged, so a moved folder only hides its own files.
  return path.join(env.ProgramData || env.PROGRAMDATA || 'C:\\ProgramData', 'AgentAdminBroker', 'state');
}
// The broker's own copy of the key: next to the installed code, readable only by Administrators and SYSTEM. The /admin
// plugin signs with Josh's copy in %LOCALAPPDATA%\hermes\secrets (same key); the hardstops refuse both to agents.
export function adminKeyFile(env = process.env) {
  return (testMode(env) && env.HERMES_ADMIN_KEY_FILE) || path.join(INSTALL_ROOT, 'admin-approval.key');
}
// Relayed approvals are off until Josh installs with -AllowRelayedApprovals, which writes this marker into the admin-only
// install folder (an unelevated process cannot create or remove it). The broker reads only the installed marker.
export const RELAY_FLAG_FILE = 'relay-approvals.enabled';
export function relayEnabled(env = process.env) {
  if (testMode(env)) return String(env.HERMES_ADMIN_RELAY_ENABLED ?? '').trim() === '1';
  if (RUNNING_INSTALLED) return existsSync(path.join(INSTALL_ROOT, RELAY_FLAG_FILE));
  // Repo copy: a hint for the agent's message only; the broker makes the real decision.
  return existsSync(path.join(env.ProgramData || env.PROGRAMDATA || 'C:\\ProgramData', 'AgentAdminBroker', RELAY_FLAG_FILE));
}
export function readAdminKey(env = process.env) {
  if (!RUNNING_INSTALLED && !testMode(env)) return null; // only the installed copy (or a test) ever reads a key
  try { return readFileSync(adminKeyFile(env), 'utf8').trim() || null; } catch { return null; }
}
// Variables that make node (before admin.mjs runs) or powershell.exe (.NET) load extra code. run-broker.cmd clears the
// node ones before node starts; elevatedStartupProblem re-checks, and the approved command gets cleanChildEnv (#313 review).
const NODE_LOADER_ENV_RE = /^(?:NODE_(?!ENV$)|OPENSSL_)/i;
const CHILD_LOADER_ENV_RE = /^(?:NODE_|OPENSSL_|COR_|CORECLR_|COMPLUS_|DOTNET_)/i;
export function elevatedStartupProblem({ env = process.env, execArgv = process.execArgv } = {}) {
  if (!RUNNING_INSTALLED) return 'run-approved only runs from the installed copy in C:\\ProgramData\\AgentAdminBroker';
  if (execArgv.length) return 'node was started with extra options';
  const bad = Object.keys(env).filter(k => NODE_LOADER_ENV_RE.test(k));
  return bad.length ? `loader variables reached the elevated task: ${bad.join(', ')}` : '';
}
export function cleanChildEnv(env = process.env) {
  return Object.fromEntries(Object.entries(env).filter(([k]) => !CHILD_LOADER_ENV_RE.test(k)));
}
export function isAgentEnv(env = process.env) {
  return AGENT_ENV_MARKERS.some(k => env[k]);
}
const dirs = env => {
  const base = brokerDir(env);
  const d = { base, requests: path.join(base, 'requests'), approvals: path.join(base, 'approvals'),
    denials: path.join(base, 'denials'), used: path.join(base, 'used'), results: path.join(base, 'results'),
    log: path.join(base, 'results', 'admin-broker.log.jsonl') };
  for (const k of ['requests', 'approvals', 'denials', 'used', 'results']) {
    try { mkdirSync(d[k], { recursive: true }); } catch {}
  }
  return d;
};
const ID_RE = /^[a-f0-9]{8}$/;
export const sha256 = s => createHash('sha256').update(String(s), 'utf8').digest('hex');
const sign = (key, id, hash, expires) => createHmac('sha256', key).update(`admin.v1\n${id}\n${hash}\n${expires}`).digest('hex');
function log(d, entry) {
  // The log sits in results\ (admin-only); entries from Josh's account (request, approve, deny) go to its own file.
  try { appendFileSync(d.log, JSON.stringify({ ts: new Date().toISOString(), ...entry }) + '\n'); return; } catch {}
  try { appendFileSync(path.join(d.requests, 'user-events.log.jsonl'), JSON.stringify({ ts: new Date().toISOString(), ...entry }) + '\n'); } catch {}
}

// Patterns that hide what will run, or fetch code and run it. Refused outright: Josh must be able to read the command.
const HIDDEN_RE = [
  /(?:^|\s)-(?:e|ec|en|enc|enco|encod|encode|encoded|encodedc|encodedcommand)(?:\s|$|:)/i,
  /FromBase64String|\[Convert\]::FromBase64|-EncodedArguments/i,
  /\b(?:iex|Invoke-Expression)\b/i,
  /\b(?:DownloadString|DownloadFile|Invoke-WebRequest|iwr|Invoke-RestMethod|irm|curl|wget|Start-BitsTransfer)\b[\s\S]*\|\s*(?:iex|Invoke-Expression|powershell|pwsh|sh|bash|cmd)\b/i,
  /[\u0000\u200b-\u200f\u2028\u2029\u202a-\u202e\u2060-\u2064\ufeff]/,
];
const LANE2_RE = /guard-tripwire|tripwire|hardstops|shared-guard|protect-ward-flow|supermemory_hook|onepassword-redact|mail-guard|memory-guard|browser-secret-guard|gateway-guard|hooks\.json|settings(?:\.local)?\.json|config\.toml|hooks-src|[\\/]\.(?:claude|codex|gemini|grok)[\\/]|AgentAdminBroker|admin-approval|prod-approval|ESTOP|stop-all-agents|Set-Acl|icacls|takeown|Unregister-ScheduledTask|Register-ScheduledTask|schtasks/i;
export function checkCommand(command, opts = {}) {
  const cmd = String(command ?? '');
  if (!cmd.trim()) return { ok: false, reason: 'empty command' };
  if (cmd.length > MAX_COMMAND_CHARS) return { ok: false, reason: `command longer than ${MAX_COMMAND_CHARS} characters` };
  if (HIDDEN_RE.some(re => re.test(cmd))) return { ok: false, reason: 'hidden, encoded or download-and-run commands are refused; send the plain command' };
  // Lane 2 (guards, hooks, tripwire accept, this helper itself) needs Josh's exact words in the acting chat, never an
  // /admin tap, so those commands are refused here and go through the normal guarded route.
  if (LANE2_RE.test(cmd)) return { ok: false, reason: 'guard, hook, tripwire or admin-helper changes are refused here; they need Josh\'s exact words through the normal guarded route' };
  const hs = evaluateHardstops({ toolName: 'PowerShell', command: cmd }, opts.hardstopOpts ?? {});
  if (!hs.allowed) return { ok: false, reason: `${hs.code}: ${hs.reason}` };
  return { ok: true };
}

export function createRequest(command, { reason = '', by = '', env = process.env, now = Date.now() } = {}) {
  const check = checkCommand(command);
  if (!check.ok) return { ok: false, reason: check.reason };
  const d = dirs(env);
  const id = randomBytes(4).toString('hex');
  const rec = { id, command: String(command), sha256: sha256(command), reason: String(reason).slice(0, 300),
    by: String(by || 'agent').slice(0, 80), created: new Date(now).toISOString() };
  writeFileSync(path.join(d.requests, `${id}.json`), JSON.stringify(rec, null, 2), { flag: 'wx' });
  log(d, { event: 'request', id, by: rec.by, sha256: rec.sha256 });
  return { ok: true, id, request: rec };
}

export function readRequest(id, env = process.env) {
  if (!ID_RE.test(String(id))) return null;
  try { return JSON.parse(readFileSync(path.join(dirs(env).requests, `${id}.json`), 'utf8')); } catch { return null; }
}

export function listPending(env = process.env) {
  const d = dirs(env);
  return readdirSync(d.requests).filter(f => f.endsWith('.json')).map(f => f.slice(0, -5))
    .filter(id => ID_RE.test(id) && !existsSync(path.join(d.used, id)) && !existsSync(path.join(d.denials, id)))
    .map(id => readRequest(id, env)).filter(Boolean);
}

// Called only by the Hermes /admin plugin, with the key read from admin-approval.key.
export function approve(id, key, { env = process.env, now = Date.now(), ttlMs = APPROVAL_TTL_MS } = {}) {
  if (!key) return { ok: false, reason: 'admin helper is not set up: the approval key file is missing' };
  const req = readRequest(id, env);
  if (!req) return { ok: false, reason: `no request ${id}` };
  const d = dirs(env);
  if (existsSync(path.join(d.used, req.id)) || existsSync(path.join(d.denials, req.id))) return { ok: false, reason: `request ${id} already ran or was refused` };
  if (sha256(req.command) !== req.sha256) return { ok: false, reason: 'request file was altered' };
  const expires = now + Math.min(ttlMs, APPROVAL_TTL_MS);
  const rec = { id: req.id, sha256: req.sha256, expires, sig: sign(key, req.id, req.sha256, expires) };
  writeFileSync(path.join(d.approvals, `${req.id}.json`), JSON.stringify(rec));
  log(d, { event: 'approve', id: req.id, expires: new Date(expires).toISOString() });
  return { ok: true, request: req, expires };
}

// A relayed yes: Josh's exact words from the chat he is using, passed on by the agent he is talking to.
const YES_RE = /\b(?:yes|yep|yeah|approved?|go ahead|run it|do it|ok(?:ay)?)\b/i;
const NO_RE = /\b(?:no|nope|not|don'?t|do not|deny|denied|refuse|stop|hold|wait|cancel)\b/i;
const SAID_AT_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,3})?)?\+08:00$/;
const field = (v, max) => { const s = String(v ?? '').trim(); return s && s.length <= max && !/[\u0000-\u001f]/.test(s) ? s : ''; };
export function checkRelay(rel, req, now = Date.now()) {
  if (!req) return 'no such request';
  const words = field(rel?.words, 500);
  if (!words) return 'Josh\'s exact words are missing or longer than 500 characters';
  if (!new RegExp(`\\b${req.id}\\b`, 'i').test(words)) return `Josh's words must name the request id ${req.id}, so a yes to one command never approves another`;
  if (NO_RE.test(words)) return 'Josh\'s words contain a no, stop or wait; nothing was approved';
  if (!YES_RE.test(words)) return 'Josh\'s words do not say yes';
  if (/\d{6,}/.test(words.replace(req.id, ''))) return 'the words hold a long number; relay only Josh\'s approval sentence (no IDs, patient numbers or codes)';
  for (const [k, max] of [['said_in', 120], ['source', 200], ['relayed_by', 80]]) if (!field(rel?.[k], max)) return `${k} is missing`;
  const saidAt = String(rel?.said_at ?? '');
  if (!SAID_AT_RE.test(saidAt)) return 'said_at must be the time Josh spoke, Perth time with +08:00, e.g. 2026-12-12T20:05:00+08:00';
  const t = Date.parse(saidAt);
  if (!Number.isFinite(t)) return 'said_at is not a valid time';
  if (t > now + 60_000) return 'said_at is in the future';
  if (t < Date.parse(req.created) - 5_000) return 'Josh\'s words predate the request, so they cannot be his yes to this command';
  if (now - t > APPROVAL_TTL_MS) return 'Josh\'s yes is more than 15 minutes old; ask him again';
  return '';
}

// Called by the agent Josh is talking to, after he says yes in that chat. Writes an unsigned, relayed approval.
export function relayApprove(id, { words, saidIn, saidAt, source, by, env = process.env, now = Date.now() } = {}) {
  const req = readRequest(id, env);
  if (!req) return { ok: false, reason: `no request ${id}` };
  const d = dirs(env);
  if (existsSync(path.join(d.used, req.id)) || existsSync(path.join(d.denials, req.id))) return { ok: false, reason: `request ${id} already ran or was refused` };
  if (sha256(req.command) !== req.sha256) return { ok: false, reason: 'request file was altered' };
  const rel = { words, said_in: saidIn, said_at: saidAt, source, relayed_by: by };
  const bad = checkRelay(rel, req, now);
  if (bad) return { ok: false, reason: bad };
  const rec = { id: req.id, sha256: req.sha256, kind: 'relayed', words: String(words).trim(), said_in: String(saidIn).trim(),
    said_at: saidAt, source: String(source).trim(), relayed_by: String(by).trim(), expires: Date.parse(saidAt) + APPROVAL_TTL_MS };
  writeFileSync(path.join(d.approvals, `${req.id}.json`), JSON.stringify(rec));
  log(d, { event: 'relay_approve', id: req.id, said_in: rec.said_in, relayed_by: rec.relayed_by, words_sha256: sha256(rec.words) });
  return { ok: true, request: req, expires: rec.expires, enabled: relayEnabled(env) };
}

export function deny(id, { env = process.env } = {}) {
  const req = readRequest(id, env);
  if (!req) return { ok: false, reason: `no request ${id}` };
  const d = dirs(env);
  // Josh's account cannot write used\ (admin-only), so a denial goes to denials\, which it may add to but not delete
  // from; the broker checks it before running anything. A denial that cannot be written is reported, never assumed.
  const marker = path.join(d.denials, req.id);
  try { closeSync(openSync(marker, 'wx')); } catch (e) {
    if (!existsSync(marker)) return { ok: false, reason: `could not record the refusal (${e?.code ?? 'error'}); nothing was refused` };
  }
  log(d, { event: 'deny', id: req.id });
  return { ok: true };
}

function verify(approval, req, key, now, env) {
  if (!approval || !req || approval.id !== req.id) return 'approval does not match a request';
  if (typeof approval.expires !== 'number' || approval.expires < now) return 'approval expired';
  if (sha256(req.command) !== req.sha256 || approval.sha256 !== req.sha256) return 'command changed after approval';
  if (approval.kind === 'relayed') {
    if (!relayEnabled(env)) return 'relayed approvals are switched off (install with -AllowRelayedApprovals to allow them)';
    if (approval.expires !== Date.parse(approval.said_at) + APPROVAL_TTL_MS) return 'approval expired';
    return checkRelay(approval, req, now);
  }
  const want = Buffer.from(sign(key, req.id, req.sha256, approval.expires), 'hex');
  const got = Buffer.from(String(approval.sig ?? ''), 'hex');
  if (got.length !== want.length || !timingSafeEqual(got, want)) return 'bad signature';
  return '';
}

// Runs in the elevated scheduled task. exec(command) -> { code, stdout, stderr }.
export function runApproved({ key, exec, env = process.env, now = Date.now(), hardstopOpts } = {}) {
  const d = dirs(env);
  const out = [];
  if (!key) { log(d, { event: 'broker_no_key' }); return out; }
  for (const f of readdirSync(d.approvals).filter(n => n.endsWith('.json'))) {
    const id = f.slice(0, -5);
    if (!ID_RE.test(id) || existsSync(path.join(d.used, id))) continue;
    if (existsSync(path.join(d.denials, id))) {
      try { closeSync(openSync(path.join(d.used, id), 'wx')); } catch {}
      log(d, { event: 'refuse', id, reason: 'denied by Josh' });
      out.push({ id, ran: false, reason: 'denied by Josh' });
      continue;
    }
    let approval = null;
    try { approval = JSON.parse(readFileSync(path.join(d.approvals, f), 'utf8')); } catch {}
    const req = readRequest(id, env);
    const bad = verify(approval, req, key, now, env);
    if (bad) { log(d, { event: 'refuse', id, reason: bad }); out.push({ id, ran: false, reason: bad }); continue; }
    if (out.some(o => o.ran)) continue; // one command per broker run, so a long command never meets the task time limit
    // Single use: claim the id before running; a second broker run cannot claim it again.
    try { closeSync(openSync(path.join(d.used, id), 'wx')); } catch { continue; }
    const recheck = checkCommand(req.command, { hardstopOpts });
    if (!recheck.ok) {
      log(d, { event: 'refuse', id, reason: recheck.reason });
      writeFileSync(path.join(d.results, `${id}.json`), JSON.stringify({ id, ran: false, reason: recheck.reason }));
      out.push({ id, ran: false, reason: recheck.reason });
      continue;
    }
    let r;
    try { r = exec(req.command); } catch (e) { r = { code: -1, stdout: '', stderr: String(e?.message ?? e) }; }
    const result = { id, ran: true, code: r.code, stdout: String(r.stdout ?? '').slice(0, 20_000),
      stderr: String(r.stderr ?? '').slice(0, 20_000), finished: new Date().toISOString() };
    writeFileSync(path.join(d.results, `${id}.json`), JSON.stringify(result, null, 2));
    log(d, { event: 'run', id, code: r.code, sha256: req.sha256, approval: approval.kind === 'relayed' ? 'relayed' : 'signed',
      ...(approval.kind === 'relayed' ? { said_in: approval.said_in, relayed_by: approval.relayed_by, words_sha256: sha256(approval.words) } : {}) });
    out.push(result);
  }
  return out;
}

export function readResult(id, env = process.env) {
  if (!ID_RE.test(String(id))) return null;
  try { return JSON.parse(readFileSync(path.join(dirs(env).results, `${id}.json`), 'utf8')); } catch { return null; }
}

export function requestState(id, env = process.env) {
  const req = readRequest(id, env);
  if (!req) return null;
  const d = dirs(env);
  const result = readResult(id, env);
  if (result) return { state: result.ran ? 'ran' : 'refused', result };
  if (existsSync(path.join(d.denials, id))) return { state: 'denied by Josh' };
  if (existsSync(path.join(d.approvals, `${id}.json`))) return { state: 'approved, runs within a minute while Josh is logged on' };
  return { state: `waiting for Josh's yes in the chat he is using; relay his exact words with admin.mjs relay-approve ${id}` };
}
