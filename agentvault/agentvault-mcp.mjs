#!/usr/bin/env node
// agentvault: a small stdio MCP server that gives an agent blind, read-only use of 1Password vaults through the
// 1Password CLI. Two modes (AGENTVAULT_AUTH):
//   * service (default; cloud and headless): the PC agents' service account. Every vault the service account can
//     see is usable (1Password never lets a service account see Personal/Private/Employee). It refuses without a
//     service-account token, refuses unless `op whoami` reports SERVICE_ACCOUNT, and never uses the desktop app:
//     every op call gets a fresh environment with OP_LOAD_DESKTOP_APP_SETTINGS=false, biometric unlock off, a
//     private empty OP_CONFIG_DIR and no other OP_* variable. If a Personal/Private vault is ever visible to the
//     token, every tool refuses (the token is over-scoped).
//   * desktop (Josh's PC only; Josh's decision 7 Dec 2026): op through the signed-in 1Password desktop app, pinned to
//     one account (AGENTVAULT_ACCOUNT), so every vault Josh can see is usable, Personal included. Each new session
//     needs Josh's approval in the 1Password app; it refuses unless the pinned account is listed by `op account list` (`op whoami` always says "not signed in" with the app).
//   * Pinned vaults (Agent API Keys, Agent Browser Logins) keep their ID+name check: a pinned ID under a different
//     name (renamed) or a pinned name under a different ID (impostor) is refused. Other vaults are used by exact
//     live ID or exact name.
//   * Fill only: never returns a secret value. `run` injects items from every live agent vault (Agent API Keys,
//     Agent Browser Logins and other shared vaults) into ONE child command as env vars, strips every OP_* variable
//     from the child, and redacts the injected values (raw, base64, base64url, URL-encoded, hex, JSON-escaped) from
//     the child's stdout/stderr. In service mode a login, or any Agent Browser Logins item, with no parseable website
//     is refused, because it cannot be checked against the sensitive-site list. `run` never creates, edits or deletes
//     an item (`save` creates, `update` changes one existing item; nothing deletes).
//   * No caller text ever reaches the op command line: vaults and items are resolved to op's own IDs first.
//   * Rate-limit friendly: whoami, vault and item lists are cached briefly, and "Too many requests" starts a
//     cooldown during which no op call is made.
import { spawn } from 'node:child_process';
import { existsSync, lstatSync, mkdtempSync, readFileSync, realpathSync, rmSync, statSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const SERVER_NAME = 'agentvault';
export const SERVER_VERSION = '1.4.0';
export const AUTH_MODES = Object.freeze(['service', 'desktop']);
// 1Password CLI service accounts need op 2.18 or later; major 3 is unknown ground, so it is refused until reviewed.
export const OP_MIN_VERSION = [2, 18, 0];
export const OP_MAX_MAJOR = 2;
// `op item edit` reads a JSON template on stdin from 2.23.0.
export const OP_EDIT_MIN_VERSION = [2, 23, 0];

// Pinned in global-rules.md and the vault-rule skill. Both the ID and the exact name must match.
export const ALLOWED_VAULTS = Object.freeze([
  Object.freeze({ alias: 'api-keys', id: '7tagrg6hpcwf2ul6laiuv74egi', name: 'Agent API Keys', injectable: true }),
  Object.freeze({ alias: 'browser-logins', id: 'fgp4sytzn7gzj7ssc5q66wna4e', name: 'Agent Browser Logins', injectable: true }),
]);
// Vault names that mean the token can see Josh's own data; seeing one is a misconfiguration, so everything stops.
// 1Password's own default personal vault names. "Shared" is an ordinary shareable vault, so it is not in this list.
const PERSONAL_VAULT_RE = /^(?:personal|private|employee|primary)$/i;

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OP_ID_RE = /^[a-z0-9]{26}$/;
const ACCOUNT_ID_RE = /^[A-Z0-9]{26}$/;
const SA_TOKEN_RE = /^ops_[A-Za-z0-9+/=_.-]{20,}$/;
const TOKEN_LIKE_RE = /\bops_[A-Za-z0-9+/=_.-]{12,}|\beyJ[A-Za-z0-9_-]{16,}(?:\.[A-Za-z0-9_-]+){0,2}/g;
const ENV_NAME_RE = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;
// Names a child's behaviour or loader depends on; a secret must never be injected under one of these.
const RESERVED_ENV_RE = /^(?:OP_.*|AGENTVAULT_.*|PATH|PATHEXT|COMSPEC|SYSTEMROOT|WINDIR|SYSTEMDRIVE|PSMODULEPATH|HOME|USERPROFILE|APPDATA|LOCALAPPDATA|TEMP|TMP|TMPDIR|NODE_OPTIONS|NODE_PATH|PYTHONPATH|PYTHONSTARTUP|PYTHONHOME|PERL5OPT|RUBYOPT|LD_PRELOAD|LD_LIBRARY_PATH|DYLD_.*|BASH_ENV|ENV|PROMPT_COMMAND|SHELLOPTS|IFS|GIT_.*|SSH_.*|CODEX_.*)$/i;
const MAX_ENV = 10;
const MAX_COMMAND = 64_000;
const MAX_OUTPUT = 1_000_000;
const MAX_SECRET = 64 * 1024;
const num = (v, d) => (Number.isFinite(Number(v)) && Number(v) >= 0 ? Number(v) : d);

// ---------------------------------------------------------------- pure helpers (exported for tests)

/** Exact-match a caller's vault selector to a pinned vault. No case folding, no Unicode normalisation:
 *  "agent api keys", a Cyrillic "А", a trailing space or an op:// reference are all refused. */
export function resolveVaultSelector(selector, { allowAll = false, vaults = ALLOWED_VAULTS } = {}) {
  if (selector === undefined || selector === null || selector === '') selector = allowAll ? 'all' : '';
  if (typeof selector !== 'string') throw new ToolError('vault must be a string.');
  if (allowAll && selector === 'all') return [...vaults];
  const hit = vaults.find(v => selector === v.alias || selector === v.id || selector === v.name);
  if (!hit) {
    const names = vaults.length > 12 ? `${vaults.length} live vaults (use check to see them)` : vaults.map(v => (v.alias === v.name ? `"${v.name}"` : `${v.alias} ("${v.name}")`)).join(', ');
    throw new ToolError(`vault is not on the agentvault allowlist. Allowed: ${names}${allowAll ? ', all' : ''}.`);
  }
  return [hit];
}

/** AGENTVAULT_AUTH: "service" (default) or "desktop". Anything else refuses. */
export function authMode(env = {}) {
  const m = String(env.AGENTVAULT_AUTH ?? 'service').trim().toLowerCase() || 'service';
  if (!AUTH_MODES.includes(m)) throw new ToolError(`AGENTVAULT_AUTH must be one of ${AUTH_MODES.join(', ')}.`);
  return m;
}

/** Validate an item reference for run: an item title or op item ID inside Agent API Keys, nothing else. */
export function validateItemRef(ref) {
  if (typeof ref !== 'string' || !ref.trim()) throw new ToolError('each env value must name an item (title or ID).');
  if (ref.length > 200) throw new ToolError('item reference is too long.');
  if (/[\u0000-\u001f\u007f]/.test(ref)) throw new ToolError('item reference contains control characters.');
  if (/^\s*-/.test(ref)) throw new ToolError('item reference may not start with "-".');
  if (/:\/\//.test(ref) || /^op:/i.test(ref.trim())) throw new ToolError('secret references (op://...) are not accepted; name an item (title or ID) and, if needed, its vault.');
  return ref;
}

export function validateEnvName(name) {
  if (!ENV_NAME_RE.test(name)) throw new ToolError(`env name ${JSON.stringify(String(name).slice(0, 70))} is not a valid variable name.`);
  if (RESERVED_ENV_RE.test(name)) throw new ToolError(`env name ${name} is reserved (OP_*, PATH, loader and shell variables cannot carry a secret).`);
  return name;
}

/** The environment for every op call: built from scratch, never inherited wholesale. */
export function buildOpEnv(parentEnv, token, configDir, mode = 'service') {
  const keep = ['PATH', 'Path', 'PATHEXT', 'SystemRoot', 'SYSTEMROOT', 'windir', 'SystemDrive', 'TEMP', 'TMP', 'TMPDIR', 'LANG', 'LC_ALL'];
  const env = {};
  for (const k of keep) if (typeof parentEnv[k] === 'string') env[k] = parentEnv[k];
  if (mode === 'desktop') {
    // Desktop mode: op must find Josh's own profile and talk to the signed-in 1Password app, which shows its own
    // approval prompt. No token, no inherited OP_* (the account is passed as --account on each call).
    for (const k of ['HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'XDG_CONFIG_HOME', 'XDG_RUNTIME_DIR', 'USERNAME', 'USER', 'COMPUTERNAME', 'HOMEDRIVE', 'HOMEPATH', 'ProgramData', 'ProgramFiles', 'PROGRAMFILES'])
      if (typeof parentEnv[k] === 'string') env[k] = parentEnv[k];
    env.OP_LOAD_DESKTOP_APP_SETTINGS = 'true';
    env.OP_BIOMETRIC_UNLOCK_ENABLED = 'true';
    env.OP_CACHE = 'false';
    return env;
  }
  // HOME/USERPROFILE point at the private dir too, so no default op config, session or cache is found.
  env.HOME = configDir; env.USERPROFILE = configDir; env.APPDATA = configDir; env.LOCALAPPDATA = configDir;
  env.XDG_CONFIG_HOME = configDir;
  env.OP_CONFIG_DIR = configDir;
  env.OP_SERVICE_ACCOUNT_TOKEN = token;
  env.OP_LOAD_DESKTOP_APP_SETTINGS = 'false';
  env.OP_BIOMETRIC_UNLOCK_ENABLED = 'false';
  env.OP_CACHE = 'false';
  return env;
}

/** The environment for run's child: the parent's minus every OP_* and AGENTVAULT_* variable (any case),
 *  plus the injected values, plus the two desktop-off switches so a nested `op` cannot reach the desktop app. */
export function buildChildEnv(parentEnv, injected) {
  const env = {};
  for (const [k, v] of Object.entries(parentEnv)) {
    if (/^(?:OP_|AGENTVAULT_)/i.test(k) || /^BASH_ENV$/i.test(k)) continue;
    env[k] = v;
  }
  for (const [k, v] of Object.entries(injected)) env[k] = v;
  env.OP_LOAD_DESKTOP_APP_SETTINGS = 'false';
  env.OP_BIOMETRIC_UNLOCK_ENABLED = 'false';
  return env;
}

/** Every encoding of a secret that a child could plausibly print. */
export function secretVariants(value) {
  const out = new Set([value]);
  const buf = Buffer.from(value, 'utf8');
  const b64 = buf.toString('base64');
  out.add(b64); out.add(b64.replace(/=+$/, ''));
  out.add(buf.toString('base64url'));
  out.add(buf.toString('hex')); out.add(buf.toString('hex').toUpperCase());
  out.add(encodeURIComponent(value)); out.add(encodeURIComponent(value).toLowerCase());
  out.add(JSON.stringify(value).slice(1, -1));
  out.add(Buffer.from(value, 'utf16le').toString('base64'));
  if (value.includes('\n')) for (const line of value.split(/\r?\n/)) if (line.length >= 8) out.add(line);
  return [...out].filter(v => v.length >= 3).sort((a, b) => b.length - a.length);
}

/** Replace every variant of every secret, plus anything shaped like a 1Password token. */
export function redact(text, secrets = []) {
  let s = String(text ?? '');
  let count = 0;
  for (const secret of secrets) {
    if (!secret) continue;
    for (const v of secretVariants(secret)) {
      if (!s.includes(v)) continue;
      const parts = s.split(v);
      count += parts.length - 1;
      s = parts.join('[REDACTED]');
    }
  }
  s = s.replace(TOKEN_LIKE_RE, () => { count += 1; return '[REDACTED]'; });
  return { text: s, count };
}

export class ToolError extends Error {}

/** How run starts its one command. PowerShell gets the exact text as -EncodedCommand (UTF-16LE base64), so Windows
 *  command-line quoting can never make it run something other than the string the hooks inspected. */
export function shellInvocation(platform, command, env = {}, shell = platform === 'win32' ? 'powershell' : 'bash') {
  if (platform === 'win32') {
    if (shell === 'bash') {
      const roots = [env.ProgramFiles || env.PROGRAMFILES || 'C:\\Program Files', env['ProgramFiles(x86)']].filter(Boolean);
      const candidates = roots.map(root => path.win32.join(root, 'Git', 'bin', 'bash.exe'));
      const bash = candidates.find(candidate => existsSync(candidate)) ?? candidates[0];
      return [bash, ['--noprofile', '--norc', '-c', command]];
    }
    const root = env.SystemRoot || env.SYSTEMROOT || 'C:\\Windows';
    return [path.join(root, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe'),
      ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', Buffer.from(command, 'utf16le').toString('base64')]];
  }
  return ['/bin/bash', ['--noprofile', '--norc', '-c', command]];
}

/** Refuse any argument the tool does not declare, so no second command field can ride along unseen. */
export function strictArgs(args, allowed) {
  if (args === undefined || args === null) return {};
  if (typeof args !== 'object' || Array.isArray(args)) throw new ToolError('arguments must be an object.');
  const extra = Object.keys(args).filter(k => !allowed.includes(k));
  if (extra.length) throw new ToolError(`unknown argument(s): ${extra.map(k => JSON.stringify(k.slice(0, 40))).join(', ')}.`);
  return args;
}

export function parseOpVersion(text) {
  const m = /(\d+)\.(\d+)\.(\d+)/.exec(String(text));
  return m ? m.slice(1, 4).map(Number) : null;
}
export function opVersionAllowed(v, min = OP_MIN_VERSION) {
  if (!v || v[0] > OP_MAX_MAJOR) return false;
  for (let i = 0; i < 3; i++) { if (v[i] > min[i]) return true; if (v[i] < min[i]) return false; }
  return true;
}

function loadSensitive() {
  const spec = JSON.parse(readFileSync(path.join(HERE, '..', 'sensitive-patterns.json'), 'utf8'));
  const o = spec.sensitive_origins, g = spec.browser_and_secret_shell_guards;
  if (!o || !Array.isArray(o.exact_or_subdomain) || !o.exact_or_subdomain.length || !g?.onepassword_cli_secret_regex) throw new Error('incomplete');
  return {
    exact: o.exact_or_subdomain.map(s => String(s).toLowerCase()),
    labels: new Set((o.sensitive_host_labels ?? []).map(s => String(s).toLowerCase())),
    prefixes: (o.sensitive_host_label_prefixes ?? []).map(s => String(s).toLowerCase()),
    opSecret: new RegExp(g.onepassword_cli_secret_regex, 'i'),
    cdp: g.cdp_port_9222_regex ? new RegExp(g.cdp_port_9222_regex, 'i') : /:9222\b/,
    profile: g.personal_browser_profiles_regex ? new RegExp(g.personal_browser_profiles_regex, 'i') : null,
  };
}
let SENSITIVE = null;
function sensitive() {
  if (!SENSITIVE) {
    try { SENSITIVE = loadSensitive(); } catch { throw new ToolError('sensitive-patterns.json could not be read, so agentvault refuses (fail closed).'); }
  }
  return SENSITIVE;
}
export function isSensitiveHost(host) {
  const s = sensitive();
  const h = String(host || '').toLowerCase().replace(/\.+$/, '');
  if (!h) return true;
  if (s.exact.some(d => h === d || h.endsWith('.' + d))) return true;
  return h.split('.').some(l => s.labels.has(l) || s.prefixes.some(p => l.startsWith(p)));
}
/** Host of an item's website entry. Entries are often stored without a scheme ("www.example.com/login"), which
 *  `new URL` rejects, so one is added before parsing. Returns null when nothing sensible can be parsed. */
export function hostOfItemUrl(href) {
  const raw = String(href ?? '').trim();
  if (!raw) return null;
  const hasScheme = /^[a-z][a-z0-9+.-]*:\/\//i.test(raw);
  for (const candidate of hasScheme ? [raw] : [`https://${raw.replace(/^\/\//, '')}`]) {
    try { const u = new URL(candidate); if (/^https?:$/.test(u.protocol) && u.hostname) return u.hostname; } catch {}
  }
  return null;
}
const cleanUrl = href => {
  try { const u = new URL(href); return `${u.protocol}//${u.host}${u.pathname}`; } catch { return null; }
};

// ---------------------------------------------------------------- op runner

// Each op call's private config dir is removed when the server exits.
const PRIVATE_DIRS = new Set();
process.once('exit', () => { for (const d of PRIVATE_DIRS) { try { rmSync(d, { recursive: true, force: true }); } catch {} } });

export function createVault({ env = process.env, now = () => Date.now() } = {}) {
  const ttl = num(env.AGENTVAULT_CACHE_TTL_MS, 300_000);
  const baseBackoff = num(env.AGENTVAULT_BACKOFF_MS, 30_000);
  const opTimeout = num(env.AGENTVAULT_OP_TIMEOUT_MS, 240_000);
  const cache = new Map();
  const inflight = new Map();
  let cooldownUntil = 0, backoff = baseBackoff, configDir = null;
  let modeError = null, mode = 'service';
  try { mode = authMode(env); } catch (e) { modeError = e; }
  const desktop = () => { if (modeError) throw modeError; return mode === 'desktop'; };
  const account = () => {
    const a = String(env.AGENTVAULT_ACCOUNT ?? '').trim();
    if (!ACCOUNT_ID_RE.test(a)) throw new ToolError('desktop mode needs AGENTVAULT_ACCOUNT set to the 1Password account ID (26 characters, from `op account list`).');
    return a;
  };

  const token = () => {
    const t = env.OP_SERVICE_ACCOUNT_TOKEN;
    if (typeof t !== 'string' || !t) throw new ToolError('OP_SERVICE_ACCOUNT_TOKEN is not set, so agentvault refuses. It never falls back to the 1Password desktop app.');
    if (!SA_TOKEN_RE.test(t.trim())) throw new ToolError('OP_SERVICE_ACCOUNT_TOKEN is not a service account token, so agentvault refuses.');
    return t.trim();
  };
  const opPath = () => {
    const p = env.AGENTVAULT_OP_PATH;
    if (!p) throw new ToolError('AGENTVAULT_OP_PATH is not set. Pin the absolute path of the 1Password CLI (op) in the MCP registration.');
    if (!path.isAbsolute(p)) throw new ToolError('AGENTVAULT_OP_PATH must be an absolute path.');
    if (!/^op(?:\.exe)?$/i.test(path.basename(p))) throw new ToolError('AGENTVAULT_OP_PATH must point at op or op.exe.');
    let st; try { st = statSync(p); } catch { throw new ToolError('AGENTVAULT_OP_PATH does not exist.'); }
    if (!st.isFile()) throw new ToolError('AGENTVAULT_OP_PATH is not a file.');
    return p;
  };
  const privateDir = () => {
    if (!configDir) { configDir = mkdtempSync(path.join(tmpdir(), 'agentvault-op-')); PRIVATE_DIRS.add(configDir); }
    return configDir;
  };
  const scrub = (text, extra = []) => {
    let t; try { t = desktop() ? '' : token(); } catch { t = ''; }
    return redact(text, [t, ...extra].filter(Boolean)).text;
  };

  function op(args, { secrets = [], stdin = null, withhold = false } = {}) {
    if (now() < cooldownUntil) {
      const secs = Math.ceil((cooldownUntil - now()) / 1000);
      return Promise.reject(new ToolError(`1Password rate limit: agentvault is backing off for ${secs}s more and made no call. Try again later.`));
    }
    for (const a of args) if (typeof a !== 'string' || /[\u0000-\u001f]/.test(a)) return Promise.reject(new ToolError('internal: bad op argument'));
    const isDesktop = desktop();
    const t = isDesktop ? '' : token(); const bin = opPath();
    const argv = isDesktop && args[0] !== '--version' && args[0] !== 'account' ? [...args, '--account', account()] : args;
    return new Promise((resolve, reject) => {
      const child = spawn(bin, argv, { env: buildOpEnv(env, t, isDesktop ? null : privateDir(), isDesktop ? 'desktop' : 'service'), shell: false, windowsHide: true, stdio: [stdin === null ? 'ignore' : 'pipe', 'pipe', 'pipe'] });
      if (stdin !== null) { child.stdin.on('error', () => {}); child.stdin.end(stdin); }
      let out = '', err = '', killed = false;
      const timer = setTimeout(() => { killed = true; killTree(child); }, opTimeout);
      child.stdout.setEncoding('utf8'); child.stderr.setEncoding('utf8');
      child.stdout.on('data', d => { if (out.length < 8 * MAX_OUTPUT) out += d; });
      child.stderr.on('data', d => { if (err.length < 64_000) err += d; });
      child.on('error', e => { clearTimeout(timer); reject(new ToolError(`could not start op: ${scrub(e.code || e.message)}`)); });
      child.on('close', code => {
        clearTimeout(timer);
        if (killed) return reject(new ToolError('op timed out.'));
        if (code === 0) { backoff = baseBackoff; return resolve(out); }
        if (/too many requests|rate[- ]?limit/i.test(err)) {
          cooldownUntil = now() + backoff;
          const secs = Math.ceil(backoff / 1000);
          backoff = Math.min(backoff * 2, 10 * 60_000);
          return reject(new ToolError(`1Password rate limit hit; agentvault will make no op call for ${secs}s.`));
        }
        // A call that reads or sends item values never forwards op's message, which could quote one.
        if (withhold) return reject(new ToolError(`op failed (exit ${code}); its message is withheld because it could hold a value. Check the item with list before trying again.`));
        // op's own message, minus anything secret-shaped, never op's stdout (which may hold item values).
        const msg = scrub(err, secrets).replace(/\s+/g, ' ').trim().slice(0, 300);
        reject(new ToolError(`op failed (exit ${code}): ${msg || 'no message'}`));
      });
    });
  }
  const parseJson = text => { try { return JSON.parse(text); } catch { throw new ToolError('op returned output that was not JSON (not shown).'); } };
  async function cached(key, fn) {
    const hit = cache.get(key);
    if (hit && now() - hit.at < ttl) return hit.value;
    // Callers that arrive while the same read is running share it.
    const pending = inflight.get(key);
    if (pending) return pending;
    const promise = Promise.resolve().then(fn).then(value => {
      if (inflight.get(key) === promise) cache.set(key, { at: now(), value });
      return value;
    }).finally(() => { if (inflight.get(key) === promise) inflight.delete(key); });
    inflight.set(key, promise);
    return promise;
  }
  /** Drop a cached read and disown any read already running, so the next one is fresh. */
  const forget = key => { cache.delete(key); inflight.delete(key); };

  async function whoami() {
    return cached('whoami', async () => {
      // In service mode --version and whoami run together, which halves a cold start on a slow PC.
      const [versionRaw, whoRaw] = await Promise.all([op(['--version']), desktop() ? null : op(['whoami', '--format', 'json'])]);
      const v = parseOpVersion(versionRaw);
      if (!opVersionAllowed(v)) throw new ToolError(`op version ${v ? v.join('.') : 'unknown'} is outside the pinned range (>= ${OP_MIN_VERSION.join('.')}, major ${OP_MAX_MAJOR}).`);
      if (desktop()) {
        // `op whoami` always says "account is not signed in" when op is integrated with the desktop app (there is no
        // CLI session), so identity is checked from `op account list`: the pinned account must be one the app has.
        // No token is ever passed in this mode, so a service-account session is impossible.
        const accounts = parseJson(await op(['account', 'list', '--format', 'json']));
        const hit = Array.isArray(accounts) && accounts.some(a => String(a?.account_uuid ?? a?.accountUuid ?? '') === account());
        if (!hit) throw new ToolError('the pinned AGENTVAULT_ACCOUNT is not an account in the 1Password app, so desktop mode refuses.');
        return { op_version: v.join('.'), user_type: 'HUMAN (desktop app)', account: account() };
      }
      const who = parseJson(whoRaw);
      const typeKey = Object.keys(who ?? {}).find(k => /^user_?type$/i.test(k));
      const type = typeKey ? String(who[typeKey]) : '';
      if (type !== 'SERVICE_ACCOUNT') throw new ToolError(`op whoami reports "${type.slice(0, 40) || 'unknown'}", not SERVICE_ACCOUNT, so agentvault refuses. It never uses the desktop app or a personal session.`);
      return { op_version: v.join('.'), user_type: type };
    });
  }

  /** Live vault check: returns the pinned vaults the token can see under their pinned name, and refuses when
   *  a personal vault is visible. Renamed or impostor vaults are reported and never used. */
  async function vaults() {
    await whoami();
    return cached('vaults', async () => {
      const list = parseJson(await op(['vault', 'list', '--format', 'json']));
      if (!Array.isArray(list)) throw new ToolError('op vault list returned an unexpected shape.');
      const visible = list.map(v => ({ id: String(v?.id ?? ''), name: String(v?.name ?? '') })).filter(v => OP_ID_RE.test(v.id) && v.name);
      const personalVisible = visible.some(v => PERSONAL_VAULT_RE.test(v.name.trim()));
      if (personalVisible && !desktop()) {
        throw new ToolError('the service account can see a Personal/Private vault. That token is over-scoped, so agentvault refuses everything until the token is fixed.');
      }
      const allowed = [], problems = [];
      for (const pin of ALLOWED_VAULTS) {
        const byId = visible.find(v => v.id === pin.id);
        if (byId && byId.name === pin.name) allowed.push(pin);
        else if (byId) problems.push(`${pin.alias}: pinned ID is visible under a different name (renamed); refused until the pin is updated`);
        else problems.push(`${pin.alias}: not visible to the service account`);
        if (visible.some(v => v.name.normalize('NFKC').toLowerCase() === pin.name.toLowerCase() && v.id !== pin.id)) {
          problems.push(`${pin.alias}: another vault uses this name (or a lookalike) with a different ID; it is never used`);
        }
      }
      // Every other live vault is usable by its exact live ID or exact name. A vault whose name (or look-alike)
      // copies a pinned vault's name is an impostor and is never used.
      const pinnedNames = ALLOWED_VAULTS.map(p => p.name.toLowerCase());
      const others = visible.filter(v => !ALLOWED_VAULTS.some(p => p.id === v.id) && !pinnedNames.includes(v.name.normalize('NFKC').toLowerCase()));
      const dupNames = new Set(others.map(v => v.name).filter((n, i, a) => a.indexOf(n) !== i));
      for (const v of others) allowed.push(Object.freeze({ alias: v.name, id: v.id, name: v.name, injectable: true, pinned: false, ambiguous_name: dupNames.has(v.name) }));
      return { allowed, problems, other_visible_vaults: others.length, personal_visible: personalVisible };
    });
  }
  async function requireVault(pin) {
    const { allowed } = await vaults();
    const live = allowed.find(a => a.id === pin.id);
    if (!live) throw new ToolError(`vault ${pin.alias} failed its live check (missing, renamed or impostor), so it is refused.`);
    return live;
  }
  /** Resolve a caller's vault selector: pinned aliases/IDs/names first (no op call), then exact live ID or name. */
  async function selectVaults(selector, { allowAll = false } = {}) {
    let pinned = null;
    try { pinned = resolveVaultSelector(selector, { allowAll: false }); } catch {}
    if (pinned) return pinned;
    if (typeof selector === 'string' && selector && selector !== 'all' && /[\u0000-\u001f\u007f]|:\/\//.test(selector)) throw new ToolError('vault must be a plain vault name or ID.');
    const { allowed } = await vaults();
    const picked = resolveVaultSelector(selector, { allowAll, vaults: allowed.map(a => ({ ...a, alias: a.alias })) });
    if (picked.length === 1 && picked[0].ambiguous_name && selector === picked[0].name) throw new ToolError(`more than one vault is named "${picked[0].name}"; use its vault ID.`);
    return picked;
  }
  async function items(pin) {
    await requireVault(pin);
    return cached(`items:${pin.id}`, async () => {
      const list = parseJson(await op(['item', 'list', '--vault', pin.id, '--format', 'json']));
      if (!Array.isArray(list)) throw new ToolError('op item list returned an unexpected shape.');
      // Defence in depth: anything op returns from another vault is dropped.
      return list.filter(i => i && String(i.vault?.id ?? '') === pin.id && OP_ID_RE.test(String(i.id ?? '')));
    });
  }
  /** Every website entry of an item, in either shape op returns. Fill and update check the same set. */
  const siteEntries = item => [...(Array.isArray(item?.urls) ? item.urls : []), ...(item?.url ? [{ href: item.url }] : [])];
  /** Item lists of several vaults, read together after one vault check. */
  async function itemsOf(pins) {
    await vaults();
    return Promise.all(pins.map(async pin => [pin, await items(pin)]));
  }
  const meta = (i, pin) => ({
    id: String(i.id), title: String(i.title ?? ''), category: String(i.category ?? ''), vault: pin.name,
    updated_at: i.updated_at ?? null, tags: Array.isArray(i.tags) ? i.tags.map(String) : [],
    urls: Array.isArray(i.urls) ? i.urls.map(u => cleanUrl(u?.href)).filter(Boolean) : [],
  });

  // ---------------------------------------------------------------- tools
  async function check(args = {}) {
    strictArgs(args, []);
    const isDesktop = desktop();
    const status = { server: SERVER_NAME, version: SERVER_VERSION, mode: isDesktop ? 'desktop' : 'service' };
    if (!isDesktop) status.token_present = Boolean(env.OP_SERVICE_ACCOUNT_TOKEN);
    const ignored = Object.keys(env).filter(k => /^OP_/i.test(k) && !/^OP_SERVICE_ACCOUNT_TOKEN$/.test(k));
    if (ignored.length) status.ignored_op_variables = ignored.sort();
    const who = await whoami();
    const v = await vaults();
    return { ...status, ...who, desktop_app: isDesktop ? 'used (approval prompt in the 1Password app)' : 'never used',
      allowed_vaults: v.allowed.map(a => ({ alias: a.alias, name: a.name, id: a.id })),
      personal_visible: Boolean(v.personal_visible), other_visible_vaults: v.other_visible_vaults, problems: v.problems,
      values: 'never returned (fill only: run injects into one command and redacts its output)' };
  }
  async function list(args = {}) {
    args = strictArgs(args, ['vault', 'query']);
    if (args.vault !== undefined && typeof args.vault !== 'string') throw new ToolError('vault must be a string.');
    const pins = await selectVaults(args.vault ?? 'all', { allowAll: true });
    const q = typeof args.query === 'string' ? args.query.toLowerCase() : '';
    const out = [];
    for (const [pin, listed] of await itemsOf(pins)) {
      for (const i of listed) if (!q || String(i.title ?? '').toLowerCase().includes(q)) out.push(meta(i, pin));
    }
    return { items: out, count: out.length, note: 'Metadata only. Values are never returned.' };
  }
  async function findLogin(args = {}) {
    args = strictArgs(args, ['url']);
    let u; try { u = new URL(String(args.url ?? '')); } catch { throw new ToolError('url must be a full http(s) URL.'); }
    if (!/^https?:$/.test(u.protocol)) throw new ToolError('url must be http or https.');
    const host = u.hostname.toLowerCase();
    if (u.port === '9222') throw new ToolError('the remote-debugging port is never a login target.');
    if (isSensitiveHost(host)) throw new ToolError(`${host} is a sensitive site (WA Health, 1Password, banking, government or webmail). Its sign-in belongs to Josh.`);
    const { allowed } = await vaults();
    const matches = [];
    for (const [pin, listed] of await itemsOf(allowed)) {
      for (const i of listed) {
        if (/^LOGIN$/i.test(String(i.category ?? '')) && (i.urls ?? []).some(x => {
          const h = (hostOfItemUrl(x.href) ?? '').toLowerCase(); return Boolean(h) && (host === h || (h.includes('.') && host.endsWith('.' + h)));
        })) matches.push(meta(i, pin));
      }
    }
    return { host, matches, note: 'Metadata only. Fill without seeing the value: run with env {USER: {item, field: "username", vault}, PASS: {item, vault}} into a fill script, Hermes browser_vault_fill, or hand over to Josh (Rung 4). agentvault never returns passwords.' };
  }
  async function resolveItem(ref, vaultSel) {
    validateItemRef(ref);
    let pins;
    if (vaultSel !== undefined) {
      if (typeof vaultSel !== 'string' || !vaultSel || vaultSel === 'all') throw new ToolError('vault must name one vault.');
      pins = await selectVaults(vaultSel);
    } else {
      pins = (await vaults()).allowed;
    }
    pins = pins.map(p => (p.pinned === false ? p : ALLOWED_VAULTS.find(a => a.id === p.id) ?? p));
    // Every live agent vault is injectable (Josh, 13 Dec 2026: full agent-vault access); sensitive-site, OTP, card
    // and passkey checks still apply per item.
    const usable = pins.filter(p => desktop() || p.injectable);
    if (!usable.length) throw new ToolError(`${pins.map(p => p.name).join(', ')} items are not injectable in service mode.`);
    const hits = [];
    for (const [pin, list] of await itemsOf(usable)) {
      const byId = list.filter(i => i.id === ref);
      for (const i of byId.length ? byId : list.filter(x => String(x.title ?? '') === ref)) hits.push({ pin, id: i.id, category: String(i.category ?? '') });
    }
    const where = usable.length === 1 ? usable[0].name : `${usable.length} vaults`;
    if (!hits.length) throw new ToolError(`no item ${JSON.stringify(ref.slice(0, 80))} in ${where} (exact title or ID).`);
    if (hits.length > 1) throw new ToolError(`${hits.length} items in ${where} share that title; use the item ID or name the vault.`);
    return hits[0];
  }
  // OTP seeds, card and passkey fields stay Josh's, even in the two agent vaults. The current 2FA code of a
  // non-sensitive login is available only through otp: true (otpFor above), never by naming the field.
  const SENSITIVE_FIELD_RE = /(?:totp|hotp|otpauth|\botp\b|one[\s_-]*time|two[\s_-]*factor|2fa|mfa|authenticator|credit[\s_-]*card|debit[\s_-]*card|card[\s_-]*(?:number|no|pin|verification)|cvv|cvc|csc|\biban\b|cardholder|expir(?:y|ation)|valid[\s_-]*thru|routing[\s_-]*number|sort[\s_-]*code|passkey|webauthn|fido2?|private[\s_-]*key)/i;
  const SENSITIVE_TYPE_RE = /^(?:OTP|TOTP|HOTP|CREDIT_CARD_NUMBER|CREDIT_CARD_TYPE|CREDIT_CARD_VERIFICATION_NUMBER|MONTH_YEAR|PASSKEY|FIDO|FIDO2)$/i;
  const SENSITIVE_CATEGORY_RE = /(?:CREDIT_CARD|DEBIT_CARD|BANK_ACCOUNT|PASSKEY|PAYMENT_CARD)/i;
  const foldFieldName = v => String(v ?? '').normalize('NFKC').replace(/[\p{Cf}\p{Mn}]/gu, '');
  function assertInjectable(requested, field, item) {
    const category = foldFieldName(item?.category ?? item?.categoryName ?? '');
    if (category && SENSITIVE_CATEGORY_RE.test(category.replace(/[\s_-]+/g, '_'))) {
      throw new ToolError('this item is a card, bank or passkey item, so agentvault will not inject it. Those stay Josh\'s.');
    }
    const bits = [requested, field?.id, field?.label, field?.type, field?.purpose, field?.field_type, field?.fieldType]
      .map(foldFieldName).filter(Boolean);
    for (const b of bits) {
      if (SENSITIVE_TYPE_RE.test(b) || SENSITIVE_FIELD_RE.test(b)) {
        throw new ToolError('OTP, TOTP, card and passkey fields cannot be injected. Those stay Josh\'s.');
      }
    }
  }

  // Current 2FA code (Josh, 14 Dec 2026: "Approve all recommendations" on the no-PC access plan): an agent may use
  // the CURRENT one-time code of a login in an agent vault, never the seed, and only for a login whose every saved
  // website was checked and none is sensitive. Service mode only. The code is injected and redacted like any value.
  async function otpFor(spec) {
    if (desktop()) throw new ToolError('2FA codes are filled only in service mode (agent vaults only).');
    if (spec.field !== undefined) throw new ToolError('otp: true takes no field; the item\'s one-time password field is used.');
    const { pin, id, category: listCategory } = await resolveItem(spec.item, spec.vault);
    const raw = await op(['item', 'get', id, '--vault', pin.id, '--format', 'json', '--reveal'], { withhold: true });
    let item; try { item = JSON.parse(raw); } catch { throw new ToolError('op returned an item that was not JSON (not shown).'); }
    if (String(item?.id) !== id || String(item?.vault?.id ?? '') !== pin.id) throw new ToolError('op returned an item from outside the allowed vault; refused.');
    const isLogin = [item?.category, item?.categoryName, listCategory].some(c => /^LOGIN$/i.test(foldFieldName(c).trim()));
    if (!isLogin) throw new ToolError('2FA codes are filled only for login items.');
    const itemUrls = siteEntries(item);
    if (!itemUrls.length) throw new ToolError('this login has no website saved, so its 2FA code is not filled. Add the site\'s address to the item first.');
    for (const u of itemUrls) {
      const h = hostOfItemUrl(u?.href);
      if (h === null) throw new ToolError('this item has a website entry that cannot be parsed, so its 2FA code is not filled.');
      if (isSensitiveHost(h)) throw new ToolError(`this item signs in to a sensitive site (${h.toLowerCase()}); its 2FA code belongs to Josh.`);
    }
    const fields = (Array.isArray(item.fields) ? item.fields : []).filter(f => /^OTP$/i.test(foldFieldName(f?.type).trim()));
    if (fields.length !== 1) throw new ToolError(fields.length ? 'this login has more than one one-time password field; refused.' : 'this login has no one-time password field.');
    const code = fields[0].totp;
    if (typeof code !== 'string' || !/^\d{6,8}$/.test(code)) throw new ToolError('op did not return a current one-time code for this login (not shown).');
    return code;
  }

  async function secretFor(spec) {
    if (spec && typeof spec === 'object') strictArgs(spec, ['item', 'field', 'vault', 'otp']);
    if (spec && typeof spec === 'object' && spec.otp !== undefined) {
      if (spec.otp !== true) throw new ToolError('otp must be true or left out.');
      return otpFor(spec);
    }
    const ref = typeof spec === 'string' ? spec : spec?.item;
    const field = typeof spec === 'object' && spec ? spec.field : undefined;
    if (field !== undefined && (typeof field !== 'string' || !field || field.length > 100)) throw new ToolError('field must be a short string.');
    if (field !== undefined) assertInjectable(field, { id: field, label: field }, {});
    const { pin, id, category: listCategory } = await resolveItem(ref, typeof spec === 'object' && spec ? spec.vault : undefined);
    const raw = await op(['item', 'get', id, '--vault', pin.id, '--format', 'json', '--reveal'], { withhold: true });
    let item; try { item = JSON.parse(raw); } catch { throw new ToolError('op returned an item that was not JSON (not shown).'); }
    if (String(item?.id) !== id || String(item?.vault?.id ?? '') !== pin.id) throw new ToolError('op returned an item from outside the allowed vault; refused.');
    const fields = Array.isArray(item.fields) ? item.fields : [];
    const pick = field
      ? fields.find(f => f?.id === field || f?.label === field)
      : (['credential', 'password', 'api_key', 'token'].map(k => fields.find(f => f?.id === k || String(f?.label ?? '').toLowerCase() === k.replace('_', ' ')))).find(f => f && f.value)
        ?? fields.find(f => f?.purpose === 'PASSWORD' && f.value);
    if (!pick) throw new ToolError(`item ${id} has no usable ${field ? `field "${field.slice(0, 40)}"` : 'credential/password field'}.`);
    assertInjectable(field, pick, item);
    // Sensitive sites (WA Health, banks, government, webmail, 1Password) stay Josh's, whatever the vault.
    const itemUrls = siteEntries(item);
    let checkedHosts = 0;
    for (const u of itemUrls) {
      const h = hostOfItemUrl(u?.href);
      // An entry that cannot be parsed even after adding a scheme is refused, never skipped.
      if (h === null) throw new ToolError('this item has a website entry that cannot be parsed, so agentvault cannot check it against the sensitive-site list and will not inject it.');
      if (isSensitiveHost(h)) throw new ToolError(`this item signs in to a sensitive site (${h.toLowerCase()}); that sign-in belongs to Josh, so it is not injected.`);
      checkedHosts += 1;
    }
    // Service mode: a login (or any Agent Browser Logins item) with no website could be a bank or WA Health sign-in
    // that the sensitive-site check never sees, so it is refused. API-key style items (API_CREDENTIAL, PASSWORD and
    // the like outside Agent Browser Logins) carry no website and still inject.
    if (!desktop() && checkedHosts === 0) {
      const isLogin = [item?.category, item?.categoryName, listCategory].some(c => /^LOGIN$/i.test(foldFieldName(c).trim()));
      const browserVault = ALLOWED_VAULTS.find(a => a.alias === 'browser-logins');
      if (isLogin || pin.id === browserVault?.id) {
        throw new ToolError('this login has no website saved, so agentvault cannot check it against the sensitive-site list and will not inject it. Add the site\'s address (website) to the item in 1Password, then try again.');
      }
    }
    const value = pick.value;
    if (typeof value !== 'string' || !value) throw new ToolError(`item ${id} has no usable ${field ? `field "${field.slice(0, 40)}"` : 'credential/password field'}.`);
    if (value.length > MAX_SECRET) throw new ToolError(`item ${id} value is too large to inject.`);
    // Shorter values cannot be redacted from output without mangling it, so they are never injected.
    if (value.length < 8) throw new ToolError(`item ${id} value is too short to redact safely, so it is not injected.`);
    return value;
  }
  async function run(args = {}) {
    args = strictArgs(args, ['command', 'shell', 'env', 'cwd', 'timeout_sec']);
    const { command, shell, env: wanted, cwd } = args;
    if (shell !== 'bash' && !(process.platform === 'win32' && shell === 'powershell')) {
      const expected = process.platform === 'win32' ? '"powershell" or "bash"' : '"bash"';
      throw new ToolError(`shell must be ${expected} on this host (the hook inspects the command in that grammar).`);
    }
    if (typeof command !== 'string' || !command.trim()) throw new ToolError('command must be a non-empty string.');
    if (command.length > MAX_COMMAND) throw new ToolError('command is too long to inspect.');
    const s = sensitive();
    if (s.opSecret.test(command)) throw new ToolError('the command calls an op secret command; agentvault injects values itself and never runs op for a child.');
    if (s.cdp.test(command) || (s.profile && s.profile.test(command))) throw new ToolError('the command touches port 9222 or a personal browser profile.');
    if (!wanted || typeof wanted !== 'object' || Array.isArray(wanted)) throw new ToolError('env must be an object of VAR: item.');
    const names = Object.keys(wanted);
    if (!names.length || names.length > MAX_ENV) throw new ToolError(`env must name 1-${MAX_ENV} variables.`);
    const seen = new Set();
    for (const n of names) {
      validateEnvName(n);
      if (seen.has(n.toUpperCase())) throw new ToolError(`env name ${n} is repeated (names are case-insensitive on Windows).`);
      seen.add(n.toUpperCase());
    }
    let workdir = process.cwd();
    if (cwd !== undefined) {
      if (typeof cwd !== 'string' || !path.isAbsolute(cwd) || !existsSync(cwd) || !statSync(cwd).isDirectory()) throw new ToolError('cwd must be an existing absolute directory.');
      workdir = cwd;
    }
    const timeoutMs = Math.min(Math.max(num(args.timeout_sec, 120), 1), 600) * 1000;
    const injected = {}, secrets = [];
    for (const n of names) { const v = await secretFor(wanted[n]); injected[n] = v; secrets.push(v); }
    const [bin, argv] = shellInvocation(process.platform, command, env, shell);
    let tok = ''; try { tok = desktop() ? '' : token(); } catch {}
    const all = [...secrets, tok].filter(Boolean);
    return await new Promise((resolve, reject) => {
      const child = spawn(bin, argv, { env: buildChildEnv(env, injected), cwd: workdir, shell: false, windowsHide: true, detached: process.platform !== 'win32', stdio: ['ignore', 'pipe', 'pipe'] });
      let out = '', err = '', killed = false, truncated = false;
      // Collect beyond the limit, redact, THEN cut, so a secret straddling the cut can never leave a prefix behind.
      const RAW_CAP = 2 * MAX_OUTPUT + 8 * MAX_SECRET;
      const cap = (buf, d) => { if (buf.length + d.length > RAW_CAP) { truncated = true; return (buf + d).slice(0, RAW_CAP); } return buf + d; };
      let settled = false;
      const finish = code => {
        if (settled) return; settled = true;
        clearTimeout(timer); clearTimeout(grace);
        const o = redact(out, all), e = redact(err, all);
        const cut = t => { if (t.length > MAX_OUTPUT) { truncated = true; return t.slice(0, MAX_OUTPUT); } return t; };
        resolve({ exit_code: code, timed_out: killed, stdout: cut(o.text), stderr: cut(e.text), injected: names, redactions: o.count + e.count, truncated });
      };
      let grace;
      const timer = setTimeout(() => {
        killed = true; killTree(child);
        // A descendant that escaped the kill can hold the pipes open; the call still ends shortly after the timeout.
        grace = setTimeout(() => { try { child.stdout.destroy(); child.stderr.destroy(); } catch {} finish(null); }, 2000);
      }, timeoutMs);
      // Decode as a stream so a multibyte character split across chunks is never turned into replacement characters
      // (which would no longer match the secret and so defeat redaction).
      child.stdout.setEncoding('utf8'); child.stderr.setEncoding('utf8');
      child.stdout.on('data', d => { out = cap(out, d); });
      child.stderr.on('data', d => { err = cap(err, d); });
      child.on('error', e => { clearTimeout(timer); reject(new ToolError(`could not start the shell: ${redact(e.message, all).text}`)); });
      child.on('close', code => finish(code));
    });
  }
  // ---------------------------------------------------------------- save and update (write)
  // save (Josh, 13 Dec 2026) creates ONE new item; update (Josh, 22 Dec 2026) changes ONE existing item. Neither
  // deletes, and both work only in live agent vaults. A secret is generated by 1Password (generate_password) or read
  // from a file a script wrote (secret_file, deleted after success), so the model never has to see it. Values go to op
  // on stdin, never argv.
  const SAVE_CATEGORIES = Object.freeze({ login: 'LOGIN', password: 'PASSWORD', api_credential: 'API_CREDENTIAL', secure_note: 'SECURE_NOTE' });
  const GENERATE_FLAG = '--generate-password=letters,digits,symbols,32';
  const MAX_FIELDS = 10;
  const plainText = (v, name, max) => {
    if (v === undefined) return undefined;
    if (typeof v !== 'string' || !v.trim() || v.length > max || /[\u0000-\u001f\u007f]/.test(v)) throw new ToolError(`${name} must be a short plain string.`);
    return v.trim();
  };
  const readSecretFile = (file, name = 'secret_file') => {
    if (typeof file !== 'string' || !path.isAbsolute(file)) throw new ToolError(`${name} must be an absolute path.`);
    let st; try { st = lstatSync(file); } catch { throw new ToolError(`${name} does not exist.`); }
    if (!st.isFile() || st.isSymbolicLink()) throw new ToolError(`${name} must be a regular file (not a link).`);
    if (st.size > MAX_SECRET) throw new ToolError(`${name} is too large.`);
    // The file is deleted after a save, so only a temporary file made for it is accepted, never an original.
    let inTemp = false;
    try {
      const rel = path.relative(realpathSync.native(tmpdir()), realpathSync.native(file));
      inTemp = Boolean(rel) && !path.isAbsolute(rel) && rel.split(path.sep)[0] !== '..';
    } catch {}
    if (!inTemp) throw new ToolError(`${name} must be inside the temporary folder (${tmpdir()}), because it is deleted after saving.`);
    const secret = readFileSync(file, 'utf8').replace(/^\uFEFF/, '').replace(/\r?\n$/, '');
    if (secret.length < 8 || /[\u0000]/.test(secret)) throw new ToolError(`${name} must hold one value of at least 8 characters.`);
    return secret;
  };
  const removeFiles = files => {
    let ok = true;
    for (const f of files) { try { rmSync(f, { force: true }); } catch { ok = false; } }
    return ok;
  };
  const siteUrl = value => {
    if (value === undefined) return undefined;
    let u; try { u = new URL(String(value)); } catch { throw new ToolError('url must be a full http(s) URL.'); }
    if (!/^https?:$/.test(u.protocol)) throw new ToolError('url must be http or https.');
    if (isSensitiveHost(u.hostname)) throw new ToolError(`${u.hostname.toLowerCase()} is a sensitive site; its sign-in belongs to Josh and is not saved by agents.`);
    return `${u.protocol}//${u.host}${u.pathname}`;
  };
  const tagList = value => {
    if (value === undefined) return undefined;
    if (!Array.isArray(value) || value.length > 10) throw new ToolError('tags must be a list of up to 10 short strings.');
    return value.map(x => {
      const tag = plainText(x, 'tag', 40);
      if (!tag || tag.includes(',')) throw new ToolError('a tag must be a short string with no comma.');
      return tag;
    });
  };
  const wantsGenerate = args => {
    if (![undefined, true, false].includes(args.generate_password)) throw new ToolError('generate_password must be true or false.');
    if (args.generate_password && args.secret_file !== undefined) throw new ToolError('use generate_password or secret_file, not both.');
    return args.generate_password === true;
  };
  /** Extra named fields, such as a client ID beside its client secret: {label, value} is plain text that the caller
   *  already knows; {label, secret_file} is concealed and read from a file. OTP, card and passkey fields are refused. */
  const extraFields = value => {
    if (value === undefined) return [];
    if (!Array.isArray(value) || value.length > MAX_FIELDS) throw new ToolError(`fields must be a list of up to ${MAX_FIELDS}.`);
    const seen = new Set();
    return value.map(f => {
      f = strictArgs(f, ['label', 'value', 'secret_file']);
      const label = plainText(f.label, 'field label', 60);
      if (!label) throw new ToolError('each field needs a label.');
      assertInjectable(label, null, null);
      const key = foldFieldName(label).toLowerCase();
      if (/^(?:username|password|credential|notes|notesplain)$/.test(key)) throw new ToolError(`"${label}" is a built-in field; use the matching argument.`);
      if (seen.has(key)) throw new ToolError(`field "${label}" is repeated.`);
      seen.add(key);
      if ((f.value === undefined) === (f.secret_file === undefined)) throw new ToolError('each field needs exactly one of value or secret_file.');
      if (f.value !== undefined) {
        const text = plainText(f.value, 'field value', 1000);
        if (TOKEN_LIKE_RE.test(text)) { TOKEN_LIKE_RE.lastIndex = 0; throw new ToolError('that field value looks like a secret; pass it as secret_file.'); }
        TOKEN_LIKE_RE.lastIndex = 0;
        return { label, type: 'STRING', value: text };
      }
      return { label, type: 'CONCEALED', value: readSecretFile(f.secret_file, 'field secret_file'), file: f.secret_file };
    });
  };
  async function writableVault(selector) {
    if (typeof selector !== 'string' || !selector || selector === 'all') throw new ToolError('vault must name one agent vault.');
    const pins = await selectVaults(selector);
    if (pins.length !== 1) throw new ToolError('vault must name exactly one vault.');
    const pin = await requireVault(pins[0]);
    if (PERSONAL_VAULT_RE.test(pin.name.trim())) throw new ToolError('personal vaults are never written.');
    return pin;
  }
  const mainField = (category, value) => (category === 'API_CREDENTIAL'
    ? { id: 'credential', type: 'CONCEALED', label: 'credential', value }
    : category === 'SECURE_NOTE'
      ? { id: 'notesPlain', type: 'STRING', purpose: 'NOTES', label: 'notesPlain', value }
      : { id: 'password', type: 'CONCEALED', purpose: 'PASSWORD', label: 'password', value });

  async function save(args = {}) {
    args = strictArgs(args, ['vault', 'title', 'category', 'url', 'username', 'generate_password', 'secret_file', 'tags', 'fields']);
    if (desktop()) throw new ToolError('save works only in service mode (agent vaults only, Josh 13 Dec 2026).');
    const wanted = args.category ?? 'login';
    const category = Object.hasOwn(SAVE_CATEGORIES, wanted) ? SAVE_CATEGORIES[wanted] : null;
    if (!category) throw new ToolError('category must be "login", "password", "api_credential" or "secure_note".');
    const title = plainText(args.title, 'title', 200);
    if (!title) throw new ToolError('title is required.');
    const username = plainText(args.username, 'username', 300);
    const pin = await writableVault(args.vault);
    const url = siteUrl(args.url);
    if (category === 'LOGIN' && !url) throw new ToolError('a login needs its url.');
    // run refuses any Agent Browser Logins item with no website, so one saved without it could never be used.
    if (!url && pin.id === ALLOWED_VAULTS.find(a => a.alias === 'browser-logins')?.id) throw new ToolError('an Agent Browser Logins item needs its url; keep other secrets in api-keys.');
    const tags = tagList(args.tags);
    const generate = wantsGenerate(args);
    if (generate && !/^(?:LOGIN|PASSWORD)$/.test(category)) throw new ToolError('generate_password is for login and password items; an API key or secure note comes from secret_file.');
    const secret = args.secret_file !== undefined ? readSecretFile(args.secret_file) : null;
    if (!generate && secret === null) throw new ToolError('give generate_password: true or a secret_file.');
    const extras = extraFields(args.fields);
    forget(`items:${pin.id}`); // another agent may have just added this title
    const existing = await items(pin);
    if (existing.some(i => String(i.title ?? '') === title)) throw new ToolError(`an item titled ${JSON.stringify(title.slice(0, 80))} already exists in ${pin.name}; save never overwrites. Use update to change it, or pick a new title.`);
    const fields = [];
    if (username !== undefined) fields.push(category === 'LOGIN'
      ? { id: 'username', type: 'STRING', purpose: 'USERNAME', label: 'username', value: username }
      : { id: 'username', type: 'STRING', label: 'username', value: username });
    if (secret !== null) fields.push(mainField(category, secret));
    for (const f of extras) fields.push({ type: f.type, label: f.label, value: f.value });
    const template = { title, category, vault: { id: pin.id }, fields, ...(url ? { urls: [{ href: url, primary: true }] } : {}) };
    const argv = ['item', 'create', '-', '--vault', pin.id, '--format', 'json'];
    if (generate) argv.push(GENERATE_FLAG);
    if (tags?.length) argv.push('--tags', tags.join(','));
    const files = [args.secret_file, ...extras.map(f => f.file)].filter(f => f !== undefined);
    const raw = await op(argv, { withhold: true, stdin: JSON.stringify(template) });
    forget(`items:${pin.id}`);
    let created; try { created = JSON.parse(raw); } catch { throw new ToolError('op created the item but returned output that was not JSON (not shown); check with list.'); }
    const id = String(created?.id ?? '');
    if (!OP_ID_RE.test(id)) throw new ToolError('op did not return the new item ID (output not shown); check with list.');
    return { saved: true, id, title, category: category.toLowerCase(), vault: pin.name, ...(url ? { url } : {}),
      password: generate ? 'generated by 1Password (never shown; fill it with run)' : undefined,
      secret_file_deleted: files.length ? removeFiles(files) : undefined, note: 'Values are never returned.' };
  }

  // Overwriting one of these could lock every agent out or make backups unreadable, so they stay Josh's.
  const PROTECTED_VALUE_RE = /\bops_[A-Za-z0-9+/=_.-]{12,}|AGE-SECRET-KEY-|-----BEGIN [A-Z ]*PRIVATE KEY/i;
  const PROTECTED_NAME_RE = /\b(?:1password|service accounts?|sa tokens?|agents rw|cloud agents|backups?|recovery|age keys?|private keys?)\b/i;
  const protectedName = v => PROTECTED_NAME_RE.test(foldFieldName(v).replace(/[\s_-]+/g, ' '));
  // One update at a time. Every PC agent shares one hub worker, so their changes cannot interleave.
  let lastUpdate = Promise.resolve();
  function update(args = {}) {
    const mine = lastUpdate.then(() => updateOne(args));
    lastUpdate = mine.catch(() => {});
    return mine;
  }
  async function updateOne(args) {
    args = strictArgs(args, ['vault', 'item', 'username', 'generate_password', 'secret_file', 'tags', 'fields']);
    if (desktop()) throw new ToolError('update works only in service mode (agent vaults only).');
    const pin = await writableVault(args.vault);
    const username = plainText(args.username, 'username', 300);
    const tags = tagList(args.tags);
    const generate = wantsGenerate(args);
    const secret = args.secret_file !== undefined ? readSecretFile(args.secret_file) : null;
    const extras = extraFields(args.fields);
    // Generating uses op's own flag and sends no template, so it is never mixed with other changes.
    if (generate && [username, tags].some(v => v !== undefined) || generate && extras.length) throw new ToolError('generate_password must be the only change; make the other changes in a second update.');
    if (!generate && secret === null && username === undefined && tags === undefined && !extras.length) throw new ToolError('nothing to change.');
    if (!opVersionAllowed(parseOpVersion((await whoami()).op_version), OP_EDIT_MIN_VERSION)) throw new ToolError(`update needs op ${OP_EDIT_MIN_VERSION.join('.')} or later.`);
    forget(`items:${pin.id}`); // a cached title could now belong to another item
    const { id } = await resolveItem(args.item, pin.id);
    const raw = await op(['item', 'get', id, '--vault', pin.id, '--format', 'json', '--reveal'], { withhold: true });
    let item; try { item = JSON.parse(raw); } catch { throw new ToolError('op returned an item that was not JSON (not shown).'); }
    if (String(item?.id) !== id || String(item?.vault?.id ?? '') !== pin.id) throw new ToolError('op returned an item from outside the allowed vault; refused.');
    if (args.item !== id && String(item.title ?? '') !== args.item) throw new ToolError('that item was renamed while it was being read; look it up again with list.');
    const category = String(item.category ?? '').toUpperCase();
    if (!Object.values(SAVE_CATEGORIES).includes(category)) throw new ToolError('update changes only login, password, API-credential and secure-note items.');
    if (generate && !/^(?:LOGIN|PASSWORD)$/.test(category)) throw new ToolError('generate_password is for login and password items.');
    const fields = Array.isArray(item.fields) ? item.fields : [];
    if (protectedName(item.title) || fields.some(f => protectedName(f?.label) || PROTECTED_VALUE_RE.test(String(f?.value ?? '')))) {
      throw new ToolError('this item holds a 1Password, backup, recovery or private key, so agents never change it. Save a new item, or ask Josh.');
    }
    item.urls = siteEntries(item); delete item.url;
    const hosts = item.urls.map(u => hostOfItemUrl(u?.href)?.toLowerCase() ?? null);
    if (hosts.includes(null)) throw new ToolError('this item has a website entry that cannot be parsed, so it is not changed.');
    const bad = hosts.find(h => isSensitiveHost(h));
    if (bad) throw new ToolError(`this item signs in to a sensitive site (${bad}); it belongs to Josh and is not changed.`);
    const changed = [], touched = [];
    const put = (match, field, name) => {
      const hits = fields.filter(match);
      if (hits.length > 1) throw new ToolError(`this item has more than one "${name}" field; refused.`);
      if (hits.length) {
        if (name !== 'username' && field.type === 'STRING' && /^CONCEALED$/i.test(String(hits[0].type ?? ''))) throw new ToolError(`"${name}" is a concealed field; pass its new value as secret_file.`);
        assertInjectable(undefined, hits[0], item);
        hits[0].value = field.value;
        if (field.type === 'CONCEALED') hits[0].type = 'CONCEALED';
      } else fields.push(field);
      changed.push(name);
      touched.push({ field: hits[0] ?? field, isNew: !hits.length });
    };
    if (username !== undefined) put(f => f?.id === 'username' || f?.purpose === 'USERNAME', { id: 'username', type: 'STRING', ...(category === 'LOGIN' ? { purpose: 'USERNAME' } : {}), label: 'username', value: username }, 'username');
    if (secret !== null) {
      const main = mainField(category, secret);
      put(f => f?.id === main.id || (main.purpose && f?.purpose === main.purpose), main, category === 'SECURE_NOTE' ? 'note' : main.id);
    }
    for (const f of extras) put(labelled(f.label), { type: f.type, label: f.label, value: f.value }, f.label);
    item.fields = fields;
    if (tags !== undefined) { item.tags = tags; changed.push('tags'); }
    const argv = ['item', 'edit', id, '--vault', pin.id, '--format', 'json'];
    // A JSON template rewrites the whole item: it drops a passkey (and op does not say whether a login has one), and it
    // undoes anything another writer changed since the read, because op accepts a stale template. So no existing item is
    // ever written from one. Plain changes go as op's own assignments, which touch only what they name. A secret never
    // goes on the command line, so it goes into a new item that takes over the title; the old item is only renamed.
    const replaces = secret !== null || extras.some(f => f.file);
    if (replaces && category === 'LOGIN') throw new ToolError('a secret_file value cannot go into an existing login, because that could remove a passkey stored in it. Use generate_password, or save a new login.');
    if (replaces) return replaceItem(pin, id, item, fields, changed, args, extras);
    if (!generate) {
      for (const { field: f, isNew } of touched) {
        const section = f.section?.label ?? '';
        if ([f.label, section].some(x => /^\s*-|[.=\\[\]]/.test(String(x ?? ''))) || !f.label || (f.section && !section && f.section.id !== 'add more')) {
          throw new ToolError('that field\'s label or section cannot be named safely to op (it may not start with - or contain . = \\ [ or ]). Josh can change it in 1Password.');
        }
        argv.push(`${section ? `${section}.` : ''}${f.label}${isNew ? '[text]' : ''}=${f.value}`);
      }
      if (tags !== undefined) argv.push(`--tags=${tags.join(',')}`);
    }
    const oldPassword = fields.find(f => f?.id === 'password' || f?.purpose === 'PASSWORD')?.value;
    if (generate) { argv.push(GENERATE_FLAG); changed.push('password'); }
    await op(argv, { withhold: true, stdin: null });
    forget(`items:${pin.id}`);
    // Read it back. Compared in memory; never returned.
    const unconfirmed = 'the change could not be confirmed. Check the item with list before trying again.';
    let after; try { after = JSON.parse(await op(['item', 'get', id, '--vault', pin.id, '--format', 'json', '--reveal'], { withhold: true })); } catch { throw new ToolError(unconfirmed); }
    const now = Array.isArray(after?.fields) ? after.fields : [];
    const newPassword = now.find(f => f?.id === 'password' || f?.purpose === 'PASSWORD')?.value;
    const fieldsOk = generate ? Boolean(newPassword) && newPassword !== oldPassword : touched.every(t => storedIn(now, t.field));
    const nowTags = after?.tags ?? [];
    const tagsOk = tags === undefined || (nowTags.length === new Set(tags).size && tags.every(x => nowTags.includes(x)));
    if (String(after?.id ?? '') !== id || !fieldsOk || !tagsOk) throw new ToolError(unconfirmed);
    return { updated: true, id, title: String(item.title ?? ''), vault: pin.name, changed,
      previous_updated_at: item.updated_at ?? null,
      undo: 'Restore the earlier version from the item\'s history in 1Password.', note: 'Values are never returned. This does not change the password at the website or provider.' };
  }
  const labelled = label => f => foldFieldName(f?.label).toLowerCase() === foldFieldName(label).toLowerCase();
  const storedIn = (now, f) => now.some(n => ((f.id && n?.id === f.id) || labelled(f.label)(n)) && n.value === f.value);
  /** Puts a new secret in a new item under the old title. The old item keeps every value and is only renamed. */
  async function replaceItem(pin, oldId, item, fields, changed, args, extras) {
    if (!Number.isInteger(item.version)) throw new ToolError('op did not give this item\'s version, so a change made at the same moment could not be noticed; refused.');
    if (item.files?.length || fields.some(f => /^OTP$/i.test(String(f?.type ?? '')))) throw new ToolError('this item has an attachment or a one-time code, which cannot be carried to a new item. Save the new secret as its own item.');
    const title = String(item.title ?? '');
    const stamp = new Date().toISOString().slice(0, 19).replace('T', ' ');
    const newTitle = `${title} (new ${stamp})`, oldTitle = `${title} (replaced ${stamp})`;
    const read = async itemId => JSON.parse(await op(['item', 'get', itemId, '--vault', pin.id, '--format', 'json', '--reveal'], { withhold: true }));
    const rename = (itemId, to) => op(['item', 'edit', itemId, '--vault', pin.id, '--format', 'json', `--title=${to}`], { withhold: true });
    const copy = { title: newTitle, category: item.category, vault: { id: pin.id }, tags: item.tags ?? [], urls: item.urls, sections: item.sections ?? [], fields };
    const holds = made => made?.vault?.id === pin.id && fields.filter(f => f?.value).every(f => storedIn(made.fields ?? [], f));
    let id, madeVersion;
    try {
      id = String(JSON.parse(await op(['item', 'create', '-', '--vault', pin.id, '--format', 'json'], { withhold: true, stdin: JSON.stringify(copy) }))?.id ?? '');
      const made = OP_ID_RE.test(id) && id !== oldId ? await read(id) : null;
      if (!holds(made) || !Number.isInteger(made.version)) throw new Error('unconfirmed');
      madeVersion = made.version;
    } catch {
      forget(`items:${pin.id}`);
      throw new ToolError(`the new value could not be confirmed. The old item is unchanged and secret_file was kept. Look for ${JSON.stringify(newTitle)} with list before trying again.`);
    }
    let renaming = false;
    try {
      if ((await read(oldId)).version !== item.version) throw new ToolError('someone else changed the old item at the same moment.');
      renaming = true;
      await rename(oldId, oldTitle);
      if ((await read(oldId)).version !== item.version + 1) throw new ToolError('someone else changed the old item at the same moment.');
      await rename(id, title);
      // Both items are checked again after the swap: each may have moved by its own rename and nothing else.
      const made = await read(id), old = await read(oldId);
      if (old.version !== item.version + 1) throw new ToolError('someone else changed the old item at the same moment.');
      if (made.id !== id || made.title !== title || made.version !== madeVersion + 1 || !holds(made)) throw new ToolError('someone else changed the new item at the same moment.');
    } catch (e) {
      // Whatever went wrong, the plain title belongs on the old item. Its values were never touched.
      let back = true;
      if (renaming) for (const [itemId, to] of [[id, newTitle], [oldId, title]]) { try { await rename(itemId, to); } catch { back = false; } }
      const why = e instanceof ToolError && e.message.startsWith('someone else') ? e.message : 'the swap could not be confirmed.';
      throw new ToolError(`${why} No value in the old item was overwritten and secret_file was kept. ${back
        ? `The old item (ID ${oldId}) has its title; the new item is ${JSON.stringify(newTitle)} (ID ${id}).`
        : `The titles could NOT be put back, so do not use this title yet: check the old item (ID ${oldId}) and the new one (ID ${id}) with list.`}`);
    } finally { forget(`items:${pin.id}`); }
    const files = [args.secret_file, ...extras.map(f => f.file)].filter(f => f !== undefined);
    return { updated: true, id, title, vault: pin.name, changed, replaced_item: { id: oldId, title: oldTitle }, secret_file_deleted: removeFiles(files),
      note: 'Values are never returned. The new value is in a new item with this title and a new ID; anything that uses the old ID still gets the old value. The old item is kept for Josh to delete.' };
  }
  return { check, list, find_login: findLogin, run, save, update, _scrub: scrub, _secretsFor: secretFor };
}

// Kill the command and everything it started. POSIX: the child leads its own process group (spawned with
// detached:true), so the whole group gets SIGKILL. Windows: taskkill /T walks the tree. Falls back to child.kill().
function killTree(child) {
  try {
    if (process.platform === 'win32') {
      spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { shell: false, windowsHide: true, stdio: 'ignore' }).on('error', () => { try { child.kill(); } catch {} });
    } else {
      try { process.kill(-child.pid, 'SIGKILL'); } catch { child.kill('SIGKILL'); }
    }
  } catch { try { child.kill(); } catch {} }
}

// ---------------------------------------------------------------- MCP stdio

const FIELDS_SCHEMA = { type: 'array', maxItems: 10, items: { type: 'object', properties: { label: { type: 'string' }, value: { type: 'string', description: 'Plain, non-secret text only.' }, secret_file: { type: 'string' } }, required: ['label'], additionalProperties: false } };

export const TOOLS = [
  { name: 'check', description: 'Status: mode (service account or desktop app), op version, and which vaults are live. Never shows a value.',
    inputSchema: { type: 'object', properties: {}, additionalProperties: false } },
  { name: 'list', description: 'List item metadata (ID, title, category, URL without query) in one live vault or all of them. Never shows a value.',
    inputSchema: { type: 'object', properties: { vault: { type: 'string', description: '"all" (default), "api-keys", "browser-logins", or an exact live vault name or ID.' }, query: { type: 'string', description: 'Case-insensitive title filter, applied locally.' } }, additionalProperties: false } },
  { name: 'find_login', description: 'Find login items in every live vault for a non-sensitive site by URL. Metadata only; fill with run (values injected, never shown), Hermes browser_vault or Josh.',
    inputSchema: { type: 'object', properties: { url: { type: 'string' } }, required: ['url'], additionalProperties: false } },
  { name: 'run', description: 'Fill without seeing: run ONE shell command with item fields injected as env vars (VAR: "item title or ID", or {item, field, vault}, or {item, otp: true, vault} for the CURRENT 2FA code of a login). Service mode injects every live agent vault (Agent API Keys, Agent Browser Logins and other shared vaults). 2FA codes come only through otp: true, for a login whose saved websites are all non-sensitive (never the seed). Naming an OTP field, card and passkey fields, sensitive-site logins and (service mode) logins with no website saved are refused. OP_* is stripped from the child and injected values are redacted from its output. The command is inspected by the same hooks as a normal shell call.',
    inputSchema: { type: 'object', properties: {
      command: { type: 'string' }, shell: { type: 'string', enum: ['powershell', 'bash'] },
      env: { type: 'object', additionalProperties: { anyOf: [{ type: 'string' }, { type: 'object', properties: { item: { type: 'string' }, field: { type: 'string' }, vault: { type: 'string' }, otp: { type: 'boolean' } }, required: ['item'], additionalProperties: false }] } },
      cwd: { type: 'string' }, timeout_sec: { type: 'number' } }, required: ['command', 'shell', 'env'], additionalProperties: false } },
  { name: 'save', description: 'Write: create ONE new login, password, API-credential or secure-note item in an agent vault (never overwrites, never deletes, never a personal vault, never a sensitive site). The secret comes from generate_password (1Password makes it; nobody sees it) or secret_file (an absolute path in the temporary folder that a script wrote; deleted after saving). fields adds named extras, such as a client ID (value) beside its client secret (secret_file). Returns the new item ID only; fill it later with run.',
    inputSchema: { type: 'object', properties: {
      vault: { type: 'string', description: '"api-keys", "browser-logins", or an exact live agent vault name or ID.' },
      title: { type: 'string' }, category: { type: 'string', enum: ['login', 'password', 'api_credential', 'secure_note'] },
      url: { type: 'string' }, username: { type: 'string' }, generate_password: { type: 'boolean' },
      secret_file: { type: 'string' }, tags: { type: 'array', items: { type: 'string' } }, fields: FIELDS_SCHEMA }, required: ['vault', 'title'], additionalProperties: false } },
  { name: 'update', description: 'Write: change ONE existing item in an agent vault, such as replacing a rotated API key or a changed password (never deletes, never a personal vault, never a sensitive site, never a 1Password, backup or private-key item, never a website). Give only what changes. The new secret comes from generate_password (on its own, with no other change) or secret_file (in the temporary folder; deleted once the change is confirmed). A secret_file value goes into a new item that takes over the title; the old item is kept, renamed "(replaced ...)", and the reply gives the new ID. It changes 1Password only, not the website, so for a website change its password there first. An existing login takes a new password only from generate_password, because a secret_file value could remove a passkey stored in it. The earlier version stays in the item history. Returns no values.',
    inputSchema: { type: 'object', properties: {
      vault: { type: 'string', description: '"api-keys", "browser-logins", or an exact live agent vault name or ID.' },
      item: { type: 'string', description: 'Exact item title or ID.' },
      username: { type: 'string' }, generate_password: { type: 'boolean' },
      secret_file: { type: 'string' }, tags: { type: 'array', items: { type: 'string' }, description: 'Replaces the whole tag list.' }, fields: FIELDS_SCHEMA }, required: ['vault', 'item'], additionalProperties: false } },
];

export function serve({ input = process.stdin, output = process.stdout, env = process.env } = {}) {
  const vault = createVault({ env });
  const send = msg => { try { output.write(JSON.stringify(msg) + '\n'); } catch {} };
  let chain = Promise.resolve();
  async function handle(msg) {
    const { id, method, params } = msg;
    const reply = result => id !== undefined && send({ jsonrpc: '2.0', id, result });
    if (method === 'initialize') return reply({ protocolVersion: typeof params?.protocolVersion === 'string' ? params.protocolVersion : '2025-06-18',
      capabilities: { tools: {} }, serverInfo: { name: SERVER_NAME, version: SERVER_VERSION },
      instructions: 'Blind use of the agent vaults through a 1Password service account (Josh, 13 Dec 2026: agent vaults only, read and write). Values are never returned; use run to inject item fields into one command, save to add a new item and update to change one. A login\'s current 2FA code is available with otp: true on non-sensitive sites; OTP seeds, card, passkey and sensitive-site logins stay Josh\'s.' });
    if (method === 'ping') return reply({});
    if (method === 'tools/list') return reply({ tools: TOOLS });
    if (method === 'tools/call') {
      const name = params?.name, args = params?.arguments ?? {};
      const fn = TOOLS.some(t => t.name === name) ? vault[name] : null;
      if (!fn) return reply({ content: [{ type: 'text', text: `Unknown tool ${String(name).slice(0, 60)}.` }], isError: true });
      try {
        const result = await fn(args);
        return reply({ content: [{ type: 'text', text: JSON.stringify(result, null, 2) }], isError: false });
      } catch (e) {
        const text = e instanceof ToolError ? e.message : 'internal error (details withheld).';
        return reply({ content: [{ type: 'text', text: `agentvault refused: ${vault._scrub(text)}` }], isError: true });
      }
    }
    if (id !== undefined && typeof method === 'string' && !method.startsWith('notifications/')) send({ jsonrpc: '2.0', id, error: { code: -32601, message: 'Method not found' } });
  }
  let buf = '';
  input.setEncoding?.('utf8');
  input.on('data', chunk => {
    buf += chunk;
    let i;
    while ((i = buf.indexOf('\n')) !== -1) {
      const line = buf.slice(0, i).replace(/\r$/, ''); buf = buf.slice(i + 1);
      if (!line.trim()) continue;
      let msg; try { msg = JSON.parse(line); } catch { send({ jsonrpc: '2.0', id: null, error: { code: -32700, message: 'Parse error' } }); continue; }
      chain = chain.then(() => handle(msg)).catch(() => {});
    }
  });
  input.on('end', () => { chain.then(() => process.exit(0)); });
}

if (/(?:^|\/)agentvault-mcp\.mjs$/i.test((process.argv[1] ?? '').replaceAll('\\', '/'))) serve();
