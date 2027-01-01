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
//      (Broker note: approve-in-chat is the PC admin broker's Claude-chat record step; separate verified Telegram
//      owner intake is planned/pending live switch-on via channel_approval.py with a numeric ID allowlist under JOSA-993.
//      The Telegram /admin plugin and /admin yes remain retired.) A signed approval is still checked against admin-approval.key,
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
import { hostname as osHostname } from 'node:os';
import { validAssertion } from './passkey.mjs';
import { createHash, createHmac, randomBytes, timingSafeEqual } from 'node:crypto';
import { appendFileSync, existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync, openSync, closeSync, rmSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { evaluateHardstops } from '../../hardstops.mjs';
import { buildRecord, emitAudit } from './admin-audit.mjs';
import { loadOwnerPublicKeys, v2Time, verifyOwnerApprovalV2 } from './owner-record.mjs';
export { flushAudit } from './admin-audit.mjs';

export const APPROVAL_TTL_MS = 15 * 60_000; // automatic checks and other agents' approvals
// Josh, 31 Dec 2026 21:41 AWST: "My yes to a PC admin command lasts 24 hours instead of 15 minutes, for the exact command I
// was shown, without disk and boot commands." His signed records carry their own expiry (24 hours at most, owner-record.mjs).
export const JOSH_TTL_MS = 24 * 60 * 60_000;
// An approval on a signed record is a short lease, counted from when the yes was last seen standing on the hub. The helper
// repeats it while the yes stands, so one Josh takes back, or a helper that stops, lapses within this time.
export const RECORD_LEASE_MS = 15_000;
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
// The elevated PowerShell may load modules and tools only from folders administrators own. Without this, a look-up could
// load a module planted in Josh's own Documents, which any agent can write to. Windows PowerShell adds that folder back
// by itself at startup, so the path is set again inside the session, before the command.
export function adminOnlyPaths(drive = 'C:\\') {
  const win = `${drive}Windows\\System32`;
  return { modules: `${win}\\WindowsPowerShell\\v1.0\\Modules;${drive}Program Files\\WindowsPowerShell\\Modules`, tools: `${win};${drive}Windows;${win}\\Wbem;${win}\\WindowsPowerShell\\v1.0` };
}
export function elevatedChild(command, { env = process.env, drive = 'C:\\' } = {}) {
  const { modules, tools } = adminOnlyPaths(drive), clean = cleanChildEnv(env);
  const old = Object.entries(clean).find(([k]) => k.toLowerCase() === 'path')?.[1] ?? '';
  const rest = Object.fromEntries(Object.entries(clean).filter(([k]) => !/^(?:path|psmodulepath)$/i.test(k)));
  return { command: `$env:PSModulePath='${modules}'\n${command}`, env: { ...rest, Path: old ? `${tools};${old}` : tools, PSModulePath: modules } };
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
// JOSA-1083: audit record once the outcome is known; never throws, never waits (see admin-audit.mjs).
const audit = (d, env, req, approval, outcome) => {
  try { emitAudit(buildRecord({ req, approval, outcome }), { env, installed: RUNNING_INSTALLED, installRoot: INSTALL_ROOT, localDir: path.join(d.base, 'audit') }); } catch {}
};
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
  // The gap stops at the next download word, which is then tried itself, so long text is read once.
  /\b(?:DownloadString|DownloadFile|Invoke-WebRequest|iwr|Invoke-RestMethod|irm|curl|wget|Start-BitsTransfer)\b(?:(?!\b(?:DownloadString|DownloadFile|Invoke-WebRequest|iwr|Invoke-RestMethod|irm|curl|wget|Start-BitsTransfer)\b)[\s\S])*?\|\s*(?:iex|Invoke-Expression|powershell|pwsh|sh|bash|cmd)\b/i,
  /[\u0000\u200b-\u200f\u2028\u2029\u202a-\u202e\u2060-\u2064\ufeff]/,
];
// Josh, 19 Dec 2026 (guard strip): guard, hook, tripwire, settings and scheduled-task commands are no longer refused
// here (guard changes go via PR and deploy). Still refused, because elevation would let them undo a core line: the
// ESTOP and its state files, this helper's own install and state (AgentAdminBroker, so it cannot widen itself), and the
// admin/prod approval keys (secrets). The installer and the source folder it copies from (scripts\admin-broker in the
// agent-editable ai-rules checkout) are refused too (21 Dec 2026): run elevated, the installer would make unreviewed local
// code the admin-only copy. The folder itself (e.g. Remove-Item ...\\admin-broker) is matched as well as paths under it. Josh runs install-admin-broker.ps1 himself from an Administrator window.
const CORE_RE = /AgentAdminBroker|admin-approval|prod-approval|owner-approval-pubkeys|owner-passkey|chat-approvals\.on|\bESTOP\b|stop-all-agents|install-admin-broker|admin-broker(?![\w-])|run-broker\.cmd/i;
// The names above, reached by the common other spellings: a wildcard (AgentAdm*), a short 8.3 name (AGENTA~1) or a simply split
// name. A wildcard counts only when the command also points at ProgramData, so ordinary wildcards stay free. This narrows the
// gap and does not close it: whole-folder copies, links, clever splitting and script files can still get past matching words.
const CORE_NAMES = ['agentadminbroker', 'admin-approval.key', 'prod-approval.key', 'owner-approval-pubkeys.json', 'owner-passkey.json', 'chat-approvals.on',
  'run-broker.cmd', 'admin-broker', 'hardstops.mjs'];
const DATA_ROOT_RE = /Program\s*Data|ALLUSERSPROFILE|CommonApplicationData|PROGRA~\d|\bAll Users\b|:[\\/]+\*[\\/]/i;
const WHOLE_DRIVE = [/\bC:[\\/]*["']?(?:\s|$)/i, /-Recurse\b|\s\/[st]\b/i]; // both present: a search of the whole drive
// Every folder of ProgramData at once: C:\ProgramData\* or, after a cd there, *\file or a plain * at the end.
const BARE_STAR_RE = /(?:Program\s*Data|ALLUSERSPROFILE|PROGRA~\d|All Users)[%)}"']{0,3}[\\/]+\*(?:\.\*)?(?![\w.])|(?:^|[\s"',(])(?:\.[\\/])?\*[\\/]/i;
const SHORT_CORE_RE = /\b(?:AGENTA|AG[0-9A-F]{4}|ADMIN-|ADMINB|ADMINA|PROD-A|OWNER-|RUN-BR|CHAT-A)~\d/i;
const globRe = g => {
  let out = '';
  for (let i = 0; i < g.length; i += 1) {
    const c = g[i], end = c === '[' ? g.indexOf(']', i + 1) : -1;
    if (c === '*') { if (!out.endsWith('[^]*')) out += '[^]*'; }
    else if (c === '?' || end > i + 1) { out += '[^]'; if (end > 0) i = end; } // [abc] is read as any one character: never narrower than Windows
    else out += c.replace(/[.+^${}()|\\[\]]/g, '\\$&');
  }
  return new RegExp(`^${out}$`, 'i');
};
function reachesCore(text) {
  if (CORE_RE.test(text) || SHORT_CORE_RE.test(text)) return true;
  const parts = new Set(), inPath = new Set();
  for (const m of text.matchAll(/[^\\/\s"'`,;|&(){}=<>$%]+/g)) {
    const p = m[0];
    if (p.length > 80 || !/[*?\[]/.test(p) || !/[a-z\d?\[]/i.test(p)) continue;
    parts.add(p);
    if (/[\\/]/.test((text[m.index - 1] ?? '') + (text[m.index + p.length] ?? ''))) inPath.add(p);
  }
  const tooMany = p => (p.match(/\*/g) ?? []).length > 6;
  if (!DATA_ROOT_RE.test(text) && !WHOLE_DRIVE.every(re => re.test(text)) &&
    ![...inPath].some(p => /[a-z]/i.test(p) && !tooMany(p) && globRe(p).test('programdata'))) return false;
  if (/Admin-?Broker|AgentAdmin|hardstops\.mjs/i.test(text) || BARE_STAR_RE.test(text)) return true;
  return [...parts].some(p => tooMany(p) || CORE_NAMES.some(n => globRe(p).test(n)));
}
export function checkCommand(command, opts = {}) {
  const cmd = String(command ?? '');
  if (!cmd.trim()) return { ok: false, reason: 'empty command' };
  if (HIDDEN_RE.some(re => re.test(cmd))) return { ok: false, reason: 'hidden, encoded or download-and-run commands are refused; send the plain command' };
  if (reachesCore(cmd) || reachesCore(plainForm(cmd))) return { ok: false, reason: 'ESTOP, admin-helper and approval-key changes are refused here (core); ESTOP is released only by Josh' };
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

// F230 (Josh's card "All three", 19 Dec 2026): an agent may not approve its own admin request; a second agent must.
// Names compare case-insensitively with surrounding punctuation or emoji ignored, as the merge bot compares reviewer and author.
const identity = v => String(v ?? '').toLowerCase().replace(/[^a-z0-9]+/g, ''); // claude-code, claude code and Claude_Code are one agent
// A request filed with no --by is stored as 'agent': nobody can show they are a different agent, so no agent approval is accepted for it.
const anonymousRequester = v => { const r = identity(v); return !r || r === 'agent'; };
export function selfApprovalProblem(requester, approver, { required = false } = {}) {
  const a = identity(approver);
  if (!a) return required ? 'name the approving agent with --by; it must be a different agent from the requester' : '';
  const r = identity(requester);
  if (r && a === r) return `self-approval refused: ${String(approver).trim()} filed this request, so a second agent must approve it`;
  return '';
}

// Signed approval (formerly the Hermes /admin plugin), with the key from ADMIN_APPROVAL_KEY. The signature covers the
// request file's sha256 as shown (requestSha256, from admin.mjs show).
export function approve(id, key, { requestSha256 = '', by = '', env = process.env, now = Date.now(), ttlMs = APPROVAL_TTL_MS } = {}) {
  if (!key) return { ok: false, reason: 'admin helper is not set up: the approval key file is missing' };
  const file = readRequestFile(id, env);
  if (!file) return { ok: false, reason: `no request ${id}` };
  const { req } = file;
  const d = dirs(env);
  if (existsSync(path.join(d.used, req.id)) || existsSync(path.join(d.denials, req.id))) return { ok: false, reason: `request ${id} already ran or was refused` };
  if (sha256(req.command) !== req.sha256) return { ok: false, reason: 'request file was altered' };
  const bad = hashProblem(requestSha256, file.requestSha256);
  if (bad) { log(d, { event: 'approve_refused', id: req.id, reason: bad }); return { ok: false, reason: bad }; }
  const self = selfApprovalProblem(req.by, by);
  if (self) { log(d, { event: 'approve_refused', id: req.id, reason: 'self-approval', by: String(by).slice(0, 80) }); return { ok: false, reason: self }; }
  const owner = ownerWordsProblem(req.command);
  if (owner) { log(d, { event: 'approve_refused', id: req.id, reason: 'irreversible-needs-owner-words' }); return { ok: false, reason: owner }; }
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
// The Telegram /admin plugin is retired (Josh, 13 Dec 2026: the approval route then was his Claude chat; from 19 Dec
// Telegram approval routes are kept too, JOSA-993). The broker accepts chat approvals only while the installer's
// admin-only marker C:\ProgramData\AgentAdminBroker\chat-approvals.on exists (install-admin-broker.ps1 -NoChatApprovals
// leaves it out). checkCommand (hidden-command, guard-file and vital hardstop refusals) and ESTOP still apply.
export const CHAT_APPROVALS_MARKER = 'chat-approvals.on';
export function chatApprovalsEnabled(env = process.env) {
  if (testMode(env)) return String(env.ADMIN_CHAT_APPROVALS ?? '') === '1';
  return existsSync(path.join(INSTALL_ROOT, CHAT_APPROVALS_MARKER));
}

// JOSA-1142 (plan F2): a typed quote is unsigned text that any agent could write, so it is no longer owner approval
// for a request that is not routine. Routine is the broker's own list (docs/routine-approvals.md: reversible, outside
// the hard lines); a command on the hold list (core lockout and irreversible changes) needs a signed v2 owner approval
// record instead (approve-by-record / --record). Never loosened: the routine path keeps every other check.
export function unsignedQuoteProblem(command) {
  const hold = autoHoldReason(command);
  return hold ? `an unsigned chat quote is not owner approval for a command that ${hold}; it needs a signed owner approval record (admin.mjs approve-by-record --record <path|json>, see docs/approval-records.md)` : '';
}

// The request a signed record must cover: its target names this request id and the whole request file hash
// (64 hex, within the notary's 120-character limit), so a record for one request can never approve another. A card must show
// the command itself (recordProblem), never only this id and hash. An irreversible command also names its hard line, so the verifier takes only a typed record that was signed as a hard line.
export const RECORD_STEP = 'admin-run';
export function adminApprovalRequest(req, requestSha256) {
  const hash = String(requestSha256 ?? '');
  // The phrase is in the signed step too: the notary takes only words the step names, and the scope then binds them.
  const phrase = approvalPhrase(req.command);
  const step = phrase ? `${RECORD_STEP}:${phrase.slice(5).toLowerCase().replace(/ /g, '-')}` : RECORD_STEP;
  return { target: `admin-request:${req.id}:${hash}`, step, question: `Run admin request ${req.id} (hash ${hash.slice(0, 12)})?`,
    ...(irreversibleReason(req.command) ? { hard_line: IRREVERSIBLE_HARD_LINE } : {}) };
}
// Owner public keys: a file named by OWNER_APPROVAL_PUBKEYS_PATH ({key_id: base64 raw public key}), never the repo.
// The installed elevated copy ignores the environment (as for every other path above) and reads only an admin-only file
// beside the install.
export const OWNER_KEYS_FILE = 'owner-approval-pubkeys.json';
export function ownerKeyPath(env = process.env) {
  return RUNNING_INSTALLED ? path.join(INSTALL_ROOT, OWNER_KEYS_FILE) : (env.OWNER_APPROVAL_PUBKEYS_PATH || '');
}
// Josh's own verified accounts, for a yes an agent passes on: a JSON list of account ids in a file named by OWNER_ACCOUNTS_PATH, never
// the repo. The installed elevated copy reads only the admin-only file beside the install. No file means no relayed yes counts.
export const OWNER_ACCOUNTS_FILE = 'owner-accounts.json';
export function ownerAccounts(env = process.env) {
  const file = RUNNING_INSTALLED ? path.join(INSTALL_ROOT, OWNER_ACCOUNTS_FILE) : (env.OWNER_ACCOUNTS_PATH || '');
  try { const list = JSON.parse(readFileSync(file, 'utf8')); return Array.isArray(list) ? list.filter(x => typeof x === 'string' && x.trim()) : []; } catch { return []; }
}
// The broker is not one of the listed agents; owner_record only needs a known label for the verifier, and who approved
// is checked separately (selfApprovalProblem, record taken_by / key_id).
const RECORD_VERIFIER = 'claude-cli';
// Signed-only phone requests leave normal broker routing unchanged.
export const PHONE_SIGNED_ONLY = 2;
const PHONE_COMMANDS = new Set(['Get-Date', 'Get-Service -Name Spooler', 'Get-Process -Name explorer',
  'Restart-Service -Name Spooler', 'Get-Service -Name W32Time', 'Restart-Service -Name W32Time']);
// Face ID covers any command this helper would accept, except the kinds phoneRoute turns away. The six commands above
// still limit the older typed phone route. Adding a file named face-id-off to denials\ stops every Face ID yes at once:
// Josh's account may add it, so any agent can do it for him (a lost phone), and only an administrator can take it away.
export const PHONE_OFF = 'face-id-off';
// The broker, which launches one command at a time, copies it to used\, where only administrators can write: from then on it holds
// even if the first file could be moved away, and no later launch is possible.
export const phoneIsOff = (env = process.env) => { const d = dirs(env); return existsSync(path.join(d.denials, PHONE_OFF)) || existsSync(path.join(d.used, PHONE_OFF)); };
function lockPhoneOff(d) {
  if (!existsSync(path.join(d.denials, PHONE_OFF)) || existsSync(path.join(d.used, PHONE_OFF))) return;
  try { closeSync(openSync(path.join(d.used, PHONE_OFF), 'wx')); log(d, { event: 'phone_off' }); } catch {}
}
// A request is claimed in used\ before the last look at the switch. So once the switch is on, any phone request that could still start
// is already claimed, and is listed here as started. Everything else can't start.
export function phoneOffState(env = process.env, now = Date.now()) {
  const d = dirs(env), started = [];
  for (const f of readdirSync(d.requests)) {
    const id = f.slice(0, -5);
    if (!f.endsWith('.json') || !ID_RE.test(id) || !existsSync(path.join(d.used, id)) || existsSync(path.join(d.results, f))) continue;
    const req = readRequestFile(id, env)?.req;
    if (req?.phoneMachine && !(now - Date.parse(req.created) > JOSH_TTL_MS)) started.push(id);
  }
  return { off: phoneIsOff(env), locked: existsSync(path.join(d.used, PHONE_OFF)), started };
}
export function turnPhoneOff(env = process.env) {
  const file = path.join(dirs(env).denials, PHONE_OFF);
  try { closeSync(openSync(file, 'wx')); } catch (e) { if (!existsSync(file)) throw e; }
  return phoneOffState(env);
}
// Use a separately enrolled phone key. Never fall back to the general key file.
function phoneKeyPath(env) {
  if (RUNNING_INSTALLED) return path.join(INSTALL_ROOT, 'phone-approval-pubkeys.json');
  return testMode(env) ? env.FIXTURE_PHONE_KEYS : '';
}
// Returns '' when the signed record validly authorises this request, else the reason.
export function recordProblem(record, req, requestSha256, by, { env = process.env, now = Date.now() } = {}) {
  if (!record || typeof record !== 'object' || Array.isArray(record)) return 'owner approval record is missing or not an object';
  const phone = Object.hasOwn(req, 'phoneMachine');
  if (phone && RUNNING_INSTALLED && record.kind !== 'passkey') return 'phone passkey required';
  if (record.kind === 'passkey') {
    if (typeof record.expires_at !== 'string') return 'passkey request refused';
    const start = Date.parse(req.created);
    if (phoneIsOff(env)) return 'Face ID approvals are switched off on this PC';
    const route = phoneRoute(req.command);
    if (!route.ok) return `passkey request refused: ${route.reason}`;
    if (!phone || req.phoneMachine !== osHostname() || selfApprovalProblem(req.by, by, { required: true }) ||
        !(start <= now && Date.parse(record.expires_at) <= start + 600000))
      return 'passkey request refused';
    try {
      const file = RUNNING_INSTALLED ? path.join(INSTALL_ROOT, 'owner-passkey.json') :
        testMode(env) ? env.FIXTURE_PASSKEY : '';
      const pin = JSON.parse(readFileSync(file, 'utf8'));
      if (validAssertion(pin, record, phoneDigest(requestSha256, route), now)) return '';
    } catch {}
    return 'passkey verification failed';
  }
  if (phone) {
    const expected = 'admin-request:' + req.id + ':' + requestSha256;
    const age = now - Date.parse(req.created);
    const issued = Date.parse(record.said_at), expires = Date.parse(record.expires_at);
    if (!PHONE_COMMANDS.has(req.command) || !req.phoneMachine || req.phoneMachine !== osHostname() ||
        record.machine !== req.phoneMachine || record.asked_by !== req.by || record.request_id !== req.id ||
        record.kind !== 'typed' || record.words !== 'I approve admin ' + req.id ||
        record.channel !== 'owner-device' || record.risk !== 'hard_line' || irreversibleReason(req.command) ||
        record.scope?.steps?.length !== 1 || record.scope.steps[0] !== 'admin-run' ||
        record.scope?.targets?.length !== 1 || record.scope.targets[0] !== expected ||
        !(age >= 0 && age < 600000) || record.issued_at !== record.said_at ||
        !(issued >= Date.parse(req.created) && issued <= now && now < expires && expires - issued <= 120000))
      return 'phone approval does not match the current request';
  } else if (record.channel === 'owner-device' && record.request_id) {
    return 'phone approval requires a signed-only request';
  }
  const request = adminApprovalRequest(req, requestSha256);
  const hold = autoHoldReason(req.command);
  if (irreversibleReason(req.command)) return NOT_BY_PHONE;
  if (hold && record.kind !== 'typed') return `a command that ${hold} needs Josh's typed words in the record, not a card (hard-line-needs-typed-words)`;
  // A tap counts for more wordings than before, so the card he tapped must have shown this exact command, not only its id and hash.
  if (record.kind === 'card') {
    const unseen = shownProblem(record.card?.question, req);
    if (unseen) return `owner approval record refused: ${unseen}`;
    request.question = record.card.question;
  }
  const keyPath = phone ? phoneKeyPath(env) : ownerKeyPath(env);
  if (phone && !keyPath) return 'phone trust is not installed';
  if (!keyPath) return 'no owner public keys: set OWNER_APPROVAL_PUBKEYS_PATH to the key file';
  const publicKeys = loadOwnerPublicKeys({ path: keyPath, env });
  if (phone && publicKeys.size !== 1) return 'expected one enrolled phone key';
  const r = verifyOwnerApprovalV2(record, request, { publicKeys, agent: RECORD_VERIFIER, now, ownerAccounts: phone ? [] : ownerAccounts(env) });
  if (!r.ok) return `owner approval record refused: ${r.reason}`;
  // The hash proves which request the record names, not what Josh was shown: the signed question must show this command.
  if (record.kind === 'typed') {
    const unseen = shownProblem(record.question, req);
    if (unseen) return `owner approval record refused: ${unseen}`;
    const phrase = approvalPhrase(req.command);
    if (phrase && spoken(record.words) !== spoken(phrase)) return `owner approval record refused: this risky command needs Josh's exact words "${phrase}"`;
  }
  // Self-approval: a record taken by, or signed under a key named for, the requesting agent is the agent's own.
  const self = selfApprovalProblem(req.by, by, { required: true });
  if (self) return self;
  const requester = identity(req.by);
  if (requester && requester !== 'agent' && [record.taken_by, record.key_id].some(v => identity(v) === requester)) {
    return 'self-approval refused: the record was taken or signed by the requesting agent';
  }
  return '';
}

// '' when the signed question shows exactly this request's command: the broker's own opening line, an optional "Asked by"
// line, the whole command, then the reply line (which a risky command cannot leave out). Plain ASCII only, so nothing can look like something else.
export const ASK_INTRO = 'Run this admin command on the PC?';
// Josh, 31 Dec 2026, on phone approvals: "without disk and boot commands", and "for risky i have to state exactlyw hat i
// want" / "you tell me the phrase to say". Risky is the hold list. The phrase names every held thing the command touches,
// is shown in the question, and only that phrase approves it.
export const NOT_BY_PHONE = 'a disk, partition, boot, encryption or recovery command cannot be approved from a phone or by another agent; Josh runs it himself in an Administrator window';
const RISKY_WORDS = [
  ['Microsoft Defender', 'Microsoft Defender'], ['the firewall', 'the firewall'], ['a Windows account', 'Windows accounts'],
  ['remote access', 'remote access'], ['permissions on a system folder', 'system folder permissions'], ['Tailscale', 'Tailscale'],
];
export function approvalPhrase(command) {
  if (!autoHoldReason(command) || irreversibleReason(command)) return '';
  const forms = [String(command), plainForm(String(command))]; // quoted or escaped spellings are named too
  const why = AUTO_HOLD.filter(([re]) => forms.some(x => re.test(x))).map(([, w]) => w);
  const what = why.map(w => RISKY_WORDS.find(([k]) => w.includes(k))?.[1] ?? 'protected settings');
  if (!what.length) what.push('protected settings');
  return `yes, change ${what.join(' and ')} on my PC`;
}
// Capitals, extra spaces, the comma and a final full stop do not change what he said; any other difference does.
const spoken = s => String(s ?? '').toLowerCase().replace(/,/g, ' ').replace(/\s+/g, ' ').trim().replace(/ ?\.$/, '');
export const replyLine = command => `To approve: swipe left on this message to reply, then type${approvalPhrase(command) ? `: ${approvalPhrase(command)}` : ' yes.'}`;
export function shownProblem(question, req) {
  const command = String(req.command);
  if (command !== command.trim()) return 'the command starts or ends with blank space that a phone does not show; file it again without that';
  if (!/^[\x20-\x7e\n]+$/.test(command)) return 'the command has characters that can be hidden or look different on a phone';
  const head = `${ASK_INTRO}\n`, text = String(question ?? '');
  const body = text.startsWith(head) ? text.slice(head.length).replace(/^Asked by [A-Za-z0-9 _.-]{1,60}\n/, '') : '';
  if (body !== `${command}\n${replyLine(command)}` && (body !== command || approvalPhrase(command))) return 'the signed question does not show exactly this command and how to approve it';
  return '';
}

// Face ID: what the phone may approve, and the words it must ask for. This helper works the answer out again from the
// command itself, when a yes is recorded and just before it runs, so a page or tool that leaves the words out gets nothing.
const DELETES_RE = new RegExp([
  String.raw`(?<![\w$.-])(?:Remove-Item(?:Property)?|ri|rm|rmdir|rd|del|erase|Clear-Content|Clear-Item(?:Property)?|Clear-RecycleBin|Clear-EventLog|sdelete(?:64)?|rimraf)(?:\.exe)?(?![\w:=-])`,
  String.raw`(?<![\w$.-])(?:Remove|Unregister|Uninstall)-[A-Za-z]\w*`, String.raw`\brobocopy\b[^;|&\n]*\/(?:mir|purge|move?)\b`, String.raw`\b(?:reg|sc|schtasks|pnputil)(?:\.exe)?\s+[-\/]?delete`,
  String.raw`\bwevtutil(?:\.exe)?\s+(?:cl|clear-log)\b`, String.raw`\bnet(?:\.exe)?\s[^;|&\n]*\/del`, String.raw`\bpnputil(?:\.exe)?\s+\/remove-`, String.raw`\b(?:winget|choco|scoop|pip|npm)(?:\.exe)?\s+(?:uninstall|remove|rm)\b`, String.raw`\bmsiexec(?:\.exe)?\b[^;|&\n]*\s\/(?:x|uninstall)`,
  String.raw`\bgit(?:\.exe)?\s+(?:clean|reset\s+--hard)\b`, String.raw`\bdocker(?:\.exe)?\s+(?:\w+\s+)?(?:rm|rmi|prune)\b`, String.raw`(?:\.|::)Delete\w*\s*\(`, String.raw`\b(?:DROP|TRUNCATE)\s+(?:TABLE|DATABASE)\b`,
].join('|'), 'i');
// The phone takes only commands that can be read in full: known Windows commands, spelled out, with plain values. So no
// variables, brackets, script blocks, aliases, redirection, other shells, or programs and scripts of any kind but these.
// Starting or switching on a scheduled task is left out too: the task's name doesn't show what it runs. A service is allowed by
// name: only an administrator can set which program it runs, and it would run at the next restart anyway.
// elevatedChild looks for both lists only in folders administrators own, so a name here can't be another program.
const PHONE_CMDLETS = new Set(('Get-Date Get-Service Get-Process Get-ScheduledTask Get-ScheduledTaskInfo Get-MpPreference Get-MpComputerStatus Get-MpThreat Get-MpThreatDetection Get-NetAdapter Get-NetIPAddress Get-NetIPConfiguration '
  + 'Get-NetIPInterface Get-NetTCPConnection Get-NetRoute Get-NetConnectionProfile Get-NetFirewallRule Get-NetFirewallProfile Get-DnsClientServerAddress Get-DnsClientCache Get-Volume Get-Disk Get-PhysicalDisk Get-Partition Get-HotFix '
  + 'Get-ComputerInfo Get-WinEvent Get-EventLog Get-Content Get-ChildItem Get-Item Get-ItemProperty Get-ItemPropertyValue Get-Acl Get-FileHash Get-AuthenticodeSignature Get-LocalUser Get-LocalGroup Get-LocalGroupMember Get-CimInstance '
  + 'Get-WindowsOptionalFeature Get-WindowsCapability Get-PnpDevice Get-Printer Get-PrintJob Get-TimeZone Get-AppxPackage Get-SmbShare Get-ExecutionPolicy Test-Path Test-NetConnection Resolve-DnsName Write-Output Start-Sleep '
  + 'Select-Object Sort-Object Format-Table Format-List Measure-Object Out-String ConvertTo-Json '
  + 'Start-Service Stop-Service Restart-Service Suspend-Service Resume-Service Set-Service Stop-Process Stop-ScheduledTask Disable-ScheduledTask Unregister-ScheduledTask '
  + 'New-Item Copy-Item Move-Item Rename-Item Remove-Item Set-ItemProperty New-ItemProperty Rename-ItemProperty Remove-ItemProperty Set-Content Add-Content Clear-Content Unblock-File Clear-RecycleBin Clear-EventLog '
  + 'Restart-Computer Stop-Computer Rename-Computer Set-Date Set-TimeZone New-NetFirewallRule Set-NetFirewallRule Enable-NetFirewallRule Disable-NetFirewallRule Remove-NetFirewallRule Set-NetFirewallProfile '
  + 'New-NetIPAddress Set-NetIPAddress Remove-NetIPAddress Set-NetIPInterface New-NetRoute Remove-NetRoute Set-DnsClientServerAddress Clear-DnsClientCache Enable-NetAdapter Disable-NetAdapter Restart-NetAdapter Set-NetConnectionProfile '
  + 'Enable-LocalUser Disable-LocalUser Remove-LocalUser New-LocalGroup Remove-LocalGroup Add-LocalGroupMember Remove-LocalGroupMember Set-MpPreference Add-MpPreference Remove-MpPreference Update-MpSignature Start-MpScan '
  + 'Enable-WindowsOptionalFeature Disable-WindowsOptionalFeature Add-WindowsCapability Remove-WindowsCapability Enable-PnpDevice Disable-PnpDevice Remove-Printer Remove-PrintJob Remove-AppxPackage Remove-SmbShare Checkpoint-Computer').toLowerCase().split(' '));
const LOCAL = String.raw`(?!.*(?:^|\s)[-\/](?:s|u|p)(?:[\s:]|$))`; // no other computer, no password
// Windows' own tools, each with the uses that can't load a file of instructions or set a program to run later. Plain "sc" is
// left out: Windows PowerShell reads it as Set-Content.
const PHONE_TOOLS = Object.fromEntries(Object.entries({
  ipconfig: String.raw`(?:\/(?:all|flushdns|release|renew|registerdns|displaydns))?`, w32tm: String.raw`\/(?:resync|query \/(?:status|source|configuration|peers))`,
  powercfg: String.raw`[-\/](?:l|list|getactivescheme|q|query|a|devicequery|requests|lastwake|waketimers|h|hibernate|s|setactive|change|x)(?: .*)?`,
  netsh: String.raw`(?!.*(?:\bexec\b|\bimport\b|\bhelper\b|\bkey=|\s-[a-z]\b))(?:advfirewall|interface|int|winsock|winhttp|wlan|lan) .*`, net: String.raw`(?:start|stop|pause|continue|user|localgroup|accounts|share|session|statistics)(?: .*)?`,
  'sc.exe': String.raw`(?:query|queryex|qc|qfailure|start|stop|delete|description) .*|config \S+ start= ?(?:auto|demand|disabled|delayed-auto)`, reg: String.raw`(?:query|add|delete) (?!\\\\).*`,
  schtasks: String.raw`${LOCAL}\/(?:query|end|delete)(?: .*)?|\/change \/tn (?:(?! [-\/]).)+ \/disable`, tasklist: `${LOCAL}.*`, taskkill: `${LOCAL}.*`, systeminfo: `${LOCAL}.*`, getmac: `${LOCAL}.*`, driverquery: `${LOCAL}.*`, takeown: `${LOCAL}.*`,
  shutdown: String.raw`(?!.*[-\/](?:m|i|o|fw)\b).*`, whoami: '.*', hostname: '', gpupdate: '.*', ping: '.+', tracert: '.+', netstat: '.*', route: '.+', arp: '.+', tzutil: '.+', sfc: String.raw`\/(?:scannow|verifyonly)`, attrib: '.+',
  icacls: String.raw`(?!.*\/restore).+`, wevtutil: String.raw`(?!.*\/r(?:emote)?:)(?:el|gl|gli|qe|cl|enum-logs|get-log|get-log-info|query-events|clear-log)(?: .*)?`,
  dism: String.raw`(?!.*\/(?:source|packagepath)\b)\/online \/(?:get-\w+|cleanup-image|enable-feature|disable-feature)\b.*`, pnputil: String.raw`\/(?:enum-\w+|scan-devices|restart-device|enable-device|disable-device|remove-device|delete-driver)\b.*`,
  robocopy: String.raw`(?!.*\/(?:job|save|if)\b).+`, tailscale: String.raw`(?!.*auth-?key)(?:status|ip|up|down|set|switch|ping|netcheck|version|logout)\b.*`,
}).map(([k, v]) => [k, new RegExp(`^(?:${v})$`, 'i')]));
const TAILSCALE = 'c:\\program files\\tailscale\\tailscale.exe', SYSTEM32 = 'c:\\windows\\system32\\';
const QUOTED = String.raw`'[^'\n]*'|"[^"\n$\x60]*"`, BARE = String.raw`[\w.:\\\/*?+=%~!^-]+`;
const VALUE = String.raw`(?:${BARE}(?<=[=:])(?:${QUOTED})|${BARE}|${QUOTED})`;
const PART_RE = new RegExp(String.raw`[ \t]*(?:(?<sep>[;|\n])|(?<call>&[ \t]*(?:"[^"\n$\x60]*"|'[^'\n]*'))(?=[ \t;|\n]|$)|(?<arg>-[A-Za-z]+:\$(?:true|false)|\$(?:true|false|null)|${VALUE}(?:[ \t]*,[ \t]*${VALUE})*)(?=[ \t;|\n]|$))`, 'y');
const PROGRAM_RE = /\.(?:exe|com|bat|cmd|ps1|psm1|psd1|vbs|vbe|js|jse|mjs|wsf|wsh|hta|msi|scr|dll|cpl|sct|lnk|reg|py|sys|ocx)(?![\w])|(?:^|[\s\\\/,=])(?:powershell|pwsh|cmd|python\w*|node|wscript|cscript|mshta|rundll32|regsvr32|msiexec|wsl|bash)(?![\w])/i;
const RUN_LATER = new Set(['set-itemproperty', 'new-itemproperty', 'new-item', 'reg']);
// '' when every part of the command can be read in full, else why not.
function unreadable(s) {
  const commands = [[]];
  for (let at = 0; at < s.length;) {
    PART_RE.lastIndex = at;
    const m = PART_RE.exec(s);
    if (!m) { if (!s.slice(at).trim()) break; return 'it has more than plain commands and plain values (such as a variable, bracket, redirection or comment)'; }
    at = PART_RE.lastIndex;
    if (m.groups.sep) commands.push([]); else commands.at(-1).push(m.groups);
  }
  const used = commands.filter(c => c.length);
  if (!used.length || /\|[ \t]*(?:[;|\n]|$)|^\||[;\n][ \t]*\|/.test(s.replace(/'[^'\n]*'|"[^"\n]*"/g, 'x'))) return 'it has an unfinished step';
  for (const [first, ...rest] of used) {
    if (rest.some(x => x.call)) return 'it starts a program in the middle of a step';
    const raw = first.call ? first.call.replace(/^&[ \t]*/, '').slice(1, -1) : first.arg, values = rest.map(x => x.arg.replace(/["']/g, ''));
    let name = raw.toLowerCase();
    if (values.some(x => /(?<![a-z])(?:function|alias|env|variable):/i.test(x))) return 'it could change what a later command means';
    if (PHONE_CMDLETS.has(name)) {
      if (values.some(x => /^-(?:co(?!n|mpr)\w*|ci\w*|cn)(?::|$)/i.test(x))) return 'it is for another computer';
    } else {
      if (name === TAILSCALE) name = 'tailscale';
      else if (name === 'tailscale' || name === 'tailscale.exe') return 'Tailscale must be started by its full path, C:\\Program Files\\Tailscale\\tailscale.exe';
      else {
        if (name.startsWith(SYSTEM32)) { name = name.slice(SYSTEM32.length); if (!name.endsWith('.exe')) name = ''; }
        if (name !== 'sc.exe') name = name.replace(/\.exe$/, '');
      }
      const use = Object.hasOwn(PHONE_TOOLS, name) && PHONE_TOOLS[name];
      if (!use) return `"${raw.slice(0, 60)}" isn't on the list of Windows commands that can be read in full`;
      // Windows PowerShell passes these on wrongly, so the tool could see other words than the ones shown.
      if (rest.some(x => /'[^']*"[^']*'|\\["']|""|''/.test(x.arg)) || values.includes('--%')) return 'it has quotes the tool could read differently';
      if (!use.test(values.join(' '))) return `this use of ${name} isn't one that can be read in full`;
    }
    if (RUN_LATER.has(name) && values.some(x => PROGRAM_RE.test(x))) return 'it sets a program or script that could run later';
  }
  return '';
}
export function phoneRoute(command) {
  const no = reason => ({ ok: false, reason, phrase: '', warnings: [] }), s = String(command ?? '');
  if (s !== s.trim() || !/^[\x20-\x7e\n]+$/.test(s) || / {9}|\n{3}/.test(s)) return no('it has characters, blank space or blank lines that could hide something on a phone');
  if (s.length > MAX_COMMAND_CHARS) return no(`it is longer than ${MAX_COMMAND_CHARS} characters, too long to read on a phone; split it into steps`);
  if (irreversibleReason(s)) return no(NOT_BY_PHONE);
  const forms = [s, plainForm(s)];
  const unclear = unreadable(s);
  if (unclear) return no(`${unclear}, so the phone could not show what would really run. Send plain Windows commands, or ask a second agent`);
  const hold = autoHoldReason(s), deletes = forms.some(x => DELETES_RE.test(x)), warnings = [];
  if (hold) warnings.push(`It ${hold}.`);
  if (deletes) warnings.push('It deletes or removes something. That may not be possible to undo.');
  const words = approvalPhrase(s);
  return { ok: true, reason: '', warnings, phrase: words ? `${words}${deletes ? ' and delete this for good' : ''}` : deletes ? 'yes, delete this for good' : '' };
}
// What the passkey signs: the request file's own hash, joined to the words and warnings when there are any. So a page that
// showed other warnings than this helper worked out has signed something else, and its yes is refused.
export const phoneDigest = (requestSha256, { phrase = '', warnings = [] } = {}) => phrase || warnings.length ? sha256(JSON.stringify(['face-id-v2', requestSha256, phrase, warnings])) : requestSha256;

export const LOOK_AGAIN = 'the yes was last seen too long ago; look it up again';
export function approveByRecord(id, { requestSha256 = '', record = null, by = '', env = process.env, now = Date.now(), seenAt = now } = {}) {
  const file = readRequestFile(id, env);
  if (!file) return { ok: false, reason: `no request ${id}` };
  const { req } = file;
  const d = dirs(env);
  if (existsSync(path.join(d.used, req.id)) || existsSync(path.join(d.denials, req.id))) return { ok: false, reason: `request ${id} already ran or was refused` };
  if (sha256(req.command) !== req.sha256) return { ok: false, reason: 'request file was altered' };
  const bad = hashProblem(requestSha256, file.requestSha256);
  if (bad) { log(d, { event: 'approve_refused', id: req.id, reason: bad }); return { ok: false, reason: bad }; }
  const self = selfApprovalProblem(req.by, by, { required: true });
  if (self) { log(d, { event: 'approve_refused', id: req.id, reason: 'self-approval', by: String(by).slice(0, 80) }); return { ok: false, reason: self }; }
  const check = checkCommand(req.command);
  if (!check.ok) return { ok: false, reason: check.reason };
  const problem = recordProblem(record, req, file.requestSha256, by, { env, now });
  if (problem) { log(d, { event: 'approve_refused', id: req.id, reason: 'record', detail: problem.slice(0, 120) }); return { ok: false, reason: problem }; }
  if (!Number.isFinite(seenAt) || seenAt > now || seenAt + RECORD_LEASE_MS <= now) return { ok: false, reason: LOOK_AGAIN };
  const expires = Math.min(seenAt + RECORD_LEASE_MS, v2Time(record.expires_at, 'expires_at'));
  const rec = { id: req.id, sha256: req.sha256, request_sha256: file.requestSha256, expires, kind: 'record', record,
    by: String(by).slice(0, 80), approved: new Date(now).toISOString() };
  writeFileSync(path.join(d.approvals, `${req.id}.json`), JSON.stringify(rec, null, 2));
  log(d, { event: 'approve_record', id: req.id, by: rec.by, record_id: String(record.id).slice(0, 64), expires: new Date(expires).toISOString() });
  return { ok: true, request: req, expires };
}

export function approveInChat(id, { requestSha256 = '', quote = '', where = '', by = '', env = process.env, now = Date.now(), ttlMs = JOSH_TTL_MS } = {}) {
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
  const self = selfApprovalProblem(req.by, by, { required: true });
  if (self) { log(d, { event: 'approve_refused', id: req.id, reason: 'self-approval', by: String(by).slice(0, 80) }); return { ok: false, reason: self }; }
  const check = checkCommand(req.command);
  if (!check.ok) return { ok: false, reason: check.reason };
  const unsigned = unsignedQuoteProblem(req.command);
  if (unsigned) { log(d, { event: 'approve_refused', id: req.id, reason: 'unsigned-quote-non-routine' }); return { ok: false, reason: unsigned }; }
  if (req.command.length > MAX_COMMAND_CHARS) return { ok: false, reason: `command longer than ${MAX_COMMAND_CHARS} characters, too long to show Josh in one message` };
  if (everydayHold(req.command) && anonymousRequester(req.by)) return { ok: false, reason: 'the request names no requesting agent; file it again with --by' };
  const quoteKept = words.slice(0, 500), whereKept = place.slice(0, 200);
  // Recording the same yes again does not start a new 24 hours: they count from when it was first recorded.
  let since = now;
  try {
    const old = JSON.parse(readFileSync(path.join(d.approvals, `${req.id}.json`), 'utf8'));
    const first = Date.parse(old.approved);
    if (old.kind === 'chat' && old.request_sha256 === file.requestSha256 && old.quote === quoteKept && old.where === whereKept && first < now) since = first;
  } catch {}
  const expires = Math.min(now + ttlMs, since + JOSH_TTL_MS);
  if (expires <= now) return { ok: false, reason: 'this yes was first recorded more than 24 hours ago; ask Josh again' };
  const rec = { id: req.id, sha256: req.sha256, request_sha256: file.requestSha256, expires, kind: 'chat', quote: quoteKept, where: whereKept,
    by: String(by || 'agent').slice(0, 80), approved: new Date(since).toISOString() };
  writeFileSync(path.join(d.approvals, `${req.id}.json`), JSON.stringify(rec, null, 2));
  log(d, { event: 'approve_chat', id: req.id, by: rec.by, expires: new Date(expires).toISOString() });
  return { ok: true, request: req, expires };
}

// Josh, 19 Dec 2026 17:51 AWST (plan Q25, "yes, automatic checker", JOSA-953 a): routine admin commands pass the automatic
// rule checker above with no wait and no second agent. A risky (held) command, one that changes security settings,
// accounts or remote access, waits for a DIFFERENT agent to approve it here (or for Josh's signed typed words via approve-by-record).
// Josh, 22 Dec 2026: a disk, boot or restore-point command is never approved here, nor from a phone since 31 Dec 2026: he runs it himself.
// No agent ever approves its own request, and an agent approval is never accepted for a routine command.
export function approveByAgent(id, { requestSha256 = '', where = '', by = '', env = process.env, now = Date.now(), ttlMs = APPROVAL_TTL_MS } = {}) {
  const place = String(where).trim();
  if (!place) return { ok: false, reason: 'say where the second agent reviewed it with --where (Paperclip task or comment)' };
  if (!autoApproveEnabled(env)) return { ok: false, reason: "auto mode is off on this PC, so only Josh's yes in chat approves a command" };
  if (!chatApprovalsEnabled(env)) return { ok: false, reason: 'agent approvals are switched off on this PC (chat-approvals marker missing)' };
  const file = readRequestFile(id, env);
  if (!file) return { ok: false, reason: `no request ${id}` };
  const { req } = file;
  if (anonymousRequester(req.by)) return { ok: false, reason: 'the request names no requesting agent (filed without --by), so a second agent cannot be told apart; file it again with --by' };
  const d = dirs(env);
  if (existsSync(path.join(d.used, req.id)) || existsSync(path.join(d.denials, req.id))) return { ok: false, reason: `request ${id} already ran or was refused` };
  if (sha256(req.command) !== req.sha256) return { ok: false, reason: 'request file was altered' };
  const bad = hashProblem(requestSha256, file.requestSha256);
  if (bad) { log(d, { event: 'approve_refused', id: req.id, reason: bad }); return { ok: false, reason: bad }; }
  const self = selfApprovalProblem(req.by, by, { required: true });
  if (self) { log(d, { event: 'approve_refused', id: req.id, reason: 'self-approval', by: String(by).slice(0, 80) }); return { ok: false, reason: self }; }
  const owner = ownerWordsProblem(req.command);
  if (owner) { log(d, { event: 'approve_refused', id: req.id, reason: 'irreversible-needs-owner-words', by: String(by).slice(0, 80) }); return { ok: false, reason: owner }; }
  if (!autoHoldReason(req.command) && !everydayHold(req.command)) return { ok: false, reason: 'this command is routine: the automatic checker handles it, no second agent is needed' };
  const check = checkCommand(req.command);
  if (!check.ok) return { ok: false, reason: check.reason };
  const expires = now + Math.min(ttlMs, APPROVAL_TTL_MS);
  const rec = { id: req.id, sha256: req.sha256, request_sha256: file.requestSha256, expires, kind: 'agent', where: place.slice(0, 200),
    by: String(by).trim().slice(0, 80), approved: new Date(now).toISOString() };
  writeFileSync(path.join(d.approvals, `${req.id}.json`), JSON.stringify(rec, null, 2));
  log(d, { event: 'approve_agent', id: req.id, by: rec.by, expires: new Date(expires).toISOString() });
  return { ok: true, request: req, expires };
}

// Auto mode (Josh, 13 Dec 2026: "try and automate ... give yourself and all agents access to have maximal and full
// control"; default since 19 Dec 2026). Unless the admin-only marker auto-approve.off exists (install-admin-broker.ps1
// -NoAutoApprove writes it), the elevated task approves a filed request by itself when it passes checkCommand (no hidden commands, no guard/hook/
// broker changes, vital hardstops, ESTOP) and is not on the hold list below. Held commands, which switch off Windows
// security or change who is an administrator, need a DIFFERENT agent (approve-by-agent) or Josh's signed typed words. Every auto approval is logged.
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
// Josh, 19 Dec 2026 (guard strip): the hold list is trimmed to core lines: lockout protection (Defender, firewall,
// remote access, Tailscale, Windows accounts) and irreversible disk, boot, BitLocker, restore-point and shadow-copy
// changes. UAC, execution policy and restart/shutdown/logoff no longer wait for Josh.
// 20 Dec 2026 (Grok audit JOSA-1400, within the kept lockout lines): Defender exclusion paths, cloud protection, sample
// submission, controlled-folder and network protection; firewall rules with no direction (Windows defaults to inbound),
// re-enabled rules and netsh port forwards; net1.exe; and remote-desktop tools (AnyDesk, TeamViewer, RustDesk,
// ScreenConnect) are held too. UAC stays unheld (Josh, 19 Dec).
// >>> shared hold rules: identical in ai-rules scripts/admin-broker/admin-core.mjs and agent-estate
// >>> pc/adapters/owner-approval.mjs. Change both together; a test in each repo compares them.
const rx = (...parts) => new RegExp(parts.map(p => p.source ?? p).join('|'), 'i');
// "a, then later b". The gap never steps over another a, so a long text is read once, not once per a. That finds exactly
// the same texts as a[\s\S]*b (or a[^stop]*b): if any a comes before b, the last such a does.
const gap = (a, b, stop = '') => new RegExp(`(?:${a})(?:(?!${a})${stop ? `[^${stop}]` : '[\\s\\S]'})*?(?:${b})`, 'i');
const AUTO_HOLD = [
  [rx(gap(String.raw`(?:Set|Add|Remove)-MpPreference`, String.raw`-(?:Disable|Exclusion|MAPSReporting|SubmitSamplesConsent|EnableControlledFolderAccess|ControlledFolderAccess|EnableNetworkProtection|PUAProtection|CloudBlockLevel|AttackSurfaceReduction)`),
    /DisableAntiSpyware|DisableRealtimeMonitoring/, gap('Uninstall-WindowsFeature', 'Defender'), gap('MpCmdRun', String.raw`-(?:RemoveDefinitions|DisableService)`),
    /\bWinDefend\b|\bSense\b|\bWdNisSvc\b|\bWdFilter\b|Windows Defender|Microsoft\\Windows Defender|Tamper\s*Protection/), 'switches off, reconfigures or carves out Microsoft Defender'],
  // An outbound rule is free. The look-ahead stops at the next New-NetFirewallRule, which is then judged itself.
  [rx(/Set-NetFirewallProfile|Disable-NetFirewallRule|Remove-NetFirewallRule|New-NetFirewallRule(?![^;|&\n]*?(?:New-NetFirewallRule|-Direction\s+['"]?Out))|Enable-NetFirewallRule|netsh(?:\.exe)?\s+interface\s+portproxy/,
    gap('Set-NetFirewallRule', String.raw`-(?:Action\s+Allow|Enabled|Direction)`), /netsh(?:\.exe)?\s+(?:advfirewall|firewall)|\bMpsSvc\b|\bBFE\b|FirewallPolicy|EnableFirewall/), 'changes the firewall or opens an inbound port'],
  [rx(/\bnet1?(?:\.exe)?\s+(?:user|localgroup|accounts)\b|-LocalGroup(?:Member)?\b|-LocalUser\b/, gap(String.raw`\bwmic\b`, 'useraccount'), /lusrmgr|DirectoryServices\.AccountManagement|\[ADSI\]|WinNT:\/\//), 'creates or changes a Windows account or group'],
  [/\b(?:Format-Volume|Clear-Disk|Initialize-Disk|(?:New|Set|Resize|Remove)-Partition|Set-Disk|diskpart|format(?:\.com)?\s+[a-z]:|bcdedit|bcdboot|reagentc|manage-bde|(?:Disable|Suspend)-BitLocker|cipher(?:\.exe)?\s+\/w|vssadmin|wbadmin|Remove-ComputerRestorePoint|Disable-ComputerRestore)\b/i, 'touches disks, partitions, boot or recovery settings, BitLocker, restore points or shadow copies'],
  [/Enable-PSRemoting|\bwinrm\b|\bAnyDesk\b|\bTeamViewer\b|\bRustDesk\b|\bScreenConnect\b|WSMan:|sshd_config|\bsshd\b|OpenSSH\.Server|RDP-Tcp|fDenyTSConnections|TermService|Terminal Server/i, 'changes remote access to the PC'],
  [gap(String.raw`\b(?:icacls|takeown|Set-Acl)\b`, String.raw`ProgramData|[\\/]Windows\b|Program Files|(?:^|\s)['"]?[A-Za-z]:[\\/]?['"]?(?:\s|$)`, String.raw`;|\n`), 'changes permissions on a system folder (it could let any process change what runs elevated)'],
  [rx(/\btailscale(?:\.exe)?\s+(?:down|logout|up|set|serve|funnel|switch|login)\b/, gap('(?:Stop|Set|Restart|Remove)-Service', 'Tailscale', String.raw`;|\n`), /sc(?:\.exe)?\s+(?:stop|config|delete)\s+Tailscale/), 'changes Tailscale, the cloud link to the PC'],
];
// Josh, 22 Dec 2026: a command that wipes a disk always needs his own typed yes, for every agent; another agent can never
// approve it. This is the disk line above plus the forms below: volumes, partitions, boot and recovery tools, BitLocker,
// restore points, raw device writes, and deleting everything on a drive (a drive root, never an ordinary folder).
export const IRREVERSIBLE_HARD_LINE = 'unrecoverable-delete';
const DISK_HOLD = AUTO_HOLD.find(([, why]) => why.startsWith('touches disks'));
const PART = String.raw`;|&\n`; // one command of a line
// A whole drive: D:, D:\, D:\*, the system drive variable, an admin share or a WSL mount. D:\folder is not one.
const ROOT = String.raw`(?:\\\\[.?]\\)?(?:(?<!\w)[a-z]:|\$\{?env:(?:SystemDrive|HomeDrive)\}?|%(?:SystemDrive|HomeDrive)%|\\\\[\w.-]+\\[a-z]\$|(?<![\w.])\/mnt\/[a-z](?![\w.-]))[\\/.]*\**(?:\.\*)?(?=[\s"',;|&)}\]>]|$)`;
// The format command: its name, then switches, separators or -ArgumentList, then a drive. dotnet format and ruff format
// are code formatters.
const FMT = String.raw`(?<![\w$.-])format(?:\.com|\.exe)?`;
const FMT_CMD = String.raw`(?<!\b(?:dotnet|ruff)(?:\.exe)?[ \t]{1,3})${FMT}(?=[\s,(@\/])`;
const FMT_DRIVE = String.raw`[a-z]:(?:\\?(?=["'\x60;|&)}\]<>,\r\n]|[ \t]*(?:$|[\r\n"'\x60;|&)}\]<>,])|[ \t]+[\/$%#@(-])|(?=\/(?:[a-z](?![\w-])|fs:|dax|logsize|norepair|txf|devdrv|sha256)))|\\\\[.?]\\`;
const DEL = String.raw`(?<![\w$.-])(?:Remove-Item|ri|rm|rmdir|rd|(?<!\/)del|erase)(?:\.exe)?(?![\w.:=-])`;
// A plain name filter, such as -Include *.tmp, means some files, not the whole drive.
// A variable, comment or sub-expression in it could be empty, so none is accepted there.
const ONLY_SOME = String.raw`\s-(?:Include|Filter)\s+["']?[^\s"',;|&$#(]*\w[^\s"',;|&$#(]*["']?(?!\s*,)(?=[\s;|)}]|$)`;
const DEVICE = String.raw`\/dev\/(?!(?:null|zero|full|stdout|stderr|stdin|tty|pts|shm|fd)\b)`;
const BLOCK_DEVICE = String.raw`\/dev\/(?:[shv]d[a-z]|xvd[a-z]|nvme\d|mmcblk\d|md\d|dm-\d|loop\d|disk\/|mapper\/|r?disk\d)`;
const LIST = String.raw`(?<![\w$.-])(?:Get-ChildItem|gci|ls|dir|Get-Item|gi)`;
// Pipe stages that pass every item on, then a delete.
const PIPED_DEL = String.raw`(?:\|\s*(?:(?:Select-Object|select|Sort-Object|sort)\b[^|;&\n]{0,200}|(?:%|ForEach-Object|foreach)\s*(?:\{[^{}|\n]{0,200}\}|\w+)\s*)){0,3}\|\s*(?:(?:%|ForEach-Object|foreach)\s*\{\s*)?${DEL}`;
// "delete ... D:\\": the drive is one of the delete command's own arguments. Two ordinary words may stand between them, or
// none before a bare D:, so a sentence that mentions a delete and later a drive is not a command.
const DEL_RE = new RegExp(DEL, 'gi'), ROOT_RE = new RegExp(ROOT, 'gi'), ONLY_SOME_RE = new RegExp(ONLY_SOME, 'i');
const ONLY_SOME_AFTER = new RegExp(String.raw`^["']?[^;|&\n$#(]{0,300}?${ONLY_SOME}`, 'i');
const deletesRoot = { test(text) {
  for (const { 0: part } of text.matchAll(/[^;|&\n]+/g)) {
    const dels = [...part.matchAll(DEL_RE)].map(m => m.index + m[0].length);
    if (!dels.length) continue;
    let next = 0;
    for (const m of part.matchAll(ROOT_RE)) {
      while (next < dels.length && dels[next] <= m.index) next++;
      if (!next) continue;
      const between = part.slice(dels[next - 1], m.index);
      if (between.length > 2000) continue;
      const words = between.replace(/"[^"]*"|'[^']*'/g, ' ').replace(/(\s-\w+)\s+\w+(?=\s)/g, '$1').split(/\s+/).filter(w => /^\W*\w+(?:-\w+)*[^\w\\\/.*$:]*$/.test(w) && !/^[-\/]/.test(w));
      if (words.length > (/[\\/$%*]/.test(m[0]) ? 2 : 0)) continue;
      const end = m.index + m[0].length;
      if (!ONLY_SOME_AFTER.test(part.slice(end, end + 700))) return true;
    }
  }
  return false;
} };
// "go to a drive root, then delete everything here", read in order. Going to any other place ends it.
const HERE_STEP = new RegExp(String.raw`(?<![\w$.\\/-])(?:(?:Set-Location|sl|cd|chdir|Push-Location|pushd)(?:\.exe)?(?:\s+(?:\/d|-(?:Literal)?Path))?\s*(?<to>"[^"\n]*"|'[^'\n]*'|[^\s"';|&)}]+)|(?<back>Pop-Location|popd)\b)|(?<del>${DEL})(?<args>[^;|&\n]{0,2000})|(?<list>${LIST})(?=(?:\s+(?:-\w+|\*|\.))*\s*${PIPED_DEL})`, 'gi');
const TO_ROOT = new RegExp(String.raw`^(?:${ROOT}|[\\/]$)`, 'i');
const HERE_ALL = /(?:^|[\s,"'(])(?:\.[\\/])?(?:\*(?:\.\*)?|\.[\\/]?)(?=[\s"',)}]|$)/;
const deletesHere = { test(text) {
  let atRoot = false;
  for (const { groups: g } of text.matchAll(HERE_STEP)) {
    if (g.to) { const to = g.to.replace(/["']/g, ''); if (!/^\.{1,2}[\\/]?$/.test(to)) atRoot = TO_ROOT.test(to); }
    else if (g.back) atRoot = false;
    else if (atRoot && (g.list || (HERE_ALL.test(g.args) && !(ONLY_SOME_RE.test(g.args) && !/[$#(]/.test(g.args))))) return true;
  }
  return false;
} };
const DISK_MORE = [
  new RegExp(String.raw`${FMT_CMD}[(@]*(?:[\s,][(@]*(?:-a\w*:?)?|\/(?:(?!${FMT}(?:[\s\/]|$))[^\s,\/])*)*(?:${FMT_DRIVE})`, 'i'),
  new RegExp(String.raw`${FMT_CMD}(?:\s+\/(?:(?!${FMT}(?:\s|$))\S)+)*\s+(?:${FMT_DRIVE})`, 'i'), // the same with any text inside a switch
  gap(FMT_CMD, String.raw`\/(?:q|fs:\w+)(?![\w-])`, PART),
  /\b(?:(?:Reset|Remove)-PhysicalDisk|Remove-VirtualDisk|(?:New|Remove)-StoragePool|diskshadow|systemreset|(?:Add|Remove)-PartitionAccessPath|(?:New|Initialize)-Volume|mbr2gpt|bootsect|bootrec|(?:Enable|Disable|Suspend|Lock|Clear|Add|Remove)-BitLocker\w*|Restore-Computer|SRRemoveRestorePoint)\b/i,
  gap(String.raw`\bmountvol\b`, String.raw`\/[dprnes]\b|\\\\[.?]\\`, PART),
  gap(String.raw`\bshadowcopy\b`, String.raw`\bdelete\b`, PART),
  gap(String.raw`\bwmic\b`, String.raw`\bcall\s+format\b`),
  gap(String.raw`\bWin32_Volume\b`, String.raw`\bFormat\b\s*(?:\(|$)`),
  new RegExp(String.raw`\bof=(?:[\\/]{2}[.?][\\/]|${DEVICE})|>\s*${BLOCK_DEVICE}`, 'i'),
  gap(String.raw`(?<![\w$.-])(?:mkfs(?:\.\w+)?|mke2fs|mkswap|mkntfs|wipefs|parted|sgdisk|sfdisk|blkdiscard|badblocks|cryptsetup|shred|tee|cp|[cg]?fdisk(?!\s+(?:-l|--list)\b))(?![\w.-])`, DEVICE, PART),
  deletesRoot,
  deletesHere,
  new RegExp(String.raw`${DEL}(?:\s+[-\/][\w-]+){0,12}\s+["']?[\\/]\**(?:\.\*)?(?=["';|&)\r\n]|[ \t]*(?:$|["';|&)#\r\n-]))`, 'i'),
  new RegExp(String.raw`${LIST}(?:\s+-\w+){0,8}\s+["']?${ROOT}["']?(?:\s+-(?:Recurse|r|Force|fo|File|Directory|Hidden)\b){0,8}\s*${PIPED_DEL}`, 'i'),
  new RegExp(String.raw`\b(?:rmtree|Delete(?:Folder|File|Directory)?|rmSync|rmdirSync|rimraf|rmdir|rm)\s*\(\s*(?:Path\(\s*)?(?:[rbu]{0,2}["'])?${ROOT}`, 'i'),
  new RegExp(String.raw`\brobocopy(?:\.exe)?(?=[^;|&\n]{0,600}?\/(?:mir|purge)\b)\s+(?:"[^"\n]{0,300}"|[^\s"]{1,300})\s+["']?${ROOT}`, 'i'),
  gap(String.raw`\bsdelete(?:64)?(?:\.exe)?\b`, String.raw`\s[-\/][zc]\b|${ROOT}`, PART),
];
// Held when every part is somewhere in the text, in any order.
const CALL = String.raw`\b(?:Invoke-(?:Cim|Wmi)Method|icim|iwmi)\b`;
const DISK_ALL = [
  [/(?<![\w$.-])(?<!\/\/)format\.com\b/i, new RegExp(String.raw`${ROOT}|\/(?:q|y|fs:\w+)(?![\w-])`, 'i')],
  [gap(String.raw`\b(?:Start-Process|saps)\b`, String.raw`(?<!\b(?:run|dotnet|ruff)[ \t]{1,3})${FMT}(?![\w.:=-])`, PART), new RegExp(ROOT, 'i')],
  [/\bWin32_Volume\b/i, new RegExp(CALL, 'i'), /\bFormat\b(?![-:.])/i],
  [/\bWin32_EncryptableVolume\b/i, new RegExp(String.raw`${CALL}|\bcall\b|\.(?!Get)[a-z]\w*\s*\(`, 'i')],
  [/\bWin32_ShadowCopy\b/i, /\bDelete\b|Remove-(?:CimInstance|WmiObject)|\b(?:rcim|rwmi)\b/i],
  [/\bMSFT_(?:Disk|PhysicalDisk|VirtualDisk|StoragePool|Partition|Volume)\b/i, /Invoke-(?:Cim|Wmi)Method|Remove-(?:CimInstance|WmiObject)|\b(?:icim|iwmi|rcim|rwmi)\b|\.(?:Clear|Initialize|Format|Delete\w*|Reset|Offline|CreatePartition|Resize)\s*\(/i],
  [/\bSystemRestore\b/i, /\bDisable(?:SR|Config)\b|\.(?:Disable|Restore)\s*\(|-(?:MethodName|Name)\s+["']?(?:Disable|Restore)\b/i],
  [/PhysicalDrive|Harddisk\d+Partition\d|[\\/]{2}[.?][\\/]{1,2}[a-z]:(?![\\/]{1,2}[\w.])/i, /\bOpen\s*\(|\bOpenWrite\b|FileStream|\bCreateFile|\bWriteAll|\bWrite(?:Bytes|File)?\s*\(|\b(?:Set-Content|Add-Content|Out-File|Copy-Item|x?copy|cp|tee)\b|>\s*["']?[\\/]{2}[.?]/i],
  [new RegExp(BLOCK_DEVICE, 'i'), /\bopen\s*\(/i],
];
// Checks that only read, and only when the whole text is that one plain call: no path, quote, variable, second command or
// other character. `manage-bde -protectors -get` is not here because it prints recovery keys.
const READ_ONLY_RE = /^[ \t]*(?:manage-bde(?:\.exe)?[ \t]+-status(?:[ \t]+[a-z]:)?|vssadmin(?:\.exe)?[ \t]+list[ \t]+(?:shadows|shadowstorage|volumes|providers|writers)(?:[ \t]+\/for=[a-z]:)?|bcdedit(?:\.exe)?[ \t]+\/enum(?:[ \t]+(?:active|all|firmware|bootapp|bootmgr|osloader))?(?:[ \t]+\/v)?|reagentc(?:\.exe)?[ \t]+\/info|wbadmin(?:\.exe)?[ \t]+get[ \t]+(?:versions|status|disks))[ \t]*$/i;
// One plain quoted sentence that is printed or used as a commit message, with nothing in it that a shell would act on.
// It frees only the forms in DISK_MORE and DISK_ALL, never the disk line itself.
const PLAIN_TEXT_RE = /^[ \t]*(?:git(?:\.exe)?[ \t]+commit[ \t]+-a?m|Write-Output|Write-Host|echo)[ \t]+(?:"[\w \t.,:?!()\\\/*=+@#-]*"|'[\w \t.,:?!()\\\/*=+@#-]*')[ \t]*$/i;
// The same text with continued lines and strings joined, and quotes and shell escape marks taken out, so Clear-Di`sk or
// disk^part still reads.
const unquoted = s => s.replace(/[`^]\r?\n/g, ' ').replace(/["']\s*\+\s*["']/g, '').replace(/[`^"']/g, '');
export function irreversibleReason(command) {
  const s = String(command ?? '');
  if (READ_ONLY_RE.test(s)) return '';
  const forms = [s, unquoted(s)];
  if (forms.some(x => DISK_HOLD[0].test(x))) return DISK_HOLD[1];
  if (PLAIN_TEXT_RE.test(s)) return '';
  return forms.some(x => DISK_MORE.some(re => re.test(x)) || DISK_ALL.some(all => all.every(re => re.test(x)))) ? DISK_HOLD[1] : '';
}
function holdReason(command) {
  const s = String(command ?? '');
  if (READ_ONLY_RE.test(s)) return '';
  const hit = AUTO_HOLD.find(([re]) => re.test(s));
  return hit ? hit[1] : irreversibleReason(s);
}
// <<< shared hold rules
// Josh, 31 Dec 2026: "I approve the PC admin helper also holding protected commands when they're written in quotes." The same
// rules, read again with quotes and escape marks taken out, so "netsh" advfirewall or tail`scale down is held like the plain form.
export function autoHoldReason(command) {
  const s = String(command ?? '');
  return holdReason(s) || (PLAIN_TEXT_RE.test(s) ? '' : holdReason(plainForm(s)));
}
// Josh, 1 Jan 2027: "Only everyday PC admin commands may run by themselves. Anything else needs a second agent's yes first."
// Everyday means every statement is one of these, spelled plainly: no path, variable, bracket, script or other computer. The
// hold list and checkCommand still apply on top.
const WORD = String.raw`(?:[A-Za-z0-9_][\w.@-]*|"[A-Za-z0-9_][\w .@-]*"|'[A-Za-z0-9_][\w .@-]*')`;
const WORDS = String.raw`${WORD}(?:[ \t]*,[ \t]*${WORD}){0,9}`;
const VIEW = String.raw`(?:[ \t]*\|[ \t]*(?:Select-Object(?:[ \t]+(?:-Property[ \t]+)?${WORDS})?(?:[ \t]+-(?:First|Last)[ \t]+\d{1,4})?|Sort-Object[ \t]+${WORDS}(?:[ \t]+-Descending)?|Format-(?:List|Table)(?:[ \t]+${WORDS})?(?:[ \t]+-AutoSize)?|ConvertTo-Json(?:[ \t]+-Depth[ \t]+\d)?|Measure-Object|Out-String))`;
const LOOK = '(?:Date|Service|Process|ScheduledTask|ScheduledTaskInfo|MpPreference|MpComputerStatus|NetAdapter|NetIPAddress|NetIPConfiguration|NetIPInterface|NetTCPConnection|NetFirewallRule|NetFirewallProfile|Volume|Disk|PhysicalDisk|HotFix|ComputerInfo|WinEvent|EventLog)';
const EVERYDAY = [
  // Looking: named things and simple views only, never a file, a filter script or another computer.
  String.raw`Get-${LOOK}(?:[ \t]+(?:-(?:Name|DisplayName|TaskName|LogName|ServiceName|InterfaceAlias|State|AddressFamily)[ \t]+)?${WORDS})?(?:[ \t]+-(?:MaxEvents|Newest|Id|LocalPort)[ \t]+\d{1,5})?${VIEW}{0,3}`,
  // Starting or restarting one named service or scheduled task.
  String.raw`(?:Start|Restart)-Service(?:[ \t]+-Name)?[ \t]+${WORD}(?:[ \t]+-(?:Force|PassThru)){0,2}`,
  String.raw`Start-ScheduledTask[ \t]+(?:-TaskName[ \t]+)?${WORD}`,
  String.raw`powercfg(?:\.exe)?[ \t]+(?:\/l|\/list|\/getactivescheme|\/(?:change|x)[ \t]+(?:monitor|standby|hibernate|disk)-timeout-[ad]c[ \t]+\d{1,4})`,
  String.raw`ipconfig(?:\.exe)?(?:[ \t]+\/(?:all|flushdns))?`,
  String.raw`w32tm(?:\.exe)?[ \t]+\/(?:resync|query[ \t]+\/status)`,
  String.raw`Write-Output[ \t]+${WORD}`,
  String.raw`\[(?:System\.)?Diagnostics\.Process\]::GetCurrentProcess\(\)\.PriorityClass[ \t]*=[ \t]*'Normal'`,
].map(x => new RegExp(`^${x}$`, 'i'));
export const NOT_EVERYDAY = "isn't on the short list of everyday commands";
export function everydayHold(command) {
  const s = String(command ?? '');
  if (s.length > MAX_COMMAND_CHARS || /[^\x20-\x7e\t\r\n]/.test(s)) return NOT_EVERYDAY;
  if (READ_ONLY_RE.test(s)) return '';
  const parts = s.split(/;|\r?\n/).map(x => x.trim()).filter(Boolean); // no allowed form has ; or a new line inside it
  return parts.length && parts.length <= 12 && parts.every(x => x.length <= 300 && EVERYDAY.some(re => re.test(x))) ? '' : NOT_EVERYDAY;
}
// What to tell the agent that filed one: Josh is not asked, a second agent is.
export const secondAgentRoute = (req, requestSha256) => `A different agent (not the one that filed it) reads the exact command and approves it: node scripts/admin-broker/admin.mjs approve-by-agent ${req.id} --sha256 ${requestSha256} --by <agent> --where "<Paperclip task or comment>". Josh doesn't need to be asked`;
// PowerShell also takes curly quotes as quotes, and runs & ("netsh") as & netsh.
function plainForm(s) {
  return unquoted(s.replace(/[\u201c-\u201e]/g, '"').replace(/[\u2018-\u201b]/g, "'").replace(/([&.]\s*)\(\s*([^()\n]*?)\s*\)/g, '$1$2'));
}
function ownerWordsProblem(command) {
  const why = irreversibleReason(command);
  return why ? `a command that ${why} is not run here: ${NOT_BY_PHONE}` : '';
}
// The ask to send Josh, ready to copy. The notary reads the ref only as the last line, on its own. For a hard line his
// reply must share two words with the ask, so the ask says in plain words what it is about.
export function approvalAsk(req, requestSha256) {
  const q = adminApprovalRequest(req, requestSha256);
  const ref = `Approval ref: target=${q.target} step=${q.step}${q.hard_line ? ` hard=${q.hard_line}` : ''}`;
  return { ref, ask: `${ASK_INTRO}\n${req.command}\n${replyLine(req.command)}\n${ref}` };
}
// How a held command can be approved, for `request` and `status`. An unsigned chat quote never approves one, so neither
// text points to approve-in-chat.
export function heldApprovalRoute(req, requestSha256, { auto = true } = {}) {
  if (irreversibleReason(req.command)) return `${NOT_BY_PHONE}.`;
  const { ask } = approvalAsk(req, requestSha256);
  const record = `With the signed record: node scripts/admin-broker/admin.mjs approve-by-record ${req.id} --sha256 ${requestSha256} --by <agent, not the requester> --record <path|json> (lasts 15 seconds: repeat it while his yes stands, or have Hermes Local run scripts/admin-broker/phone_admin.py ${req.id}, which asks him and does this)`;
  const send = `Send him this, with nothing after the last line:\n\n${ask}\n\n`;
  const signed = `a signed record of Josh's typed words can. ${send}${record}`;
  return auto ? `A different agent (not the one that filed it) can approve it: node scripts/admin-broker/admin.mjs approve-by-agent ${req.id} --sha256 ${requestSha256} --by <agent> --where "<Paperclip task or comment>". Or ${signed}`
    : `Auto mode is off, so only ${signed}`;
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
    if (Object.hasOwn(req, 'phoneMachine')) continue;
    const age = now - Date.parse(req.created);
    if (!(age >= 0 && age <= AUTO_MAX_AGE_MS)) continue;
    if (autoHoldReason(req.command) || everydayHold(req.command) || !checkCommand(req.command, { hardstopOpts }).ok) continue; // left for a second agent or Josh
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

function verify(approval, req, requestSha256, key, now, env = process.env) {
  if (!approval || !req || approval.id !== req.id) return 'approval does not match a request';
  if (Object.hasOwn(req, 'phoneMachine') && approval.kind !== 'record') return 'phone request requires signed owner approval';
  if (typeof approval.expires !== 'number' || approval.expires < now) return 'approval expired';
  if (sha256(req.command) !== req.sha256 || approval.sha256 !== req.sha256) return 'command changed after approval';
  // Fail closed: every approval must name the request file's hash as approved, and the file must still hash to it.
  if (typeof approval.request_sha256 !== 'string' || !HEX64_RE.test(approval.request_sha256)) return 'approval is not bound to a request sha256';
  if (approval.request_sha256 !== requestSha256) return 'request file changed after approval (sha256 does not match)';
  // Whatever kind of approval is on file, an irreversible command is refused (a signed record is refused below).
  if (approval.kind !== 'record') {
    const owner = ownerWordsProblem(req.command);
    if (owner) return owner;
  }
  if (approval.kind === 'auto') {
    if (!autoApproveEnabled(env)) return 'auto mode is switched off on this PC';
    const hold = autoHoldReason(req.command);
    if (hold) return `auto mode holds commands that ${hold}; it needs Josh's yes in chat`;
    if (everydayHold(req.command)) return `this command ${NOT_EVERYDAY}; it needs a second agent's yes first`;
    if (approval.expires > now + APPROVAL_TTL_MS) return 'approval lasts too long';
    return '';
  }
  if (approval.kind === 'chat') {
    if (!chatApprovalsEnabled(env)) return 'chat approvals are switched off on this PC';
    if (typeof approval.quote !== 'string' || approval.quote.trim().length < 2) return "chat approval has no words from Josh";
    const unsigned = unsignedQuoteProblem(req.command);
    if (unsigned) return unsigned;
    if (everydayHold(req.command)) {
      // An unsigned note of Josh's words is written by an agent, so here it counts only as that second agent's yes.
      if (anonymousRequester(req.by)) return 'the request names no requesting agent, so a second agent cannot be told apart from it';
      const self = selfApprovalProblem(req.by, approval.by, { required: true });
      if (self) return self;
    }
    if (approval.expires > now + JOSH_TTL_MS) return 'approval lasts too long';
    return '';
  }
  if (approval.kind === 'record') {
    // Re-verified from the stored signed record at run time (signature, expiry, scope, owner-only, self-approval).
    if (!chatApprovalsEnabled(env)) return 'chat approvals are switched off on this PC';
    if (approval.expires > now + RECORD_LEASE_MS) return 'approval lasts too long';
    return recordProblem(approval.record, req, requestSha256, approval.by, { env, now });
  }
  if (approval.kind === 'agent') {
    if (!chatApprovalsEnabled(env)) return 'agent approvals are switched off on this PC';
    if (!autoApproveEnabled(env)) return "auto mode is off on this PC, so only Josh's yes in chat approves a command";
    if (anonymousRequester(req.by)) return 'the request names no requesting agent, so an agent approval cannot be told apart from it';
    if (typeof approval.where !== 'string' || !approval.where.trim()) return 'agent approval does not say where it was reviewed';
    // Re-checked here, so a hand-written approval cannot skip the rules: a named second agent, and only for a risky command.
    const self = selfApprovalProblem(req.by, approval.by, { required: true });
    if (self) return self;
    if (!autoHoldReason(req.command) && !everydayHold(req.command)) return 'agent approval is only for commands that do not run by themselves';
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
export function runApproved({ key, exec, env = process.env, now = null, clock = now === null ? Date.now : () => now, hardstopOpts } = {}) {
  const d = dirs(env);
  const out = [];
  lockPhoneOff(d);
  const auto = autoApproveEnabled(env);
  if (!key && !chatApprovalsEnabled(env) && !auto) { log(d, { event: 'broker_no_key' }); return out; }
  if (auto) autoApprovePending(d, env, clock(), hardstopOpts);
  for (const f of readdirSync(d.approvals).filter(n => n.endsWith('.json'))) {
    const id = f.slice(0, -5);
    if (!ID_RE.test(id) || existsSync(path.join(d.used, id))) continue;
    if (existsSync(path.join(d.denials, id))) {
      try { closeSync(openSync(path.join(d.used, id), 'wx')); } catch { continue; }
      const denied = readRequestFile(id, env);
      if (denied?.req?.phoneMachine) writeFileSync(path.join(d.results, f),
        JSON.stringify({ id, ran: false, request_sha256: denied.requestSha256, reason: 'denied' }), {flag:'wx'});
      log(d, { event: 'refuse', id, reason: 'denied by Josh' });
      out.push({ id, ran: false, reason: 'denied by Josh' });
      continue;
    }
    let approval = null;
    try { approval = JSON.parse(readFileSync(path.join(d.approvals, f), 'utf8')); } catch {}
    // Re-read and re-hash the request now; the command that runs below comes from these same bytes.
    const file = readRequestFile(id, env);
    const req = file?.req ?? null;
    const bad = verify(approval, req, file?.requestSha256 ?? '', key, clock(), env);
    // Only the 15-second lease ran out, not the signature: `wait` renews it, so this is not an answer yet.
    const leaseOnly = why => why === 'approval expired' && req?.phoneMachine && approval?.kind === 'record' && Date.parse(approval.record?.expires_at) > clock();
    if (bad) {
      if (leaseOnly(bad)) continue;
      if (req?.phoneMachine && approval?.kind === 'record' && approval.request_sha256 === file.requestSha256) {
        try { closeSync(openSync(path.join(d.used, id), 'wx')); } catch { continue; }
        writeFileSync(path.join(d.results, f), JSON.stringify({ id, ran: false,
          request_sha256: file.requestSha256, reason: 'refused' }), {flag:'wx'});
      }
      log(d, { event: 'refuse', id, reason: bad, approved_sha256: approval?.request_sha256 ?? null, request_sha256: file?.requestSha256 ?? null });
      out.push({ id, ran: false, reason: bad }); continue;
    }
    if (out.some(o => o.ran)) continue; // one command per broker run, so a long command never meets the task time limit
    // Single use: claim the id before running; a second broker run cannot claim it again.
    try { closeSync(openSync(path.join(d.used, id), 'wx')); } catch { continue; }
    const recheck = checkCommand(req.command, { hardstopOpts });
    // The whole approval is checked again at the last moment (the lease and Josh's signed expiry), so a pause since the
    // check above cannot outlive either.
    const late = recheck.ok ? verify(approval, req, file.requestSha256, key, clock(), env) : '';
    // Nothing has started, so the claim is given back and the next renewal can use it. A no or the off switch is still looked at then.
    if (late && leaseOnly(late)) { try { rmSync(path.join(d.used, id)); continue; } catch {} }
    if (late) Object.assign(recheck, { ok: false, reason: `approval no longer valid at launch: ${late}` });
    if (existsSync(path.join(d.denials, id))) Object.assign(recheck, { ok: false, reason: 'denied by Josh' }); // a no that came after the claim
    if (recheck.ok && req.phoneMachine && phoneIsOff(env)) Object.assign(recheck, { ok: false, reason: 'Face ID approvals are switched off on this PC' }); // the last look, after the claim and every slow check
    if (!recheck.ok) {
      log(d, { event: 'refuse', id, reason: recheck.reason });
      writeFileSync(path.join(d.results, `${id}.json`), JSON.stringify({ id, ran: false, request_sha256:file.requestSha256, reason: recheck.reason }));
      audit(d, env, req, approval, 'refused');
      out.push({ id, ran: false, reason: recheck.reason });
      continue;
    }
    let r;
    try { r = exec(req.command); } catch (e) { r = { code: -1, stdout: '', stderr: String(e?.message ?? e), outcome: 'unknown' }; }
    // launched false: Windows never started it. outcome unknown: it started, but the broker did not see it finish.
    const ran = r.launched !== false;
    const result = { id, ran, request_sha256: file.requestSha256, code: r.code, ...(ran ? {} : { reason: 'the command could not be launched' }), ...(ran && r.outcome ? { outcome: r.outcome } : {}),
      stdout: String(r.stdout ?? '').slice(0, 20_000), stderr: String(r.stderr ?? '').slice(0, 20_000), finished: new Date().toISOString() };
    writeFileSync(path.join(d.results, `${id}.json`), JSON.stringify(result, null, 2));
    log(d, { event: ran ? 'run' : 'launch_failed', id, code: r.code, ...(ran && r.outcome ? { outcome: r.outcome } : {}), sha256: req.sha256 });
    audit(d, env, req, approval, !ran ? 'refused' : r.outcome === 'unknown' ? 'ran:unknown' : r.code === 0 ? 'ran:ok' : `ran:exit-${r.code}`);
    out.push(result);
  }
  return out;
}

/** What the elevated run prints for each command; an outcome nobody saw keeps its marker. */
export const runSummary = results => results.map(r => ({ id: r.id, ran: r.ran, code: r.code, reason: r.reason, outcome: r.outcome }));

export function readResult(id, env = process.env) {
  if (!ID_RE.test(String(id))) return null;
  try { return JSON.parse(readFileSync(path.join(dirs(env).results, `${id}.json`), 'utf8')); } catch { return null; }
}

export function requestState(id, env = process.env) {
  const file = readRequestFile(id, env);
  if (!file) return null;
  const { req } = file;
  const d = dirs(env);
  const result = readResult(id, env);
  if (result) return { state: !result.ran ? 'refused' : result.outcome === 'unknown' ? 'outcome unknown: it started, but the broker did not see it finish; check what it did before filing it again' : 'ran', result };
  if (existsSync(path.join(d.denials, id))) return { state: 'denied by Josh' };
  if (existsSync(path.join(d.used, id))) return { state: 'claimed: the broker has taken it and it may be running; no result yet' };
  // An approval that has lapsed approves nothing, so the request reads as waiting again.
  let live = false;
  try { live = JSON.parse(readFileSync(path.join(d.approvals, `${id}.json`), 'utf8')).expires >= Date.now(); } catch {}
  if (live) return { state: 'approved, runs within a minute while Josh is logged on' };
  const auto = autoApproveEnabled(env);
  const hold = autoHoldReason(req.command);
  // The ref is also its own field, so it can be copied without the text around it.
  if (irreversibleReason(req.command)) return { state: `held: ${NOT_BY_PHONE}` };
  if (hold) return { state: `held: this command ${hold}. ${heldApprovalRoute(req, file.requestSha256, { auto })}`, approval_ref: approvalAsk(req, file.requestSha256).ref, approval_question: approvalAsk(req, file.requestSha256).ask };
  if (auto && everydayHold(req.command)) return { state: `waiting for a second agent: this command ${NOT_EVERYDAY}. ${secondAgentRoute(req, file.requestSha256)}` };
  if (auto) return { state: 'auto mode: runs within a minute while Josh is logged on' };
  return { state: `waiting for Josh's yes in chat (then: admin.mjs approve-in-chat ${id} --sha256 <request_sha256 shown with the command> --quote "<his words>" --where "<chat, time>")` };
}
