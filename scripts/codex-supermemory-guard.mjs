#!/usr/bin/env node
// Puts the shared patient filter in front of the Codex Supermemory plugin's automatic saving and recall (JOSA-1755).
//
// The plugin (codex-supermemory) runs flush.js after each turn and recall.js on each prompt, as hooks and not as tool
// calls, so the tool-call patient filter never sees them. Both send everything with the global `fetch`. This script adds
// a marked block near the top of each installed file; the block loads this module, which wraps `fetch` before any of the
// plugin's own code runs:
//   - a request body that holds a likely patient (a UMRN/MRN beside a name), or a government ID number, is refused, and
//     so is a session that used the Health WA mail or patient tools. The plugin keeps its place in the transcript when a
//     save fails, so the rest of that session is not saved either;
//   - a hospital number is refused even with no name in the same save. Each turn is added to one session, so the name may
//     already be there from an earlier turn;
//   - text is checked as written, with invisible characters taken out, and with nested JSON opened up;
//   - passwords, keys, card and bank numbers are masked by scripts/supermemory-capture-filter.mjs, as for Claude Code;
//   - a body this module cannot read is refused, and so is a save that is not the transcript itself (the plugin's
//     "legacy" format leaves out the tool calls). Signing in (a form with only OAuth fields) passes;
//   - if the filter cannot load, or fails its self-test, the hook stops before the plugin's code runs.
//
// Saving has its own switch: flush.js is only kept guarded while the file `guard-on` is beside it (`--on` writes it,
// `--off` removes it). Without it, any flush.js that could send is replaced with one that does nothing.
//
// The plugin's installer copies its own files over these. They are left read-only, so that copy fails instead of putting an
// unfiltered file in place. If they are replaced some other way, `--ensure` puts the block back on a build it knows
// (KNOWN_BUILDS) and replaces any other file with one that does nothing. It runs before every Codex tool call and at every
// session start (run-ward-shell-hook.mjs), and in the hourly tripwire run (daily-rules-check.ps1).
// Left over: someone deletes this folder and installs again, and a chat then ends a turn with no tool call in between.
//
//   node scripts/codex-supermemory-guard.mjs            # --check: report; exit 1 if a file could send unfiltered text
//   node scripts/codex-supermemory-guard.mjs --ensure   # put missing blocks back, or switch the file off
//   node scripts/codex-supermemory-guard.mjs --on <original flush.js>   # install that copy as flush.js, with the block
//   node scripts/codex-supermemory-guard.mjs --off      # flush.js does nothing (the one-step undo for --on)
//   options: --root <dir> (default ~/.codex/supermemory), --quiet (print problems only)
import { createHash } from 'node:crypto';
import { chmodSync, existsSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { CORE_FILTER_TIER, CORE_REASONS, checkObjectPatientData, loadPatientSpec } from '../patient-filter.mjs';
import { maskCaptureText, maskCaptureValue, maskSessionRaw } from './supermemory-capture-filter.mjs';

export const VERSION = 2;
export const FILES = ['flush.js', 'recall.js', 'session-start.js'];
const SELF = fileURLToPath(import.meta.url);
const DEFAULT_ROOT = path.join(homedir(), '.codex', 'supermemory');

// --- Runtime: loaded by the block inside the plugin's files ---------------------------------------------------------
const MASKABLE = new Set([CORE_REASONS.secret, CORE_REASONS.card, CORE_REASONS.bank]);
// Wider than isPatientLookupTool in shared-guard-adapter.mjs: any tool with "patient" in its name counts.
const PATIENT_TOOL_RE = /outlook|patient|health[_-]?wa|wa[_-]?health/i;
// The same tools reached from inside another call, such as a code cell that calls tools.mcp__outlook_local__search.
const PATIENT_TOOL_INSIDE_RE = /mcp__[\w-]*(?:outlook|patient|health[_-]?wa)|outlook[_-]local|patients?[_-]?(?:look[_-]?up|search|records?|details|find)/i;
const TOOL_CALL_RE = /(?:^|_)(?:call|use)(?:_|$)|tool/i;
const OAUTH_FIELDS = new Set(['grant_type', 'client_id', 'client_secret', 'resource', 'refresh_token', 'code', 'code_verifier', 'redirect_uri', 'device_code', 'scope']);

// Characters nobody sees. The server may drop them, which would join up text that looked harmless here.
const INVISIBLE_RE = /[\x00-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F\xAD\u034F\u061C\u115F\u1160\u17B4\u17B5\u180B-\u180F\u200B-\u200F\u202A-\u202E\u2060-\u206F\u3164\uFE00-\uFE0F\uFEFF\uFFA0\uFFF0-\uFFFF]/g;
// A hospital number by itself: a UMRN (capital letter and seven digits), or any number labelled as one.
const UMRN_RE = /(?<![\w-])[A-Z]\d{7}(?![\w-])/;
const LABELLED_NUMBER_RE = /(?<![A-Za-z])(?:u?mrn|urn)s?(?:[\s:=#"',|*_[(-]|no\b|num\b|number|value|is\b|\.)*[A-Za-z]?(?:[ -]?\d){6,9}(?![\dA-Za-z])/i;

const visible = (text) => text.replace(INVISIBLE_RE, '').normalize('NFKC');
// The text as it reads once JSON held inside JSON, to any depth, is opened.
const opened = (text) => visible(text
  .replace(/\\+u([0-9a-fA-F]{4})/g, (_, hex) => String.fromCharCode(parseInt(hex, 16)))
  .replace(/\\+[nrtbf]/g, ' ')
  .replace(/\\+(["'/])/g, '$1'));

// A copy with `change` applied to every string and key. Adds each key and each "key: value" to the lists.
function mapped(value, change, texts, keys, depth = 0, label = '') {
  if (depth > 60) throw new Error('too deep');
  if (typeof value === 'string') { const text = change(value); texts.push(text); return text; }
  if (value === null || typeof value !== 'object') { if (value !== undefined) texts.push(String(value)); return value; }
  if (value instanceof Map || value instanceof Set) return mapped([...value], change, texts, keys, depth + 1, label);
  if (Array.isArray(value)) {
    return value.map((item) => {
      const next = mapped(item, change, texts, keys, depth + 1, label);
      if (label && (next === null || typeof next !== 'object')) texts.push(`${label}: ${next}`); // a list keeps its field's name
      return next;
    });
  }
  const out = {};
  for (const [key, item] of Object.entries(value)) {
    let name = change(key);
    keys.add(name);
    texts.push(name);
    const next = mapped(item, change, texts, keys, depth + 1, name);
    if (next === null || typeof next !== 'object') texts.push(`${name}: ${next}`);
    while (Object.hasOwn(out, name)) name += ' '; // two keys that read the same once cleaned are both kept
    out[name] = next;
  }
  return out;
}

const refused = (why) => new TypeError(`Supermemory guard: not sent (${why})`);

/** True when a transcript record is a call to a Health WA mail or patient tool. */
function usesPatientTool(value, depth = 0) {
  if (!value || typeof value !== 'object') return false;
  if (depth > 32) return true;
  if (Array.isArray(value)) return value.some((v) => usesPatientTool(v, depth + 1));
  if (typeof value.type === 'string' && TOOL_CALL_RE.test(value.type)) {
    const names = [value.name, value.tool, value.tool_name, value.server, value.namespace, value.invocation?.server, value.invocation?.tool];
    if (names.some((n) => typeof n === 'string' && PATIENT_TOOL_RE.test(n))) return true;
    if ([value.arguments, value.input, value.code].some((v) => v && PATIENT_TOOL_INSIDE_RE.test(typeof v === 'string' ? v : JSON.stringify(v)))) return true;
  }
  return Object.values(value).some((v) => usesPatientTool(v, depth + 1));
}

// Every string in the body that is itself JSON, or JSON lines, is opened, so records are checked field by field.
function parsedRecords(text) {
  const out = [];
  for (const piece of [text, ...text.split('\n')]) {
    if (!/^\s*[[{]/.test(piece)) continue;
    try { out.push(JSON.parse(piece)); } catch { /* not JSON on its own */ }
  }
  return out;
}
// The plugin's older "legacy" format sends plain text with the tool calls left out, so a session that read patient mail
// would look ordinary. Only the transcript itself, one JSON record a line, can be checked.
function isTranscript(text) {
  return text.split('\n').filter((l) => l.trim()).every((l) => {
    try { const r = JSON.parse(l); return Boolean(r) && typeof r === 'object' && !Array.isArray(r); } catch { return false; }
  });
}
/** What the filter finds, read three ways: as written, cleaned, and with nested JSON opened. */
function findings(value, spec) {
  const reasons = new Set();
  const seen = new Set();
  const check = (v) => checkObjectPatientData(v, { tier: CORE_FILTER_TIER, spec }).reasons.forEach((r) => reasons.add(r));
  for (const change of [(text) => text, visible, opened]) {
    const texts = [];
    const keys = new Set();
    const view = mapped(value, change, texts, keys);
    const same = JSON.stringify(texts);
    if (seen.has(same)) continue;
    seen.add(same);
    check(view);
    for (const key of keys) check(key);
    if (texts.some((text) => UMRN_RE.test(text) || LABELLED_NUMBER_RE.test(text))) reasons.add('hospital_number');
  }
  return [...reasons];
}
const mustRefuse = (value, spec) => findings(value, spec).some((r) => !MASKABLE.has(r));

/** The body to send in place of `text`. Throws when it must not be sent at all. */
export function guardJsonBody(text, spec = loadPatientSpec()) {
  let body;
  try { body = JSON.parse(text); } catch { throw refused('unreadable body'); }
  if (!body || typeof body !== 'object' || Array.isArray(body)) throw refused('unknown body');
  if (body.content !== undefined && (typeof body.content !== 'string' || !isTranscript(body.content))) throw refused('not a transcript');
  const records = typeof body.content === 'string' ? parsedRecords(body.content) : [];
  if (mustRefuse(body, spec) || records.some((r) => mustRefuse(r, spec))) throw refused('patient filter');
  if (usesPatientTool(records)) throw refused('this session used patient mail or records');
  const opened = typeof body.content === 'string' ? { ...body, content: maskSessionRaw(body.content) } : body;
  const masked = maskCaptureValue(opened);
  if (!masked || typeof masked !== 'object') throw refused('patient filter');
  // Anything masking could not reach, such as a password deep inside nested JSON.
  if (findings(masked, spec).length) throw refused('patient filter');
  return JSON.stringify(masked);
}

/** Throws when the address itself carries text that must not be sent, such as a search put in ?q=. */
function guardUrl(url, spec) {
  let text = String(url).replace(/\+/g, ' ');
  try { text = decodeURIComponent(text); } catch { throw refused('unreadable address'); }
  if (findings({ url: text }, spec).length) throw refused('patient filter');
}

function isSignIn(body) {
  const fields = [...new URLSearchParams(body).keys()];
  return fields.includes('grant_type') && fields.every((f) => OAUTH_FIELDS.has(f));
}

export function guardedFetch(send, spec) {
  return async function supermemoryGuardedFetch(input, init) {
    const request = typeof Request !== 'undefined' && input instanceof Request ? input : null;
    const method = String(init?.method ?? request?.method ?? 'GET').toUpperCase();
    guardUrl(request?.url ?? input, spec);
    const body = init?.body;
    if (body === undefined || body === null) {
      if (request?.body) throw refused('unknown body');
      return send(input, init);
    }
    if (method === 'GET' || method === 'HEAD') throw refused('unknown body');
    if (body instanceof URLSearchParams) {
      if (!isSignIn(body)) throw refused('unknown form');
      return send(input, init);
    }
    if (typeof body !== 'string') throw refused('unknown body');
    return send(input, { ...init, body: guardJsonBody(body, spec) });
  };
}

/** '' when the filter works; else what is wrong. Made-up values, put together here so no file holds a whole one. */
export function selfTest(spec = loadPatientSpec()) {
  try {
    if (!spec || spec.degraded !== false) return 'the patient filter patterns are missing or invalid';
    const number = ['A', '12', '34', '567'].join('');
    const card = ['2', '123', '45670', '1'].join('');
    const secret = ['Zebra', 'Quartz', '8841'].join('-');
    const record = (text) => JSON.stringify({ content: `${JSON.stringify({ type: 'message', text })}\n`, id: 'self-test' });
    for (const text of [`Patient: Jane Citizen, UMRN ${number}`, JSON.stringify({ medicareNumber: card }),
      JSON.stringify({ a: JSON.stringify({ b: JSON.stringify({ medicareNumber: card }) }) }), `The number is ${number}.`]) {
      let sent = true;
      try { guardJsonBody(record(text), spec); } catch { sent = false; }
      if (sent) return 'the patient filter let a made-up patient or Medicare number through';
    }
    if (guardJsonBody(record(`password: ${secret}`), spec).includes(secret)) return 'the filter let a made-up password through';
    if (maskCaptureText(`password: ${secret}`).includes(secret)) return 'the filter let a made-up password through';
    const plain = record('The clinic roster is printed on blue paper every second Tuesday.');
    if (guardJsonBody(plain, spec) !== plain) return 'the filter changed an ordinary sentence';
    return '';
  } catch {
    return 'the patient filter could not be used';
  }
}

/** Called by the block. True only when every later `fetch` in this process goes through the filter. */
export function install(target = globalThis) {
  const spec = loadPatientSpec();
  if (selfTest(spec) || typeof target.fetch !== 'function') return false;
  const guarded = guardedFetch(target.fetch.bind(target), spec);
  Object.defineProperty(target, 'fetch', { value: guarded, writable: false, configurable: false, enumerable: true });
  return target.fetch === guarded;
}

// --- Installer --------------------------------------------------------------------------------------------------------
const START = '/* >>> ai-rules memory guard';
const END = '/* <<< ai-rules memory guard <<< */';
const OFF_MARK = '// ai-rules memory guard: off';
const OFF = `${OFF_MARK}. Automatic Codex memory is off (scripts/codex-supermemory-guard.mjs in ai-rules).\nprocess.exit(0);\n`;

export const block = (guard = SELF) => `${START} v${VERSION} >>> */
{
  let guarded = false;
  try { guarded = require(${JSON.stringify(guard)}).install() === true; } catch { guarded = false; }
  if (!guarded) process.exit(0);
}
${END}
`;

function strip(text) {
  const from = text.indexOf(START);
  if (from < 0) return text;
  const to = text.indexOf(END, from);
  if (to < 0) throw new Error('damaged block');
  return text.slice(0, from) + text.slice(to + END.length).replace(/^\r?\n/, '');
}

// Right after the shebang and "use strict" lines, before any plugin code.
export function withBlock(text, guard = SELF) {
  const plain = strip(text);
  const head = /^(?:#![^\n]*\n)?(?:\s*["']use strict["'];?[^\S\n]*\r?\n)?/.exec(plain)[0];
  return head + block(guard) + plain.slice(head.length);
}

// A file that does nothing at all: only comments and one process.exit(0).
const isOff = (text) => /^process\.exit\(0\);?$/.test(text.replace(/^\s*\/\/[^\n]*$/gm, '').trim());

// The plugin builds this guard was read and tested against (codex-supermemory 1.2.1), by SHA-256 of the published file.
// They send only with the global fetch. An unknown build may have another way out, so it is switched off, not trusted.
// To support a new build: read how it sends, run the tests against it, then add its three hashes here in a reviewed PR.
export const KNOWN_BUILDS = new Set([
  '19f1df32a2b5bb17edf80790eeb59fff40103d36190815f07abbba7823c0a521', // flush.js
  '1be1ca17eea67f2cdead3f76b15833e6fd5358dccb3d04cd399ac715083f604e', // recall.js
  '8f2364aaa78ef99b2f61ff6359de8ce5558f6a0451cb2dca6e30f348bbbb29fe', // session-start.js
]);
export const buildHash = (text) => createHash('sha256').update(text, 'utf8').digest('hex');

// Read-only, so that the plugin's own installer cannot copy an unfiltered file over it.
const readOnly = (file, on) => { try { chmodSync(file, on ? 0o444 : 0o644); } catch { /* not there yet, or not ours to change */ } };
function write(file, text) {
  readOnly(file, false);
  try {
    const temp = `${file}.guard-${process.pid}`;
    writeFileSync(temp, text);
    renameSync(temp, file);
  } catch {
    writeFileSync(file, text);
  }
  readOnly(file, true);
}

const switchFile = (root) => path.join(root, 'guard-on');
const savingOn = (root) => existsSync(switchFile(root));

export function status(file, guard = SELF, known = KNOWN_BUILDS) {
  if (!existsSync(file)) return 'absent';
  const text = readFileSync(file, 'utf8');
  if (isOff(text)) return 'off';
  let current = false;
  try { current = text === withBlock(text, guard); } catch { /* damaged */ }
  if (!current) return 'NOT GUARDED';
  if (!known.has(buildHash(strip(text)))) return 'UNKNOWN PLUGIN';
  return path.basename(file) === 'flush.js' && !savingOn(path.dirname(file)) ? 'SHOULD BE OFF' : 'guarded';
}
const SAFE = new Set(['absent', 'off', 'guarded']);

/** Leaves every file guarded, off or absent. A file that is switched off is kept beside it as <name>.unguarded if possible. */
export function ensure({ root = DEFAULT_ROOT, guard = SELF, known = KNOWN_BUILDS } = {}) {
  return FILES.map((name) => {
    const file = path.join(root, name);
    let before = 'UNREADABLE';
    try {
      before = status(file, guard, known);
      if (SAFE.has(before)) {
        if (before !== 'absent') readOnly(file, true);
        return { file, before, after: before };
      }
      const text = readFileSync(file, 'utf8');
      let next = OFF;
      const wanted = name !== 'flush.js' || savingOn(root);
      try { if (wanted && known.has(buildHash(strip(text)))) next = withBlock(text, guard); } catch { /* damaged: switch it off */ }
      // Switching off matters more than keeping the copy.
      if (next === OFF) try { write(`${file}.unguarded`, text); } catch { /* no copy kept */ }
      write(file, next);
      return { file, before, after: status(file, guard, known) };
    } catch {
      return { file, before, after: 'COULD NOT FIX' };
    }
  });
}
export const isSafe = (results) => results.every((r) => SAFE.has(r.after));
/** True when this run switched off a file that was not off before, such as a new plugin build or a fresh install. */
export const switchedOff = (results) => results.some((r) => r.after === 'off' && r.before !== 'off');

export function turnOn(original, { root = DEFAULT_ROOT, guard = SELF, known = KNOWN_BUILDS } = {}) {
  const problem = selfTest();
  if (problem) throw new Error(problem);
  const text = strip(readFileSync(original, 'utf8'));
  if (isOff(text)) throw new Error('that copy does nothing; give the original flush.js');
  if (!known.has(buildHash(text))) throw new Error('that copy is not a plugin build this guard knows');
  write(path.join(root, 'flush.js'), withBlock(text, guard));
  writeFileSync(switchFile(root), 'Automatic Codex memory is on, behind the patient filter. Written by codex-supermemory-guard.mjs --on.\n');
}
export function turnOff({ root = DEFAULT_ROOT } = {}) {
  write(path.join(root, 'flush.js'), OFF);
  rmSync(switchFile(root), { force: true });
}

function main(argv) {
  const arg = (name) => { const i = argv.indexOf(name); return i >= 0 ? argv[i + 1] : undefined; };
  const root = path.resolve(arg('--root') ?? DEFAULT_ROOT);
  const quiet = argv.includes('--quiet');
  if (argv.includes('--on')) turnOn(path.resolve(arg('--on') ?? ''), { root });
  if (argv.includes('--off')) turnOff({ root });
  const results = argv.includes('--ensure') ? ensure({ root })
    : FILES.map((name) => { const file = path.join(root, name); const s = status(file); return { file, before: s, after: s }; });
  for (const r of results) {
    if (!quiet || !SAFE.has(r.after)) console.log(`${(r.before === r.after ? r.after : `${r.after} (was ${r.before})`).padEnd(18)} ${r.file}`);
  }
  // A failing filter is safe (the hooks stop), but memory is then silently off, so it is reported.
  const problem = results.some((r) => r.after === 'guarded') ? selfTest() : '';
  if (problem) console.log(`Automatic Codex memory is stopped: ${problem}.`);
  return isSafe(results) && !problem ? 0 : 1;
}

if (process.argv[1] && path.resolve(process.argv[1]) === SELF) {
  try { process.exitCode = main(process.argv.slice(2)); } catch (error) { console.error(error.message); process.exitCode = 1; }
}
