#!/usr/bin/env node
/**
 * L7.0 Minimal, zero-dependency, fail-closed vital hard-stop guard (Node/JS).
 *
 * Enforces:
 *   1. Vital fence (R57, R98): ESTOP, no force-push, no protected deletes, no secret
 *      printing, no WA Health send without R52 receipt, no push to main (Josh, 19 Dec
 *      2026: main is reached only through pull requests).
 *   2. Signature-verified approvals (R38, R41): single channel bound to Josh's
 *      approver ID, or relayed with verbatim quote + source + time + scope.
 *   3. (Retired 10 Dec 2026) Godmode session lock (R104): no longer enforced here. The lock
 *      helpers remain exported; godmode stays inside the vital fence like any other caller.
 *   4. Untrusted-content taint rule (R102, Q182): mail/web/board/untrusted memory
 *      cannot trigger any vital action or satisfy approvals.
 *   5. Production writes, deploys and DB migrations (L1.15): Josh, 19 Dec 2026, full
 *      autonomy: agents may do them without a `prod open` window or a signed per-migration
 *      OK. Each one is still refused from untrusted content (taint rule) and is logged to
 *      the prod write log. The window code and scripts/prod.mjs were deleted.
 *
 * Zero external dependencies. Fail-closed on malformed inputs or corrupt flags.
 */
