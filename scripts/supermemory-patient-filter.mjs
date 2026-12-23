#!/usr/bin/env node
// Puts the shared patient filter in front of the Claude Code Supermemory plugin's automatic capture.
//
// The official plugin (supermemoryai/claude-supermemory) saves each turn from its own Stop hook, which is not a tool
// call, so the PreToolUse patient filter never sees it. This script appends a marked block to three plugin files in
// each installed copy, all loading scripts/supermemory-capture-filter.mjs:
//   hooks/lib/redact.js  every string passed to `redactSecrets` (each JSON field on the default v5 path, the whole
//                        text on the older path) has every known patient identifier masked, name or no name.
//   hooks/lib/api.js     the write functions get the whole payload: `addSession` (v5 transcript records, checked
//                        together so a name and a number in different fields or records are never missed) and
//                        `addMemory`. Any other exported write function the plugin adds later is refused, and
//                        --check reports a copy whose api.js no longer exports both as functions. The text of a recall
//                        search (`searchMemories`, `getProfile`) is masked too.
//   hooks/lib/session-scope.js  `getSkipReason`, which the plugin asks before each save and each prompt search, also
//                        skips a session that has used a work-mail or patient-lookup tool (`mailHoldReason`), or one
//                        that cannot be checked.
// If the filter cannot load, the capture text is withheld (fail closed).
//
// A plugin update replaces these files. `--ensure` re-applies a missing or outdated patch and logs what it did; it
// runs from the Claude Code SessionStart hook (run-ward-shell-hook.mjs session claude), from the 15-minute tripwire
// run and from the daily check (daily-rules-check.ps1), which alerts when the patch cannot be restored.
//
//   node scripts/supermemory-patient-filter.mjs            # --check: report, exit 1 if any copy is not fully patched
//   node scripts/supermemory-patient-filter.mjs --apply    # patch every installed copy (idempotent, keeps backups)
//   node scripts/supermemory-patient-filter.mjs --ensure   # check, re-apply where needed, check again; log changes
//   node scripts/supermemory-patient-filter.mjs --remove   # take the blocks out again (the plugin's current code stays)
//   options: --root <dir> (default ~/.claude/plugins), --filter <path> (default this repo's
//            scripts/supermemory-capture-filter.mjs), --log <file> (--ensure; default supermemory-patient-filter.log
//            in this repo, or AI_RULES_SUPERMEMORY_FILTER_LOG), --quiet (print problems only)
import { appendFileSync, existsSync, readdirSync, readFileSync, writeFileSync, copyFileSync } from 'node:fs';
import { homedir } from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
export const DEFAULT_FILTER = path.join(REPO, 'scripts', 'supermemory-capture-filter.mjs');
export const DEFAULT_LOG = process.env.AI_RULES_SUPERMEMORY_FILTER_LOG || path.join(REPO, 'supermemory-patient-filter.log');
export const VERSION = 3;
const START = `// >>> ai-rules patient filter v${VERSION} (scripts/supermemory-patient-filter.mjs) >>>`;
const ANY_START_RE = /\/\/ >>> ai-rules patient filter v(\d+)\b[^\n]*/;
const END = '// <<< ai-rules patient filter <<<';
const BACKUP_SUFFIX = '.orig-ai-rules';
const UNAVAILABLE = '[REDACTED:patient_filter_unavailable]';

const blockHead = (filterPath) => `
${START}
;(() => {
  const FILTER = ${JSON.stringify(filterPath)};
  const UNAVAILABLE = ${JSON.stringify(UNAVAILABLE)};
  let filter = null;
  try { filter = require(FILTER); } catch (_) { filter = null; }`;

// redact.js: every string the plugin redacts is masked first; a value that is not text is withheld.
function redactBlock(filterPath) {
  return `${blockHead(filterPath)}
  const ok = Boolean(filter && typeof filter.maskCaptureText === 'function');
  const base = module.exports.redactSecrets;
  const wrapped = function redactSecretsAndPatientDetails(text) {
    if (text === undefined || text === null || text === '') return base(text);
    if (typeof text !== 'string' || !ok) return UNAVAILABLE;
    let masked;
    try { masked = filter.maskCaptureText(text); } catch (_) { return UNAVAILABLE; }
    return typeof masked === 'string' ? base(masked) : UNAVAILABLE;
  };
  wrapped.aiRulesPatientFilter = ${VERSION};
  module.exports.redactSecrets = wrapped;
})();
${END}
`;
}

