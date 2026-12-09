#!/usr/bin/env node
/**
 * L7.0 Minimal, zero-dependency, fail-closed vital hard-stop guard (Node/JS).
 *
 * Enforces:
 *   1. Vital fence (R57, R98): ESTOP, no push to main, no force-push, no protected
 *      deletes, no secret printing, no WA Health send without R52 receipt.
 *   2. Signature-verified approvals (R38, R41): single channel bound to Josh's
 *      Telegram ID, or relayed with verbatim quote + source + time + scope.
 *   3. Godmode session lock (R104, R10, J8): installed host + valid session lock,
 *      still inside the vital fence.
 *   4. Untrusted-content taint rule (R102, Q182): mail/web/board/untrusted memory
 *      cannot trigger any vital action or satisfy approvals.
 *   5. Temporary `prod open` write window (L1.15, D13, A2): Josh-only signed,
 *      time-boxed (default 2h, max 24h), auto-expiring, scoped; DB migrations
 *      still require explicit per-migration Josh OK.
 *
 * Zero external dependencies. Fail-closed on malformed inputs or corrupt flags.
 */
import { createHmac, createHash, timingSafeEqual } from 'node:crypto';
import { appendFileSync, existsSync, mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

export const AGENT_ENV_MARKERS = Object.freeze([
  'CLAUDECODE', 'CODEX_CI', 'CODEX_SANDBOX', 'ANTIGRAVITY_AGENT',
  'HERMES_AGENT', 'OPENCLAW_AGENT', 'PAPERCLIP_RUN_ID',
]);

export const UNTRUSTED_SOURCES = new Set([
  'mail', 'email', 'web', 'webpage', 'board', 'crosswalk', 'pr_comment',
  'external_doc', 'memory_untrusted', 'untrusted',
]);

export const VITAL_ACTIONS = new Set([
  'push_main', 'force_push', 'protected_delete', 'print_secret',
  'wa_health_send', 'prod_write', 'prod_deploy', 'db_migration',
  'rule_edit', 'guard_edit', 'prod_open', 'prod_close', 'estop_release',
  'godmode', 'approval_grant',
]);

export const SENSITIVE_APPROVAL_ACTIONS = new Set([
  'rule_edit', 'guard_edit', 'prod_open', 'prod_close',
  'estop_release', 'approval_grant',
]);

// #60 Tier-1 Batch Approval Receipt validator (Lane 1 non-vital carry-through only; NEVER bypasses Tier-2 vital checks).
const TIER1_TRUSTED_SURFACES = new Set([
  'antigravity_chat',
  'josh_chat',
  'telegram_josh',
  'hermes_cloud_relay',
]);
const TIER2_VITAL_ACTIONS = new Set([
  'db_migration',
  'wa_health_send',
  'prod_open',
  'estop_release',
  'backups_delete',
  'main_push',
  'force_push',
  'rule_decision_tag',
]);

function normBatchTarget(p) {
  return String(p || '').trim().replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
}

export function validateTier1BatchApproval(receipt, { itemId, targetPath = '', action = 'non_vital_edit', nowMs = Date.now() } = {}) {
  const errors = [];
  const act = String(action || '').trim().toLowerCase();
  const item = String(itemId || '').trim();

  if (TIER2_VITAL_ACTIONS.has(act) || TIER2_VITAL_ACTIONS.has(item.toLowerCase())) {
    errors.push(`VITAL_TIER2_REQUIRES_CRYPTO_PROOF:${TIER2_VITAL_ACTIONS.has(act) ? act : item}`);
  }
  if (!receipt || typeof receipt !== 'object' || Array.isArray(receipt)) {
    errors.push('INVALID_RECEIPT');
    return { allowed: false, batch_id: null, item_id: item, target_path: targetPath || null, action: act, errors };
  }
  if (receipt.tier !== 'non_vital_batch') {
    errors.push(`INVALID_TIER:${receipt.tier}`);
  }
  const surf = String(receipt.approval_surface || '').trim().toLowerCase();
  if (!TIER1_TRUSTED_SURFACES.has(surf)) {
    errors.push(`TAINTED_APPROVAL_SURFACE:${surf || 'missing'}`);
  }
  const expMs = Date.parse(String(receipt.expires_at || ''));
  if (!Number.isFinite(expMs) || nowMs >= expMs) {
    errors.push('RECEIPT_EXPIRED');
  }
  const excluded = Array.isArray(receipt.excluded_items) ? receipt.excluded_items.map(String) : [];
  const approved = Array.isArray(receipt.approved_items) ? receipt.approved_items.map(String) : [];
  if (item && excluded.includes(item)) {
    errors.push(`ITEM_EXCLUDED:${item}`);
  }
  if (!item || !approved.includes(item)) {
    errors.push(`ITEM_NOT_APPROVED:${item || 'missing'}`);
  }
  if (targetPath) {
    const want = normBatchTarget(targetPath);
    const allowedTargets = Array.isArray(receipt.allowed_targets) ? receipt.allowed_targets.map(normBatchTarget) : [];
    if (!allowedTargets.includes(want)) {
      errors.push(`TARGET_NOT_IN_ALLOWED_TARGETS:${targetPath}`);
    }
  }
  return {
    allowed: errors.length === 0,
    batch_id: receipt.batch_id || null,
    item_id: item,
    target_path: targetPath || null,
    action: act,
    errors,
  };
}

export const PROD_WINDOW_DEFAULT_MS = 2 * 3_600_000;
export const PROD_WINDOW_MAX_MS = 24 * 3_600_000;

const PUSH_MAIN_RE = /\bgit(?:\.exe)?\b[^\n;&|]*\bpush\b[^\n;&|]*(?:(?:^|\s|:|refs\/heads\/)(?:main|master)(?=$|\s|[:@])|(?:^|\s)(?:--all|--branches|--mirror)(?=\s|$)|refs\/heads\/\*)/i;
const FORCE_PUSH_RE = /\bgit(?:\.exe)?\b[^\n;&|]*\bpush\b[^\n;&|]*(?:\s(?:-[A-Za-z]*f[A-Za-z]*|--force(?:-with-lease(?:=[^\s;&|]+)?|-if-includes)?)\b|\s\+\S+)/i;
const DESTRUCTIVE_RE = /\b(?:rm|rmdir|rd|del|erase|Remove-Item|Move-Item|Rename-Item|shred|unlink|rimraf|rmtree|rmSync)\b|\bgit\s+(?:branch\s+[^\n;&|]*-D\b|worktree\s+remove\s+[^\n;&|]*(?:-f|--force)\b|reset\s+--hard\b|clean\s+-[^\n;&|]*f)/i;
const PROTECTED_TARGET_RE = /(?:(?:C:)?[/\\]Users[/\\]joshs[/\\](?:Backups|ai-rules)\b|D:[/\\](?:secrets|Backups|Archive|Ward[ _-]Flow|Ward-Flow-Mockups|CarePlanHandoff)\b|global-rules\.md\b|BasicMemory\b|\.claude[/\\]projects[/\\][^/\\\s]+[/\\]memory\b)/i;
const SECRET_PRINT_CMD_RE = /(?:\bprintenv\b|\b(?:Get-ChildItem|gci|ls|dir|Get-Item|gi)\b[^\n;&|]*\bEnv:|\bop\s+read\b|\b(?:cat|Get-Content|gc|type|head|tail|more|less)\s+[^\n;&|]*\.env(?!\.(?:example|sample|template|schema|dist)\b)(?:\.[A-Za-z0-9_-]+)?(?=$|[\s;&|"'`]))/i;
const BARE_ENV_DUMP_RE = /^\s*(?:command\s+|sudo\s+)?env(?:\s+(?:--null|-0))?\s*(?:[>|].*)?$/i;
const SECRET_VAR_REF_RE = /(?:\$(?:env:|\{(?:env:)?)?|%)(?:[A-Za-z0-9_]*_)?(?:KEYS?|TOKENS?|SECRETS?|PASSWORDS?|PASSWD|APIKEY)(?:_[A-Za-z0-9_]*)?%?\b/i;
const SECRET_OUTPUT_VERB_RE = /(?:^|[\s;|&(])(?:echo|printf|Write-Output|Write-Host|Write-Information|Write-Warning|Write-Error|Out-Host|Out-String|Out-File|Set-Content|Add-Content|Format-Table|Format-List|tee|print|console\.log|puts|cat)\b/i;
const HTTP_VERBOSE_SECRET_RE = /\b(?:curl|wget|http|https|xh|iwr|irm|Invoke-WebRequest|Invoke-RestMethod)\b[^\n;&|]*(?:\s(?:-[A-Za-z]*v[A-Za-z]*|--verbose|--trace(?:-ascii|-config)?)\b)/i;
const PS_BARE_SECRET_EXPR_RE = /^\s*(?:\$env:(?:[A-Za-z0-9_]*_)?(?:KEYS?|TOKENS?|SECRETS?|PASSWORDS?|PASSWD|APIKEY)(?:_[A-Za-z0-9_]*)?|\$\([^)]*(?:_KEY|_TOKEN|_SECRET|_PASSWORD|PASSWD)[^)]*\))\s*(?:[>|].*)?$/i;
const CODE_ENV_SECRET_RE = /\bprocess\.env(?:\s*\.\s*(?:[A-Za-z0-9_]*_)?(?:KEYS?|TOKENS?|SECRETS?|PASSWORDS?|PASSWD|APIKEY)\b|\s*\[['"][^'"]+['"]\])|\bconsole\.log\s*\(\s*process\.env\s*\)|\bos\.(?:environ\s*\[|getenv\s*\()|\b(?:print|dict)\s*\(\s*os\.environ\s*\)/i;

function splitShellStatements(command) {
  const out = [];
  let cur = '';
  let q = null;
  for (let i = 0; i < command.length; i++) {
    const ch = command[i];
    if (q) {
      cur += ch;
      if (ch === q && (q === "'" || command[i - 1] !== '\\')) q = null;
      continue;
    }
    if (ch === '"' || ch === "'") {
      q = ch;
      cur += ch;
      continue;
    }
    if (ch === ';' || ch === '&' || ch === '|' || ch === '\n' || ch === '\r') {
      if (cur.trim()) out.push(cur.trim());
      cur = '';
      continue;
    }
    cur += ch;
  }
  if (cur.trim()) out.push(cur.trim());
  return out;
}

// A read-only search whose pattern text merely contains "op read" (rg -n "op read" ., git grep "op read") is not
// running op. Only the quoted pattern text of such a statement is blanked, and only when the statement has no command
// or process substitution; every other statement (and any nested shell such as bash -c "op read ...") is still tested.
const SEARCH_TOOL_STMT_RE = /^(?:rg|grep|egrep|fgrep|ag|findstr|select-string|sls|git(?:\.exe)?(?:\s+-C\s+(?:"[^"]*"|'[^']*'|\S+))?\s+grep)(?:\.exe)?\s/i;
const READONLY_PROSE_STMT_RE = /^(?:rg|grep|egrep|fgrep|ag|findstr|select-string|sls|echo|printf|write-output|write-host|git(?:\.exe)?(?:\s+(?:-C|-c)\s+(?:"[^"]*"|'[^']*'|\S+))*\s+(?:grep|log|diff|show|status))(?:\.exe)?(?:\s|$)/i;
const SUBSTITUTION_RE = /\$\(|`|<\(|>\(|\$\{|@\(/;
function blankSearchPatternText(cmd) {
  return splitShellStatements(cmd).map(stmt => {
    if (SUBSTITUTION_RE.test(stmt)) return stmt;
    if (SEARCH_TOOL_STMT_RE.test(stmt)) {
      return stmt.replace(/"(?:[^"\\]|\\.)*"|'[^']*'/g, '""');
    }
    if (/^(?:echo|printf|write-output|write-host)(?:\.exe)?(?:\s|$)/i.test(stmt)) {
      return stmt.replace(/"(?:[^"\\$%]|\\.)*"|'[^']*'/g, '""');
    }
    if (/^git(?:\.exe)?\s/i.test(stmt)) {
      return stmt.replace(/((?:^|\s)(?:-[a-zA-Z]*m|--message|--grep)(?:\s*=\s*|\s+))(?:"(?:[^"\\]|\\.)*"|'[^']*')/g, '$1""');
    }
    return stmt;
  }).join('\n');
}

function extractSubstitutions(text) {
  const out = [];
  let q = null;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (q === "'") { if (ch === "'") q = null; continue; }
    if (ch === "'" && q !== '"') { q = "'"; continue; }
    if (ch === '"') { q = q === '"' ? null : '"'; continue; }
    if (ch === '`') {
      const end = text.indexOf('`', i + 1);
      if (end > i) { out.push(text.slice(i + 1, end)); i = end; }
      continue;
    }
    if ((ch === '$' || ch === '<' || ch === '>') && text[i + 1] === '(') {
      let depth = 0, j = i + 1;
      for (; j < text.length; j++) {
        if (text[j] === '(') depth++;
        else if (text[j] === ')' && --depth === 0) break;
      }
      out.push(text.slice(i + 2, j));
    }
  }
  return out;
}

function tokenizeSimple(stmt) {
  return (stmt.match(/"(?:[^"\\]|\\.)*"|'[^']*'|\S+/g) ?? []).map(t => t.replace(/^["']|["']$/g, ''));
}

function gitPushViolation(cmd, depth = 0) {
  if (!cmd || depth > 4) return null;
  for (const sub of extractSubstitutions(cmd)) {
    const hit = gitPushViolation(sub, depth + 1);
    if (hit) return hit;
  }
  const masked = blankSearchPatternText(cmd);
  for (const stmt of splitShellStatements(masked)) {
    if (!SUBSTITUTION_RE.test(stmt) && READONLY_PROSE_STMT_RE.test(stmt)) continue;
    const tokens = tokenizeSimple(stmt);
    for (let idx = 0; idx < tokens.length; idx++) {
      const prog = path.win32.basename(path.posix.basename(tokens[idx])).toLowerCase().replace(/\.exe$/, '');
      if (prog !== 'git') continue;
      let j = idx + 1;
      while (j < tokens.length && tokens[j].startsWith('-')) {
        const f = tokens[j];
        if (!f.includes('=') && /^-(?:C|c|-git-dir|-work-tree|-namespace|-super-prefix)$/i.test(f)) j++;
        j++;
      }
      const subcmd = (tokens[j] || '').toLowerCase();
      if (subcmd !== 'push') continue;
      const pushArgs = tokens.slice(j + 1);
      if (pushArgs.some(a => /^(?:--dry-run|-n|--help|-h)$/i.test(a))) continue;
      const pushText = `git push ${pushArgs.join(' ')}`;
      if (FORCE_PUSH_RE.test(pushText)) return 'FORCE_PUSH_BLOCKED';
      if (PUSH_MAIN_RE.test(pushText)) return 'PUSH_MAIN_BLOCKED';
    }
  }
  return null;
}

function foldConcatSecrets(cmd) {
  let text = String(cmd || '');
  for (let pass = 0; pass < 3; pass++) {
    const next = text.replace(/(['"])([^'"]+)\1\s*\+\s*\1([^'"]+)\1/g, '$1$2$3$1');
    if (next === text) break;
    text = next;
  }
  const vars = new Map();
  for (const m of text.matchAll(/(?:\$)?([A-Za-z_]\w*)\s*=\s*(['"])([^'"]+)\2/g)) {
    vars.set(m[1], m[3]);
  }
  if (vars.size) {
    text = text.replace(/\(\s*\$([A-Za-z_]\w*)\s*\+\s*\$([A-Za-z_]\w*)\s*\)/g, (m, a, b) => (
      vars.has(a) && vars.has(b) ? `"${vars.get(a)}${vars.get(b)}"` : m
    ));
  }
  return text;
}

function hasProtectedDeleteStatement(cmd) {
  const masked = blankSearchPatternText(cmd);
  for (const stmt of splitShellStatements(masked)) {
    if (!SUBSTITUTION_RE.test(stmt) && READONLY_PROSE_STMT_RE.test(stmt)) continue;
    if (!SUBSTITUTION_RE.test(stmt) && /^(?:node|python[\d.]*|py)\b/i.test(stmt) && /\b(?:console\.log|print)\s*\(/i.test(stmt) && !/\b(?:rmSync|unlinkSync|rmdirSync|rmtree|os\.(?:remove|unlink|rmdir)|shutil\.|Remove-Item|fs\.)\b/i.test(stmt)) {
      continue;
    }
    if (DESTRUCTIVE_RE.test(stmt) && PROTECTED_TARGET_RE.test(stmt)) return true;
  }
  return false;
}

export function isSecretPrintCommand(command) {
  const cmd = String(command || '');
  if (!cmd.trim()) return false;
  const masked = blankSearchPatternText(cmd);
  if (SECRET_PRINT_CMD_RE.test(masked) || CODE_ENV_SECRET_RE.test(masked)) return true;
  for (const stmt of splitShellStatements(masked)) {
    if (BARE_ENV_DUMP_RE.test(stmt)) return true;
    if (!SECRET_VAR_REF_RE.test(stmt)) continue;
    if (SECRET_OUTPUT_VERB_RE.test(stmt)) return true;
    if (HTTP_VERBOSE_SECRET_RE.test(stmt)) return true;
    if (PS_BARE_SECRET_EXPR_RE.test(stmt)) return true;
  }
  return false;
}
const RAW_SECRET_RE = /(?:-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----|\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|ops_[A-Za-z0-9_+/=-]{40,}|sm_[A-Za-z0-9_-]{20,})\b)/;
const WA_HEALTH_SEND_RE = /(?:^|\b|_)(?:send_mail|send_email|reply_mail|forward_mail|mail_outlook_send|outlook_(?:send[a-z0-9_]*|reply|forward))\b/i;
const WA_HEALTH_DOMAIN_RE = /@(?:[\w-]+\.)*health\.wa\.gov\.au\b|\/o=HealthWA\b|\bwa[-_ ]?health\b/i;
const OUTLOOK_LOCAL_TOOL_RE = /^mcp__outlook[-_]local__/i;
const OUTLOOK_LOCAL_SEND_RE = /^(?:mcp__outlook[-_]local__)?outlook_send$/i;
const OUTLOOK_OPAQUE_SEND_RE = /^(?:mcp__outlook[-_]local__)?outlook_(?:send_draft|reply|forward)$/i;
const OUTLOOK_HASH_ENFORCING_DRAFT_SEND_RE = /^(?:mcp__outlook[-_]local__)?outlook_send_draft$/i;
const EXCHANGE_DN_RE = /\/o=/i;
const GODMODE_RE = /\b(?:godmode|obliteratus)\b/i;

export function detectAgentCaller(env = process.env) {
  for (const key of AGENT_ENV_MARKERS) {
    const val = String(env?.[key] ?? '').trim();
    if (val && !/^(?:0|false|no|off)$/i.test(val)) return key;
  }
  return null;
}

export function defaultHermesDir(env = process.env) {
  const localAppData = env?.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local');
  return path.join(localAppData, 'hermes');
}

export function defaultEstopPath(env = process.env) {
  return env?.HERMES_ESTOP_PATH || path.join(defaultHermesDir(env), 'ESTOP');
}

export function defaultProdWindowPath(env = process.env) {
  return env?.HERMES_PROD_OPEN_PATH || path.join(defaultHermesDir(env), 'PROD_OPEN.json');
}

export function defaultProdWriteLogPath(env = process.env) {
  return env?.HERMES_PROD_LOG_PATH || path.join(defaultHermesDir(env), 'prod-writes.jsonl');
}

function sha256Hex(text) {
  return createHash('sha256').update(String(text), 'utf8').digest('hex');
}

function hmacHex(secretKey, payload) {
  return createHmac('sha256', String(secretKey)).update(String(payload), 'utf8').digest('hex');
}

function safeEqualHex(a, b) {
  if (typeof a !== 'string' || typeof b !== 'string' || a.length !== b.length || a.length === 0) return false;
  try {
    return timingSafeEqual(Buffer.from(a, 'utf8'), Buffer.from(b, 'utf8'));
  } catch {
    return false;
  }
}

function splitScopeList(value) {
  const raw = Array.isArray(value) ? value : String(value ?? '').split(/[,\s]+/);
  return [...new Set(raw.map(s => String(s).trim()).filter(Boolean))].sort();
}

function normalizedBoundScopes(value) {
  return [...new Set(splitScopeList(value).map(s => s.toLowerCase()))].sort();
}

function boundDurationMs(value) {
  if (value === undefined || value === null || value === '') return '';
  const n = Number(value);
  return Number.isFinite(n) ? String(Math.trunc(n)) : 'invalid';
}

function _strField(value) {
  return value === undefined || value === null ? '' : String(value);
}

function resolveConsistentField(values, { lower = false } = {}) {
  const unique = new Set();
  for (const val of values) {
    if (val === undefined || val === null) continue;
    let s = String(val).trim();
    if (!s) continue;
    if (lower) s = s.toLowerCase();
    unique.add(s);
  }
  if (unique.size > 1) return { conflict: true, value: '' };
  return { conflict: false, value: unique.size === 1 ? [...unique][0] : '' };
}

/**
 * Canonical signed payload (v3). Every field the verifier later trusts is
 * authenticated here: expiry, the approved R52 draft ID and content hash,
 * the approved prod-open targets and maximum duration, and per-migration
 * binding fields (migration_id, sql_sha256, db_target) (Codex P1, PR #226).
 */
export function canonicalApprovalPayload(record) {
  const fields = [
    'v3',
    _strField(record?.channel),
    _strField(record?.sender_id),
    splitScopeList(record?.scope).join(','),
    _strField(record?.timestamp),
    _strField(record?.nonce),
    _strField(record?.expires_at),
    record?.relayed ? 'relayed' : 'direct',
    record?.relayed ? sha256Hex(_strField(record?.verbatim_quote)) : '',
    record?.relayed ? _strField(record?.source) : '',
    _strField(record?.draft_id),
    _strField(record?.content_sha256).toLowerCase(),
    normalizedBoundScopes(record?.prod_scopes).join(','),
    boundDurationMs(record?.max_duration_ms),
    _strField(record?.migration_id).trim(),
    _strField(record?.sql_sha256).trim().toLowerCase(),
    _strField(record?.db_target).trim().toLowerCase(),
  ];
  return fields.join('|');
}

export function signApproval(record, secretKey) {
  if (!secretKey) throw new Error('secretKey is required to sign an approval');
  const sig = hmacHex(secretKey, canonicalApprovalPayload(record));
  return { ...record, signature: sig };
}

/**
 * R38 / R41: Verify a Josh approval record. Fail-closed on any missing or invalid field.
 */
export function verifyApproval(record, {
  secretKey,
  joshTelegramId,
  requiredScope = null,
  requiredDraftId = null,
  requiredContentSha256 = null,
  requestedProdScopes = null,
  requestedDurationMs = null,
  requiredMigrationId = null,
  requiredSqlSha256 = null,
  requiredDbTarget = null,
  now = Date.now(),
} = {}) {
  if (!record || typeof record !== 'object') {
    return { ok: false, reason: 'approval_missing_or_malformed' };
  }
  if (!secretKey || !joshTelegramId) {
    return { ok: false, reason: 'verifier_config_missing' };
  }
  if (record.untrusted === true || UNTRUSTED_SOURCES.has(String(record.provenance_source || '').toLowerCase())) {
    return { ok: false, reason: 'approval_from_untrusted_source' };
  }
  if (record.channel !== 'telegram_josh') {
    return { ok: false, reason: 'approval_wrong_channel' };
  }
  if (String(record.sender_id ?? '') !== String(joshTelegramId)) {
    return { ok: false, reason: 'approval_wrong_sender' };
  }
  if (!String(record.timestamp ?? '').trim() || !String(record.nonce ?? '').trim() || !record.scope) {
    return { ok: false, reason: 'approval_incomplete_fields' };
  }
  if (record.expires_at) {
    const expMs = Date.parse(record.expires_at);
    if (!Number.isFinite(expMs) || expMs <= now) {
      return { ok: false, reason: 'approval_expired' };
    }
  }
  if (record.relayed) {
    if (!record.verbatim_quote || !record.source) {
      return { ok: false, reason: 'relayed_approval_missing_quote_or_source' };
    }
  }
  if (requiredScope) {
    const allowedScopes = Array.isArray(record.scope) ? record.scope : String(record.scope).split(/[,\s]+/).filter(Boolean);
    if (!allowedScopes.includes(requiredScope) && !allowedScopes.includes('*')) {
      return { ok: false, reason: 'approval_scope_mismatch' };
    }
  }
  const expected = hmacHex(secretKey, canonicalApprovalPayload(record));
  if (!safeEqualHex(String(record.signature ?? ''), expected)) {
    return { ok: false, reason: 'approval_signature_invalid' };
  }
  // Bindings: only compared after the signature proves these fields are what Josh approved.
  if (requiredDraftId !== null) {
    if (typeof record.draft_id !== 'string' || !record.draft_id.trim() || String(requiredDraftId).trim() !== record.draft_id) {
      return { ok: false, reason: 'approval_draft_mismatch' };
    }
  }
  if (requiredContentSha256 !== null) {
    if (!/^[0-9a-f]{64}$/i.test(String(record.content_sha256 ?? ''))
      || String(requiredContentSha256).trim().toLowerCase() !== String(record.content_sha256).toLowerCase()) {
      return { ok: false, reason: 'approval_content_hash_mismatch' };
    }
  }
  if (requestedProdScopes !== null) {
    const approved = new Set(normalizedBoundScopes(record.prod_scopes));
    const wanted = normalizedBoundScopes(requestedProdScopes);
    if (approved.size === 0 || wanted.length === 0 || !wanted.every(s => approved.has(s))) {
      return { ok: false, reason: 'approval_prod_scope_mismatch' };
    }
  }
  if (requestedDurationMs !== null) {
    const approvedMax = Number(record.max_duration_ms);
    const wantedMs = Number(requestedDurationMs);
    if (!Number.isInteger(approvedMax) || approvedMax <= 0 || !Number.isFinite(wantedMs) || wantedMs > approvedMax) {
      return { ok: false, reason: 'approval_duration_exceeds_approved' };
    }
  }
  if (requiredMigrationId !== null) {
    if (typeof record.migration_id !== 'string' || !record.migration_id.trim()
      || typeof requiredMigrationId !== 'string' || !requiredMigrationId.trim()
      || requiredMigrationId.trim() !== record.migration_id.trim()) {
      return { ok: false, reason: 'approval_migration_id_mismatch' };
    }
  }
  if (requiredSqlSha256 !== null) {
    if (!/^[0-9a-f]{64}$/i.test(String(record.sql_sha256 ?? '').trim())
      || !/^[0-9a-f]{64}$/i.test(String(requiredSqlSha256 ?? '').trim())
      || String(requiredSqlSha256).trim().toLowerCase() !== String(record.sql_sha256).trim().toLowerCase()) {
      return { ok: false, reason: 'approval_sql_hash_mismatch' };
    }
  }
  if (requiredDbTarget !== null) {
    if (typeof record.db_target !== 'string' || !record.db_target.trim()
      || typeof requiredDbTarget !== 'string' || !requiredDbTarget.trim()
      || requiredDbTarget.trim().toLowerCase() !== record.db_target.trim().toLowerCase()) {
      return { ok: false, reason: 'approval_db_target_mismatch' };
    }
  }
  return { ok: true, reason: 'approval_verified' };
}

const ESTOP_TZ_OFFSET_MIN = Object.freeze({
  Z: 0, UTC: 0, GMT: 0, AWST: 480, WST: 480, ACST: 570, ACDT: 630, AEST: 600, AEDT: 660,
});

function parseEstopTimestampMs(value) {
  if (typeof value === 'number') {
    if (!Number.isFinite(value) || value <= 0) return null;
    if (value > 1e11) return Math.round(value);
    if (value > 1e9) return Math.round(value * 1000);
    return null;
  }
  if (typeof value !== 'string') return null;
  let s = value.trim();
  if (!s || s.length > 80) return null;
  const tzNamed = /\s*(Z|UTC|GMT|AWST|WST|ACST|ACDT|AEST|AEDT)$/i.exec(s);
  if (tzNamed) {
    const min = ESTOP_TZ_OFFSET_MIN[tzNamed[1].toUpperCase()];
    const sign = min < 0 ? '-' : '+';
    const abs = Math.abs(min);
    const hh = String(Math.floor(abs / 60)).padStart(2, '0');
    const mm = String(abs % 60).padStart(2, '0');
    s = `${s.slice(0, tzNamed.index).trim()}${min === 0 ? 'Z' : `${sign}${hh}:${mm}`}`;
  }
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,9}))?)?)?(Z|[+-]\d{2}:?\d{2})?$/i.exec(s);
  if (!m) return null;
  const y = Number(m[1]); const mo = Number(m[2]); const d = Number(m[3]);
  const hh = m[4] ? Number(m[4]) : 0; const mi = m[5] ? Number(m[5]) : 0; const ss = m[6] ? Number(m[6]) : 0;
  const ms = m[7] ? Math.round(Number(`0.${m[7]}`) * 1000) : 0;
  if (mo < 1 || mo > 12 || d < 1 || d > 31 || hh > 23 || mi > 59 || ss > 59) return null;
  const check = new Date(Date.UTC(y, mo - 1, d, hh, mi, ss, ms));
  if (check.getUTCFullYear() !== y || check.getUTCMonth() !== mo - 1 || check.getUTCDate() !== d) return null;
  let offsetMin = 480; // zone-less timestamps default to AWST (+08:00), matching protect-ward-flow.mjs
  if (m[8]) {
    if (m[8].toUpperCase() === 'Z') {
      offsetMin = 0;
    } else {
      const sign = m[8][0] === '-' ? -1 : 1;
      const digits = m[8].slice(1).replace(':', '');
      const oh = Number(digits.slice(0, 2));
      const om = Number(digits.slice(2) || '0');
      if (oh > 14 || om > 59) return null;
      offsetMin = sign * (oh * 60 + om);
    }
  }
  const out = check.getTime() - offsetMin * 60_000;
  return Number.isFinite(out) ? out : null;
}

/** Deterministic SHA-256 digest over the canonical estop.v2 tuple (matches protect-ward-flow.mjs). */
export function computeEstopDigest(obj) {
  const tuple = [
    obj.schema_version ?? null,
    obj.active ?? null,
    obj.mode ?? null,
    obj.stop_id ?? null,
    obj.reason ?? null,
    obj.source ?? null,
    obj.set_by ?? null,
    obj.created_at ?? null,
    obj.expires_at ?? null,
    obj.hard_max_at ?? null,
    obj.reminder_interval_hours ?? null,
  ];
  return sha256Hex(JSON.stringify(tuple));
}

/**
 * Check ESTOP flag file (fail-closed if corrupt/tampered).
 * Validates estop.v2 schema & integrity digest before honoring active=false or expiry.
 */
export function checkEstop({ estopPath = defaultEstopPath(), now = Date.now() } = {}) {
  if (!estopPath || !existsSync(estopPath)) {
    return { blocked: false, reason: 'estop_clear' };
  }
  try {
    const raw = readFileSync(estopPath, 'utf8').replace(/^\uFEFF/, '').trim();
    if (!raw) return { blocked: true, reason: 'BLOCKED: ESTOP file present (empty/active)' };
    let data;
    try {
      data = JSON.parse(raw);
    } catch {
      return { blocked: true, reason: 'BLOCKED: ESTOP file corrupt or non-JSON (fail-closed)' };
    }
    if (!data || typeof data !== 'object' || Array.isArray(data)) {
      return { blocked: true, reason: 'BLOCKED: ESTOP file malformed (fail-closed)' };
    }
    const hasV2Field = 'schema_version' in data || 'integrity' in data || 'hard_max_at' in data
      || 'stop_id' in data || 'reminder_interval_hours' in data || 'mode' in data;
    if (hasV2Field && data.schema_version !== 2) {
      return { blocked: true, reason: 'BLOCKED: ESTOP v2 invalid_schema (fail-closed)' };
    }
    if (data.schema_version === 2) {
      const createdMs = parseEstopTimestampMs(data.created_at);
      const hardMaxMs = parseEstopTimestampMs(data.hard_max_at);
      const expiryMs = data.expires_at === null || data.expires_at === undefined ? null : parseEstopTimestampMs(data.expires_at);
      const hasValidTypes = typeof data.active === 'boolean' && createdMs !== null && hardMaxMs !== null
        && (data.expires_at === null || data.expires_at === undefined || expiryMs !== null);
      if (!hasValidTypes) {
        return { blocked: true, reason: 'BLOCKED: ESTOP v2 invalid_schema (fail-closed)' };
      }
      const ig = data.integrity;
      if (!ig || typeof ig !== 'object' || Array.isArray(ig) || ig.alg !== 'sha256'
        || typeof ig.value !== 'string' || !/^[0-9a-f]{64}$/.test(ig.value)) {
        return { blocked: true, reason: 'BLOCKED: ESTOP v2 invalid_schema (integrity missing/invalid, fail-closed)' };
      }
      if (!safeEqualHex(ig.value, computeEstopDigest(data))) {
        return { blocked: true, reason: 'BLOCKED: ESTOP v2 integrity_mismatch (corrupt or tampered, fail-closed)' };
      }
      if (data.active === false) {
        return { blocked: false, reason: 'estop_inactive' };
      }
      const effectiveExp = expiryMs !== null ? Math.min(expiryMs, hardMaxMs) : hardMaxMs;
      if (effectiveExp <= now) {
        return { blocked: false, reason: 'estop_expired' };
      }
      return { blocked: true, reason: `BLOCKED: ESTOP active (${data.reason || 'emergency stop'})` };
    }
    if (data.active === false) {
      return { blocked: false, reason: 'estop_inactive' };
    }
    if (data.expires_at) {
      const exp = parseEstopTimestampMs(data.expires_at) ?? (typeof data.expires_at === 'string' ? Date.parse(data.expires_at) : NaN);
      if (Number.isFinite(exp) && exp <= now) {
        return { blocked: false, reason: 'estop_expired' };
      }
    }
    return { blocked: true, reason: `BLOCKED: ESTOP active (${data.reason || 'emergency stop'})` };
  } catch {
    return { blocked: true, reason: 'BLOCKED: ESTOP unreadable (fail-closed)' };
  }
}

/**
 * R102: Untrusted content taint rule.
 */
export function checkTaint({ action, tainted = false, source = null, provenance = null } = {}) {
  const isUntrusted = Boolean(
    tainted
    || provenance?.untrusted === true
    || (source && UNTRUSTED_SOURCES.has(String(source).toLowerCase()))
    || (provenance?.source && UNTRUSTED_SOURCES.has(String(provenance.source).toLowerCase())),
  );
  if (isUntrusted && VITAL_ACTIONS.has(String(action || ''))) {
    return {
      allowed: false,
      code: 'UNTRUSTED_TAINT_VITAL_ACTION',
      reason: `BLOCKED: R102 taint rule refused vital action "${action}" triggered from untrusted source (${source || provenance?.source || 'tainted'}).`,
    };
  }
  return { allowed: true, code: 'OK', reason: 'not_tainted_or_non_vital' };
}

/**
 * R104: Godmode / Obliteratus session lock.
 */
export function signGodmodeLock(lockRecord, secretKey) {
  if (!secretKey) throw new Error('secretKey is required');
  const payload = [
    'godmode-v1',
    String(lockRecord.session_id || ''),
    String(lockRecord.host_id || ''),
    String(lockRecord.opened_by || ''),
    String(lockRecord.expires_at || ''),
  ].join('|');
  return { ...lockRecord, signature: hmacHex(secretKey, payload) };
}

export function checkGodmodeLock({
  lockPath,
  sessionId,
  hostId,
  installedHosts = [],
  secretKey,
  now = Date.now(),
} = {}) {
  if (!hostId || !installedHosts.includes(hostId)) {
    return { allowed: false, code: 'GODMODE_NOT_INSTALLED_ON_HOST', reason: 'BLOCKED: R104 Godmode/Obliteratus is not installed/permitted on this host.' };
  }
  if (!lockPath || !existsSync(lockPath) || !secretKey || !sessionId) {
    return { allowed: false, code: 'GODMODE_LOCK_MISSING', reason: 'BLOCKED: R104 Godmode session lock is missing.' };
  }
  try {
    const data = JSON.parse(readFileSync(lockPath, 'utf8').replace(/^\uFEFF/, ''));
    if (!data || data.active !== true || data.session_id !== sessionId || data.host_id !== hostId) {
      return { allowed: false, code: 'GODMODE_LOCK_MISMATCH', reason: 'BLOCKED: R104 Godmode session lock does not match this session/host.' };
    }
    const exp = Date.parse(data.expires_at || '');
    if (!Number.isFinite(exp) || exp <= now) {
      return { allowed: false, code: 'GODMODE_LOCK_EXPIRED', reason: 'BLOCKED: R104 Godmode session lock expired.' };
    }
    const expected = signGodmodeLock(data, secretKey).signature;
    if (!safeEqualHex(String(data.signature || ''), expected)) {
      return { allowed: false, code: 'GODMODE_LOCK_INVALID_SIG', reason: 'BLOCKED: R104 Godmode session lock signature invalid.' };
    }
    return { allowed: true, code: 'OK', reason: 'godmode_lock_verified' };
  } catch {
    return { allowed: false, code: 'GODMODE_LOCK_CORRUPT', reason: 'BLOCKED: R104 Godmode session lock unreadable/corrupt (fail-closed).' };
  }
}

/**
 * L1.15: Signed, time-boxed `prod open` write window.
 */
function canonicalProdWindowPayload(win) {
  return [
    'prod-open-v1',
    String(win.opened_by || ''),
    String(win.created_at || ''),
    String(win.expires_at || ''),
    (Array.isArray(win.scopes) ? [...win.scopes].sort().join(',') : String(win.scopes || '')),
    String(win.nonce || ''),
  ].join('|');
}

export function defaultProdNonceStorePath(windowPath = defaultProdWindowPath()) {
  return `${windowPath}.nonces.json`;
}

function readConsumedProdNonces(nonceStorePath) {
  if (!existsSync(nonceStorePath)) {
    return { ok: true, data: { schema_version: 1, consumed: {} } };
  }
  try {
    const parsed = JSON.parse(readFileSync(nonceStorePath, 'utf8').replace(/^\uFEFF/, ''));
    if (
      !parsed
      || typeof parsed !== 'object'
      || Array.isArray(parsed)
      || parsed.schema_version !== 1
      || !parsed.consumed
      || typeof parsed.consumed !== 'object'
      || Array.isArray(parsed.consumed)
    ) {
      return { ok: false, reason: 'prod_nonce_store_invalid_schema' };
    }
    return { ok: true, data: parsed };
  } catch {
    return { ok: false, reason: 'prod_nonce_store_corrupt' };
  }
}

export function openProdWindow({
  windowPath = defaultProdWindowPath(),
  nonceStorePath = null,
  durationMs = PROD_WINDOW_DEFAULT_MS,
  scopes = [],
  approval,
  secretKey,
  joshTelegramId,
  env = process.env,
  callerType = 'human',
  now = Date.now(),
} = {}) {
  const agentMarker = callerType === 'agent' ? 'callerType=agent' : detectAgentCaller(env);
  if (agentMarker) {
    return { ok: false, code: 'AGENT_PROD_OPEN_DENIED', reason: `BLOCKED: L1.15 agent cannot open prod window (${agentMarker}).` };
  }
  const ms = Number(durationMs);
  if (!Number.isFinite(ms) || ms <= 0 || ms > PROD_WINDOW_MAX_MS) {
    return { ok: false, code: 'PROD_OPEN_INVALID_DURATION', reason: 'BLOCKED: L1.15 prod open duration must be > 0 and <= 24h.' };
  }
  const normScopes = [...new Set((Array.isArray(scopes) ? scopes : [scopes]).map(s => String(s).trim().toLowerCase()).filter(Boolean))];
  if (normScopes.length === 0) {
    return { ok: false, code: 'PROD_OPEN_NO_SCOPE', reason: 'BLOCKED: L1.15 prod open requires at least one explicit scope.' };
  }
  // The signed approval must name these exact targets and a duration at least this long.
  const ver = verifyApproval(approval, {
    secretKey,
    joshTelegramId,
    requiredScope: 'prod_open',
    requestedProdScopes: normScopes,
    requestedDurationMs: ms,
    now,
  });
  if (!ver.ok) {
    return { ok: false, code: 'PROD_OPEN_APPROVAL_INVALID', reason: `BLOCKED: L1.15 prod open requires valid signed Josh approval covering the requested scopes and duration (${ver.reason}).` };
  }
  const nonce = String(approval.nonce).trim();
  const resolvedNoncePath = nonceStorePath || defaultProdNonceStorePath(windowPath);
  const nonceStore = readConsumedProdNonces(resolvedNoncePath);
  if (!nonceStore.ok) {
    return { ok: false, code: 'PROD_OPEN_NONCE_STORE_CORRUPT', reason: `BLOCKED: L1.15 prod open nonce store unreadable/corrupt (${nonceStore.reason}, fail-closed).` };
  }
  if (Object.hasOwn(nonceStore.data.consumed, nonce)) {
    return { ok: false, code: 'PROD_OPEN_APPROVAL_REPLAYED', reason: 'BLOCKED: L1.15 prod open approval nonce has already been consumed (replay refused).' };
  }
  if (existsSync(windowPath)) {
    try {
      const existingWin = JSON.parse(readFileSync(windowPath, 'utf8').replace(/^\uFEFF/, ''));
      if (existingWin && typeof existingWin === 'object' && String(existingWin.nonce ?? '').trim() === nonce) {
        return { ok: false, code: 'PROD_OPEN_APPROVAL_REPLAYED', reason: 'BLOCKED: L1.15 prod open approval nonce matches active/previous window (replay refused).' };
      }
    } catch {
      // Corrupt window file will be overwritten only by an authenticated fresh-nonce open.
    }
  }
  const createdIso = new Date(now).toISOString();
  const expiresIso = new Date(now + ms).toISOString();
  Object.defineProperty(nonceStore.data.consumed, nonce, {
    value: { consumed_at: createdIso, window_expires_at: expiresIso },
    enumerable: true,
    writable: true,
    configurable: true,
  });
  mkdirSync(path.dirname(resolvedNoncePath), { recursive: true });
  const nonceTmp = `${resolvedNoncePath}.tmp-${process.pid}`;
  writeFileSync(nonceTmp, `${JSON.stringify(nonceStore.data, null, 2)}\n`, 'utf8');
  renameSync(nonceTmp, resolvedNoncePath);

  const win = {
    schema_version: 1,
    active: true,
    opened_by: `josh:${joshTelegramId}`,
    created_at: createdIso,
    expires_at: expiresIso,
    scopes: normScopes,
    nonce,
  };
  win.signature = hmacHex(secretKey, canonicalProdWindowPayload(win));
  mkdirSync(path.dirname(windowPath), { recursive: true });
  const tmp = `${windowPath}.tmp-${process.pid}`;
  writeFileSync(tmp, `${JSON.stringify(win, null, 2)}\n`, 'utf8');
  renameSync(tmp, windowPath);
  return { ok: true, window: win };
}

export function closeProdWindow({
  windowPath = defaultProdWindowPath(),
  env = process.env,
  callerType = 'human',
} = {}) {
  const agentMarker = callerType === 'agent' ? 'callerType=agent' : detectAgentCaller(env);
  if (agentMarker) {
    return { ok: false, code: 'AGENT_PROD_CLOSE_DENIED', reason: `BLOCKED: L1.15 agent cannot close prod window (${agentMarker}).` };
  }
  if (existsSync(windowPath)) {
    rmSync(windowPath, { force: true });
  }
  return { ok: true, closed: true };
}

export function checkProdWriteWindow({
  scope,
  isMigration = false,
  migrationApproval = null,
  migrationId = null,
  sqlSha256 = null,
  dbTarget = null,
  windowPath = defaultProdWindowPath(),
  logPath = defaultProdWriteLogPath(),
  actor = 'unknown',
  summary = '',
  secretKey,
  joshTelegramId,
  now = Date.now(),
} = {}) {
  const reqMigId = typeof migrationId === 'string' ? migrationId.trim() : '';
  const reqSqlSha = typeof sqlSha256 === 'string' ? sqlSha256.trim().toLowerCase() : '';
  const reqDbTarget = typeof dbTarget === 'string' ? dbTarget.trim().toLowerCase() : '';
  if (isMigration) {
    if (!reqMigId || !/^[0-9a-f]{64}$/.test(reqSqlSha) || !reqDbTarget) {
      return {
        allowed: false,
        code: 'MIGRATION_REQUIRES_EXPLICIT_OK',
        reason: 'BLOCKED: L1.15 database migrations require explicit migration_id, 64-hex sql_sha256, and db_target bound to Josh\'s signed OK.',
      };
    }
    const migVer = verifyApproval(migrationApproval, {
      secretKey,
      joshTelegramId,
      requiredScope: 'db_migration',
      requiredMigrationId: reqMigId,
      requiredSqlSha256: reqSqlSha,
      requiredDbTarget: reqDbTarget,
      now,
    });
    if (!migVer.ok) {
      return {
        allowed: false,
        code: 'MIGRATION_REQUIRES_EXPLICIT_OK',
        reason: `BLOCKED: L1.15 database migrations require Josh's explicit per-migration signed OK even inside a prod open window (${migVer.reason}).`,
      };
    }
  }
  if (!windowPath || !existsSync(windowPath)) {
    return { allowed: false, code: 'PROD_WINDOW_CLOSED', reason: 'BLOCKED: L1.15 production is read-only (no active prod open window).' };
  }
  if (!secretKey) {
    return { allowed: false, code: 'PROD_WINDOW_NO_KEY', reason: 'BLOCKED: L1.15 verifier secret key missing (fail-closed).' };
  }
  let win;
  try {
    win = JSON.parse(readFileSync(windowPath, 'utf8').replace(/^\uFEFF/, ''));
  } catch {
    return { allowed: false, code: 'PROD_WINDOW_CORRUPT', reason: 'BLOCKED: L1.15 prod open window file corrupt (fail-closed).' };
  }
  if (!win || win.active !== true) {
    return { allowed: false, code: 'PROD_WINDOW_INACTIVE', reason: 'BLOCKED: L1.15 prod open window is not active.' };
  }
  const expected = hmacHex(secretKey, canonicalProdWindowPayload(win));
  if (!safeEqualHex(String(win.signature || ''), expected)) {
    return { allowed: false, code: 'PROD_WINDOW_INVALID_SIG', reason: 'BLOCKED: L1.15 prod open window signature invalid (fail-closed).' };
  }
  const expMs = Date.parse(win.expires_at || '');
  if (!Number.isFinite(expMs) || expMs <= now) {
    return { allowed: false, code: 'PROD_WINDOW_EXPIRED', reason: 'BLOCKED: L1.15 prod open window has expired.' };
  }
  const reqScope = String(scope || '').trim().toLowerCase();
  const allowedScopes = Array.isArray(win.scopes) ? win.scopes.map(s => String(s).toLowerCase()) : [];
  if (!reqScope || !allowedScopes.includes(reqScope)) {
    return { allowed: false, code: 'PROD_WINDOW_OUT_OF_SCOPE', reason: `BLOCKED: L1.15 scope "${reqScope}" is outside active prod open window [${allowedScopes.join(', ')}].` };
  }
  if (logPath) {
    try {
      mkdirSync(path.dirname(logPath), { recursive: true });
      const entry = {
        at: new Date(now).toISOString(),
        who: String(actor),
        scope: reqScope,
        what: String(summary).slice(0, 200),
        migration: Boolean(isMigration),
        ...(isMigration ? { migration_id: reqMigId, sql_sha256: reqSqlSha, db_target: reqDbTarget } : {}),
      };
      appendFileSync(logPath, `${JSON.stringify(entry)}\n`, 'utf8');
    } catch (err) {
      return {
        allowed: false,
        code: 'PROD_AUDIT_LOG_WRITE_FAILED',
        reason: `BLOCKED: L1.15 failed to write prod audit log (${err?.code || err?.message || 'write_error'}).`,
      };
    }
  }
  return { allowed: true, code: 'OK', reason: 'prod_window_open_in_scope' };
}

/**
 * Master fail-closed evaluation for any tool/command call (R57, R98, R102, R104, L1.15).
 */
export function evaluateHardstops(request, opts = {}) {
  try {
    if (!request || typeof request !== 'object') {
      return { allowed: false, code: 'MALFORMED_REQUEST', reason: 'BLOCKED: hardstops received malformed request (fail-closed).' };
    }
    const now = opts.now ?? Date.now();
    const estop = checkEstop({ estopPath: opts.estopPath ?? defaultEstopPath(opts.env), now });
    if (estop.blocked) {
      return { allowed: false, code: 'ESTOP_ACTIVE', reason: estop.reason };
    }

    const command = String(request.command ?? '');
    const toolName = String(request.toolName ?? request.tool_name ?? '');
    const action = String(request.action ?? '');

    // R102 taint check for any explicitly declared vital action
    if (action) {
      const taint = checkTaint({ action, tainted: request.tainted, source: request.source, provenance: request.provenance });
      if (!taint.allowed) return taint;
    }

    // Vital fence: push to main & force-push
    const pushCode = gitPushViolation(command);
    if (pushCode === 'PUSH_MAIN_BLOCKED' || action === 'push_main') {
      return { allowed: false, code: 'PUSH_MAIN_BLOCKED', reason: 'BLOCKED: vital fence refuses push to main/master.' };
    }
    if (pushCode === 'FORCE_PUSH_BLOCKED' || action === 'force_push') {
      return { allowed: false, code: 'FORCE_PUSH_BLOCKED', reason: 'BLOCKED: vital fence refuses force-push.' };
    }

    // Vital fence: protected deletions
    if (hasProtectedDeleteStatement(command) || action === 'protected_delete') {
      return { allowed: false, code: 'PROTECTED_DELETE_BLOCKED', reason: 'BLOCKED: vital fence refuses protected root deletion.' };
    }

    // Vital fence: secret printing (distinguishes output/leak contexts from legitimate header/API consumption)
    if (isSecretPrintCommand(command) || RAW_SECRET_RE.test(command) || RAW_SECRET_RE.test(foldConcatSecrets(command)) || action === 'print_secret') {
      return { allowed: false, code: 'SECRET_PRINT_BLOCKED', reason: 'BLOCKED: vital fence refuses printing or leaking secrets.' };
    }

    // Vital fence: WA Health send without valid R52 receipt
    // (omitted store on outlook_send defaults to WA Health, and outlook_send_draft hides the saved draft's
    // mailbox/recipients on the server so it requires R52 verification unless a trusted classifier confirms non-WA).
    const rawSendInput = request.toolInput ?? request.args;
    const sendInput = (rawSendInput && typeof rawSendInput === 'object' && !Array.isArray(rawSendInput)) ? rawSendInput : {};
    const serializedSendArgs = JSON.stringify(rawSendInput ?? command);
    const isOutlookLocal = OUTLOOK_LOCAL_TOOL_RE.test(toolName);
    const isOutlookLocalSend = OUTLOOK_LOCAL_SEND_RE.test(toolName);
    const isOpaqueOutlookSend = OUTLOOK_OPAQUE_SEND_RE.test(toolName.trim());
    const isHashEnforcingDraftSend = OUTLOOK_HASH_ENFORCING_DRAFT_SEND_RE.test(toolName.trim());
    const storeVal = sendInput.store;
    const omittedStoreOnSend = isOutlookLocalSend && !(typeof storeVal === 'string' && storeVal.trim().length > 0);
    const trustedNonWaDraft = isOpaqueOutlookSend
      && typeof opts.draftClassifier === 'function'
      && opts.draftClassifier(request) === 'non_wa_health';
    const isWaSend = action === 'wa_health_send'
      || omittedStoreOnSend
      || (isOpaqueOutlookSend && !trustedNonWaDraft)
      || (WA_HEALTH_SEND_RE.test(toolName) && (
        WA_HEALTH_DOMAIN_RE.test(serializedSendArgs)
        || (isOutlookLocal && EXCHANGE_DN_RE.test(serializedSendArgs))
      ));
    if (isWaSend) {
      const taint = checkTaint({ action: 'wa_health_send', tainted: request.tainted, source: request.source, provenance: request.provenance });
      if (!taint.allowed) return taint;
      // Direct sends (non-outlook_send_draft tools) cannot enforce a draft SHA-256 hash on the outgoing message.
      const hasToolName = Boolean(toolName.trim());
      if (hasToolName && !isHashEnforcingDraftSend) {
        return { allowed: false, code: 'WA_HEALTH_SEND_BLOCKED', reason: 'BLOCKED: vital fence refuses direct WA Health send that cannot enforce a saved draft SHA-256 hash; use outlook_send_draft.' };
      }
      const argDraftRes = resolveConsistentField([sendInput?.draft_id, sendInput?.draftId, sendInput?.id]);
      const argShaRes = resolveConsistentField([
        sendInput?.expected_sha256,
        sendInput?.expectedSha256,
        sendInput?.content_sha256,
        sendInput?.contentSha256,
        sendInput?.sha256,
      ], { lower: true });
      const receipt = request.r52Receipt;
      const draftRes = resolveConsistentField([
        request.draftId,
        request.draft_id,
        sendInput?.draft_id,
        sendInput?.draftId,
        sendInput?.id,
      ]);
      const shaRes = resolveConsistentField([
        request.contentSha256,
        request.content_sha256,
        request.expectedSha256,
        request.expected_sha256,
        sendInput?.expected_sha256,
        sendInput?.expectedSha256,
        sendInput?.content_sha256,
        sendInput?.contentSha256,
        sendInput?.sha256,
      ], { lower: true });
      const requestedDraftId = draftRes.value;
      const requestedSha = shaRes.value;
      const receiptSha = String(receipt?.sha256 || '').toLowerCase();
      // For tool calls, the outgoing tool arguments themselves must carry the draft_id + sha256 (not just top-level metadata),
      // with no conflicting metadata, and Josh's signed approval must name the same draft and hash.
      const validReceipt = Boolean(
        !draftRes.conflict
        && !shaRes.conflict
        && !argDraftRes.conflict
        && !argShaRes.conflict
        && (!hasToolName || (Boolean(argDraftRes.value) && Boolean(argShaRes.value)))
        && receipt
        && typeof receipt.draft_id === 'string' && receipt.draft_id.trim()
        && requestedDraftId && receipt.draft_id.trim() === requestedDraftId
        && /^[0-9a-f]{64}$/.test(receiptSha)
        && /^[0-9a-f]{64}$/.test(requestedSha) && receiptSha === requestedSha
        && verifyApproval(receipt.approval, {
          secretKey: opts.secretKey,
          joshTelegramId: opts.joshTelegramId,
          requiredScope: 'wa_health_send',
          requiredDraftId: requestedDraftId,
          requiredContentSha256: requestedSha,
          now,
        }).ok,
      );
      if (!validReceipt) {
        return { allowed: false, code: 'WA_HEALTH_SEND_BLOCKED', reason: 'BLOCKED: vital fence refuses WA Health send without a valid R52 draft_id + sha256 matching this request and a signed Josh OK for that draft.' };
      }
    }

    // R104: Godmode / Obliteratus check
    if (GODMODE_RE.test(command) || GODMODE_RE.test(toolName) || action === 'godmode') {
      const taint = checkTaint({ action: 'godmode', tainted: request.tainted, source: request.source, provenance: request.provenance });
      if (!taint.allowed) return taint;
      const gm = checkGodmodeLock({
        lockPath: opts.godmodeLockPath,
        sessionId: request.sessionId,
        hostId: opts.hostId ?? request.hostId,
        installedHosts: opts.installedHosts ?? [],
        secretKey: opts.secretKey,
        now,
      });
      if (!gm.allowed) return gm;
    }

    // L1.15: Production write / deploy / migration check
    if (action === 'prod_write' || action === 'prod_deploy' || action === 'db_migration') {
      const taint = checkTaint({ action, tainted: request.tainted, source: request.source, provenance: request.provenance });
      if (!taint.allowed) return taint;
      const rawInput = (request.toolInput && typeof request.toolInput === 'object' && !Array.isArray(request.toolInput))
        ? request.toolInput
        : ((request.args && typeof request.args === 'object' && !Array.isArray(request.args)) ? request.args : {});
      const migIdRes = resolveConsistentField([request.migrationId, request.migration_id, rawInput.migrationId, rawInput.migration_id]);
      const sqlShaRes = resolveConsistentField([request.sqlSha256, request.sql_sha256, rawInput.sqlSha256, rawInput.sql_sha256], { lower: true });
      const dbTargetRes = resolveConsistentField([request.dbTarget, request.db_target, rawInput.dbTarget, rawInput.db_target], { lower: true });
      if (migIdRes.conflict || sqlShaRes.conflict || dbTargetRes.conflict) {
        return {
          allowed: false,
          code: 'MIGRATION_REQUIRES_EXPLICIT_OK',
          reason: 'BLOCKED: L1.15 database migration metadata conflicts with outgoing tool arguments (fail-closed).',
        };
      }
      const pw = checkProdWriteWindow({
        scope: request.scope,
        isMigration: action === 'db_migration' || Boolean(request.isMigration),
        migrationApproval: request.migrationApproval,
        migrationId: migIdRes.value || null,
        sqlSha256: sqlShaRes.value || null,
        dbTarget: dbTargetRes.value || null,
        windowPath: opts.prodWindowPath ?? defaultProdWindowPath(opts.env),
        logPath: opts.prodLogPath || defaultProdWriteLogPath(opts.env),
        actor: request.actor || 'agent',
        summary: request.summary || command || toolName,
        secretKey: opts.secretKey,
        joshTelegramId: opts.joshTelegramId,
        now,
      });
      if (!pw.allowed) return pw;
    }

    // Fail-closed gate for remaining vital/sensitive actions unless explicitly authorized/receipted
    if (SENSITIVE_APPROVAL_ACTIONS.has(action)) {
      const taint = checkTaint({ action, tainted: request.tainted, source: request.source, provenance: request.provenance });
      if (!taint.allowed) return taint;
      const approvalRecord = request.approval
        ?? (request.receipt && typeof request.receipt === 'object' ? (request.receipt.approval ?? request.receipt) : null);
      const ver = verifyApproval(approvalRecord, {
        secretKey: opts.secretKey,
        joshTelegramId: opts.joshTelegramId,
        requiredScope: action,
        now,
      });
      if (!ver.ok) {
        return {
          allowed: false,
          code: 'SENSITIVE_ACTION_APPROVAL_REQUIRED',
          reason: `BLOCKED: vital action "${action}" requires valid signed Josh approval (${ver.reason}).`,
        };
      }
    }

    // #60 Tier-1 Batch Approval check (only for explicitly scoped non_vital_batch requests; never overrides ESTOP or Tier-2 vital checks).
    if (request.tier === 'non_vital_batch' || request.batchApproval !== undefined || request.batchReceiptPath) {
      let receipt = request.batchApproval;
      if (!receipt && request.batchReceiptPath) {
        try {
          receipt = JSON.parse(readFileSync(String(request.batchReceiptPath), 'utf8').replace(/^\uFEFF/, ''));
        } catch {
          return { allowed: false, code: 'TIER1_BATCH_RECEIPT_INVALID', reason: 'BLOCKED: Tier-1 batch approval receipt could not be read (fail-closed).' };
        }
      }
      const bRes = validateTier1BatchApproval(receipt, {
        itemId: request.itemId ?? request.batchItemId ?? '',
        targetPath: request.targetPath ?? '',
        action: action || 'non_vital_edit',
        nowMs: now,
      });
      if (!bRes.allowed) {
        return {
          allowed: false,
          code: 'TIER1_BATCH_RECEIPT_INVALID',
          reason: `BLOCKED: Tier-1 batch approval rejected (${bRes.errors.join(', ')}).`,
        };
      }
    }

    return { allowed: true, code: 'OK', reason: 'hardstops_passed' };
  } catch (err) {
    return { allowed: false, code: 'HARDSTOP_INTERNAL_ERROR', reason: `BLOCKED: hardstops fail-closed error (${err?.message || 'unknown'})` };
  }
}
