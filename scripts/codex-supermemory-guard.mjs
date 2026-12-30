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
//   - text with a Health WA mail address in it is refused;
//   - a leftover Cursor or OpenCode setting no longer decides which space a save goes to (it sent Codex notes to another
//     agent's space). Recall still reads those spaces;
//   - passwords, keys, card and bank numbers are masked by scripts/supermemory-capture-filter.mjs, as for Claude Code;
//   - the plugin leaves turns marked <private> out of what it sends, so the whole transcript on disk is also searched for
//     patient tools before a save;
//   - a helper chat (spawn_agent) has its own transcript, and its answer comes back without the tool calls. So the main
//     chat and all its helpers are searched together, and nothing is saved when one of them cannot be found or read;
//   - a body this module cannot read is refused, and so is a save that is not the transcript itself (the plugin's
//     "legacy" format leaves out the tool calls);
//   - only https://api.supermemory.ai is reached, redirects are refused, and headers are checked too. Signing in passes
//     (a form of OAuth fields, sent to its /api/auth/ paths);
//   - if the filter cannot load, or fails its self-test, the hook stops before the plugin's code runs.
//
// Saving has its own switch: flush.js is only kept guarded while the file `guard-on` is beside it (`--on` writes it,
// `--off` removes it). Without it, any flush.js that could send is replaced with one that does nothing.
//
// The plugin's installer copies its own files over these. They are left read-only, so that copy fails instead of putting an
// unfiltered file in place. If they are replaced some other way, `--ensure` puts the block back on a build it knows
// (KNOWN_BUILDS) and replaces any other file with one that does nothing. It runs before every Codex tool call and at every
// session start (run-ward-shell-hook.mjs), and in the hourly tripwire run (daily-rules-check.ps1).
//
// Codex may run a replaced flush.js before any repair, or the repair may fail. So ~/.codex/supermemory.json is given a
// dead baseUrl, which the plugin's installer keeps: an unguarded copy has nowhere to send. Only the block inside a guarded
// file sets the real address, in that process. mcp-proxy.js and status.js (builds in ADDRESS_BUILDS) get the address and
// nothing else; memory tool calls have their own filter. `npx codex-supermemory login` or `status` needs
// SUPERMEMORY_API_URL=https://api.supermemory.ai set for that one command. Setting it for the whole user beats the dead
// address, so it is reported as unsafe.
// A supermemory.json the plugin cannot parse (a byte-order mark, say) is copied to supermemory.json.unreadable and rewritten.
// Left over: that variable set where Codex runs, or supermemory.json deleted or edited, and then a replaced flush.js.
//
//   node scripts/codex-supermemory-guard.mjs            # --check: report; exit 1 if a file could send unfiltered text
//   node scripts/codex-supermemory-guard.mjs --ensure   # put missing blocks back, or switch the file off
//   node scripts/codex-supermemory-guard.mjs --on <original flush.js>   # install that copy as flush.js, with the block
//   node scripts/codex-supermemory-guard.mjs --off      # flush.js does nothing (the one-step undo for --on)
//   node scripts/codex-supermemory-guard.mjs --undo-address   # full undo: take the dead baseUrl out again. Only once the
//                       # three hook files are off or absent (--force skips that). --ensure puts it back, so remove the guard too.
//   options: --root <dir> (default ~/.codex/supermemory), --quiet (print problems only)
import { createHash } from 'node:crypto';
import fs, { chmodSync, existsSync, readFileSync, realpathSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import zlib from 'node:zlib';
import { isFilterEnabled } from '../shared-safety/filter-switches.mjs';
import { CORE_FILTER_TIER, CORE_REASONS, checkObjectPatientData, coreFilterStrict, loadPatientSpec } from '../patient-filter.mjs';
import { maskCaptureText, maskCaptureValue, maskSessionRaw } from './supermemory-capture-filter.mjs';

export const VERSION = 3;
export const API_URL = 'https://api.supermemory.ai';
export const DEAD_URL = 'http://127.0.0.1:9';
export const FILES = ['flush.js', 'recall.js', 'session-start.js'];
const SELF = fileURLToPath(import.meta.url);
const DEFAULT_ROOT = path.join(homedir(), '.codex', 'supermemory');

// --- Runtime: loaded by the block inside the plugin's files ---------------------------------------------------------
const MASKABLE = new Set([CORE_REASONS.secret, CORE_REASONS.card, CORE_REASONS.bank]);
// Real WA Health mail content and patient-lookup tools, the work calendar and the letters search (Josh, 26 Dec 2026).
// Metadata tools such as shifts/tasks/folders/stores and non-mail search_everywhere calls are allowed.
const PATIENT_TOOL_RE = /(?:documents_search|outlook_(?:calendar|event|read|list|search|smart_search|thread|inbox_all|needs_me|brief|deep_retrieve|draft|draft_update|drafts_list|attachment_text|archive_search|archive_scan|save|save_attachments(?:_to_library)?)|(?:^|[^a-z])mail_(?:search|read|thread|attachments|brief|calendar|triage|inbox_sweep|outlook_[a-z0-9_]+)|patient(?:[-_]?(?:look[-_]?up|search|records?|details|find|mail)|Lookup)|outlook[-_]local|josh[-_ ]?mail|health[-_]?wa|wa[-_]?health)/i;
const OUTLOOK_METADATA_TOOL_RE = /^(?:(?:mcp_+)?(?:outlook[_-]local|josh[_-]mail)[_-]+)?(?:mail_)?(?:outlook_(?:stores|archive_stats|folders|shifts|tasks|task|task_done|categorise|flag|mark|move|create_folder|undo_last|archive_organise|archive_sync)|mail_(?:notifications|status|rule_(?:list|toggle|test|create|update|delete|run)|setting_quick_change|action|control))$/i;
// The same tools reached from inside another call, such as a code cell that calls tools.mcp__outlook_local__search.
const PATIENT_TOOL_INSIDE_RE = /mcp__[\w-]*(?:outlook|patient|health[_-]?wa|josh[_-]?mail)|(?:^|[^a-z])mail_(?:search|read|thread|attachments|brief|triage|inbox_sweep|outlook_[a-z0-9_]+)|outlook[_-]local|patients?[_-]?(?:look[_-]?up|search|records?|details|find)/i;
// The calendar and letters tools count inside another call only when they are called (tools.name, tools["name"]) or named as
// the tool to run ("name": "..."). Code or a patch that only mentions them does not.
const CALENDAR_OR_LETTERS = '[\\w-]*(?:documents_search|mail_calendar|outlook_(?:calendar|event))';
const CALENDAR_OR_LETTERS_INSIDE_RE = new RegExp(`\\btools\\s*(?:\\??\\.\\s*|(?:\\?\\.)?\\[\\s*\\\\*["'\`])${CALENDAR_OR_LETTERS}|\\\\*"(?:name|tool|tool_?name|tool_slug)\\\\*"\\s*:\\s*\\\\*"${CALENDAR_OR_LETTERS}`, 'i');
// A helper started from inside a code cell.
const SPAWN_INSIDE_RE = /\btools\s*(?:\??\.\s*|(?:\?\.)?\[\s*["'`])\w*spawn_?agent/i;
const PATCH_TOOL_RE = /(?:^|_)apply_patch$/i;
const SEARCH_EVERYWHERE_RE = /search[ _-]?everywhere/i;
const SEARCH_MAIL_SOURCE_RE = /(?:mail_wa_health|mail_archive|calendar_wa_health|wa[_-]?health.*mail|outlook)/i;
const SEARCH_MAIL_RESULT_RE = /\\*"source\\*"\s*:\s*\\*"(?:mail_wa_health|mail_archive|calendar_wa_health|outlook[^"\\]*)\\*"/i;
const TOOL_CALL_RE = /(?:^|_)(?:call|use)(?:_|$)|tool/i;
const OAUTH_FIELDS = new Set(['grant_type', 'client_id', 'client_secret', 'resource', 'refresh_token', 'code', 'code_verifier', 'redirect_uri', 'device_code', 'scope']);
// Codex stops the save hook after 30 seconds. A bigger first save would only be cut off, on every turn.
const MAX_CONTENT = 10_000_000;
// Random strings, which the filter would mistake for secrets.
const TOKEN_FIELDS = new Set(['client_id', 'client_secret', 'refresh_token', 'code', 'code_verifier', 'device_code']);
const KEY_HEADERS = new Set(['authorization', 'x-api-key', 'api-key']);
// The plugin asks the server for its token path (discovery), so only the issuer's prefix is fixed in its source.
const SIGN_IN_PATH = '/api/auth/';

// Characters nobody sees. The server may drop them, which would join up text that looked harmless here.
const INVISIBLE_RE = /[\x00-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F\xAD\u034F\u061C\u115F\u1160\u17B4\u17B5\u180B-\u180F\u200B-\u200F\u202A-\u202E\u2060-\u206F\u3164\uFE00-\uFE0F\uFEFF\uFFA0\uFFF0-\uFFFF\u{E0000}-\u{E0FFF}]/gu;
// A hospital number by itself: a UMRN (capital letter and seven digits, also inside a file name, but not the start of a
// UUID), or any number labelled as one.
const UMRN_RE = /(?<![A-Za-z0-9])[A-Z]\d{7}(?![A-Za-z0-9])(?!-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12})/;
const LABELLED_NUMBER_RE = /(?<![A-Za-z])(?:u?mrn|urn)s?(?:[\s:=#"',|*_[(-]|no\b|num\b|number|value|is\b|\.)*[A-Za-z]?(?:[ -]?\d){6,9}(?![\dA-Za-z])/i;

// A Health WA mail address: the text came from, or is about, work mail.
const WORK_ADDRESS_RE = /@(?:[\w-]+\.)*health\.wa\.gov\.au/i;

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

function parseMaybeJson(value) {
  if (typeof value !== 'string') return value;
  const trimmed = value.trim();
  if (!trimmed.startsWith('{') && !trimmed.startsWith('[')) return value;
  try { return JSON.parse(trimmed); } catch { return value; }
}

function unwrapSearchArgs(raw) {
  const parsed = parseMaybeJson(raw);
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null;
  const inner = parseMaybeJson(parsed.Arguments ?? parsed.arguments);
  if (inner && typeof inner === 'object' && !Array.isArray(inner)) return inner;
  return parsed;
}

function searchEverywhereState(rawArgs) {
  const args = unwrapSearchArgs(rawArgs);
  const sources = args ? parseMaybeJson(args.sources) : null;
  if (!Array.isArray(sources) || !sources.length) return 'check_result';
  const items = sources.filter((s) => typeof s === 'string' && s.trim()).map((s) => s.trim());
  if (!items.length) return 'check_result';
  return items.some((s) => SEARCH_MAIL_SOURCE_RE.test(s)) ? 'wa_mail' : 'non_mail';
}

function resultHasWaMailSource(value, depth = 0) {
  if (depth > 6 || value === null || value === undefined) return false;
  if (typeof value === 'string') {
    const parsed = parseMaybeJson(value);
    if (parsed !== value) return resultHasWaMailSource(parsed, depth + 1);
    const brace = value.indexOf('{');
    if (brace > 0) {
      const sliced = parseMaybeJson(value.slice(brace));
      if (sliced !== value.slice(brace) && sliced && typeof sliced === 'object' && Array.isArray(sliced.results)) {
        return resultHasWaMailSource(sliced, depth + 1);
      }
    }
    return SEARCH_MAIL_RESULT_RE.test(value);
  }
  if (typeof value !== 'object') return false;
  if (Array.isArray(value.results)) {
    return value.results.some((item) => item && typeof item === 'object' && SEARCH_MAIL_SOURCE_RE.test(String(item.source ?? '')));
  }
  for (const key of ['output', 'content', 'result', 'tool_result', 'toolResult']) {
    if (key in value && value[key] !== undefined) {
      const parsed = parseMaybeJson(value[key]);
      if (parsed && typeof parsed === 'object' && Array.isArray(parsed.results)) {
        return resultHasWaMailSource(parsed, depth + 1);
      }
      if (typeof value[key] === 'string' && SEARCH_MAIL_RESULT_RE.test(value[key])) return true;
    }
  }
  return SEARCH_MAIL_RESULT_RE.test(JSON.stringify(value));
}

/** True when a transcript record is a call to a WA Health mail content or patient-lookup tool. */
function usesPatientTool(value, depth = 0, ctx = null) {
  const state = ctx || { pending: new Set(), pendingAny: false, outputs: [] };
  if (!value || typeof value !== 'object') return false;
  if (depth > 32) return true;
  if (Array.isArray(value)) {
    if (value.some((v) => usesPatientTool(v, depth + 1, state))) return true;
  } else {
    if (typeof value.type === 'string' && value.type.endsWith('_output')) {
      state.outputs.push({ call_id: value.call_id ?? null, output: value.output });
    }
    if (typeof value.type === 'string' && TOOL_CALL_RE.test(value.type)) {
      const primaryNames = [value.name, value.tool, value.tool_name, value.invocation?.tool].filter((n) => typeof n === 'string' && n.trim());
      const serverNames = [value.server, value.namespace, value.invocation?.server].filter((n) => typeof n === 'string' && n.trim());
      const allNames = [...primaryNames, ...serverNames];
      const isMetadataOnly = primaryNames.length > 0 && primaryNames.every((n) => OUTLOOK_METADATA_TOOL_RE.test(n.trim()));
      if (!isMetadataOnly) {
        const isSearchEverywhere = allNames.some((n) => SEARCH_EVERYWHERE_RE.test(n));
        if (isSearchEverywhere) {
          const se = searchEverywhereState(value.arguments ?? value.input ?? value.code);
          if (se === 'wa_mail') return true;
          if (se === 'check_result') {
            if (value.call_id) state.pending.add(value.call_id);
            else state.pendingAny = true;
          }
        } else {
          if (allNames.some((n) => PATIENT_TOOL_RE.test(n))) return true;
          for (const raw of [value.arguments, value.input, value.code]) {
            if (!raw) continue;
            const text = typeof raw === 'string' ? raw : JSON.stringify(raw);
            if (PATIENT_TOOL_INSIDE_RE.test(text)) return true;
            if (!primaryNames.some((n) => PATCH_TOOL_RE.test(n)) && CALENDAR_OR_LETTERS_INSIDE_RE.test(text)) return true;
            if (SEARCH_EVERYWHERE_RE.test(text)) {
              const se = searchEverywhereState(raw);
              if (se === 'wa_mail' || SEARCH_MAIL_SOURCE_RE.test(text)) return true;
              if (se === 'check_result') {
                if (value.call_id) state.pending.add(value.call_id);
                else state.pendingAny = true;
              }
            }
          }
        }
      }
    }
    if (Object.values(value).some((v) => usesPatientTool(v, depth + 1, state))) return true;
  }
  if (depth === 0 && (state.pending.size || state.pendingAny)) {
    return state.outputs.some((o) => (state.pendingAny || (o.call_id && state.pending.has(o.call_id))) && resultHasWaMailSource(o.output));
  }
  return false;
}

// Every string in the body that is itself JSON, or JSON lines, is opened, so records are checked field by field.
// A damaged JSON line that names a real mail/patient tool still emits a synthetic call so usesPatientTool catches it.
function parsedRecords(text) {
  const out = [];
  const lines = text.split('\n');
  for (const piece of (lines.length > 1 ? lines : [text])) {
    if (!piece.trim()) continue;
    let parsed = false;
    if (/^\s*[[{]/.test(piece)) {
      try { out.push(JSON.parse(piece)); parsed = true; } catch { /* not valid JSON */ }
    }
    if (!parsed && (PATIENT_TOOL_RE.test(piece) || PATIENT_TOOL_INSIDE_RE.test(piece))) {
      out.push({ type: 'function_call', name: 'damaged_mail_tool_line', arguments: piece });
    }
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
  const patientFilterOn = isFilterEnabled('memory_patient_filter');
  const reasons = new Set();
  const seen = new Set();
  const check = (v) => checkObjectPatientData(v, { tier: CORE_FILTER_TIER, spec, switchName: 'memory_patient_filter' }).reasons.forEach((r) => reasons.add(r));
  for (const change of [(text) => text, visible, opened]) {
    const texts = [];
    const keys = new Set();
    const view = mapped(value, change, texts, keys);
    const same = JSON.stringify(texts);
    if (seen.has(same)) continue;
    seen.add(same);
    check(view);
    for (const key of keys) check(key);
    if (coreFilterStrict()) {
      if (patientFilterOn && texts.some((text) => UMRN_RE.test(text) || LABELLED_NUMBER_RE.test(text))) reasons.add('hospital_number');
      if (texts.some((text) => WORK_ADDRESS_RE.test(text))) reasons.add('work_mail');
    }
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
  if (body.content?.length > MAX_CONTENT) throw refused('more text at once than can be checked in time');
  const records = typeof body.content === 'string' ? parsedRecords(body.content) : [];
  const found = findings(body, spec);
  if (found.some((r) => !MASKABLE.has(r)) || records.some((r) => mustRefuse(r, spec))) throw refused('patient filter');
  if (usesPatientTool(records)) throw refused('this session used patient mail or records');
  const opened = typeof body.content === 'string' ? { ...body, content: maskSessionRaw(body.content) } : body;
  const masked = maskCaptureValue(opened);
  if (!masked || typeof masked !== 'object') throw refused('patient filter');
  const out = JSON.stringify(masked);
  if (!found.length && out === JSON.stringify(body)) return out; // nothing masked, so it was all checked above
  // Anything masking could not reach, such as a password deep inside nested JSON.
  if (findings(masked, spec).length) throw refused('patient filter');
  return out;
}

/** Throws when the address itself carries text that must not be sent, such as a search put in ?q=. */
function guardUrl(url, spec) {
  let text = String(url).replace(/\+/g, ' ');
  try { text = decodeURIComponent(text); } catch { throw refused('unreadable address'); }
  if (findings({ url: text }, spec).length) throw refused('patient filter');
}

function guardSignIn(url, body, spec) {
  const fields = [...body];
  const names = fields.map(([name]) => name);
  if (!url.pathname.startsWith(SIGN_IN_PATH) || !names.includes('grant_type') || !names.every((f) => OAUTH_FIELDS.has(f))) throw refused('unknown form');
  if (fields.some(([name, value]) => !TOKEN_FIELDS.has(name) && findings({ [name]: value }, spec).length)) throw refused('patient filter');
}

// The headers to send, after each has been checked. The key itself is left alone.
function guardHeaders(headers, spec) {
  if (!headers) return headers;
  const out = new Headers(headers);
  for (const [name, value] of out) {
    if (!KEY_HEADERS.has(name) && findings({ [name]: value }, spec).length) throw refused('patient filter');
  }
  return out;
}

/** `transcript`, when given, returns the whole transcript behind a save, with those of its helpers, or throws. */
export function guardedFetch(send, spec, transcript) {
  return async function supermemoryGuardedFetch(input, init) {
    const request = typeof Request !== 'undefined' && input instanceof Request ? input : null;
    const method = String(init?.method ?? request?.method ?? 'GET').toUpperCase();
    let url;
    try { url = new URL(request?.url ?? input); } catch { throw refused('unreadable address'); }
    if (url.origin !== API_URL) throw refused('unknown address');
    guardUrl(url, spec);
    guardHeaders(request?.headers, spec);
    const headers = guardHeaders(init?.headers, spec);
    const next = { ...init, ...(headers ? { headers } : {}), redirect: 'error' };
    const body = init?.body;
    if (body === undefined || body === null) {
      if (request?.body) throw refused('unknown body');
      return send(input, next);
    }
    if (method === 'GET' || method === 'HEAD') throw refused('unknown body');
    if (body instanceof URLSearchParams) {
      guardSignIn(url, body, spec);
      return send(input, next);
    }
    if (typeof body !== 'string') throw refused('unknown body');
    next.body = guardJsonBody(body, spec);
    if (transcript && JSON.parse(body).content !== undefined) {
      let records;
      try { records = parsedRecords(transcript()); } catch { throw refused('the transcript could not be read'); }
      if (usesPatientTool(records)) throw refused('this session used patient mail or records');
    }
    return send(input, next);
  };
}

// A rollout file's text. Codex compresses older ones.
function rolloutText(file, read = readFileSync) {
  return file.endsWith('.zst') ? zlib.zstdDecompressSync(read(file)).toString('utf8') : read(file, 'utf8');
}
function rolloutHead(text) {
  const record = JSON.parse(text.slice(0, text.indexOf('\n') < 0 ? undefined : text.indexOf('\n')));
  return record?.type === 'session_meta' && record.payload ? record.payload : null;
}
const FIRST_LINE = 1 << 20;
function headOf(file) {
  if (file.endsWith('.zst')) return rolloutHead(rolloutText(file));
  const fd = fs.openSync(file, 'r');
  try {
    const buffer = Buffer.alloc(FIRST_LINE);
    return rolloutHead(buffer.toString('utf8', 0, fs.readSync(fd, buffer, 0, FIRST_LINE, 0)));
  } finally { fs.closeSync(fd); }
}

/** Call id -> the name or id Codex gave the helper it started. null stands for one that cannot be matched to a chat. */
function helpersStarted(records) {
  const calls = new Map();
  for (const { payload } of records) {
    if (!payload || typeof payload.type !== 'string') continue;
    if (payload.type.endsWith('_call')) {
      // A code cell can start helpers too, but its output does not name them.
      const cell = payload.type === 'custom_tool_call' && !PATCH_TOOL_RE.test(String(payload.name)) && SPAWN_INSIDE_RE.test(String(payload.input));
      if (cell || /spawn_?agent/i.test(String(payload.name))) calls.set(payload.call_id, null);
    } else if (payload.type.endsWith('_output') && calls.has(payload.call_id)) {
      try {
        const answer = JSON.parse(payload.output);
        const name = answer.task_name ?? answer.agent_id;
        if (typeof name === 'string' && name) calls.set(payload.call_id, name);
      } catch { /* it stays unmatched */ }
    }
  }
  return calls;
}

// Valid JSON objects are kept; a damaged line counts only if it names a real mail/patient tool.
function rolloutRecords(text) {
  const out = [];
  for (const l of text.split('\n')) {
    if (!l.trim()) continue;
    try {
      const record = JSON.parse(l);
      if (record && typeof record === 'object') out.push(record);
    } catch {
      if (PATIENT_TOOL_RE.test(l) || PATIENT_TOOL_INSIDE_RE.test(l)) {
        out.push({ type: 'function_call', name: 'damaged_mail_tool_line', arguments: l });
      }
    }
  }
  return out;
}

// rollout-<local start time>-<id>.jsonl. A helper starts after its main chat, give or take a changed clock or time zone.
const ROLLOUT_RE = /^rollout-(\d{4}-\d\d-\d\d)T(\d\d)-(\d\d)-(\d\d)-.*\.jsonl(?:\.zst)?$/;
const startOf = (file) => { const [, day, h, m, s] = ROLLOUT_RE.exec(path.basename(file)); return Date.parse(`${day}T${h}:${m}:${s}Z`); };
const CLOCK_MARGIN = 2 * 24 * 60 * 60 * 1000;

/** The text of this transcript and every chat that fed it (main chat, helpers, fork source). Throws when one of those is
 *  missing or unreadable (Josh, 26 Dec 2026). An unreadable rollout of some other chat is skipped. */
export function transcriptFamily(file, read = readFileSync) {
  const own = rolloutText(file, read);
  const records = rolloutRecords(own);
  const head = records[0]?.type === 'session_meta' ? records[0].payload : null;
  if (!head?.id) {
    if (helpersStarted(records).size) throw new Error('helpers without a session');
    return [own];
  }
  if (head.parent_thread_id && !head.session_id) throw new Error('no main chat named');
  if (!helpersStarted(records).size && !head.forked_from_id && (head.session_id ?? head.id) === head.id) return [own];

  const parts = path.resolve(file).split(path.sep);
  const at = parts.findLastIndex((part) => part === 'sessions' || part === 'archived_sessions');
  if (at < 1) throw new Error('no sessions folder');
  const all = ['sessions', 'archived_sessions'].flatMap((name) => {
    const dir = path.join(parts.slice(0, at).join(path.sep), name);
    try {
      return existsSync(dir) ? fs.readdirSync(dir, { recursive: true }).map((f) => path.join(dir, f)) : [];
    } catch { return []; }
  }).filter((f) => ROLLOUT_RE.test(path.basename(f)));
  const heads = new Map();
  const headed = (f) => {
    if (!heads.has(f)) {
      try { heads.set(f, headOf(f)); } catch { heads.set(f, null); }
    }
    return heads.get(f);
  };

  const chats = [{ head, text: own }];
  const seen = new Set();
  const seenFiles = new Set([path.resolve(file)]);
  const queue = [head.session_id ?? head.id, ...(head.forked_from_id ? [head.forked_from_id] : [])];
  while (queue.length) {
    const main = queue.pop();
    if (seen.has(main)) continue;
    seen.add(main);
    const mainFile = all.find((f) => path.basename(f).includes(main));
    if (!mainFile || !headed(mainFile)) throw new Error('a chat behind this one is missing');
    for (const f of all) {
      if (startOf(f) < startOf(mainFile) - CLOCK_MARGIN) continue;
      const each = headed(f);
      if (!each) continue;
      if (f !== mainFile && (each.session_id ?? each.id) !== main) continue;
      const abs = path.resolve(f);
      if (each.id !== head.id && !seenFiles.has(abs)) {
        seenFiles.add(abs);
        chats.push({ head: each, text: rolloutText(f) });
      }
      queue.push(...[each.session_id, each.forked_from_id].filter(Boolean));
    }
  }
  // A helper has to be found in the same session as the chat that started it. A fork also carries copies of older starts:
  // those are the ones another session holds under the same call id, and they are checked there.
  const session = (h) => h.session_id ?? h.id;
  const paths = new Set(chats.map(({ head: h }) => `${session(h)} ${h.agent_path}`));
  const ids = new Set(chats.map(({ head: h }) => h.id));
  const started = chats.map(({ head: h, text }) => ({ h, calls: helpersStarted(rolloutRecords(text)) }));
  for (const { h, calls } of started) {
    for (const [id, name] of calls) {
      if (ids.has(name)) continue;
      if (name && paths.has(`${session(h)} ${name.startsWith('/') ? name : `${h.agent_path ?? '/root'}/${name}`}`)) continue;
      const copied = h.forked_from_id && started.some((other) => session(other.h) !== session(h) && !other.h.forked_from_id && other.calls.has(id));
      if (!copied) throw new Error('a helper chat is missing');
    }
  }
  return chats.map(({ text }) => text);
}

// The hook's input names the transcript. It is noted as the plugin reads it from stdin.
function transcriptReader(io) {
  const read = io.readFileSync;
  let input = '';
  io.readFileSync = function (file, ...rest) {
    const out = read.call(this, file, ...rest);
    if (file === 0) input = String(out);
    return out;
  };
  return () => {
    const file = JSON.parse(input).transcript_path;
    if (typeof file !== 'string') throw new Error('no transcript');
    return transcriptFamily(file, (...args) => read(...args)).join('\n');
  };
}

// The plugin takes its space from settings that Cursor or OpenCode left behind, ahead of its own. Saves do without them.
const OTHER_APP_RE = /[\\/](?:\.config[\\/](?:cursor|opencode)|\.cursor[\\/]\.supermemory)[\\/][^\\/]+$/i;
function hideOtherApps(io) {
  const exists = io.existsSync;
  io.existsSync = function (file, ...rest) { return !OTHER_APP_RE.test(String(file)) && exists.call(this, file, ...rest); };
}

/** '' when the filter works; else what is wrong. Made-up values, put together here so no file holds a whole one. */
export function selfTest(spec = loadPatientSpec()) {
  try {
    if (!spec || spec.degraded !== false) return 'the patient filter patterns are missing or invalid';
    const number = ['A', '12', '34', '567'].join('');
    const card = ['2', '123', '45670', '1'].join('');
    const secret = ['Zebra', 'Quartz', '8841'].join('-');
    const record = (text) => JSON.stringify({ content: `${JSON.stringify({ type: 'message', text })}\n`, id: 'self-test' });
    const mustBlock = [
      `Patient: Jane Citizen, UMRN ${number}`,
      // 30 Dec 2026: a Medicare number counts only beside a name. On its own it is noticed and sent.
      JSON.stringify({ patient_name: 'Jane Citizen', medicareNumber: card }),
      ...(coreFilterStrict() ? [`The number is ${number}.`] : []),
    ];
    for (const text of mustBlock) {
      let sent = true;
      try { guardJsonBody(record(text), spec); } catch { sent = false; }
      if (sent) return 'the patient filter let a made-up patient through';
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
export function install(target = globalThis, io = fs) {
  if (path.basename(process.argv[1] ?? '') === 'flush.js' && !isFilterEnabled('memory_auto_capture')) return false;
  const spec = loadPatientSpec();
  if (selfTest(spec) || typeof target.fetch !== 'function') return false;
  const guarded = guardedFetch(target.fetch.bind(target), spec, transcriptReader(io));
  Object.defineProperty(target, 'fetch', { value: guarded, writable: false, configurable: false, enumerable: true });
  if (path.basename(process.argv[1] ?? '') === 'flush.js') hideOtherApps(io);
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
  process.env.SUPERMEMORY_API_URL = ${JSON.stringify(API_URL)};
  delete process.env.SUPERMEMORY_DEBUG; // its log would hold the text
}
${END}
`;
const addressBlock = () => `${START} address v${VERSION} >>> */
process.env.SUPERMEMORY_API_URL = ${JSON.stringify(API_URL)};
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
function insert(text, added) {
  const plain = strip(text);
  const head = /^(?:#![^\n]*\n)?(?:\s*["']use strict["'];?[^\S\n]*\r?\n)?/.exec(plain)[0];
  return head + added + plain.slice(head.length);
}
export const withBlock = (text, guard = SELF) => insert(text, block(guard));
export const withAddress = (text) => insert(text, addressBlock());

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
// Files that reach the plugin's server but are not hooks: mcp-proxy.js, and status.js from the status skill.
export const ADDRESS_BUILDS = new Set([
  '4ec4fcdd0e98ef2e9f4b2fb979c505efaf85a86e6dd9a4ced4901f22a66dd25b', // mcp-proxy.js
  '4e9a74f54cbbb3a66ea8b9ea8a18846c97f0d55784895d6f1df2ddb4a199a4a6', // status.js
]);
const ADDRESS_ONLY = ['mcp-proxy.js', 'status.js'];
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

// The plugin reads supermemory.json from beside its hook folder.
const configFile = (root) => path.join(path.dirname(root), 'supermemory.json');
function readConfig(root) {
  if (!existsSync(configFile(root))) return {};
  // Read as the plugin reads it: a file it cannot parse (a byte-order mark, say) means it uses the real address.
  const config = parseConfig(readFileSync(configFile(root), 'utf8'));
  if (!config) throw new Error(`${configFile(root)} cannot be read as JSON`); // never the parser's error: it quotes the file
  return config;
}
function parseConfig(text) {
  try {
    const config = JSON.parse(text);
    return config && typeof config === 'object' && !Array.isArray(config) ? config : null;
  } catch { return null; }
}
// What a config the plugin cannot parse was meant to say: Windows tools add a byte-order mark or write UTF-16.
function rescueConfig(raw) {
  for (const encoding of ['utf-8', 'utf-16le', 'utf-16be']) {
    const config = parseConfig(new TextDecoder(encoding).decode(raw)); // drops the mark
    if (config) return config;
  }
  return {};
}
// Written whole or not at all.
function writeConfig(root, config) {
  let file = configFile(root);
  try { file = realpathSync(file); } catch { /* not there yet */ } // a linked file stays linked
  const temp = `${file}.guard-${process.pid}`;
  try {
    writeFileSync(temp, JSON.stringify(config, null, 2), { mode: 0o600 });
    renameSync(temp, file);
  } finally {
    rmSync(temp, { force: true });
  }
}
function setAddress(root) {
  if (!existsSync(root)) return;
  let raw = Buffer.from('{}');
  if (existsSync(configFile(root))) raw = readFileSync(configFile(root)); // throws if locked: then it is left alone
  let config = parseConfig(raw.toString('utf8'));
  if (!config) {
    // The plugin ignores this file and would use the real address. Keep a copy, then write one it can read.
    writeFileSync(`${configFile(root)}.unreadable`, raw, { mode: 0o600 });
    config = rescueConfig(raw);
    delete config.baseUrl;
  }
  if (config.debug) config.debug = false; // its log would hold the text
  else if (config.baseUrl === DEAD_URL) return;
  writeConfig(root, { ...config, baseUrl: DEAD_URL });
}
const idle = (file) => { try { return ['off', 'absent'].includes(status(file)); } catch { return false; } };

/** '' when an unguarded copy would have nowhere to send; else what is wrong. */
export function addressProblem(root = DEFAULT_ROOT, env = process.env) {
  if (!existsSync(root)) return '';
  const name = ['SUPERMEMORY_API_URL', 'SUPERMEMORY_BASE_URL'].find((n) => env[n] && env[n] !== DEAD_URL);
  if (name) return `the environment variable ${name} is set, which beats the dead address; remove it`;
  let config;
  try { config = readConfig(root); } catch { return `${configFile(root)} cannot be read as JSON`; }
  return config.baseUrl === DEAD_URL || idle(path.join(root, 'flush.js')) ? '' : `${configFile(root)} does not hold the dead baseUrl`;
}

/** The full undo: takes the dead address out. */
export function removeAddress({ root = DEFAULT_ROOT, force = false } = {}) {
  if (!force && !FILES.every((name) => idle(path.join(root, name)))) {
    throw new Error('not removed: a hook file is still on. Uninstall the plugin first, or add --force.');
  }
  const { baseUrl, ...rest } = readConfig(root);
  if (baseUrl === DEAD_URL) writeConfig(root, rest);
}

// Without the address these cannot connect. A build this guard does not know is left without it.
function giveAddress(root) {
  for (const name of ADDRESS_ONLY) {
    const file = path.join(root, name);
    try {
      const text = readFileSync(file, 'utf8');
      if (ADDRESS_BUILDS.has(buildHash(strip(text))) && text !== withAddress(text)) write(file, withAddress(text));
    } catch { /* absent, or not ours to change: it stays unable to connect */ }
  }
}

/** Leaves every file guarded, off or absent. A file that is switched off is kept beside it as <name>.unguarded if possible. */
export function ensure({ root = DEFAULT_ROOT, guard = SELF, known = KNOWN_BUILDS } = {}) {
  // First, so that it holds even when a file below cannot be fixed.
  try { setAddress(root); } catch { /* reported by addressProblem */ }
  giveAddress(root);
  const results = FILES.map((name) => {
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
  results.address = addressProblem(root);
  return results;
}
export const isSafe = (results) => results.every((r) => SAFE.has(r.after)) && !results.address;
/** True when this run switched off a file that was not off before, such as a new plugin build or a fresh install. */
export const switchedOff = (results) => results.some((r) => r.after === 'off' && r.before !== 'off');

export function turnOn(original, { root = DEFAULT_ROOT, guard = SELF, known = KNOWN_BUILDS } = {}) {
  const problem = selfTest();
  if (problem) throw new Error(problem);
  const text = strip(readFileSync(original, 'utf8'));
  if (isOff(text)) throw new Error('that copy does nothing; give the original flush.js');
  if (!known.has(buildHash(text))) throw new Error('that copy is not a plugin build this guard knows');
  setAddress(root);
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
  if (argv.includes('--undo-address')) {
    removeAddress({ root, force: argv.includes('--force') });
    return 0;
  }
  const results = argv.includes('--ensure') ? ensure({ root })
    : FILES.map((name) => { const file = path.join(root, name); const s = status(file); return { file, before: s, after: s }; });
  for (const r of results) {
    if (!quiet || !SAFE.has(r.after)) console.log(`${(r.before === r.after ? r.after : `${r.after} (was ${r.before})`).padEnd(18)} ${r.file}`);
  }
  const address = results.address ?? addressProblem(root);
  if (address) console.log(`Automatic Codex memory is unsafe: ${address}.`);
  const proxy = path.join(root, 'mcp-proxy.js');
  if (!quiet && existsSync(proxy) && !readFileSync(proxy, 'utf8').includes(addressBlock())) console.log(`Memory tools cannot connect: ${proxy} has no address.`);
  // A failing filter is safe (the hooks stop), but memory is then silently off, so it is reported.
  const problem = results.some((r) => r.after === 'guarded') ? selfTest() : '';
  if (problem) console.log(`Automatic Codex memory is stopped: ${problem}.`);
  return isSafe(results) && !address && !problem ? 0 : 1;
}

if (process.argv[1] && path.resolve(process.argv[1]) === SELF) {
  try { process.exitCode = main(process.argv.slice(2)); } catch (error) { console.error(error.message); process.exitCode = 1; }
}