import { createHmac, createHash, randomBytes, timingSafeEqual } from 'node:crypto';
import { appendFileSync, existsSync, lstatSync, mkdirSync, readFileSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

export const AGENT_ENV_MARKERS = Object.freeze([
  'CLAUDECODE', 'CODEX_CI', 'CODEX_SANDBOX', 'ANTIGRAVITY_AGENT',
  'HERMES_AGENT', 'OPENCLAW_AGENT', 'PAPERCLIP_RUN_ID', 'PAPERCLIP_WORKER_LEASE_ID',
]);

export const UNTRUSTED_SOURCES = new Set([
  'mail', 'email', 'web', 'webpage', 'board', 'crosswalk', 'pr_comment',
  'external_doc', 'memory_untrusted', 'untrusted',
]);

export const VITAL_ACTIONS = new Set([
  'push_main', 'force_push', 'protected_delete', 'print_secret',
  'wa_health_send', 'prod_write', 'prod_deploy', 'db_migration',
  'rule_edit', 'guard_edit', 'prod_open', 'prod_close', 'estop_release',
  // Josh, 10 Dec 2026: 'godmode' removed from the vital actions (hard deny on godmode / obliteratus removed).
  'approval_grant',
]);

// Josh, 19 Dec 2026 00:02 AWST ("full permission", "Maximal control and autonomy", "all of them can do everything I can do"):
// agents merge any PR (never pushing main directly), edit guards and rules, deploy and change production without a signed approval. What still
// needs Josh's signed approval: clearing an ESTOP and granting an approval on his behalf. Everything in VITAL_ACTIONS is
// still refused when it comes from untrusted content (mail, web, boards, PR comments), so injected text cannot trigger it.
export const FULL_AUTONOMY = Object.freeze({ since: '2026-12-19T00:02+08:00', source: 'josh, AI System project chat' });
export const SENSITIVE_APPROVAL_ACTIONS = new Set([
  'estop_release', 'approval_grant',
]);
// One-step undo without a redeploy: HARDSTOPS_STRICT=1 (or opts.strict) brings back the pre-19-Dec signed-approval check for guard edits. The prod open window and per-migration signed OK were deleted (Josh, 19 Dec 2026).
export const STRICT_SENSITIVE_APPROVAL_ACTIONS = new Set([
  'guard_edit', 'prod_open', 'prod_close',
  'estop_release', 'approval_grant',
]);
export function hardstopsStrict(opts = {}) {
  if (typeof opts.strict === 'boolean') return opts.strict;
  const env = opts.env ?? process.env;
  return String(env?.HARDSTOPS_STRICT ?? '').trim() === '1';
}

// #60 Tier-1 Batch Approval Receipt validator (Lane 1 non-vital carry-through only; NEVER bypasses Tier-2 vital checks).
const TIER1_TRUSTED_SURFACES = new Set([
  'antigravity_chat',
  'josh_chat',
  'hermes_cloud_relay',
]);
// Josh, 19 Dec 2026: kept as it was. These actions need no receipt any more under full autonomy, so a Tier-1 batch receipt never needs to carry them.
const TIER2_VITAL_ACTIONS = new Set([
  'db_migration',
  'wa_health_send',
  'prod_open',
  'estop_release',
  'backups_delete',
  'push_main',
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
  if (!Number.isFinite(expMs) || !Number.isFinite(nowMs) || nowMs >= expMs) {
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
  const want = normBatchTarget(targetPath);
  const allowedTargets = Array.isArray(receipt.allowed_targets)
    ? receipt.allowed_targets.map(normBatchTarget).filter(Boolean)
    : [];
  if (!want || !allowedTargets.includes(want)) {
    errors.push(`TARGET_NOT_IN_ALLOWED_TARGETS:${targetPath || 'missing'}`);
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


// Josh, 13 Dec 2026 (batch A): main/master only counts as a whole refspec token; feature/main-menu, fix/master-data and HEAD:refs/heads/domain-main are ordinary branches.
// Josh, 19 Dec 2026: a push that can wipe history is refused with force-push:
// --mirror or --prune (deletes remote branches) and deleting main/master (`:main`, `--delete main`, `-d main`).
const PUSH_MAIN_RE = /\bgit(?:\.exe)?\b[^\n;&|]*\bpush\b[^\n;&|]*(?:(?:^|[\s:+"'])(?:refs\/heads\/)?(?:main|master)(?=$|[\s:"'])|(?:^|\s)(?:--all|--branches|--mirror)(?=\s|$)|refs\/heads\/\*)/i;
const HISTORY_WIPING_PUSH_RE = /\bgit(?:\.exe)?\b[^\n;&|]*\bpush\b[^\n;&|]*(?:(?:^|\s)(?:--mirror|--prune)(?=\s|$)|(?:^|\s)(?:--delete|-d)\s+(?:\S+\s+)?(?:refs\/heads\/)?(?:main|master)(?=$|[\s"'])|(?:^|\s):(?:refs\/heads\/)?(?:main|master)(?=$|[\s"']))/i;
const FORCE_PUSH_RE = /\bgit(?:\.exe)?\b[^\n;&|]*\bpush\b[^\n;&|]*(?:\s(?:-[A-Za-z]*f[A-Za-z]*|--force(?:-with-lease(?:=[^\s;&|]+)?|-if-includes)?)\b|\s\+\S+)/i;
const DESTRUCTIVE_RE = /\b(?:rm|rmdir|rd|del|erase|Remove-Item|Move-Item|Rename-Item|shred|unlink|rimraf|rmtree|rmSync|rmdirSync|unlinkSync)\b|\bgit\s+(?:branch\s+[^\n;&|]*-D\b|worktree\s+remove\s+[^\n;&|]*(?:-f|--force)\b|reset\s+--hard\b|clean\s+-[^\n;&|]*f)/i;
// Josh, 13 Dec 2026 (batch A): ai-rules protection narrowed to the folder itself (or its /* contents) and its .git folder; ordinary files inside stay deletable/movable (guard files have their own guard-path protection).
const PROTECTED_TARGET_RE = /(?:(?:C:)?[/\\]Users[/\\]joshs[/\\](?:Backups\b|ai-rules(?:[/\\]?(?=$|[\s"'|;&)>,])|[/\\]\*(?=$|[\s"'|;&)>,])|[/\\]\.git(?![\w.-])))|D:[/\\](?:secrets|Backups|Archive|Ward[ _-]Flow|Ward-Flow-Mockups|CarePlanHandoff)\b|global-rules\.md\b|BasicMemory\b|\.claude[/\\]projects[/\\][^/\\\s]+[/\\]memory\b)/i;
// Review fix (13 Dec 2026): a destructive target that reaches a protected root through ".." segments (ai-rules/../ai-rules) is
// treated as protected, since the regex above can't normalise paths.
const PROTECTED_DOTSEG_RE = /(?:(?:C:)?[/\\]Users[/\\]joshs[/\\](?:Backups|ai-rules)|D:[/\\](?:secrets|Backups|Archive|Ward[ _-]Flow|Ward-Flow-Mockups|CarePlanHandoff))[^\s"'|;&]*[/\\]\.\.(?=[/\\]|$|[\s"'|;&)>,])/i;
const ENV_TEMPLATE_SUFFIX = String.raw`(?!\.(?:example|sample|template|schema|defaults|dist|md|txt)(?=$|[\s"'|;&>]))`;
const PRINTENV_ARGS_RE_SRC = String.raw`\bprintenv\b(?!(?:[ \t]+(?:PATH|PATHEXT|HOME|USER|USERNAME|SHELL|PWD|LANG|TERM|TMP|TEMP|TMPDIR|OS|COMPUTERNAME|USERPROFILE|APPDATA|LOCALAPPDATA|NODE_ENV|PYTHONPATH))+[ \t]*(?:$|[\n;|&)>]))`;
// Josh, 13 Dec 2026 (batch A): `printenv PATH` (ordinary names only) is allowed; bare printenv, secret-looking names and `gh auth token` / `gh auth status --show-token|-t` stay refused.
const SECRET_PRINT_CMD_RE = new RegExp(
  String.raw`(?:${PRINTENV_ARGS_RE_SRC}|\bgh(?:\.exe)?\s+auth\s+(?:token\b|status\b[^\n;&|]*\s(?:--show-token\b|-[A-Za-z]*t[A-Za-z]*\b))|\b(?:Get-ChildItem|gci|ls|dir)(?:\s+-[A-Za-z]+)*\s+Env:(?:\\?\*?)?(?=$|[\s;|&)>\]"']|\b[A-Za-z0-9_]*)|\b(?:Get-Item|gi)(?:\s+-[A-Za-z]+)*\s+Env:[\\\/]?[A-Za-z0-9_]+|\bop\s+read\b|\b(?:cat|Get-Content|gc|type|head|tail|more|less)(?=[ \t])[^\n;&|]*?(?<=[ \t/\\'"])\.env${ENV_TEMPLATE_SUFFIX}(?:\.[A-Za-z0-9_-]+)*(?=$|[\s"'|;&>])|\b(?:Get-Content|gc|cat)\s+Env:[\\\/]?[A-Za-z0-9_]+|\[(?:System\.)?Environment\]::GetEnvironmentVariables\s*\(\s*\))`,
  'i',
);
export function defaultProdKeyFile(env = process.env) {
  return env?.HERMES_PROD_KEY_FILE || path.join(defaultHermesDir(env), 'secrets', 'prod-approval.key');
}
export function readProdKeyFile(env = process.env) {
  try { return readFileSync(defaultProdKeyFile(env), 'utf8').trim() || null; } catch { return null; }
}
const PROD_KEY_FILE_RE = /(?:prod|admin)-approval\.key\b/i; // Josh, 12 Dec 2026: admin-approval.key signs /admin yes for the admin helper
// Josh, 12 Dec 2026 (#313 review): the signing keys are matched in any folder and any case, through split or joined
// names ('admin-'+'approval.key'), through wildcards that would pick them up (admin-*.key, *.key, *approval*), and
// the Hermes secrets folder itself is refused, so listing it and piping into Get-Content is caught too.
// Mirror: _touches_signing_key in hardstops.py.
// Josh, 14 Dec 2026 (#313 post-merge review): an inline interpreter (node -e/-p, python -c, a here-string, ...) is
// matched like any other command line, and the text is also checked reversed, so a key name or the secrets folder
// written backwards ('yek.lavorppa-nimda') or as path-join pieces ('hermes', 'secrets') is refused too. A name
// computed some other way (character codes, a directory listing filtered by prefix) cannot be caught by pattern; the
// installer therefore no longer leaves any copy of the admin key that Josh's account (and so an agent) can read.
const SIGNING_KEY_NAMES = ['prod-approval.key', 'admin-approval.key'];
const SIGNING_KEY_NORM_RE = /(?:prod|admin)-approval\b|approval\.key\b|hermes(?:\/+|['"]\s*[,/+]\s*['"])+secrets\b/;
function normalizeKeyText(text) {
  const slashed = String(text).toLowerCase().replace(/\\+/g, '/').replace(/[`^]/g, '');
  const joined = slashed.replace(/['"]\s*[+,&.]?\s*['"]/g, '');
  const reversed = [slashed, joined].map(t => Array.from(t).reverse().join(''));
  return [slashed, joined, ...reversed]; // as written, with quoted pieces joined, and both reversed
}
function wildcardNameRegExp(glob) {
  let re = '';
  for (let i = 0; i < glob.length; i++) {
    const ch = glob[i];
    if (ch === '*') re += '.*';
    else if (ch === '?') re += '.';
    else if (ch === '[') {
      const end = glob.indexOf(']', i + 1);
      if (end > i + 1) { re += `[${glob.slice(i + 1, end).replace(/^!/, '^').replace(/[\\\]]/g, '\\$&')}]`; i = end; } else re += '\\[';
    } else re += ch.replace(/[.+^${}()|\\\]]/g, '\\$&');
  }
  try { return new RegExp(`^${re}$`); } catch { return null; }
}
function wildcardReachesSigningKey(norm) {
  for (const token of norm.split(/[\s'"=,;|&()<>{}]+/)) {
    const name = token.slice(token.lastIndexOf('/') + 1);
    if (!/[*?[]/.test(name) || name.length > 200) continue;
    if ((name.match(/[a-z0-9._-]/g) || []).length < 3) continue; // a bare * or *.* is everyday use
    const re = wildcardNameRegExp(name);
    if (re && SIGNING_KEY_NAMES.some(n => re.test(n))) return true;
  }
  return false;
}
export function touchesSigningKey(text) {
  const raw = String(text ?? '');
  if (PROD_KEY_FILE_RE.test(raw)) return true;
  return normalizeKeyText(raw).some((norm, i) => SIGNING_KEY_NORM_RE.test(norm) || (i < 2 && wildcardReachesSigningKey(norm)));
}
// Exempt prose mentions inside Antigravity scratch Markdown writes only; never exempt shell commands or path fields.
const SCRATCH_MD_WRITE_TOOL_RE = /^(?:write_file|edit_file|replace_file_content|multi_replace_file_content|write_to_file)$/i;
const SCRATCH_MD_PATH_RE = /^[a-z]:\/users\/[^/]+\/\.gemini\/antigravity\/brain\/[0-9a-f-]{8,}\/scratch\/.+\.md$/i;
function isScratchMarkdownDocWrite(command, request) {
  if (command && String(command).trim()) return false;
  const toolName = String(request?.toolName ?? request?.tool_name ?? request?.tool ?? '').trim();
  if (!SCRATCH_MD_WRITE_TOOL_RE.test(toolName)) return false;
  const inp = request?.toolInput ?? request?.tool_input ?? request?.args;
  const candidates = [
    request?.targetPath, request?.target_path, request?.path, request?.filePath,
    inp && typeof inp === 'object' ? inp.Path : null,
    inp && typeof inp === 'object' ? inp.TargetFile : null,
    inp && typeof inp === 'object' ? inp.file_path : null,
    inp && typeof inp === 'object' ? inp.path : null,
  ].filter(v => typeof v === 'string' && v.trim());
  if (!candidates.length) return false;
  return candidates.every(raw => {
    const norm = raw.trim().replace(/\\+/g, '/');
    if (/(?:^|\/)\.\.(?:\/|$)/.test(norm)) return false;
    if (touchesSigningKey(norm)) return false;
    return SCRATCH_MD_PATH_RE.test(norm);
  });
}
// Josh, 12 Dec 2026 (review): also the configured file's own name (HERMES_PROD_KEY_FILE) and normalized path fields such as targetPath.
function touchesProdKeyFile(command, request) {
  const inp = request?.toolInput ?? request?.tool_input ?? request?.args;
  const pathFields = [
    request?.targetPath ?? '', request?.target_path ?? '', request?.path ?? '', request?.filePath ?? '',
    inp && typeof inp === 'object' ? (inp.Path ?? '') : '',
    inp && typeof inp === 'object' ? (inp.TargetFile ?? '') : '',
    inp && typeof inp === 'object' ? (inp.file_path ?? '') : '',
    inp && typeof inp === 'object' ? (inp.path ?? '') : '',
  ];
  const own = path.basename(String(defaultProdKeyFile()).replace(/\\/g, '/'));
  const checkOwn = (s) => own.length > 0 && String(s).toLowerCase().replace(/\\\\/g, '/').includes(own.toLowerCase());
  if (isScratchMarkdownDocWrite(command, request)) {
    return pathFields.some(p => touchesSigningKey(String(p)) || checkOwn(p));
  }
  let extra = '';
  try { extra = JSON.stringify([inp ?? '', request?.targetPath ?? '', request?.target_path ?? '', request?.path ?? '', request?.filePath ?? '']) ?? ''; } catch { extra = ''; }
  const text = `${command ?? ''}\n${extra}`;
  if (touchesSigningKey(text)) return true;
  return checkOwn(text);
}
const BARE_ENV_DUMP_RE = /^\s*(?:command\s+|sudo\s+)?env(?:\s+(?:--null|-0))?\s*(?:[>|].*)?$/i;
const SECRET_VAR_TOKEN_RE = /(?:\$(?:env:|\{(?:env:)?)?|%)([A-Za-z0-9_]+)%?\b/gi;
const PS_ENV_ITEM_RE = /\b(?:Get-Item|gi|Get-Content|gc|cat|Get-ChildItem|gci|ls|dir)(?:\s+-[A-Za-z]+)*\s+Env:[\\\/]?([A-Za-z0-9_]+)\b/gi;
const DOTNET_ENV_GET_RE = /\[(?:System\.)?Environment\]::GetEnvironmentVariable\s*\(\s*['"]([A-Za-z0-9_]+)['"]/gi;
const SECRET_WORD_RE = /(?:^|_)(?:(?:API|AUTH|SECRET|PRIVATE|ACCESS|BOT|SIGNING|JWT|BEARER|SESSION|CLIENT|ADMIN|ROOT|MASTER|OAUTH|REFRESH|ENCRYPTION)_?KEY|HMAC(?:_?KEY)?|APIKEY|TOKEN|SECRET|PASSWORD|PASSWD)(?:_|\d|$)/i;
const NON_SECRET_VAR_RE = /^(?:.*_)?(?:PUBLIC_KEY|CACHE_KEY|SORT_KEY|PRIMARY_KEY|FOREIGN_KEY|PARTITION_KEY|HASH_KEY|MAX_TOKENS|TOKEN_COUNT|KEYBOARD(?:_|$)|KEYMAP|KEYCODE|MONKEY|DONKEY|KEYRING|KEYCHAIN)|_(?:NAME|LEN|LENGTH|COUNT|SIZE|ENABLED|MODE|TYPE|LABEL|HINT)$/i;
function isSecretVarName(name) {
  const n = String(name || '').trim();
  if (!n || NON_SECRET_VAR_RE.test(n)) return false;
  return SECRET_WORD_RE.test(n);
}
const SECRET_OUTPUT_VERB_RE = /(?:^|[\s;|&(])(?:echo|printf|Write-Output|Write-Host|Write-Information|Write-Warning|Write-Error|Out-Host|Out-String|Out-File|Set-Content|Add-Content|Format-Table|Format-List|tee|print|pprint|console\.(?:log|dir|info|warn|error)|sys\.stdout\.write|process\.stdout\.write|puts|cat)\b/i;
const HTTP_VERBOSE_SECRET_RE = /\b(?:curl|wget|http|https|xh|iwr|irm|Invoke-WebRequest|Invoke-RestMethod)\b[^\n;&|]*(?:\s(?:-[A-Za-z]*v[A-Za-z]*|--verbose|--trace(?:-ascii|-config)?)\b)/i;
const PS_BARE_SECRET_EXPR_RE = /^\s*(?:\$env:([A-Za-z0-9_]+)|(?:\(\s*)?(?:Get-Item|gi|Get-Content|gc)\s+Env:[\\\/]?([A-Za-z0-9_]+)(?:\s*\)\.(?:Value|ToString\(\)))?|\$\(([^)]+)\)|\[(?:System\.)?Environment\]::GetEnvironmentVariable\s*\(\s*['"]([A-Za-z0-9_]+)['"][^)]*\))\s*(?:[>|].*)?$/i;
const PY_NODE_ENV_WHOLE_RE = /\b(?:print|pprint|repr|json\.dumps|console\.(?:log|dir|info|warn|error)|process\.stdout\.write|sys\.stdout\.write|JSON\.stringify)\s*\([^()\r\n]*(?:\bos\.environ(?:\.(?:copy|items|values)\s*\(\s*\))?(?!\s*\[|\s*\.get\b)|\bprocess\.env(?![.\[]\s*[A-Za-z0-9_'"]))/i;
const PY_NODE_ENV_ACCESS_RE = /(?:os\.environ\s*\[\s*['"]([A-Za-z0-9_]+)['"]\s*\]|os\.(?:environ\.get|getenv)\s*\(\s*['"]([A-Za-z0-9_]+)['"]|process\.env\.([A-Za-z0-9_]+)\b|process\.env\s*\[\s*['"]([A-Za-z0-9_]+)['"]\s*\])/gi;
const OUTPUT_CALL_RE = /\b(?:print|pprint|console\.(?:log|dir|info|warn|error)|process\.stdout\.write|sys\.stdout\.write)\s*\(/gi;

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

// Non-executing prose statements (echo, git log/commit, gh pr create...) can mention "op read" in text.
const NON_EXEC_PROSE_STMT_RE = /^(?:echo|printf|Write-Output|Write-Host|git(?:\.exe)?(?:\s+-C\s+(?:"[^"]*"|'[^']*'|\S+))?\s+(?:log|show|diff|commit|tag|branch\s+(?!.*-D)|status|blame)|gh\s+pr\s+(?:create|edit|comment|view))\b/i;
const SUBSTITUTION_RE = /\$\(|`|<\(|>\(|\$\{|@\(/;
const HS_ENCODED_CMD_FLAG_RE = /^-(?:e|ec|en|enc|enco|encod|encode|encoded|encodedc|encodedco|encodedcom|encodedcomm|encodedcomma|encodedcomman|encodedcommand)$/i;

function hsResolveLiteralVars(text) {
  if (typeof text !== 'string' || !text.includes('=')) return text;
  const vars = new Map();
  for (const m of text.matchAll(/(?:^|[;\r\n"'])\s*(?:(?:const|let|var|export|local)\s+)?\$?([A-Za-z_]\w*)\s*=\s*(['"])([^\r\n]*?)\2(?=\s*(?:[;\r\n]|$))/g)) {
    vars.set(m[1], m[3]);
  }
  if (!vars.size) return text;
  let out = text;
  for (const [name, val] of vars) {
    const esc = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const lit = val.includes("'") ? `"${val.replace(/(?<!\\)"/g, '\\"')}"` : `'${val}'`;
    out = out.replace(new RegExp(String.raw`\$\{?${esc}\}?(?=\s*\+|\))`, 'g'), lit);
    out = out.replace(new RegExp(String.raw`(\+\s*)\$?${esc}\b`, 'g'), `$1${lit}`);
    out = out.replace(new RegExp(String.raw`\b${esc}(?=\s*\+\s*['"$A-Za-z_])`, 'g'), lit);
  }
  return out;
}

function hsFoldSimpleConcat(text) {
  if (typeof text !== 'string' || (!text.includes('+') && !text.includes('='))) return text;
  let cur = hsResolveLiteralVars(text);
  for (let pass = 0; pass < 8; pass++) {
    const next = cur.replace(/(['"])((?:\\.|(?!\1)[^\\])*)\1\s*\+\s*(['"])((?:\\.|(?!\3)[^\\])*)\3/g, (_, q1, a, _q3, b) => {
      const joined = a + b;
      if (q1 === "'" && !joined.includes("'")) return `'${joined}'`;
      return `"${joined.replace(/(?<!\\)"/g, '\\"')}"`;
    });
    if (next === cur) break;
    cur = next;
  }
  return cur;
}

function hsDeobfuscate(text, shell = 'bash') {
  if (typeof text !== 'string' || !text) return text;
  let out = text;
  const hasCmdWrapper = /\bcmd(?:\.exe)?(?:\s+\/\S+)*\s+\/[ck]\b/i.test(out);
  if (out.includes('^')) {
    let res = '', quote = '';
    for (let i = 0; i < out.length; i++) {
      const c = out[i];
      if (quote === "'") { if (c === "'") quote = ''; res += c; continue; }
      if (c === "'" && !quote) { quote = "'"; res += c; continue; }
      if (c === '"') { quote = quote === '"' ? '' : '"'; res += c; continue; }
      if (c === '^' && (!quote || hasCmdWrapper) && (i === 0 || out[i - 1] !== '\\') &&
          i + 1 < out.length && /[A-Za-z0-9_.\-/\\:]/.test(out[i + 1])) continue;
      res += c;
    }
    out = res;
  }
  if (out.includes('`') && (shell === 'powershell' || /\b(?:powershell|pwsh)(?:\.exe)?\b/i.test(out))) {
    let res = '', quote = '';
    for (let i = 0; i < out.length; i++) {
      const c = out[i];
      if (quote === "'") { if (c === "'") quote = ''; res += c; continue; }
      if (c === "'" && !quote) { quote = "'"; res += c; continue; }
      if (c === '"') { quote = quote === '"' ? '' : '"'; res += c; continue; }
      if (c === '`' && i + 1 < out.length && /[A-Za-z0-9_.\-/\\:]/.test(out[i + 1])) continue;
      res += c;
    }
    out = res;
  }
  if (shell !== 'powershell' && out.includes('\\')) {
    let res = '', quote = '', tokStart = 0;
    const isWinPath = () => /^[A-Za-z]:\\|^\\\\/.test(out.slice(tokStart).split(/[\s;&|()<>]/, 1)[0]);
    for (let i = 0; i < out.length; i++) {
      const c = out[i];
      if (quote === "'") { if (c === "'") quote = ''; res += c; continue; }
      if (c === '"') { quote = quote === '"' ? '' : '"'; res += c; continue; }
      if (c === "'" && !quote) { quote = "'"; res += c; continue; }
      if (!quote && /[\s;&|()<>]/.test(c)) tokStart = i + 1;
      if (!quote && c === '\\' && i + 1 < out.length && /[A-Za-z0-9_.\-/]/.test(out[i + 1]) && !isWinPath()) continue;
      res += c;
    }
    out = res;
  }
  if (out.includes('""') || out.includes("''")) {
    let res = '', quote = '';
    for (let i = 0; i < out.length; i++) {
      const c = out[i];
      if (!quote && (c === '"' || c === "'") && out[i + 1] === c) {
        const prev = i > 0 ? out[i - 1] : '';
        const next = i + 2 < out.length ? out[i + 2] : '';
        if (prev !== '=' && ((prev && /[A-Za-z0-9_.\-/\\]/.test(prev)) || (next && /[A-Za-z0-9_.\-/\\]/.test(next)))) {
          i++; continue;
        }
      }
      if (quote) {
        if (shell === 'powershell' && quote === "'" && c === "'" && out[i + 1] === "'") { res += "''"; i++; continue; }
        if (c === quote) quote = '';
        res += c; continue;
      }
      if (c === '"' || c === "'") { quote = c; res += c; continue; }
      res += c;
    }
    out = res;
  }
  return out;
}

function hsDecodePsEncoded(text, depth = 0) {
  const out = [];
  if (typeof text !== 'string' || !text || depth > 2) return out;
  const norm = hsDeobfuscate(text, 'powershell');
  if (!/\b(?:powershell|pwsh)(?:\.exe)?\b/i.test(norm)) return out;
  for (const stmt of splitShellStatements(norm)) {
    const tokens = stmt.match(/"(?:\\.|[^"])*"|'(?:[^']*)'|\S+/g) ?? [];
    if (!tokens.length) continue;
    const prog = tokens[0].replace(/^["']|["']$/g, '').replace(/^.*[\\/]/, '').replace(/\.exe$/i, '').toLowerCase();
    if (prog !== 'powershell' && prog !== 'pwsh') continue;
    for (let k = 1; k < tokens.length; k++) {
      const tok = tokens[k].replace(/^["']|["']$/g, '');
      if (/^-(?:f|fi|fil|file)$/i.test(tok)) break;
      if (!HS_ENCODED_CMD_FLAG_RE.test(tok)) continue;
      const raw = (tokens[k + 1] || '').trim().replace(/^["']|["']$/g, '');
      if (/^[A-Za-z0-9+/]+={0,2}$/.test(raw)) {
        try {
          const pad = raw.length % 4 === 0 ? raw : raw + '='.repeat(4 - (raw.length % 4));
          const buf = Buffer.from(pad, 'base64');
          if (buf.length >= 2 && buf.length % 2 === 0) {
            const dec = buf.toString('utf16le');
            if (dec.trim() && !dec.includes('\u0000') && !/[\x00-\x08\x0B\x0C\x0E-\x1F]/.test(dec)) {
              out.push(dec);
              if (depth < 2) out.push(...hsDecodePsEncoded(dec, depth + 1));
            }
          }
        } catch {}
      }
      k++;
    }
  }
  return out;
}

function hsExtractIexBodies(text) {
  if (typeof text !== 'string' || !/\b(?:iex|Invoke-Expression)\b|(?:^|[;\n|&"'])\s*[&.]\s*(?:\(|\$[A-Za-z_])/i.test(text)) return [];
  const folded = hsFoldSimpleConcat(text);
  const vars = new Map();
  for (const m of folded.matchAll(/(?:^|[;\r\n"'])\s*\$([A-Za-z_]\w*)\s*=\s*(['"])([\s\S]*?)\2(?=\s*(?:[;\r\n]|$))/g)) {
    vars.set(m[1].toLowerCase(), m[3]);
  }
  const bodies = [];
  for (const m of folded.matchAll(/\b(?:iex|Invoke-Expression)\s+(?:\(\s*)?(['"])([\s\S]*?)\1(?:\s*\))?/gi)) {
    if (m[2].trim()) bodies.push(m[2]);
  }
  for (const m of folded.matchAll(/\b(?:iex|Invoke-Expression)\s+\$([A-Za-z_]\w*)\b/gi)) {
    const v = vars.get(m[1].toLowerCase());
    if (v) bodies.push(v);
  }
  for (const m of folded.matchAll(/(?:^|[;\r\n"'])\s*\(?\s*(['"])([\s\S]*?)\1\s*\)?\s*\|\s*(?:iex|Invoke-Expression)\b/gi)) {
    if (m[2].trim()) bodies.push(m[2]);
  }
  for (const m of folded.matchAll(/(?:^|[;\r\n|&"'])\s*[&.]\s*\(\s*(['"])([^'"\r\n]+)\1\s*\)([^\r\n;|&"]*)/g)) {
    const s = `${m[2]}${m[3] || ''}`.trim();
    if (s) bodies.push(s);
  }
  for (const m of folded.matchAll(/(?:^|[;\r\n|&"'])\s*[&.]\s*\$([A-Za-z_]\w*)\b([^\r\n;|&"]*)/g)) {
    const v = vars.get(m[1].toLowerCase());
    if (v) bodies.push(`${v}${m[2] || ''}`.trim());
  }
  return [...new Set(bodies)];
}

function hsExtractShellCommandBodies(text) {
  const bodies = [];
  for (const m of String(text || '').matchAll(/\b(?:powershell|pwsh|bash|sh|zsh|cmd)(?:\.exe)?\b[^\r\n;|&]*(?:\s+(?:-(?:Command|c)|\/[ck])\s+)(?:"((?:\\.|[^"])*)"|'([^']*)')/gi)) {
    const inner = (m[1] ?? m[2] ?? '').trim();
    if (inner) bodies.push(inner);
  }
  return bodies;
}

function expandHardstopVariants(command) {
  const raw = String(command || '');
  const variants = [raw];
  const dBash = hsDeobfuscate(raw, 'bash');
  if (dBash !== raw) variants.push(dBash);
  const dPs = hsDeobfuscate(raw, 'powershell');
  if (dPs !== raw && dPs !== dBash) variants.push(dPs);
  for (const inner of hsExtractShellCommandBodies(raw)) if (!variants.includes(inner)) variants.push(inner);
  for (const dec of [...hsDecodePsEncoded(raw), ...hsDecodePsEncoded(dPs)]) {
    if (dec && !variants.includes(dec)) variants.push(dec);
    for (const body of hsExtractIexBodies(dec)) if (!variants.includes(body)) variants.push(body);
  }
  for (const v of [...variants]) {
    for (const body of hsExtractIexBodies(v)) if (!variants.includes(body)) variants.push(body);
  }
  return variants;
}

function balancedCallArgs(text, openParenIdx) {
  let depth = 0, q = '';
  for (let i = openParenIdx; i < text.length; i++) {
    const c = text[i];
    if (q) {
      if (c === q && (q === "'" || text[i - 1] !== '\\')) q = '';
      continue;
    }
    if (c === '"' || c === "'") { q = c; continue; }
    if (c === '(') depth++;
    else if (c === ')') {
      depth--;
      if (depth === 0) return text.slice(openParenIdx + 1, i);
    }
  }
  return text.slice(openParenIdx + 1);
}

function inlineSecretEnvLeak(stmt) {
  if (PY_NODE_ENV_WHOLE_RE.test(stmt)) return true;
  const secretAliases = new Set();
  for (const m of stmt.matchAll(/\b(?:const|let|var)?\s*([A-Za-z_]\w*)\s*=\s*([^;\r\n]+)/g)) {
    const lhs = m[1], rhs = m[2];
    let hasSecretRead = false;
    for (const am of rhs.matchAll(PY_NODE_ENV_ACCESS_RE)) {
      const k = am[1] || am[2] || am[3] || am[4];
      if (isSecretVarName(k)) { hasSecretRead = true; break; }
    }
    if (hasSecretRead) secretAliases.add(lhs);
  }
  for (const cm of stmt.matchAll(OUTPUT_CALL_RE)) {
    const openIdx = cm.index + cm[0].length - 1;
    const argsText = balancedCallArgs(stmt, openIdx);
    for (const am of argsText.matchAll(PY_NODE_ENV_ACCESS_RE)) {
      const k = am[1] || am[2] || am[3] || am[4];
      if (isSecretVarName(k)) return true;
    }
    for (const alias of secretAliases) {
      if (new RegExp(String.raw`\b${alias}\b`).test(argsText)) return true;
    }
  }
  return false;
}

function stmtHasSecretVarRef(stmt) {
  for (const m of stmt.matchAll(SECRET_VAR_TOKEN_RE)) {
    if (isSecretVarName(m[1])) return true;
  }
  for (const m of stmt.matchAll(PS_ENV_ITEM_RE)) {
    if (isSecretVarName(m[1])) return true;
  }
  for (const m of stmt.matchAll(DOTNET_ENV_GET_RE)) {
    if (isSecretVarName(m[1])) return true;
  }
  return false;
}

function stmtIsProse(stmt) {
  return NON_EXEC_PROSE_STMT_RE.test(stmt.trim()) && !SUBSTITUTION_RE.test(stmt);
}

const PUSH_VALUE_OPTS = new Set(['-o', '--push-option', '--repo', '--exec', '--receive-pack']);
function stmtIsGitPushDryRun(stmt) {
  // Only exempt the simple syntax this guard can prove non-mutating.
  return /^[ \t]*git(?:\.exe)?[ \t]+push[ \t]+(?:--dry-run|-n)(?:[ \t]+[A-Za-z0-9_./:@+][A-Za-z0-9_./:@+=-]*)*[ \t]*$/i.test(stmt);
}

// Only exempt quoted patterns in a simple search with understood options, never paths or opaque arguments.
const GREP_SWITCH = /^(?:-[EFGPHhirRInlLqsvwxczo]+|--(?:fixed-strings|ignore-case|line-number|recursive|quiet))$/;
const SEARCH_SWITCHES = new Map([
  ['rg', /^(?:-[FHhinlNqSsvwxoc]+|--(?:fixed-strings|ignore-case|line-number|quiet|hidden|no-ignore))$/],
  ['grep', GREP_SWITCH], ['egrep', GREP_SWITCH], ['fgrep', GREP_SWITCH],
  ['git', /^(?:-[EFGPHIhinlLqvwoc]+|--(?:fixed-strings|ignore-case|line-number|quiet))$/],
  ['ag', /^-[iNnQsSvw]+$/],
  ['findstr', /^\/[bilrsvxmnop]$/i],
  ['select-string', /^-(?:SimpleMatch|CaseSensitive|Quiet|List|AllMatches|NotMatch)$/i],
]);

function blankSearchStatementPattern(cmd) {
  // This runs only after shell-specific syntax has been excluded for the whole command.
  const word = /[ \t]*("[^"'&;\x00-\x1f\\]*"|'[^"'&;\x00-\x1f]*'|[A-Za-z]:\\[-\w./:+\\]+|[-\w./:+]+)(?=[ \t]|$)/gyd;
  const input = cmd.replace(/[ \t]+$/, '');
  const args = [];
  const spans = [];
  while (word.lastIndex < input.length) {
    const token = word.exec(input);
    if (!token) return cmd;
    args.push(token[1]);
    spans.push(token.indices[1]);
  }

  const quoted = value => (value?.startsWith('"') && value?.endsWith('"')) || (value?.startsWith("'") && value?.endsWith("'"));
  const unquote = value => quoted(value) ? value.slice(1, -1) : value;
  let tool = args[0]?.toLowerCase().replace(/\.exe$/, '');
  if (tool === 'sls') tool = 'select-string';
  const switches = SEARCH_SWITCHES.get(tool);
  if (!switches) return cmd;
  let i = 1;
  if (tool === 'git') {
    while (args[i] === '-C' && args[i + 1] !== undefined) i += 2;
    if (args[i++] !== 'grep') return cmd;
  }

  const explicit = [];
  const rgOrGrep = tool === 'rg' || switches === GREP_SWITCH;
  let positional = -1;
  let options = true;
  for (; i < args.length; i++) {
    const arg = args[i];
    const value = unquote(arg);
    const isOption = value.startsWith(tool === 'findstr' ? '/' : '-') && value !== '-';
    if (options && isOption) {
      // Quoting an option-like word does not reliably make it an operand.
      if (quoted(arg)) return cmd;
      if ((rgOrGrep || tool === 'git') && arg === '--') {
        if (tool === 'git' && positional < 0 && !explicit.length) return cmd;
        options = false;
        continue;
      }
      // Some tools stop parsing options at the first operand. Don't guess its mode.
      if (positional >= 0) return cmd;
      if (switches.test(arg)) continue;
      const patternOption = ((rgOrGrep || tool === 'git') && arg === '-e')
        || (rgOrGrep && arg === '--regexp')
        || (tool === 'select-string' && /^-Pattern$/i.test(arg));
      const pathOption = (tool === 'rg' && (arg === '-g' || arg === '--glob'))
        || (tool === 'select-string' && /^-(?:Path|LiteralPath)$/i.test(arg));
      if (!patternOption && !pathOption) return cmd;
      if (args[++i] === undefined || unquote(args[i]).startsWith('-')) return cmd;
      if (patternOption) explicit.push(i);
    } else if (positional < 0) {
      positional = i;
    }
  }

  const patterns = (explicit.length ? explicit : [positional]).filter(index => quoted(args[index]));
  // Keep the original quotes and all non-pattern text intact.
  const parts = [];
  let offset = 0;
  for (const index of patterns) {
    const [start, end] = spans[index];
    parts.push(cmd.slice(offset, start + 1));
    offset = end - 1;
  }
  parts.push(cmd.slice(offset));
  return parts.join('');
}

function blankSearchPatternText(cmd) {
  // Only split flat chains/pipelines. In shell-specific or compound syntax, leave
  // the original text visible rather than guessing where a command starts.
  if (/\$\(|`|[<>{}\x00-\x08\x0b-\x1f\u2018-\u201f\u2028\u2029]/.test(cmd) || /(?<!&)&(?!&)/.test(cmd)) return cmd;
  const withoutWinPaths = cmd.replace(/(?:^|(?<=[ \t]))[A-Za-z]:\\(?:[-\w./:+]|\\(?=[A-Za-z0-9_.]))+(?=[ \t]|$)/g, 'PATH');
  // Single-quoted search patterns cannot expand variables or commands in bash/PowerShell;
  // strip balanced safe single-quoted tokens before checking \, $, (), etc.
  const withoutSafeSingle = withoutWinPaths.replace(/(?:^|(?<=[ \t=]))'[^"'\n;&<>`]*'(?=[ \t]|$)/g, 'STR');
  if (/[\\`^$%!(){}<>]/.test(withoutSafeSingle)) return cmd;
  // Reject adjacent quotes ("a""b", 'a''b'), unclosed quotes, #, ;, and newlines outside safe quoted tokens.
  const unquoted = cmd.replace(/(?:^|(?<=[ \t=]))(?:"[^"'\n]*"|'[^"'\n]*')(?=[ \t]|$)/g, 'STR');
  if (/[#"';\n]/.test(unquoted)) return cmd;
  return splitShellStatements(cmd).map(blankSearchStatementPattern).join('\n');
}

export function isSecretPrintCommand(command) {
  const cmd = String(command || '');
  if (!cmd.trim()) return false;
  for (const variant of expandHardstopVariants(cmd)) {
    const blanked = blankSearchPatternText(variant);
    if (SECRET_PRINT_CMD_RE.test(blanked)) {
      // Confirm any Env: single-item read is either whole-env dump or secret-named key.
      const nonProse = splitShellStatements(blanked).filter(s => !(NON_EXEC_PROSE_STMT_RE.test(s.trim()) && !SUBSTITUTION_RE.test(s)));
      for (const stmt of nonProse) {
        if (new RegExp(String.raw`${PRINTENV_ARGS_RE_SRC}|\bgh(?:\.exe)?\s+auth\s+(?:token\b|status\b[^\n;&|]*\s(?:--show-token\b|-[A-Za-z]*t[A-Za-z]*\b))|\bop\s+read\b|\b(?:cat|Get-Content|gc|type|head|tail|more|less)(?=[ \t])[^\n;&|]*?(?<=[ \t/\\'"])\.env${ENV_TEMPLATE_SUFFIX}(?:\.[A-Za-z0-9_-]+)*(?=$|[\s"'|;&>])|\b(?:Get-ChildItem|gci|ls|dir)(?:\s+-[A-Za-z]+)*\s+Env:(?:\\?\*?)?(?=$|[\s;|&)>\]"'])|\[(?:System\.)?Environment\]::GetEnvironmentVariables\s*\(\s*\)`, 'i').test(stmt)) {
          return true;
        }
        if (stmtHasSecretVarRef(stmt)) return true;
      }
    }
    for (const stmt of splitShellStatements(blanked)) {
      if (BARE_ENV_DUMP_RE.test(stmt)) return true;
      if (inlineSecretEnvLeak(stmt)) return true;
      const psBare = PS_BARE_SECRET_EXPR_RE.exec(stmt);
      if (psBare) {
        const key = psBare[1] || psBare[2] || psBare[4] || '';
        if (key ? isSecretVarName(key) : stmtHasSecretVarRef(psBare[3] || '')) return true;
      }
      if (!stmtHasSecretVarRef(stmt)) continue;
      if (SECRET_OUTPUT_VERB_RE.test(stmt)) return true;
      if (HTTP_VERBOSE_SECRET_RE.test(stmt)) return true;
    }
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

// Josh, 19 Dec 2026 (JOSA-979): per-agent pause. One file per agent in agent-pauses/; a paused agent is stopped and every other agent
// carries on. Kill-switch direction, so it fails closed for THAT agent only: a present-but-unreadable or corrupt file counts as paused.
// A missing file or an agent with no identity is "not paused" (the global ESTOP still covers everyone). Mirrored in hardstops.py.
export function defaultAgentPauseDir(env = process.env) {
  return env?.HERMES_AGENT_PAUSE_DIR || path.join(defaultHermesDir(env), 'agent-pauses');
}

export function normalizeAgentId(raw) {
  return String(raw ?? '').trim().toLowerCase().replace(/[^a-z0-9.]+/g, '-').replace(/^[.-]+|[.-]+$/g, '').slice(0, 64);
}

// Agent runtimes announce themselves with a marker env var (the same markers scripts/estop.mjs uses to refuse a self-release), so a
// pause filed under the runtime name ("claude-code", "codex", ...) bites without extra wiring. Explicit ids come first.
const AGENT_MARKER_NAMES = [
  ['CLAUDECODE', 'claude-code'], ['CODEX_CI', 'codex'], ['CODEX_SANDBOX', 'codex'], ['ANTIGRAVITY_AGENT', 'antigravity'],
  ['HERMES_AGENT', 'hermes'], ['OPENCLAW_AGENT', 'openclaw'],
];

/** Every identity this call may be filed under; a pause on ANY of them stops the call. */
export function resolveAgentIds(env = process.env, request = {}) {
  const ids = [request?.agentId, request?.agent_id, env?.HERMES_AGENT_ID, env?.PAPERCLIP_AGENT_ID, env?.AGENT_ID].map(normalizeAgentId);
  for (const [key, name] of AGENT_MARKER_NAMES) {
    const val = String(env?.[key] ?? '').trim();
    if (val && !/^(?:0|false|no|off)$/i.test(val)) ids.push(name);
  }
  return [...new Set(ids.filter(Boolean))];
}

export function resolveAgentId(env = process.env, request = {}) {
  return resolveAgentIds(env, request)[0] ?? '';
}

// Date.parse rolls 31 Feb into March, which could end a stop or pause; a day the month does not have is unreadable (as in hardstops.py).
function isRealCalendarDay(value) {
  const ymd = typeof value === 'string' ? /^(\d{4})-(\d{2})-(\d{2})/.exec(value) : null;
  return Boolean(ymd) && Number(ymd[3]) <= new Date(Date.UTC(Number(ymd[1]), Number(ymd[2]), 0)).getUTCDate();
}

export function checkAgentPause({ agentId, pauseDir = defaultAgentPauseDir(), now = Date.now() } = {}) {
  const id = normalizeAgentId(agentId);
  if (!id) return { blocked: false, reason: 'agent_pause_no_identity' };
  const file = path.join(pauseDir, `${id}.json`);
  try {
    lstatSync(file);
  } catch (err) {
    if (err?.code === 'ENOENT' || err?.code === 'ENOTDIR') return { blocked: false, reason: 'agent_pause_clear' };
    return { blocked: true, reason: `BLOCKED: agent ${id} pause state unreadable (fail-closed for this agent).` };
  }
  try {
    const data = JSON.parse(readFileSync(file, 'utf8').replace(/^\uFEFF/, '').trim());
    if (!data || typeof data !== 'object' || Array.isArray(data) || typeof data.active !== 'boolean') {
      return { blocked: true, reason: `BLOCKED: agent ${id} pause file malformed (fail-closed for this agent).` };
    }
    if (data.active === false) return { blocked: false, reason: 'agent_pause_inactive' };
    if (data.expires_at != null) {
      const exp = isRealCalendarDay(data.expires_at) ? Date.parse(data.expires_at) : NaN;
      if (!Number.isFinite(exp)) return { blocked: true, reason: `BLOCKED: agent ${id} pause expiry unreadable (fail-closed for this agent).` };
      if (now >= exp) return { blocked: false, reason: 'agent_pause_expired' };
    }
    return { blocked: true, reason: `BLOCKED: agent ${id} is paused (${String(data.reason || 'paused').slice(0, 120)}). Other agents are unaffected; Josh resumes it with: node scripts/agent-pause.mjs resume ${id}` };
  } catch {
    return { blocked: true, reason: `BLOCKED: agent ${id} pause file corrupt or unreadable (fail-closed for this agent).` };
  }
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
  joshApproverId,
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
  if (!secretKey || !joshApproverId) {
    return { ok: false, reason: 'verifier_config_missing' };
  }
  if (record.untrusted === true || UNTRUSTED_SOURCES.has(String(record.provenance_source || '').toLowerCase())) {
    return { ok: false, reason: 'approval_from_untrusted_source' };
  }
  if (record.channel !== 'josh_chat') {
    return { ok: false, reason: 'approval_wrong_channel' };
  }
  if (String(record.sender_id ?? '') !== String(joshApproverId)) {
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
    // An approval that itself names the `all` scope covers any narrower request; a narrower approval never covers `all`.
    if (approved.size === 0 || wanted.length === 0 || !(approved.has('all') || wanted.every(s => approved.has(s)))) {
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
const ESTOP_FRESHNESS_MS = 5 * 60_000;
const ESTOP_FRESHNESS_REASON = 'BLOCKED: Edge Hub ESTOP freshness unverified (new effects held)';
const HUB_RECEIPT_TIME_RE = /^20\d{2}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/;
function strictClearCacheText(text) {
  try {
    if (text.includes('\\')) return false; // writer clear primitives are unescaped
    const keys = [...text.matchAll(/"([a-z_]+)"\s*:/g)].map(m => m[1]);
    const required = ['last_success_at', 'estop'];
    const permitted = [...required, 'hub_time'];
    if (keys.length < 2 || keys.length > 3 || new Set(keys).size !== keys.length
        || required.some(k => !keys.includes(k)) || keys.some(k => !permitted.includes(k))) return false;
    const clear = JSON.parse(text);
    if (!clear || typeof clear !== 'object' || Array.isArray(clear) || Object.keys(clear).length !== keys.length
        || required.some(k => !Object.hasOwn(clear, k)) || Object.keys(clear).some(k => !permitted.includes(k))
        || clear.estop !== null) return false;
    if (typeof clear.last_success_at !== 'string' || !HUB_RECEIPT_TIME_RE.test(clear.last_success_at)
        || parseEstopTimestampMs(clear.last_success_at) === null) return false;
    if (Object.hasOwn(clear, 'hub_time') && (typeof clear.hub_time !== 'string'
        || !clear.hub_time.endsWith('Z') || !HUB_RECEIPT_TIME_RE.test(clear.hub_time)
        || parseEstopTimestampMs(clear.hub_time) === null)) return false;
    return true;
  } catch { return false; }
}

function freshMirrorClear(mirrorPath, cache, cacheSha, now) {
  try {
    const last = parseEstopTimestampMs(cache.last_success_at);
    if (last === null || now - last < 0 || now - last > ESTOP_FRESHNESS_MS) return false;
    const receiptPath = mirrorPath + '.attempt.json';
    const stat = lstatSync(receiptPath);
    if (!stat.isFile() || stat.size > 2048) return false;
    const bytes = readFileSync(receiptPath);
    if (bytes.length > 2048) return false;
    const text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
    if (text.includes('\\')) return false; // all legitimate receipt fields are unescaped ASCII
    // Writer schema is flat and primitive; field inventory/count prevents duplicate/escaped-key ambiguity.
    const keys = [...text.matchAll(/"([a-z0-9_]+)"\s*:/g)].map(m => m[1]);
    const required = ['started_at', 'completed_at', 'duration_ms', 'outcome', 'stage', 'error_kind', 'cache_sha256'];
    if (keys.length !== required.length || new Set(keys).size !== required.length || required.some(k => !keys.includes(k))) return false;
    if (!/"duration_ms"\s*:\s*(?:0|[1-9]\d*)\s*[,}]/.test(text)) return false;
    const r = JSON.parse(text);
    if (!r || typeof r !== 'object' || Array.isArray(r) || Object.keys(r).length !== required.length || required.some(k => !Object.hasOwn(r, k))) return false;
    if (r.outcome !== 'success' || r.stage !== 'committed' || r.error_kind !== null) return false;
    if (typeof r.cache_sha256 !== 'string' || !/^[0-9a-f]{64}$/.test(r.cache_sha256) || !cacheSha || r.cache_sha256 !== cacheSha) return false;
    if (![r.started_at, r.completed_at].every(v => typeof v === 'string' && HUB_RECEIPT_TIME_RE.test(v))) return false;
    const begin = parseEstopTimestampMs(r.started_at), completed = parseEstopTimestampMs(r.completed_at);
    return Number.isInteger(r.duration_ms) && r.duration_ms >= 0 && r.duration_ms <= 45_000
      && begin !== null && completed !== null && begin <= last && last <= completed && completed <= now
      && completed - begin <= 45_000;
  } catch { return false; }
}

export function checkEstop({ estopPath = defaultEstopPath(), now = Date.now(), requireFreshMirroredEstop = false } = {}) {
  if (requireFreshMirroredEstop === true && (!estopPath || !String(estopPath).trim())) {
    return { blocked: true, reason: ESTOP_FRESHNESS_REASON, freshnessHold: true };
  }
  const local = checkEstopFile(estopPath, now);
  if (local.blocked || !estopPath) return local;
  const mirrored = checkEstopMirror(path.join(path.dirname(String(estopPath)), 'scripts', 'state', 'estop-edge-cache.json'), now, requireFreshMirroredEstop === true);
  return mirrored.blocked ? mirrored : local;
}

/**
 * The PC's copy of the hub stop, written by scripts/estop_hub_mirror.py and also read by protect-ward-flow.mjs.
 * Missing file, or a complete copy without a stop: no effect here (the local ESTOP still applies). Unreadable or incomplete copy:
 * blocked. An active copy never expires here, whatever its times say: only a newer answer from the hub replaces it.
 */
function checkEstopMirror(mirrorPath, now, required = false) {
  const freshness = { blocked: true, reason: ESTOP_FRESHNESS_REASON, freshnessHold: true };
  const corrupt = { blocked: true, reason: 'BLOCKED: ESTOP hub copy unreadable or corrupt (fail-closed)' };
  try {
    const evidence = {};
    const cache = readHubCopy(mirrorPath, required ? evidence : undefined);
    if (cache === undefined) return required ? freshness : { blocked: false, reason: 'estop_clear' };
    if (parseEstopTimestampMs(cache.last_success_at) === null) return corrupt;
    if (cache.estop === null) return required && (evidence.strictClearValid !== true || !freshMirrorClear(mirrorPath, cache, evidence.cache_sha256, now))
      ? freshness : { blocked: false, reason: 'estop_clear' };
    if (typeof cache.estop !== 'object' || cache.estop.schema_version !== 2) return corrupt;
    const verdict = evaluateEstopText(JSON.stringify(cache.estop), now, { expires: false });
    return required && !verdict.blocked ? freshness : verdict;
  } catch {
    return corrupt;
  }
}

/**
 * Reads the PC's copy of the hub stop (estop-edge-cache.json, written by scripts/estop_hub_mirror.py). Returns the parsed copy, or
 * undefined when there is no file. Throws on anything the writer would not produce, so odd content blocks in every reader.
 * The same function is in protect-ward-flow.mjs, and hardstops.py has the same rules: change all three together.
 */
function readHubCopy(file, evidence) {
  let stat;
  try {
    stat = lstatSync(file); // a dangling link counts as present, and so as unreadable
  } catch (err) {
    if (err?.code === 'ENOENT') return undefined;
    throw err;
  }
  if (!stat.isFile() || stat.size > 8192) throw new Error('hub copy must be a bounded regular file');
  const bytes = readFileSync(file);
  if (evidence) evidence.cache_sha256 = createHash('sha256').update(bytes).digest('hex');
  if (bytes.length > 8192) throw new Error('hub copy too large');
  const text = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  if (evidence) evidence.strictClearValid = strictClearCacheText(text);
  if (text.includes('[') || text.split('{').length > 4 || /\d{20}/.test(text) || /"\s*:\s*-?\d+[.eE]/.test(text)) throw new Error('hub copy has an unexpected shape');
  const copy = JSON.parse(text);
  if (!copy || typeof copy !== 'object' || !('estop' in copy)) throw new Error('hub copy is incomplete');
  const isTime = value => typeof value === 'string' && /^20\d{2}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/.test(value);
  if (!isTime(copy.last_success_at)) throw new Error('hub copy has no valid time');
  for (const key of ['created_at', 'expires_at', 'hard_max_at']) {
    const value = copy.estop?.[key];
    if (value !== null && value !== undefined && !isTime(value)) throw new Error('hub copy has no valid time');
  }
  return copy;
}

function checkEstopFile(estopPath, now) {
  if (!estopPath || !existsSync(estopPath)) {
    return { blocked: false, reason: 'estop_clear' };
  }
  try {
    return evaluateEstopText(readFileSync(estopPath, 'utf8'), now);
  } catch {
    return { blocked: true, reason: 'BLOCKED: ESTOP unreadable (fail-closed)' };
  }
}

function evaluateEstopText(text, now, { expires = true } = {}) {
  try {
    const raw = text.replace(/^\uFEFF/, '').trim();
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
      // No end of its own: holds until Josh lifts it. hard_max_at never ends a stop.
      if (expires && expiryMs !== null && expiryMs <= now) {
        return { blocked: false, reason: 'estop_expired' };
      }
      return { blocked: true, reason: `BLOCKED: ESTOP active (${data.reason || 'emergency stop'})` };
    }
    if (data.active === false) {
      return { blocked: false, reason: 'estop_inactive' };
    }
    if (data.expires_at) {
      const exp = parseEstopTimestampMs(data.expires_at) ?? (isRealCalendarDay(data.expires_at) ? Date.parse(data.expires_at) : NaN);
      if (Number.isFinite(exp) && exp <= now) {
        return { blocked: false, reason: 'estop_expired' };
      }
    }
    return { blocked: true, reason: `BLOCKED: ESTOP active (${data.reason || 'emergency stop'})` };
  } catch {
    return { blocked: true, reason: 'BLOCKED: ESTOP unreadable (fail-closed)' };
  }
}

// Josh, 10 Dec 2026: while ESTOP is active, clearly read-only checks (status, list, read file, git status/log/diff and the like) are
// allowed so Josh and the agent can still inspect the estate. Anything that writes, deletes, sends, runs code, redirects output, or that
// this check cannot positively classify as read-only stays blocked (fail-closed). Mirrored in protect-ward-flow.mjs and hardstops.py.
const ESTOP_RO_TOOL_RE = /^(?:Read|Glob|Grep|LS|NotebookRead|TodoRead|read_file|read_many_files|list_dir|list_directory|glob|grep_search|find_by_name|view_file|view_file_outline|search_file_content)$/i;
const ESTOP_RO_MCP_RE = /^mcp__[^_].*__(?:get|list|status|describe|whoami)(?:[-_a-z0-9]*)$/i;
const ESTOP_RO_MCP_UNSAFE_RE = /(?:secret|credential|password|token|key|send|delete|remove|write|create|update|exec|run|merge|deploy|push|drop|purge|reset|cancel|release|resume)/i;
const ESTOP_RO_PROGRAMS = new Set(['ls', 'dir', 'cat', 'head', 'tail', 'pwd', 'wc', 'stat', 'grep', 'rg', 'findstr', 'select-string', 'sls', 'get-childitem', 'gci', 'get-content', 'gc', 'type', 'test-path', 'get-item', 'gi', 'tree', 'du', 'which', 'where', 'whoami', 'get-date', 'get-location', 'hostname', 'uname']);
const ESTOP_RO_GIT = new Set(['status', 'log', 'diff', 'show', 'rev-parse', 'rev-list', 'ls-files', 'blame', 'describe', 'shortlog']);
// Look-only searches of mail, tasks and memory, by exact tool name (draft for Josh's approval, 31 Dec 2026). A name not listed stays refused.
const ESTOP_RO_SEARCH_TOOLS = new Set([
  'mcp__josh_mail__mail_search', 'mcp__Josh_Mail_MCP__mail_search', 'mcp__claude_ai_Josh_Mail_MCP__mail_search',
  'mcp__Josh_Personal_MCP__mail_outlook_search', 'mcp__outlook_local__outlook_search', 'mcp__Microsoft_365__outlook_email_search',
  'mcp__Paperclip__paperclip_search_tasks', 'mcp__Paperclip__paperclip_read_task', 'mcp__Todoist__find-tasks', 'mcp__Todoist__find-tasks-by-date',
  'mcp__supermemory__search_memory', 'mcp__Supermemory__search_memory', 'mcp__plugin_supermemory_supermemory__search_memory',
  'mcp__memory__memory_read', 'mcp__memory__memory_search',
]);
export function estopReadOnlyCall({ toolName = '', command = '' } = {}) {
  const tool = String(toolName ?? '');
  const cmd = typeof command === 'string' ? command : '';
  if (!cmd.trim()) {
    if (ESTOP_RO_TOOL_RE.test(tool) || ESTOP_RO_SEARCH_TOOLS.has(tool)) return true;
    return ESTOP_RO_MCP_RE.test(tool) && !ESTOP_RO_MCP_UNSAFE_RE.test(tool);
  }
  if (/[<>`$(){}]|\r/.test(cmd) || cmd.length > 2000) return false;
  // A backslash, a quote or a look-alike dash inside an option ("\--output", "-"-output) would hide it from the checks below.
  if (/(?:^|\s)(?:\\+-|-[^\s=]*[\\"'])|["']-[^"'\s]*["'][^\s;|&]|[\u2010-\u2015\u2018-\u201f]/.test(cmd)) return false;
  const stmts = cmd.split(/&&|\|\||[;|&\n]/).map(s => s.trim()).filter(Boolean);
  if (!stmts.length) return false;
  for (const stmt of stmts) {
    const tokens = stmt.match(/"[^"]*"|'[^']*'|\S+/g)?.map(t => t.replace(/^(["'])([\s\S]*)\1$/, '$2')) ?? [];
    if (!tokens.length || /^\w+=/.test(tokens[0])) return false;
    // The program must be a bare command name: no path, no script/launcher extension (a bare `name.exe` is fine).
    if (/[\\/]/.test(tokens[0]) || /\.(?:ps1|cmd|bat|sh|py|mjs|js)$/i.test(tokens[0])) return false;
    const program = tokens[0].toLowerCase().replace(/\.exe$/, '');
    const args = tokens.slice(1);
    const low = args.map(a => a.toLowerCase());
    if (ESTOP_RO_PROGRAMS.has(program)) {
      if ((program === 'rg' || program === 'grep') && low.some(a => /^--pre\b|^--pre-glob\b/.test(a))) return false;
      continue;
    }
    if (program === 'cd') {
      // Moving to one folder changes nothing by itself; what follows is judged on its own.
      if (args.length !== 1 || /^-./.test(args[0])) return false;
      continue;
    }
    if (program === 'sort') {
      // Order flags only: no file to read or write (-o, --output, Windows /O) and no helper program (--compress-program).
      if (!args.every((a, i) => /^-[bdfgiMnRrsuVz]+$/.test(a) || /^-k\d+[\d.,bdfgiMnRrV]*$/.test(a) || a === '-k'
        || (args[i - 1] === '-k' && /^\d+[\d.,bdfgiMnRrV]*$/.test(a)))) return false;
      continue;
    }
    if (program === 'find') {
      if (low.some(a => /^-(?:delete|exec|execdir|ok|okdir|fprint\w*|fls)$/.test(a))) return false;
      continue;
    }
    if (program === 'git') {
      let i = 0;
      while (low[i] === '--no-pager') i++;
      // Original-case args tell `-C <dir>` (allowed) from `-c <config>` (rejected).
      if (args[i] === '-c' || ['--git-dir', '--work-tree', '--exec-path'].includes(low[i])) return false;
      if (args[i] === '-C') i += 2;
      while (low[i] === '--no-pager') i++;
      const sub = low[i];
      if (low.some(a => /^(?:--output|-o)(?:=|$)|^--ext-diff$|^--textconv$/.test(a))) return false;
      if (ESTOP_RO_GIT.has(sub)) continue;
      if (sub === 'branch' && low.slice(i + 1).every(a => ['-a', '-r', '-v', '-vv', '--list', '--show-current', '--all', '--remotes'].includes(a))) continue;
      if (sub === 'remote' && low.slice(i + 1).every(a => a === '-v')) continue;
      return false;
    }
    if (program === 'hermes') {
      const text = low.join(' ');
      if (/^(?:status|gateway status|cron list|sessions list)$/.test(text)) continue;
      return false;
    }
    if (program === 'node') {
      // Exactly `node scripts/estop.mjs status` (or ./scripts/estop.mjs, or an absolute .../ai-rules/scripts/estop.mjs): no Node option, no extra
      // token, no chaining, no env prefix (rejected above).
      const script = low[0]?.replace(/\\/g, '/') ?? '';
      const scriptOk = /^(?:\.\/)?scripts\/estop\.mjs$/.test(script) || (!/(?:^|\/)\.\.(?:\/|$)/.test(script) && /^(?:[a-z]:)?\/(?:[^/]+\/)*ai-rules\/scripts\/estop\.mjs$/.test(script));
      if (stmts.length === 1 && tokens.length === 3 && low[1] === 'status' && scriptOk) continue;
      return false;
    }
    return false;
  }
  return true;
}
const ESTOP_CORRUPT_RE = /corrupt|unreadable|malformed|invalid_schema|integrity|could not be verified|tamper/i;
/** Best-effort alert for an unreadable or corrupt ESTOP state file: stderr plus a line in an alerts log beside the state (at most one per minute). */
export function estopCorruptAlert(reason, alertPath) {
  if (!ESTOP_CORRUPT_RE.test(String(reason ?? ''))) return false;
  let recent = false;
  try { if (alertPath) recent = Date.now() - statSync(alertPath).mtimeMs < 60_000; } catch {}
  // stderr shares the 60-second gate with the alert-file write.
  if (!recent) try { process.stderr.write(`GUARD-ALERT: ESTOP state file is unreadable or corrupt (${String(reason).slice(0, 160)}). Writes stay blocked; read-only checks are allowed. Josh needs to inspect it.\n`); } catch {}
  try {
    if (alertPath) {
      if (!recent) {
        mkdirSync(path.dirname(alertPath), { recursive: true });
        appendFileSync(alertPath, `${new Date().toISOString()} ESTOP state unreadable/corrupt: ${String(reason).slice(0, 300)}\n`);
      }
    }
  } catch {}
  return true;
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

// Josh, 19 Dec 2026: the audit line evaluateHardstops writes for every production write, deploy or migration. Never throws.
export function recordProdWrite({ logPath, scope, actor = 'agent', summary = '', isMigration = false, migrationId = null, sqlSha256 = null, dbTarget = null, now = Date.now() } = {}) {
  if (!logPath) return false;
  try {
    mkdirSync(path.dirname(logPath), { recursive: true });
    const entry = {
      at: new Date(now).toISOString(),
      who: String(actor),
      scope: String(scope || '').trim().toLowerCase(),
      what: String(summary).slice(0, 200),
      migration: Boolean(isMigration),
      ...(isMigration ? { migration_id: migrationId, sql_sha256: sqlSha256, db_target: dbTarget } : {}),
      mode: 'full_autonomy',
    };
    appendFileSync(logPath, `${JSON.stringify(entry)}\n`, 'utf8');
    return true;
  } catch {
    return false;
  }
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
    const estopFile = opts.estopPath ?? defaultEstopPath(opts.env);
    // Trusted adapter configuration only; not request or environmental opt-in/owner claims.
    const estop = checkEstop({ estopPath: estopFile, now, requireFreshMirroredEstop: opts.requireFreshMirroredEstop === true });
    if (estop.blocked) {
      // Josh, 10 Dec 2026: an unreadable or corrupt ESTOP file raises an alert/log entry; clearly read-only checks still run, writes stay blocked.
      estopCorruptAlert(estop.reason, opts.estopAlertPath ?? path.join(path.dirname(String(estopFile)), 'estop-alerts.log'));
      const readOnlyCall = !request.action && estopReadOnlyCall({ toolName: request.toolName ?? request.tool_name, command: request.command });
      if (!readOnlyCall || (opts.requireFreshMirroredEstop === true && opts.authorisedEstopReadOnly !== true))
        return { allowed: false, code: estop.freshnessHold ? 'ESTOP_FRESHNESS_UNKNOWN' : 'ESTOP_ACTIVE', reason: estop.reason };
    }

    // JOSA-979: this agent's own pause. Same read-only allowance as ESTOP; nobody else is affected.
    const pauseDir = opts.agentPauseDir ?? defaultAgentPauseDir(opts.env);
    const agentIds = opts.agentId ? [normalizeAgentId(opts.agentId)] : resolveAgentIds(opts.env ?? process.env, request);
    const pause = agentIds.map(agentId => checkAgentPause({ agentId, pauseDir, now })).find(p => p.blocked) ?? { blocked: false };
    if (pause.blocked) {
      const readOnlyCall = !request.action && estopReadOnlyCall({ toolName: request.toolName ?? request.tool_name, command: request.command });
      if (!readOnlyCall) return { allowed: false, code: 'AGENT_PAUSED', reason: pause.reason };
    }

    const command = String(request.command ?? '');
    const toolName = String(request.toolName ?? request.tool_name ?? '');
    const action = String(request.action ?? '');

    // R102 taint check for any explicitly declared vital action
    if (action) {
      const taint = checkTaint({ action, tainted: request.tainted, source: request.source, provenance: request.provenance });
      if (!taint.allowed) return taint;
    }

    const variants = command ? expandHardstopVariants(command) : [''];
    const strict = hardstopsStrict(opts);
    // Josh, 19 Dec 2026 09:44 AWST: "Never push to main however. That is protected by GitHub rules": the fence stays in every mode.
    const isPushMain = action === 'push_main' || variants.some(v =>
      splitShellStatements(blankSearchPatternText(v)).some(s => !stmtIsProse(s) && !stmtIsGitPushDryRun(s) && PUSH_MAIN_RE.test(s)),
    );
    const isForcePush = action === 'force_push' || variants.some(v =>
      splitShellStatements(blankSearchPatternText(v)).some(s => !stmtIsProse(s) && !stmtIsGitPushDryRun(s) && (FORCE_PUSH_RE.test(s) || HISTORY_WIPING_PUSH_RE.test(s))),
    );
    const INLINE_LANG_EXEC_RE = /^(?:node|deno|bun|python[\d.]*|py)(?:\.exe)?\s+(?:-[A-Za-z]+\s+)*-(?:e|c)\b/i;
    const INLINE_RUNTIME_DELETE_RE = /\b(?:subprocess|os\.(?:system|popen)|child_process|execSync|execFile|spawn|shutil\.|fs\.|promises\.|rimraf|rmtree|rmSync|rmdirSync|unlinkSync|renameSync|os\.(?:remove|unlink|rmdir|rename)|require\s*\(\s*['"](?:node:)?fs(?:\/promises)?['"]\s*\)|import\b[^;\n]*\bnode:fs)\b|(?<![.\w])(?:eval|exec)\s*\(|\bgetattr\s*\(\s*Path\b|\bgetattr\s*\((?:[^()]|\([^()]*\))*?,\s*['"](?:unlink|rmdir|rm(?:dir|tree|sync)?|rename(?:sync)?|replace|write(?:_text|_bytes|file(?:sync)?|sync)?|open(?:sync)?|remove|rmtree|system|popen|spawn(?:sync)?|exec(?:file(?:sync)?|sync)?)['"]|\.(?:unlink|rmdir|rm|rename|write_text|write_bytes)\s*\(|\bPath\.replace\s*\(|\.replace\s*\((?!\s*(?:(?:year|month|day|hour|minute|second|microsecond|tzinfo|fold)\s*=|\{))(?:[^,()]|\([^)]*\))*\)|\.open\s*\((?:[^()]|\([^()]*\))*?['"](?:[wax](?:[tb]\+?|\+[tb]?)?|[tb](?:[wax]\+?|\+[wax])|\+(?:[wax][tb]?|[tb][wax])|r(?:[tb]\+|\+[tb]?)|[tb](?:r\+|\+r)|\+(?:r[tb]?|[tb]r))\\?['"]/i;
    const isProtectedDelete = action === 'protected_delete' || variants.some(v =>
      splitShellStatements(blankSearchPatternText(v)).some(s => {
        if (stmtIsProse(s)) return false;
        if (INLINE_LANG_EXEC_RE.test(s) && !INLINE_RUNTIME_DELETE_RE.test(s)) return false;
        return DESTRUCTIVE_RE.test(s) && (PROTECTED_TARGET_RE.test(s) || PROTECTED_DOTSEG_RE.test(s));
      }),
    );
    const isRawSecretLeak = variants.some(v => {
      const blanked = blankSearchPatternText(v);
      const foldedAll = /\b(?:powershell|pwsh|python[\d.]*|py|node|deno|bun)\b|Write-Output|echo|printf|print\b|console\.log/i.test(blanked)
        && (blanked.includes('+') || blanked.includes('='))
        ? hsFoldSimpleConcat(blanked)
        : '';
      if (foldedAll && RAW_SECRET_RE.test(foldedAll)) return true;
      return splitShellStatements(blanked).some(s => {
        if (RAW_SECRET_RE.test(s)) return true;
        if ((SECRET_OUTPUT_VERB_RE.test(s) || /\b(?:python[\d.]*|py|node|deno|bun|powershell|pwsh)\b/i.test(s)) && (s.includes('+') || s.includes('='))) {
          return RAW_SECRET_RE.test(hsFoldSimpleConcat(s));
        }
        return false;
      });
    });

    // Josh, 19 Dec 2026 09:44 AWST: pushing main/master stays refused in every mode (GitHub rules protect main; use a PR).
    if (isPushMain) {
      return { allowed: false, code: 'PUSH_MAIN_BLOCKED', reason: 'BLOCKED: vital fence refuses push to main/master. Push a branch and open a pull request.' };
    }

    // Vital fence: force-push
    if (isForcePush) {
      return { allowed: false, code: 'FORCE_PUSH_BLOCKED', reason: 'BLOCKED: vital fence refuses force-push, mirror/prune pushes and deleting main/master.' };
    }

    // Vital fence: protected deletions
    if (isProtectedDelete) {
      return { allowed: false, code: 'PROTECTED_DELETE_BLOCKED', reason: 'BLOCKED: vital fence refuses protected root deletion.' };
    }

    // Vital fence: secret printing (distinguishes output/leak contexts from legitimate header/API consumption)
    if (isSecretPrintCommand(command) || isRawSecretLeak || action === 'print_secret') {
      return { allowed: false, code: 'SECRET_PRINT_BLOCKED', reason: 'BLOCKED: vital fence refuses printing or leaking secrets.' };
    }

    if (touchesProdKeyFile(command, request)) {
      return { allowed: false, code: 'PROD_KEY_BLOCKED', reason: 'BLOCKED: vital fence refuses touching direct access to a protected approval signing key (prod-approval.key, admin-approval.key).' };
    }

    // Only the installed Outlook preflight can attest an approved draft.
    const rawSendInput = request.toolInput ?? request.args;
    const sendInput = rawSendInput && typeof rawSendInput === 'object' && !Array.isArray(rawSendInput) ? rawSendInput : {};
    const serializedSendArgs = JSON.stringify(rawSendInput ?? command);
    const isOutlookLocal = OUTLOOK_LOCAL_TOOL_RE.test(toolName);
    const isOutlookLocalSend = OUTLOOK_LOCAL_SEND_RE.test(toolName);
    const isOpaqueOutlookSend = OUTLOOK_OPAQUE_SEND_RE.test(toolName.trim());
    const omittedStoreOnSend = isOutlookLocalSend && !(typeof sendInput.store === 'string' && sendInput.store.trim());
    const knownWaSend = action === 'wa_health_send' || omittedStoreOnSend || (
      WA_HEALTH_SEND_RE.test(toolName) && (
        WA_HEALTH_DOMAIN_RE.test(serializedSendArgs)
        || ((isOutlookLocal || isOpaqueOutlookSend) && EXCHANGE_DN_RE.test(serializedSendArgs))
      )
    );
    let trustedApprovedDraft = false;
    if (!knownWaSend && OUTLOOK_HASH_ENFORCING_DRAFT_SEND_RE.test(toolName.trim()) &&
        typeof sendInput.id === 'string' && sendInput.id.trim() &&
        typeof sendInput.expected_sha256 === 'string' && /^[0-9a-f]{64}$/i.test(sendInput.expected_sha256.trim()) &&
        typeof opts.draftClassifier === 'function') {
      try {
        const verdict = opts.draftClassifier(request);
        trustedApprovedDraft = verdict === 'approved_draft' && !!sendInput.approval_record_json;
      } catch {}
    }
    if (knownWaSend || (isOpaqueOutlookSend && !trustedApprovedDraft)) {
      const taint = checkTaint({ action: 'wa_health_send', tainted: request.tainted, source: request.source, provenance: request.provenance });
      if (!taint.allowed) return taint;
      return { allowed: false, code: 'WA_HEALTH_SEND_BLOCKED', reason: 'BLOCKED: use an independently verified saved draft with exact permission. WA Health policy and access mail cannot be sent.' };
    }

    // Josh, 10 Dec 2026: removed the hard deny on godmode / obliteratus skill names (serves none of the seven vitals).
    // The R104 lock helpers stay exported but are no longer consulted here; push-to-main and guard-edit checks are unchanged.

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
      recordProdWrite({
        logPath: opts.prodLogPath || defaultProdWriteLogPath(opts.env),
        scope: request.scope,
        actor: request.actor || 'agent',
        summary: request.summary || command || toolName,
        isMigration: action === 'db_migration' || Boolean(request.isMigration),
        migrationId: migIdRes.value || null,
        sqlSha256: sqlShaRes.value || null,
        dbTarget: dbTargetRes.value || null,
        now,
      });
    }

    // Fail-closed gate for remaining vital/sensitive actions unless explicitly authorized/receipted
    if ((strict ? STRICT_SENSITIVE_APPROVAL_ACTIONS : SENSITIVE_APPROVAL_ACTIONS).has(action)) {
      const taint = checkTaint({ action, tainted: request.tainted, source: request.source, provenance: request.provenance });
      if (!taint.allowed) return taint;
      const approvalRecord = request.approval
        ?? (request.receipt && typeof request.receipt === 'object' ? (request.receipt.approval ?? request.receipt) : null);
      const ver = verifyApproval(approvalRecord, {
        secretKey: opts.secretKey,
        joshApproverId: opts.joshApproverId,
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
      const toolInput = (request.toolInput && typeof request.toolInput === 'object')
        ? request.toolInput
        : (request.args && typeof request.args === 'object' ? request.args : {});
      let toolTarget = '';
      for (const k of ['TargetFile', 'target_file', 'file_path', 'filePath', 'target_path', 'path', 'Path']) {
        if (typeof toolInput[k] === 'string' && toolInput[k].trim()) {
          toolTarget = toolInput[k].trim();
          break;
        }
      }
      const reqTarget = typeof request.targetPath === 'string' ? request.targetPath.trim() : '';
      if (reqTarget && toolTarget && normBatchTarget(reqTarget) !== normBatchTarget(toolTarget)) {
        return {
          allowed: false,
          code: 'TIER1_BATCH_RECEIPT_INVALID',
          reason: 'BLOCKED: Tier-1 batch targetPath conflicts with outgoing tool arguments (fail-closed).',
        };
      }
      const bRes = validateTier1BatchApproval(receipt, {
        itemId: request.itemId ?? request.batchItemId ?? '',
        targetPath: reqTarget || toolTarget,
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