// session-scope.js: one more reason to skip a hook run. Nothing is sent and the plugin's place in the transcript stays.
function scopeBlock(filterPath) {
  return `${blockHead(filterPath)}
  const base = module.exports.getSkipReason;
  const wrapped = function getSkipReasonWithMailHold(input, settings) {
    const reason = base(input, settings);
    if (reason) return reason;
    // A filter that loads but has no mail check is the version before this one: the change was undone, so this does nothing.
    if (filter && typeof filter.maskSessionRaw === 'function' && filter.mailHoldReason === undefined) return null;
    try { return filter.mailHoldReason(input); } catch (_) { return 'patient-filter-unavailable'; }
  };
  wrapped.aiRulesPatientFilter = ${VERSION};
  module.exports.getSkipReason = wrapped;
})();
${END}
`;
}

// api.js: the whole payload of each write is masked before it leaves; an unknown write function is refused.
function apiBlock(filterPath) {
  return `${blockHead(filterPath)}
  const ok = Boolean(filter && typeof filter.maskCaptureText === 'function' && typeof filter.maskSessionRaw === 'function');
  const CONTENT_ARG = { addSession: 3, addMemory: 2 };
  const WRITE_RE = /^(?:add|save|create|upload|update|put|post|send|ingest|write|import|store|remember)/i;
  const exp = module.exports;
  for (const name of Object.keys(exp)) {
    const orig = exp[name];
    if (typeof orig !== 'function') continue;
    if (name === 'searchMemories' || name === 'getProfile') {
      exp[name] = function patientFilteredSearch(...args) {
        const a = args.slice();
        if (a[3] !== undefined && a[3] !== null) {
          try { a[3] = ok ? filter.maskCaptureText(a[3]) : UNAVAILABLE; } catch (_) { a[3] = UNAVAILABLE; }
        }
        return orig.apply(this, a);
      };
      exp[name].aiRulesPatientFilter = ${VERSION};
      continue;
    }
    if (!WRITE_RE.test(name)) continue;
    const idx = CONTENT_ARG[name];
    const wrapped = function patientFilteredWrite(...args) {
      if (idx === undefined) {
        return Promise.reject(new Error('ai-rules patient filter: ' + name + ' is not a known Supermemory write; nothing was sent. Update scripts/supermemory-patient-filter.mjs.'));
      }
      const a = args.slice();
      try {
        a[idx] = !ok ? UNAVAILABLE : name === 'addSession' ? filter.maskSessionRaw(a[idx]) : filter.maskCaptureText(a[idx]);
      } catch (_) { a[idx] = UNAVAILABLE; }
      if (typeof a[idx] !== 'string') a[idx] = UNAVAILABLE;
      return orig.apply(this, a);
    };
    wrapped.aiRulesPatientFilter = ${VERSION};
    exp[name] = wrapped;
  }
})();
${END}
`;
}

export function patchBlock(filterPath, kind = 'redact') {
  return kind === 'api' ? apiBlock(filterPath) : kind === 'scope' ? scopeBlock(filterPath) : redactBlock(filterPath);
}

// Installed copies: a hooks/lib/redact.js that exports redactSecrets, beside hooks/capture.js,
// somewhere under a path that mentions supermemory. Returns the redact.js paths; api.js sits beside each.
export function findTargets(root, depth = 0, out = []) {
  if (depth > 9 || !existsSync(root)) return out;
  let entries;
  try { entries = readdirSync(root, { withFileTypes: true }); } catch { return out; }
  for (const e of entries) {
    if (!e.isDirectory() || e.name === 'node_modules' || e.name === '.git') continue;
    const dir = path.join(root, e.name);
    const redact = path.join(dir, 'lib', 'redact.js');
    let isTarget = false;
    if (e.name === 'hooks' && existsSync(redact) && existsSync(path.join(dir, 'capture.js')) && /supermemory/i.test(dir)) {
      try { isTarget = /redactSecrets/.test(readFileSync(redact, 'utf8')); } catch { isTarget = false; }
    }
    if (isTarget) out.push(redact);
    else findTargets(dir, depth + 1, out);
  }
  return out;
}

export const apiFileFor = (redactFile) => path.join(path.dirname(redactFile), 'api.js');
export const scopeFileFor = (redactFile) => path.join(path.dirname(redactFile), 'session-scope.js');

// The version of the block in a file (0 when there is none).
function patchVersion(text) {
  const m = ANY_START_RE.exec(text);
  return m ? Number(m[1]) : 0;
}

export function isPatched(file) {
  return readFileSync(file, 'utf8').includes(START);
}

// The filter path written into an installed patch, or null when the file has no block.
export function patchedFilterPath(file) {
  const text = readFileSync(file, 'utf8');
  const m = ANY_START_RE.exec(text);
  if (!m) return null;
  const f = /const FILTER = ("(?:[^"\\]|\\.)*");/.exec(text.slice(m.index));
  return f ? JSON.parse(f[1]) : null;
}

function stripBlock(text) {
  const m = ANY_START_RE.exec(text);
  if (!m) return text;
  const j = text.indexOf(END, m.index);
  return text.slice(0, m.index).replace(/\s*$/, '\n') + (j < 0 ? '' : text.slice(j + END.length).replace(/^\s*/, ''));
}

