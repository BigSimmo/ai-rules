#!/usr/bin/env node
// Puts the shared patient filter in front of the Claude Code Supermemory plugin's automatic capture.
//
// The official plugin (supermemoryai/claude-supermemory) saves each turn from its own Stop hook, which
// is not a tool call, so the PreToolUse patient filter never sees it. Every capture passes through the
// plugin's hooks/lib/redact.js `redactSecrets`, so this script appends a small block there that runs the
// text through patient-filter.mjs first: a hospital number next to a likely name is masked. If the
// filter cannot load, the capture text is withheld (fail closed).
//
// A plugin update replaces redact.js, so run --check from the daily check and --apply again after updates.
//
//   node scripts/supermemory-patient-filter.mjs            # --check: report, exit 1 if any copy is unpatched
//   node scripts/supermemory-patient-filter.mjs --apply    # patch every installed copy (idempotent, keeps a backup)
//   node scripts/supermemory-patient-filter.mjs --remove   # take the block out again (the plugin's current code stays)
//   options: --root <dir> (default ~/.claude/plugins), --filter <path> (default this repo's patient-filter.mjs)
import { existsSync, readdirSync, readFileSync, statSync, writeFileSync, copyFileSync } from 'node:fs';
import { homedir } from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const START = '// >>> ai-rules patient filter v1 (scripts/supermemory-patient-filter.mjs) >>>';
const END = '// <<< ai-rules patient filter <<<';
const BACKUP_SUFFIX = '.orig-ai-rules';

export function patchBlock(filterPath) {
  return `
${START}
;(() => {
  const FILTER = ${JSON.stringify(filterPath)};
  const UNAVAILABLE = '[REDACTED:patient_filter_unavailable]';
  const base = module.exports.redactSecrets;
  let filter = null;
  try { filter = require(FILTER); } catch (_) { filter = null; }
  module.exports.redactSecrets = function redactSecretsAndPatientDetails(text) {
    if (typeof text !== 'string' || !text) return base(text);
    if (!filter || typeof filter.redactObjectPatientData !== 'function') return UNAVAILABLE;
    let masked;
    try {
      const result = filter.redactObjectPatientData(text);
      masked = result.blocked ? (filter.PATIENT_MASK || '[patient details removed]') : result.value;
    } catch (_) {
      return UNAVAILABLE;
    }
    return base(typeof masked === 'string' ? masked : UNAVAILABLE);
  };
})();
${END}
`;
}

// Installed copies: a hooks/lib/redact.js that exports redactSecrets, beside hooks/capture.js,
// somewhere under a path that mentions supermemory.
export function findTargets(root, depth = 0, out = []) {
  if (depth > 9 || !existsSync(root)) return out;
  let entries;
  try { entries = readdirSync(root, { withFileTypes: true }); } catch { return out; }
  for (const e of entries) {
    if (!e.isDirectory() || e.name === 'node_modules' || e.name === '.git') continue;
    const dir = path.join(root, e.name);
    const redact = path.join(dir, 'lib', 'redact.js');
    if (e.name === 'hooks' && existsSync(redact) && existsSync(path.join(dir, 'capture.js'))
        && /supermemory/i.test(dir) && /redactSecrets/.test(readFileSync(redact, 'utf8'))) {
      out.push(redact);
    } else {
      findTargets(dir, depth + 1, out);
    }
  }
  return out;
}

export function isPatched(file) {
  return readFileSync(file, 'utf8').includes(START);
}

// The filter path written into an installed patch, or null when the file is not patched.
export function patchedFilterPath(file) {
  const text = readFileSync(file, 'utf8');
  const i = text.indexOf(START);
  if (i < 0) return null;
  const m = /const FILTER = ("(?:[^"\\]|\\.)*");/.exec(text.slice(i));
  return m ? JSON.parse(m[1]) : null;
}

function stripBlock(text) {
  const i = text.indexOf(START);
  if (i < 0) return text;
  const j = text.indexOf(END, i);
  return text.slice(0, i).replace(/\s*$/, '\n') + (j < 0 ? '' : text.slice(j + END.length).replace(/^\s*/, ''));
}

export function apply(file, filterPath) {
  const text = readFileSync(file, 'utf8');
  if (text.includes(START)) {
    if (patchedFilterPath(file) === filterPath) return 'already patched';
    writeFileSync(file, stripBlock(text).replace(/\s*$/, '\n') + patchBlock(filterPath));
    return 'repatched';
  }
  // Unpatched: this is the plugin's current file (perhaps after an update), so it becomes the backup.
  copyFileSync(file, file + BACKUP_SUFFIX);
  writeFileSync(file, text.replace(/\s*$/, '\n') + patchBlock(filterPath));
  return 'patched';
}

// Take out only the marked block, so the plugin's current code stays even if it changed since the backup.
export function remove(file) {
  const text = readFileSync(file, 'utf8');
  if (!text.includes(START)) return 'not patched';
  writeFileSync(file, stripBlock(text));
  return 'removed';
}

// Can the plugin's own Node load the ESM filter with require()? Needs require(esm) (Node 20.19+ / 22.12+).
export function filterLoads(filterPath) {
  const r = spawnSync(process.execPath, ['-e', `const f=require(${JSON.stringify(filterPath)});process.exit(typeof f.redactObjectPatientData==='function'?0:3)`],
    { encoding: 'utf8', timeout: 20000 });
  return r.status === 0;
}

function main(argv) {
  const arg = (name) => { const i = argv.indexOf(name); return i >= 0 ? argv[i + 1] : undefined; };
  const mode = argv.includes('--apply') ? 'apply' : argv.includes('--remove') ? 'remove' : 'check';
  const root = arg('--root') || path.join(homedir(), '.claude', 'plugins');
  const filterPath = path.resolve(arg('--filter') || path.join(REPO, 'patient-filter.mjs'));
  const targets = findTargets(root);
  if (!targets.length) { console.log(`No Supermemory plugin copies found under ${root}.`); return 0; }
  const loads = filterLoads(filterPath);
  let bad = 0;
  for (const t of targets) {
    let status;
    if (mode === 'apply') status = apply(t, filterPath);
    else if (mode === 'remove') status = remove(t);
    else {
      const embedded = patchedFilterPath(t);
      if (!embedded) { status = 'NOT PATCHED'; bad++; }
      else if (embedded !== filterPath) { status = 'STALE FILTER PATH'; bad++; }
      else if (!filterLoads(embedded)) { status = 'FILTER FAILS'; bad++; }
      else status = 'patched';
    }
    console.log(`${status.padEnd(18)} ${t}`);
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
