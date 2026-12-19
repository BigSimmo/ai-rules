// Admin helper (Josh, 12 Dec 2026: "let agents run admin commands and just ask permission in the chat").
//
// Agents cannot get past Windows UAC safely, so Josh installs one elevated scheduled task once
// (install-admin-broker.ps1). After that:
//   1. An agent files a request:   node scripts/admin-broker/admin.mjs request "<PowerShell command>" --reason "why"
//      The command is checked first: no encoded/hidden commands, no download-and-run, and the vital hardstops
//      (push to main, force-push, protected deletes, secret printing, signing keys, ESTOP) still apply.
//   Josh, 19 Dec 2026 (guard strip: "remove all the friction such as having to click yes on ... my PC"): auto mode is
//   now the default, so a request that passes those checks and is not on the core hold list runs within a minute with
//   no chat step; the agent's own request is its approval. Step 2 below applies only to held (core) commands.
//   2. The agent asks Josh in the chat he is using, showing the exact command (from `request` or `show`, which also
//      print the request's sha256). On his yes it records his words and that hash:
//        node scripts/admin-broker/admin.mjs approve-in-chat <id> --sha256 <hash> --quote "<his words>" --where "<chat, time>"
//      (Josh, 12 Dec 2026: no Telegram confirmations for any agent. 13 Dec 2026: his Claude chat is the one approval
//      route; the Telegram /admin plugin is retired.) A signed approval is still checked against admin-approval.key,
//      a file agents are refused (hardstops PROD_KEY_BLOCKED), but nothing ships that makes one any more.
//      Chat approvals rest on the agent relaying Josh's yes honestly, the same as every other chat approval.
//   3. The elevated task (run-approved, every minute) runs each request whose approval verifies, whose request file
//      still hashes to the sha256 recorded at approval, that has not expired, and that has not run before (single
//      use). Output goes to results/<id>.json and every decision to admin-broker.log.jsonl.
// Request binding (#381 review, 14 Dec 2026): folder rights cannot stop a request swap, because a file made elsewhere
// as Josh and moved, renamed or hard-linked into requests\ keeps Josh's full control, and a creator can keep writing
// through an open handle. So every approval records the sha256 of the request file's exact bytes as shown, and the
// broker re-reads the file, re-hashes it and refuses (logged) if it differs or the approval carries no hash. The
// create-only ACL on requests\ only raises the bar; the hash is what makes the approved request the one that runs.
import { createHash, createHmac, randomBytes, timingSafeEqual } from 'node:crypto';
import { appendFileSync, existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync, openSync, closeSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { evaluateHardstops } from '../../hardstops.mjs';

export const APPROVAL_TTL_MS = 15 * 60_000;
// Short enough that Josh always sees the whole command in one message. Since 19 Dec 2026 it applies only to commands
// Josh is asked about (approve-in-chat); auto-approved commands have no length limit.
export const MAX_COMMAND_CHARS = 1500;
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
// The broker's own copy of the key: next to the installed code, readable only by Administrators and SYSTEM. It is the
// only copy: the installer deletes the user-readable one the retired /admin plugin used (14 Dec 2026, #313 post-merge
// review), and the hardstops refuse the name to agents.
export function adminKeyFile(env = process.env) {
  return (testMode(env) && env.HERMES_ADMIN_KEY_FILE) || path.join(INSTALL_ROOT, 'admin-approval.key');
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
// The request hash: sha256 of the request file's exact bytes (no re-serialising), used by show, every approval and the
// broker alike.
export const sha256Bytes = buf => createHash('sha256').update(buf).digest('hex');
const HEX64_RE = /^[a-f0-9]{64}$/;
// v2 binds the request file's hash too; a v1 signature (command hash only) no longer verifies.
const sign = (key, id, hash, requestSha256, expires) => createHmac('sha256', key)
  .update(`admin.v2\n${id}\n${hash}\n${requestSha256}\n${expires}`).digest('hex');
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
// Josh, 19 Dec 2026 (guard strip): guard, hook, tripwire, settings and scheduled-task commands are no longer refused
// here (guard changes go via PR and deploy). Still refused, because elevation would let them undo a core line: the
// ESTOP and its state files, this helper's own install and state (AgentAdminBroker, so it cannot widen itself), and the
// admin/prod approval keys (secrets).
const CORE_RE = /AgentAdminBroker|admin-approval|prod-approval|paperclip-read\.token|\bESTOP\b|stop-all-agents/i;
export function checkCommand(command, opts = {}) {
  const cmd = String(command ?? '');
  if (!cmd.trim()) return { ok: false, reason: 'empty command' };
  if (HIDDEN_RE.some(re => re.test(cmd))) return { ok: false, reason: 'hidden, encoded or download-and-run commands are refused; send the plain command' };
  if (CORE_RE.test(cmd)) return { ok: false, reason: 'ESTOP, admin-helper and approval-key changes are refused here (core); ESTOP is released only by Josh' };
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
  const bytes = Buffer.from(JSON.stringify(rec, null, 2), 'utf8');
  writeFileSync(path.join(d.requests, `${id}.json`), bytes, { flag: 'wx' });
  const requestSha256 = sha256Bytes(bytes);
  log(d, { event: 'request', id, by: rec.by, sha256: rec.sha256, request_sha256: requestSha256 });
  return { ok: true, id, request: rec, requestSha256 };
}

// One read of the request file: the record and the sha256 of the very bytes it was parsed from, so what is shown,
// approved or run is always what was hashed.
export function readRequestFile(id, env = process.env) {
  if (!ID_RE.test(String(id))) return null;
  let buf;
  try { buf = readFileSync(path.join(dirs(env).requests, `${id}.json`)); } catch { return null; }
  let req;
  try { req = JSON.parse(buf.toString('utf8')); } catch { return null; }
  if (!req || typeof req !== 'object' || req.id !== String(id)) return null;
  return { req, requestSha256: sha256Bytes(buf) };
}
export function readRequest(id, env = process.env) {
  return readRequestFile(id, env)?.req ?? null;
}
// The hash an approver passes (--sha256) must be the full 64 hex characters `request`/`show` printed, and must match
// the file now; otherwise the request changed after Josh was shown it.
function hashProblem(given, current) {
  const h = String(given ?? '').trim().toLowerCase();
  if (!HEX64_RE.test(h)) return "give the request's sha256 exactly as admin.mjs show printed it, with --sha256";
  if (h !== current) return 'request file changed since it was shown (sha256 does not match); show it to Josh again';
  return '';
}

export function listPending(env = process.env) {
  const d = dirs(env);
  return readdirSync(d.requests).filter(f => f.endsWith('.json')).map(f => f.slice(0, -5))
    .filter(id => ID_RE.test(id) && !existsSync(path.join(d.used, id)) && !existsSync(path.join(d.denials, id)))
    .map(id => readRequestFile(id, env)).filter(Boolean).map(({ req, requestSha256 }) => ({ ...req, request_sha256: requestSha256 }));
}

// Signed approval (formerly the Hermes /admin plugin), with the key from ADMIN_APPROVAL_KEY. The signature covers the
// request file's sha256 as shown (requestSha256, from admin.mjs show).
export function approve(id, key, { requestSha256 = '', env = process.env, now = Date.now(), ttlMs = APPROVAL_TTL_MS } = {}) {
  if (!key) return { ok: false, reason: 'admin helper is not set up: the approval key file is missing' };
  const file = readRequestFile(id, env);
  if (!file) return { ok: false, reason: `no request ${id}` };
  const { req } = file;
  const d = dirs(env);
  if (existsSync(path.join(d.used, req.id)) || existsSync(path.join(d.denials, req.id))) return { ok: false, reason: `request ${id} already ran or was refused` };
  if (sha256(req.command) !== req.sha256) return { ok: false, reason: 'request file was altered' };
  const bad = hashProblem(requestSha256, file.requestSha256);
  if (bad) { log(d, { event: 'approve_refused', id: req.id, reason: bad }); return { ok: false, reason: bad }; }
  const expires = now + Math.min(ttlMs, APPROVAL_TTL_MS);
  const rec = { id: req.id, sha256: req.sha256, request_sha256: file.requestSha256, expires,
    sig: sign(key, req.id, req.sha256, file.requestSha256, expires) };
  writeFileSync(path.join(d.approvals, `${req.id}.json`), JSON.stringify(rec));
  log(d, { event: 'approve', id: req.id, expires: new Date(expires).toISOString() });
  return { ok: true, request: req, expires };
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

// Josh, 12 Dec 2026: "ensure I don't have to keep sending messages to Hermes' telegram to confirm ... For any agent".
// The agent Josh is talking to asks him in that chat, shows the exact command, and on his yes records his words here.
// The Telegram /admin plugin is retired (Josh, 13 Dec 2026: one approval route, his Claude chat). The broker accepts chat approvals only while the installer's
// admin-only marker C:\ProgramData\AgentAdminBroker\chat-approvals.on exists (install-admin-broker.ps1 -NoChatApprovals
// leaves it out). checkCommand (hidden-command, guard-file and vital hardstop refusals) and ESTOP still apply.
export const CHAT_APPROVALS_MARKER = 'chat-approvals.on';
export function chatApprovalsEnabled(env = process.env) {
  if (testMode(env)) return String(env.ADMIN_CHAT_APPROVALS ?? '') === '1';
  return existsSync(path.join(INSTALL_ROOT, CHAT_APPROVALS_MARKER));
}

export function approveInChat(id, { requestSha256 = '', quote = '', where = '', by = '', env = process.env, now = Date.now(), ttlMs = APPROVAL_TTL_MS } = {}) {
  const words = String(quote).trim();
  const place = String(where).trim();
  if (words.length < 2) return { ok: false, reason: "give Josh's exact words of approval with --quote" };
  if (!place) return { ok: false, reason: 'say where and when Josh approved with --where (chat and time)' };
  const file = readRequestFile(id, env);
  if (!file) return { ok: false, reason: `no request ${id}` };
  const { req } = file;
  const d = dirs(env);
  if (existsSync(path.join(d.used, req.id)) || existsSync(path.join(d.denials, req.id))) return { ok: false, reason: `request ${id} already ran or was refused` };
  if (sha256(req.command) !== req.sha256) return { ok: false, reason: 'request file was altered' };
  const bad = hashProblem(requestSha256, file.requestSha256);
  if (bad) { log(d, { event: 'approve_refused', id: req.id, reason: bad }); return { ok: false, reason: bad }; }
  const check = checkCommand(req.command);
  if (!check.ok) return { ok: false, reason: check.reason };
  if (req.command.length > MAX_COMMAND_CHARS) return { ok: false, reason: `command longer than ${MAX_COMMAND_CHARS} characters, too long to show Josh in one message` };
  const expires = now + Math.min(ttlMs, APPROVAL_TTL_MS);
  const rec = { id: req.id, sha256: req.sha256, request_sha256: file.requestSha256, expires, kind: 'chat', quote: words.slice(0, 500), where: place.slice(0, 200),
    by: String(by || 'agent').slice(0, 80), approved: new Date(now).toISOString() };
  writeFileSync(path.join(d.approvals, `${req.id}.json`), JSON.stringify(rec, null, 2));
  log(d, { event: 'approve_chat', id: req.id, by: rec.by, expires: new Date(expires).toISOString() });
  return { ok: true, request: req, expires };
}

// Held commands: Josh's approval verified by the broker itself (F230; Josh, 19 Dec 2026 14:03 AWST card "Yes, build it
// as a PR"). Every agent runs as Josh's Windows account, so an approval file it writes, or a quote it types, proves
// nothing: the asking agent could write its own yes. For the held list (Defender, firewall, accounts, remote access,
// Tailscale, disks/boot) a chat quote is no longer enough. The chat Josh said yes in writes a [JOSH-APPROVAL v1]
// comment on the Paperclip task through the Paperclip MCP, which authors it as Josh's own Paperclip user (agent keys
// author as agents and cannot fake that). The agent then files approve-paperclip with the issue and comment ids, and
// the elevated broker fetches that comment from Paperclip ITSELF with its own admin-only read token
// (paperclip-read.token next to the installed code) and checks: written by Josh's user and no agent, names this
// request (plan ADMIN-<id>) and its request_sha256, holds his words, and is under 30 minutes old. Same block format as
// hermes-pc-control/owner_approval.py. Limit (accepted, as for every chat approval): any client signed in to
// Paperclip as Josh could write the comment. Ordinary (non-held) commands still run in auto mode with no step.
export const PAPERCLIP_MARKER = '[JOSH-APPROVAL v1]';
export const PAPERCLIP_OWNER_USER_IDS = ['Bz13YzVIwy32v5jwK1R7dI8jqDj3b06q']; // Paperclip user "Joshua Simpson"
export const PAPERCLIP_API_URL = 'https://paperclip-mcp.joshsimpson.me/api';
export const PAPERCLIP_TTL_MS = 30 * 60_000;
const PAPERCLIP_CLOCK_SKEW_MS = 5 * 60_000;
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const PC_FIELD_RE = /^(plan|bundle_sha256|scope|words|said_in|said_at)\s*:\s*(.*)$/i;
export function paperclipTokenFile(env = process.env) {
  return (testMode(env) && env.HERMES_ADMIN_PAPERCLIP_TOKEN_FILE) || path.join(INSTALL_ROOT, 'paperclip-read.token');
}
export function readPaperclipToken(env = process.env) {
  if (!RUNNING_INSTALLED && !testMode(env)) return null; // only the installed (elevated) copy reads it
  try { return readFileSync(paperclipTokenFile(env), 'utf8').trim() || null; } catch { return null; }
}
// The text the chat writes on the Paperclip task, for the agent to hand to the chat (or write itself from that chat).
export function paperclipApprovalBlock(req, requestSha256, { words = '<Josh\'s exact words>', saidIn = '<this chat>', saidAt = new Date().toISOString() } = {}) {
  return [PAPERCLIP_MARKER, `plan: ADMIN-${req.id}`, `bundle_sha256: ${requestSha256}`, `scope: run admin command ${req.id} once`,
    `words: "${words}"`, `said_in: ${saidIn}`, `said_at: ${saidAt}`].join('\n');
}
function parsePaperclipBlock(body) {
  const text = String(body ?? '');
  if (text.split(PAPERCLIP_MARKER).length !== 2) return { error: 'comment must hold exactly one approval block' };
  const f = {};
  for (const line of text.split(PAPERCLIP_MARKER)[1].split(/\r?\n/)) {
    const m = PC_FIELD_RE.exec(line.trim());
    if (!m) continue;
    const k = m[1].toLowerCase();
    if (k in f) return { error: `field repeated: ${k}` };
    let v = m[2].trim();
    if (k === 'words') v = v.replace(/^["'\u201c](.*)["'\u201d]$/s, '$1').trim();
    f[k] = v;
  }
  const missing = ['plan', 'bundle_sha256', 'scope', 'words', 'said_in', 'said_at'].filter(k => !f[k]);
  return missing.length ? { error: `missing fields: ${missing.join(', ')}` } : { fields: f };
}
const parseTime = v => { const s = String(v ?? '').trim(); if (!/(?:Z|[+-]\d\d:?\d\d)$/i.test(s)) return NaN; return Date.parse(s); };
// '' when the comment is Josh's approval of exactly this request; otherwise the reason.
export function paperclipApprovalProblem(comment, { approval, req, requestSha256, now = Date.now() } = {}) {
  if (!comment || typeof comment !== 'object') return 'could not fetch the approval comment from Paperclip';
  if (String(comment.id ?? '') !== approval.comment_id) return 'Paperclip returned a different comment';
  if (String(comment.issueId ?? '') !== approval.issue_id) return 'approval comment is not on the named Paperclip issue';
  if (comment.authorAgentId) return 'approval comment was written by an agent key; only Josh\'s own Paperclip account counts';
  if (!PAPERCLIP_OWNER_USER_IDS.includes(String(comment.authorUserId ?? ''))) return 'approval comment was not written by Josh\'s Paperclip account';
  const { fields, error } = parsePaperclipBlock(comment.body);
  if (error) return error;
  if (fields.plan !== `ADMIN-${req.id}`) return 'approval comment is for a different admin request';
  if (fields.bundle_sha256.toLowerCase() !== requestSha256) return 'approval comment names a different request_sha256';
  if (/\b(?:release|clear|lift)\b.{0,20}\bestop\b|\bestop\b.{0,20}\b(?:release|clear|lift)\b/i.test(`${fields.scope} ${fields.words}`)) return 'an ESTOP release is Josh-only and cannot be relayed';
  const created = parseTime(comment.createdAt);
  const saidAt = parseTime(fields.said_at);
  if (Number.isNaN(created) || Number.isNaN(saidAt)) return 'approval times are missing or have no timezone';
  if (saidAt > created + PAPERCLIP_CLOCK_SKEW_MS || created > now + PAPERCLIP_CLOCK_SKEW_MS) return 'approval times are in the future';
  if (now - created > PAPERCLIP_TTL_MS || now - saidAt > PAPERCLIP_TTL_MS) return 'approval comment is older than 30 minutes';
  return '';
}
export function approveViaPaperclip(id, { requestSha256 = '', issueId = '', commentId = '', by = '', env = process.env, now = Date.now() } = {}) {
  if (!UUID_RE.test(String(issueId)) || !UUID_RE.test(String(commentId))) return { ok: false, reason: 'give the Paperclip --issue and --comment ids (UUIDs) of Josh\'s approval comment' };
  const file = readRequestFile(id, env);
  if (!file) return { ok: false, reason: `no request ${id}` };
  const { req } = file;
  const d = dirs(env);
  if (existsSync(path.join(d.used, req.id)) || existsSync(path.join(d.denials, req.id))) return { ok: false, reason: `request ${id} already ran or was refused` };
  if (sha256(req.command) !== req.sha256) return { ok: false, reason: 'request file was altered' };
  const bad = hashProblem(requestSha256, file.requestSha256);
  if (bad) { log(d, { event: 'approve_refused', id: req.id, reason: bad }); return { ok: false, reason: bad }; }
  const check = checkCommand(req.command);
  if (!check.ok) return { ok: false, reason: check.reason };
  const expires = now + PAPERCLIP_TTL_MS;
  const rec = { id: req.id, sha256: req.sha256, request_sha256: file.requestSha256, expires, kind: 'paperclip',
    issue_id: String(issueId).toLowerCase(), comment_id: String(commentId).toLowerCase(), by: String(by || 'agent').slice(0, 80), approved: new Date(now).toISOString() };
  writeFileSync(path.join(d.approvals, `${req.id}.json`), JSON.stringify(rec, null, 2));
  log(d, { event: 'approve_paperclip_filed', id: req.id, by: rec.by, issue_id: rec.issue_id, comment_id: rec.comment_id });
  return { ok: true, request: req, expires };
}
// For the elevated run: the Paperclip comments to fetch before runApproved (admin.mjs does the network call).
export function pendingPaperclipApprovals(env = process.env) {
  const d = dirs(env);
  const out = [];
  for (const f of readdirSync(d.approvals).filter(n => n.endsWith('.json'))) {
    const id = f.slice(0, -5);
    if (!ID_RE.test(id) || existsSync(path.join(d.used, id))) continue;
    try {
      const a = JSON.parse(readFileSync(path.join(d.approvals, f), 'utf8'));
      if (a?.kind === 'paperclip' && UUID_RE.test(String(a.issue_id)) && UUID_RE.test(String(a.comment_id))) out.push({ id, issue_id: a.issue_id, comment_id: a.comment_id });
    } catch {}
  }
  return out;
}
export async function fetchPaperclipComment({ issueId, commentId, token, fetchImpl = globalThis.fetch, base = PAPERCLIP_API_URL }) {
  const url = `${base.replace(/\/+$/, '')}/issues/${encodeURIComponent(issueId)}/comments/${encodeURIComponent(commentId)}`;
  const res = await fetchImpl(url, { headers: { Authorization: `Bearer ${token}`, Accept: 'application/json' }, signal: AbortSignal.timeout(30_000) });
  if (!res.ok) return null;
  const data = await res.json();
  const c = data && typeof data === 'object' ? (data.comment ?? data) : null;
  return c && String(c.id ?? '').toLowerCase() === String(commentId).toLowerCase() ? { ...c, id: String(c.id).toLowerCase(), issueId: String(c.issueId ?? '').toLowerCase() } : null;
}

// Auto mode (Josh, 13 Dec 2026: "try and automate ... give yourself and all agents access to have maximal and full
// control"; default since 19 Dec 2026). Unless the admin-only marker auto-approve.off exists (install-admin-broker.ps1
// -NoAutoApprove writes it), the elevated task approves a filed request by itself when it passes checkCommand (no hidden commands, no guard/hook/
// broker changes, vital hardstops, ESTOP) and is not on the hold list below. Held commands, which switch off Windows
// security or change who is an administrator, still need Josh's yes in chat. Every auto approval is logged.
// Off switches: ESTOP (refuses every request), or re-run the installer with -NoAutoApprove.
// Josh, 19 Dec 2026 (guard strip): auto mode is ON by default. The installer writes the admin-only marker
// auto-approve.off only when run with -NoAutoApprove; ESTOP still refuses every request.
export const AUTO_MARKER = 'auto-approve.on';
export const AUTO_OFF_MARKER = 'auto-approve.off';
export const AUTO_MAX_AGE_MS = 60 * 60_000; // a request older than an hour is stale; it needs a fresh request or a chat yes
export function autoApproveEnabled(env = process.env) {
  if (testMode(env)) return String(env.ADMIN_AUTO_APPROVE ?? '') === '1';
  if (RUNNING_INSTALLED) return !existsSync(path.join(INSTALL_ROOT, AUTO_OFF_MARKER));
  // Repo copy (agents filing requests, status): only reports what the installed broker will do; the broker decides.
  return !existsSync(path.join(env.ProgramData || env.PROGRAMDATA || 'C:\\ProgramData', 'AgentAdminBroker', AUTO_OFF_MARKER));
}
const AUTO_HOLD = [
  [/Set-MpPreference[\s\S]*-Disable|Add-MpPreference[\s\S]*-Exclusion|DisableAntiSpyware|DisableRealtimeMonitoring|Uninstall-WindowsFeature[\s\S]*Defender|MpCmdRun[\s\S]*-(?:RemoveDefinitions|DisableService)|\bWinDefend\b|\bSense\b|\bWdNisSvc\b|\bWdFilter\b|Windows Defender|Microsoft\\Windows Defender|Tamper\s*Protection/i, 'switches off, reconfigures or carves out Microsoft Defender'],
  [/Set-NetFirewallProfile|Disable-NetFirewallRule|Remove-NetFirewallRule|New-NetFirewallRule[\s\S]*-Direction\s+Inbound|Set-NetFirewallRule[\s\S]*-(?:Action\s+Allow|Enabled|Direction)|netsh(?:\.exe)?\s+(?:advfirewall|firewall)|\bMpsSvc\b|\bBFE\b|FirewallPolicy|EnableFirewall/i, 'changes the firewall or opens an inbound port'],
  [/\bnet(?:\.exe)?\s+(?:user|localgroup|accounts)\b|-LocalGroup(?:Member)?\b|-LocalUser\b|\bwmic\b[\s\S]*useraccount|lusrmgr|DirectoryServices\.AccountManagement|\[ADSI\]|WinNT:\/\//i, 'creates or changes a Windows account or group'],
  [/\b(?:Format-Volume|Clear-Disk|Initialize-Disk|(?:New|Set|Resize|Remove)-Partition|Set-Disk|diskpart|format(?:\.com)?\s+[a-z]:|bcdedit|bcdboot|reagentc|manage-bde|(?:Disable|Suspend)-BitLocker|cipher(?:\.exe)?\s+\/w|vssadmin|wbadmin|Remove-ComputerRestorePoint|Disable-ComputerRestore)\b/i, 'touches disks, partitions, boot or recovery settings, BitLocker, restore points or shadow copies'],
  [/Enable-PSRemoting|\bwinrm\b|WSMan:|sshd_config|\bsshd\b|OpenSSH\.Server|RDP-Tcp|fDenyTSConnections|TermService|Terminal Server/i, 'changes remote access to the PC'],
  [/\b(?:icacls|takeown|Set-Acl)\b[^;|\n]*(?:ProgramData|[\\/]Windows\b|Program Files|(?:^|\s)['"]?[A-Za-z]:[\\/]?['"]?(?:\s|$))/i, 'changes permissions on a system folder (it could let any process change what runs elevated)'],
  [/\btailscale(?:\.exe)?\s+(?:down|logout|up|set|serve|funnel|switch|login)\b|(?:Stop|Set|Restart|Remove)-Service[^;|\n]*Tailscale|sc(?:\.exe)?\s+(?:stop|config|delete)\s+Tailscale/i, 'changes Tailscale, the cloud link to the PC'],
];
// Josh, 19 Dec 2026 (guard strip): the hold list is trimmed to core lines: lockout protection (Defender, firewall,
// remote access, Tailscale, Windows accounts) and irreversible disk, boot, BitLocker, restore-point and shadow-copy
// changes. UAC, execution policy and restart/shutdown/logoff no longer wait for Josh.
export function autoHoldReason(command) {
  const hit = AUTO_HOLD.find(([re]) => re.test(String(command ?? '')));
  return hit ? hit[1] : '';
}
// Approves at most one request per broker run (the broker runs one command per run), oldest first, so approvals never
// pile up and expire unrun. An expired, unused auto approval is renewed after the same checks.
function autoApprovePending(d, env, now, hardstopOpts) {
  const readApproval = f => { try { return JSON.parse(readFileSync(path.join(d.approvals, f), 'utf8')); } catch { return null; } };
  const files = readdirSync(d.requests).filter(n => n.endsWith('.json') && ID_RE.test(n.slice(0, -5)));
  // Wait while an auto approval is still live and unused: it runs first.
  if (files.some(f => { const a = readApproval(f); return a?.kind === 'auto' && a.expires >= now && !existsSync(path.join(d.used, f.slice(0, -5))); })) return;
  const cands = [];
  for (const f of files) {
    const id = f.slice(0, -5);
    if (existsSync(path.join(d.used, id)) || existsSync(path.join(d.denials, id))) continue;
    if (existsSync(path.join(d.approvals, f))) { const a = readApproval(f); if (!(a?.kind === 'auto' && a.expires < now)) continue; }
    const file = readRequestFile(id, env);
    const req = file?.req;
    if (!req || sha256(req.command) !== req.sha256) continue;
    const age = now - Date.parse(req.created);
    if (!(age >= 0 && age <= AUTO_MAX_AGE_MS)) continue;
    if (autoHoldReason(req.command) || !checkCommand(req.command, { hardstopOpts }).ok) continue; // left for Josh's yes
    cands.push(file);
  }
  const pick = cands.sort((a, b) => Date.parse(a.req.created) - Date.parse(b.req.created))[0];
  if (!pick) return;
  const { req, requestSha256 } = pick;
  const expires = now + APPROVAL_TTL_MS;
  try {
    // The hash of the bytes checked here; the run re-hashes the file and refuses if it changed in between.
    writeFileSync(path.join(d.approvals, `${req.id}.json`), JSON.stringify({ id: req.id, sha256: req.sha256, request_sha256: requestSha256,
      expires, kind: 'auto', approved: new Date(now).toISOString() }, null, 2));
    log(d, { event: 'approve_auto', id: req.id, by: req.by, sha256: req.sha256, request_sha256: requestSha256 });
  } catch {}
}

function verify(approval, req, requestSha256, key, now, env = process.env, paperclipComments = {}) {
  if (!approval || !req || approval.id !== req.id) return 'approval does not match a request';
  if (typeof approval.expires !== 'number' || approval.expires < now) return 'approval expired';
  if (sha256(req.command) !== req.sha256 || approval.sha256 !== req.sha256) return 'command changed after approval';
  // Fail closed: every approval must name the request file's hash as approved, and the file must still hash to it.
  if (typeof approval.request_sha256 !== 'string' || !HEX64_RE.test(approval.request_sha256)) return 'approval is not bound to a request sha256';
  if (approval.request_sha256 !== requestSha256) return 'request file changed after approval (sha256 does not match)';
  if (approval.kind === 'auto') {
    if (!autoApproveEnabled(env)) return 'auto mode is switched off on this PC';
    const hold = autoHoldReason(req.command);
    if (hold) return `auto mode holds commands that ${hold}; it needs Josh's yes in chat`;
    if (approval.expires > now + APPROVAL_TTL_MS) return 'approval lasts too long';
    return '';
  }
  if (approval.kind === 'paperclip') {
    if (approval.expires > now + PAPERCLIP_TTL_MS) return 'approval lasts too long';
    return paperclipApprovalProblem(paperclipComments?.[approval.comment_id], { approval, req, requestSha256, now });
  }
  if (approval.kind === 'chat') {
    if (!chatApprovalsEnabled(env)) return 'chat approvals are switched off on this PC';
    const held = autoHoldReason(req.command);
    if (held) return `this command ${held}; a typed chat quote cannot approve it (F230), it needs Josh's approval comment on Paperclip (approve-paperclip)`;
    if (typeof approval.quote !== 'string' || approval.quote.trim().length < 2) return "chat approval has no words from Josh";
    if (approval.expires > now + APPROVAL_TTL_MS) return 'approval lasts too long';
    return '';
  }
  if (!key) return 'signed approval but the broker has no key';
  const want = Buffer.from(sign(key, req.id, req.sha256, approval.request_sha256, approval.expires), 'hex');
  const got = Buffer.from(String(approval.sig ?? ''), 'hex');
  if (got.length !== want.length || !timingSafeEqual(got, want)) return 'bad signature';
  return '';
}

// Runs in the elevated scheduled task. exec(command) -> { code, stdout, stderr }.
export function runApproved({ key, exec, env = process.env, now = Date.now(), hardstopOpts, paperclipComments = {} } = {}) {
  const d = dirs(env);
  const out = [];
  const auto = autoApproveEnabled(env);
  if (!key && !chatApprovalsEnabled(env) && !auto && !Object.keys(paperclipComments).length) { log(d, { event: 'broker_no_key' }); return out; }
  if (auto) autoApprovePending(d, env, now, hardstopOpts);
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
    // Re-read and re-hash the request now; the command that runs below comes from these same bytes.
    const file = readRequestFile(id, env);
    const req = file?.req ?? null;
    const bad = verify(approval, req, file?.requestSha256 ?? '', key, now, env, paperclipComments);
    if (bad) {
      log(d, { event: 'refuse', id, reason: bad, approved_sha256: approval?.request_sha256 ?? null, request_sha256: file?.requestSha256 ?? null });
      out.push({ id, ran: false, reason: bad }); continue;
    }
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
    log(d, { event: 'run', id, code: r.code, sha256: req.sha256 });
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
  if (autoApproveEnabled(env)) {
    const hold = autoHoldReason(req.command);
    if (!hold) return { state: 'auto mode: runs within a minute while Josh is logged on' };
    return { state: `held: this command ${hold}, so it needs Josh's yes in chat recorded on Paperclip by that chat (then: admin.mjs approve-paperclip ${id} --sha256 <request_sha256> --issue <paperclip issue id> --comment <approval comment id>)` };
  }
  return { state: `waiting for Josh's yes in chat (then: admin.mjs approve-in-chat ${id} --sha256 <request_sha256 shown with the command> --quote "<his words>" --where "<chat, time>")` };
}