function applyFile(file, block, filterPath) {
  const text = readFileSync(file, 'utf8');
  if (patchVersion(text)) {
    if (text.includes(START) && patchedFilterPath(file) === filterPath) return 'already patched';
    writeFileSync(file, stripBlock(text).replace(/\s*$/, '\n') + block);
    return 'repatched';
  }
  // Unpatched: this is the plugin's current file (perhaps after an update), so it becomes the backup.
  copyFileSync(file, file + BACKUP_SUFFIX);
  writeFileSync(file, text.replace(/\s*$/, '\n') + block);
  return 'patched';
}

// Patch redact.js and the api.js and session-scope.js beside it. Returns one status for the set.
export function apply(redactFile, filterPath = DEFAULT_FILTER) {
  const results = [applyFile(redactFile, redactBlock(filterPath), filterPath)];
  const api = apiFileFor(redactFile);
  if (existsSync(api)) results.push(applyFile(api, apiBlock(filterPath), filterPath));
  const scope = scopeFileFor(redactFile);
  if (existsSync(scope)) results.push(applyFile(scope, scopeBlock(filterPath), filterPath));
  if (results.every((r) => r === 'already patched')) return 'already patched';
  return results.includes('patched') ? 'patched' : 'repatched';
}

// Take out only the marked blocks, so the plugin's current code stays even if it changed since the backup.
export function remove(redactFile) {
  let removed = false;
  for (const file of [redactFile, apiFileFor(redactFile), scopeFileFor(redactFile)]) {
    if (!existsSync(file)) continue;
    const text = readFileSync(file, 'utf8');
    if (!patchVersion(text)) continue;
    writeFileSync(file, stripBlock(text));
    removed = true;
  }
  return removed ? 'removed' : 'not patched';
}

// Can the plugin's own Node load the ESM filter with require()? Needs require(esm) (Node 20.19+ / 22.12+).
export function filterLoads(filterPath = DEFAULT_FILTER) {
  const r = spawnSync(process.execPath, ['-e', `const f=require(${JSON.stringify(filterPath)});process.exit(typeof f.maskCaptureText==='function'&&typeof f.maskSessionRaw==='function'&&typeof f.mailHoldReason==='function'?0:3)`],
    { encoding: 'utf8', timeout: 20000 });
  return r.status === 0;
}

// Loads the patched plugin files in a fresh Node and checks they really mask (fake values only).
const PROBE_ID = 'A1234567';
function probe(redactFile) {
  const code = `
    const r = require(${JSON.stringify(redactFile)});
    const a = require(${JSON.stringify(apiFileFor(redactFile))});
    const out = r.redactSecrets('Patient: Jane Citizen, UMRN ${PROBE_ID}');
    if (r.redactSecrets.aiRulesPatientFilter !== ${VERSION}) process.exit(4);
    if (typeof out !== 'string' || out.includes('${PROBE_ID}')) process.exit(5);
    if (out.includes(${JSON.stringify(UNAVAILABLE)})) process.exit(6);
    // Both known writes must be top-level exports and wrapped; if a plugin moves them (a class or factory), the
    // patch would no longer sit in front of them, so the copy is reported rather than passed.
    for (const k of ['addSession', 'addMemory']) {
      if (typeof a[k] !== 'function') process.exit(8);
      if (a[k].aiRulesPatientFilter !== ${VERSION}) process.exit(7);
    }
    // The skip check must really hold an invented mail session, and both hooks must still ask it.
    const s = require(${JSON.stringify(scopeFileFor(redactFile))});
    if (s.getSkipReason.aiRulesPatientFilter !== ${VERSION}) process.exit(9);
    const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'mail-hold-'));
    try {
      const reason = (name) => {
        const file = path.join(dir, name + '.jsonl');
        fs.writeFileSync(file, JSON.stringify({ type: 'assistant', message: { content: [{ type: 'tool_use', id: 't', name, input: {} }] } }) + '\\n');
        return s.getSkipReason({ hook_event_name: 'Stop', transcript_path: file }, { captureHeadless: true, captureOrchestrated: true });
      };
      if (reason('mail_read') !== 'work-mail' || reason('Bash') !== null) process.exit(9);
    } finally { fs.rmSync(dir, { recursive: true, force: true }); }
    for (const hook of ['capture.js', 'recall-directive.js']) {
      const file = path.join(${JSON.stringify(path.dirname(path.dirname(redactFile)))}, hook);
      if (fs.existsSync(file) && !fs.readFileSync(file, 'utf8').includes('getSkipReason(input')) process.exit(10);
    }
    process.exit(0);`;
  return spawnSync(process.execPath, ['-e', code], { encoding: 'utf8', timeout: 20000, cwd: path.dirname(redactFile) }).status;
}

// One status for an installed copy: 'patched' when both files carry the current block, point at this filter and mask.
export function checkTarget(redactFile, filterPath = DEFAULT_FILTER) {
  const api = apiFileFor(redactFile);
  if (!existsSync(api)) return 'NO API FILE';
  const scope = scopeFileFor(redactFile);
  if (!existsSync(scope)) return 'NO SESSION CHECK FILE';
  let redactText, apiText, scopeText;
  try { redactText = readFileSync(redactFile, 'utf8'); apiText = readFileSync(api, 'utf8'); scopeText = readFileSync(scope, 'utf8'); } catch { return 'UNREADABLE'; }
  const rv = patchVersion(redactText);
  const av = patchVersion(apiText);
  const sv = patchVersion(scopeText);
  if (!rv && !av && !sv) return 'NOT PATCHED';
  if (!rv) return 'REDACT NOT PATCHED';
  if (!av) return 'API NOT PATCHED';
  if ((rv !== VERSION) || (av !== VERSION) || (sv && sv !== VERSION)) return 'OUTDATED PATCH';
  if (!sv) return 'SESSION CHECK NOT PATCHED';
  if (patchedFilterPath(redactFile) !== filterPath || patchedFilterPath(api) !== filterPath || patchedFilterPath(scope) !== filterPath) return 'STALE FILTER PATH';
  const status = probe(redactFile);
  if (status === 0) return 'patched';
  if (status === 8) return 'API WRITES NOT FOUND';
  if (status === 9) return 'SESSION CHECK FAILS';
  if (status === 10) return 'SESSION CHECK NOT ASKED';
  return status === 6 ? 'FILTER FAILS' : 'PROBE FAILED';
}

function logLine(logFile, line) {
  if (!logFile) return;
  try { appendFileSync(logFile, `${new Date().toISOString()} ${line}\n`); } catch { /* logging never stops the repair */ }
}

/**
 * Check every installed copy, re-apply where the patch is missing, outdated or stale, then check again.
 * Returns { ok, results: [{ file, before, after }] }. Repairs and failures are appended to `log`.
 */
export function ensure({ root = path.join(homedir(), '.claude', 'plugins'), filterPath = DEFAULT_FILTER, log = DEFAULT_LOG } = {}) {
  const results = [];
  for (const t of findTargets(root)) {
    const before = checkTarget(t, filterPath);
    let after = before;
    if (before !== 'patched') {
      try {
        apply(t, filterPath);
        after = checkTarget(t, filterPath);
      } catch (err) {
        after = `APPLY FAILED (${err?.code || 'error'})`;
      }
      logLine(log, `${after === 'patched' ? 'restored' : 'NOT RESTORED'} ${t} (was ${before}, now ${after})`);
    }
    results.push({ file: t, before, after });
  }
  return { ok: results.every((r) => r.after === 'patched'), results };
}

function main(argv) {
  const arg = (name) => { const i = argv.indexOf(name); return i >= 0 ? argv[i + 1] : undefined; };
  const quiet = argv.includes('--quiet');
  const mode = argv.includes('--apply') ? 'apply' : argv.includes('--remove') ? 'remove' : argv.includes('--ensure') ? 'ensure' : 'check';
  const root = arg('--root') || path.join(homedir(), '.claude', 'plugins');
  const filterPath = path.resolve(arg('--filter') || DEFAULT_FILTER);
  if (mode === 'ensure') {
    const { ok, results } = ensure({ root, filterPath, log: arg('--log') ? path.resolve(arg('--log')) : DEFAULT_LOG });
    if (!results.length && !quiet) console.log(`No Supermemory plugin copies found under ${root}.`);
    for (const r of results) {
      if (!quiet || r.after !== 'patched') console.log(`${(r.before === r.after ? r.after : `${r.after} (was ${r.before})`).padEnd(18)} ${r.file}`);
    }
    return ok ? 0 : 1;
  }
  const targets = findTargets(root);
  if (!targets.length) { if (!quiet) console.log(`No Supermemory plugin copies found under ${root}.`); return 0; }
  const loads = filterLoads(filterPath);
  let bad = 0;
  for (const t of targets) {
    let status;
    if (mode === 'apply') status = apply(t, filterPath);
    else if (mode === 'remove') status = remove(t);
    else {
      status = checkTarget(t, filterPath);
      if (status !== 'patched') bad++;
    }
    if (!quiet || (mode === 'check' && status !== 'patched')) console.log(`${status.padEnd(18)} ${t}`);
  }
  if (mode !== 'remove' && !loads) {
    console.log(`Filter cannot be loaded by this Node (${process.version}); captures will be withheld until Node supports require(esm).`);
    bad++;
  }
  return mode === 'check' && bad ? 1 : 0;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  process.exitCode = main(process.argv.slice(2));
}
