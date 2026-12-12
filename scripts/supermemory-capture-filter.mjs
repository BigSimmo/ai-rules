// Patient-detail masking for Supermemory automatic captures. The patch that scripts/supermemory-patient-filter.mjs
// writes into the Claude Code Supermemory plugin loads this module (require of an ES module: Node 22.12+ / 20.19+).
//
// Fail closed (review of PR 326, 12 Dec 2026): the plugin's default v5 path hands `redactSecrets` one JSON string at a
// time, so a name in one field and a number in another are never seen together. So every identifier the shared filter
// knows is masked wherever it appears, with or without a name nearby: UMRN-shaped numbers, labelled UMRN/MRN/URN
// numbers, Medicare, IHI, NDIS, DVA, MHA order references and labelled dates of birth. A name next to a number is
// masked as well (the shared rule). Whole capture payloads are also walked field by field, so a bare number under an
// identifier key (`mrn: 1234567`) is masked too, and so is a value after such a key written inside text (JSON in a
// tool result, YAML, `mrn=1234567`). Second review round: everything under an identifier key is masked, nested objects
// and lists too; a six-plus-digit number or a date within about 40 characters after an identifier label is masked
// whatever separates them (prose, tables, tags, curly quotes, `=>`); a table's identifier column and a FHIR-style
// `type: MRN` / `value` pair are masked. Anything that still looks like an identifier afterwards is withheld.
// Over-masking is accepted here; these captures are coding-session memory, never clinical records.
import {
  loadPatientSpec,
  redactPatientData,
  redactObjectPatientData,
  checkObjectPatientData,
  PATIENT_MASK,
} from '../patient-filter.mjs';

export const MASK = PATIENT_MASK;
export const WITHHELD = '[REDACTED:patient_filter_withheld]';
export const VERSION = 2;

// Used only when the shared spec has no name_plus_dob rule to borrow the date-of-birth pattern from.
const DOB_FALLBACK =
  '\\b(?:DOB|D\\.O\\.B\\.?|date\\s+of\\s+birth)\\s*[:#-]?\\s*(?:\\d{1,2}[/.-]\\d{1,2}[/.-]\\d{2,4}|\\d{4}-\\d{2}-\\d{2}|\\d{1,2}\\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\\s+\\d{2,4})\\b';

// The shared spec, changed so that each identifier counts on its own: the UMRN slot no longer needs a name nearby,
// Medicare no longer needs the word "Medicare" in the same field, a labelled date of birth is an identifier, and the
// name-plus-clinical-word rules (which need no identifier) are left out.
function identifierSpec() {
  const base = loadPatientSpec();
  const store = base.store_send_tier || {};
  const patterns = (Array.isArray(store.patterns) ? store.patterns : []).map(({ require_keyword_context, ...p }) => p);
  const dob = (Array.isArray(store.cooccurrence_rules) ? store.cooccurrence_rules : []).find((r) => r.id === 'name_plus_dob');
  patterns.push({ id: 'labelled_dob', regex: dob?.b_regex || DOB_FALLBACK, flags: dob?.b_flags ?? 'i' });
  // An IHI as printed on cards and letters, in groups of four ("8003 6012 3456 7890"); the shared pattern wants 800360 unbroken.
  patterns.push({ id: 'ihi_grouped', regex: '\\b8003[\\s-]?60\\d{2}[\\s-]?\\d{4}[\\s-]?\\d{4}\\b', flags: '' });
  return {
    ...base,
    s1a_umrn_slot: { ...base.s1a_umrn_slot, require_both_in_read_tier: false },
    store_send_tier: { ...store, inherits_read_tier: true, patterns, cooccurrence_rules: [] },
  };
}
const SPEC = identifierSpec();

// Keys whose value is an identifier whatever it looks like (`mrn: "1234567"`, `dob: "1980-01-01"`, `umrn: 1234567`).
// One list, used both for parsed objects and for `key: value` pairs written inside text.
const ID_KEY =
  'u?mrns?|urns?|medicare|ihi|ndis|dva|mha|dob|d\\.o\\.b|date[-_ ]?of[-_ ]?birth|birth[-_ ]?date|' +
  '(?:patient|client|pt|hospital)[-_ ]?(?:id|ids|no|num|number|umrn|mrn|urn|dob)|' +
  '(?:u?mrn|urn|ur|medicare|ihi|ndis|dva|mha)[-_ ]?(?:no|num|number|id|ref|card)|medical[-_ ]?record[-_ ]?(?:no|num|number)';
// A parsed key counts when any run of its words is an identifier key: `mrn#`, `patientMrn`, `mrn_value`, `UR Number`.
const ID_KEY_WORDS_RE = new RegExp(`(?:^|_)(?:${ID_KEY})(?=_|$)`, 'i');
function isIdKey(key) {
  if (typeof key !== 'string' || !key) return false;
  const words = key.replace(/([a-z0-9])([A-Z])/g, '$1_$2').split(/[^A-Za-z0-9.]+/).filter(Boolean).join('_');
  return ID_KEY_WORDS_RE.test(words);
}

// An identifier label written in prose, a table, a tag or a key (review of PR 326, second round): the keys above and
// their spelled-out forms ("medical record number", "UR number", "date of birth"). Word-bounded, any case; a label
// straight after a URL escape (`%22mrn`) also counts.
const LABEL =
  `${ID_KEY}|medical\\s+record(?:\\s+(?:no|num|number))?|u\\.?r\\.?\\s*(?:no|num|number)|` +
  'date\\s+of\\s+birth|birth\\s*date|(?:patient|client|hospital)\\s+(?:id|no|num|number)|national\\s+disability\\s+insurance';
const LABEL_RE = new RegExp(`(?:(?<=%[0-9A-Fa-f]{2})|(?<![A-Za-z0-9]))(?:${LABEL})(?![A-Za-z0-9])`, 'gi');
const LABEL_ONLY_RE = new RegExp(`^(?:${LABEL})$`, 'i');
const isIdLabel = (s) => typeof s === 'string' && s.length <= 80 && new RegExp(LABEL_RE.source, 'i').test(s);

// The same keys inside text (review of PR 326: a tool result or file read reaches the capture as one JSON string, so
// `{"mrn":"1234567"}` was never parsed into an object). Matches JSON (compact or pretty-printed, and JSON escaped inside
// another JSON string: `\"mrn\":\"1234567\"`), YAML or plain `mrn: 1234567`, `mrn=1234567`, `mrn => …`, full-width
// colons, `"mrn#": …`, a Markdown table cell `| MRN | …`, a tag `<mrn>…`, curly quotes, and a key and its separator on
// different lines, any case.
//   1 quote before the key (with any backslashes)  2 the key  3 quote after it  4 separator
//   5,6 a quoted value: its backslashes and quote, the value in 7    8 an unquoted value (to the end of the line or field)
//   9 a bracketed value: its opening bracket (the rest is found by scanning)
const Q = `["'\u201C\u201D\u2018\u2019\uFF02]`;
const SEP = `[ \\t]*(?:\\r?\\n[ \\t]*)?(?:=>|->|[:=#|>\uFF1A\uFE55\uFF1D])[ \\t]*(?:\\r?\\n[ \\t]*)?`;
const TEXT_KEY_RE = new RegExp(
  `(?<![A-Za-z0-9_])(\\\\*${Q}?)(${ID_KEY})#?(?![A-Za-z0-9_])(\\\\*${Q}?)(${SEP})` +
    `(?:(\\\\*)(${Q})([^\\n]*?)(?<!\\\\)\\5(?:\\6|[\u201D\u2019\uFF02"'])|([^\\s"'\\\\,;&}\\]<>|\\[{\u201C\u201D\u2018\u2019][^\\n,;&}\\]<>|"\\\\\u201D\u2019]*)|([\\[{]))`,
  'gi',
);

// A run of digits, with single spaces, dots, dashes or slashes between groups ("2123 45670 1", "1980-01-02").
const DIGIT_RUN_RE = /\d(?:[\d.\-/]|[ \t](?=\d))*/g;
const maskDigitRuns = (text) => text.replace(DIGIT_RUN_RE, MASK);

// Every digit-bearing scalar anywhere inside a value under an identifier key (`{"mrn":{"value":"1234567"}}`,
// `"mrn": ["1234567"]`): nested keys do not lift the identifier context.
function maskIdSubtree(value, depth = 0) {
  if (depth > 64) return WITHHELD;
  if (typeof value === 'number' || typeof value === 'bigint') return MASK;
  if (typeof value === 'string') return /\d/.test(value) ? MASK : value;
  if (Array.isArray(value)) return value.map((v) => maskIdSubtree(v, depth + 1));
  if (value && typeof value === 'object') {
    const out = {};
    for (const [k, v] of Object.entries(value)) out[k] = maskIdSubtree(v, depth + 1);
    return out;
  }
  return value;
}

// From an opening bracket, the end of its balanced span (strings and escapes skipped), or the end of the text when the
// span never closes (truncated JSON): everything after the key is then treated as its value.
function bracketEnd(text, open) {
  let depthCount = 0;
  let quote = '';
  for (let i = open; i < text.length; i++) {
    const c = text[i];
    if (c === '\\') { i++; continue; }
    if (quote) { if (c === quote || c === '\n') quote = ''; continue; }
    if (c === '"' || c === "'") quote = c;
    else if (c === '[' || c === '{') depthCount++;
    else if (c === ']' || c === '}') { if (--depthCount === 0) return i + 1; }
  }
  return text.length;
}

function maskBracketed(span) {
  try {
    const parsed = JSON.parse(span);
    if (parsed && typeof parsed === 'object') return JSON.stringify(maskIdSubtree(parsed));
  } catch { /* not JSON on its own: mask every digit run in it */ }
  return maskDigitRuns(span);
}

// Mask every value written after an identifier key in text, when the value holds a digit (as for parsed objects).
function maskKeyedText(text) {
  let out = '';
  let last = 0;
  TEXT_KEY_RE.lastIndex = 0;
  let m;
  while ((m = TEXT_KEY_RE.exec(text))) {
    const [all, q1, key, q2, sep, vq, vquote, quoted, bare, bracket] = m;
    const keyPart = all.slice(0, all.length - (quoted !== undefined ? 0 : (bare ?? bracket).length));
    let replacement = all;
    let endAt = m.index + all.length;
    if (bracket !== undefined) {
      const open = m.index + all.length - 1;
      endAt = bracketEnd(text, open);
      replacement = keyPart + maskBracketed(text.slice(open, endAt));
    } else if (quoted !== undefined) {
      if (/\d/.test(quoted)) {
        const close = all.slice(all.length - 1);
        replacement = `${all.slice(0, all.length - quoted.length - vq.length - 1)}${MASK}${vq}${close}`;
      }
    } else if (/\d/.test(bare)) {
      // An unquoted value after a double-quoted key is a JSON number: quote the mask so the JSON still parses.
      const trailing = bare.match(/\s*$/)[0];
      const masked = q2.endsWith('"') ? `${q2}${MASK}${q2}` : MASK;
      replacement = `${keyPart}${masked}${trailing}`;
    }
    out += text.slice(last, m.index) + replacement;
    last = endAt;
    TEXT_KEY_RE.lastIndex = Math.max(endAt, m.index + 1);
  }
  return last === 0 ? text : out + text.slice(last);
}

// Proximity fallback (fail closed, review of PR 326, second round): whatever separates a label from its number ("MRN is
// 1234567", `<mrn>…</mrn>`, `"type":"MRN","value":"…"`), a run of six or more digits, or a date, that starts within
// NEAR characters after an identifier label is masked.
const NEAR = 40;
const NEAR_RUN_RE = new RegExp(
  '\\d{1,2}[/.\\-]\\d{1,2}[/.\\-]\\d{2,4}|\\d{1,2}\\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\\s+\\d{2,4}|' +
    '\\d(?:[ .\\-/]?\\d){5,}',
  'gi',
);
function maskNearLabels(text) {
  const ranges = [];
  LABEL_RE.lastIndex = 0;
  let m;
  while ((m = LABEL_RE.exec(text))) {
    const from = m.index + m[0].length;
    const windowText = text.slice(from, from + NEAR + 64);
    NEAR_RUN_RE.lastIndex = 0;
    let r;
    while ((r = NEAR_RUN_RE.exec(windowText)) && r.index < NEAR) {
      let end = from + r.index + r[0].length;
      if (r.index + r[0].length === windowText.length) {
        // The run reaches past the window: take all of it.
        const sticky = new RegExp(NEAR_RUN_RE.source, 'iy');
        sticky.lastIndex = from + r.index;
        end = from + r.index + (sticky.exec(text)?.[0].length ?? r[0].length);
      }
      ranges.push([from + r.index, end]);
    }
  }
  if (!ranges.length) return text;
  ranges.sort((a, b) => a[0] - b[0]);
  let out = '';
  let last = 0;
  for (const [s, e] of ranges) {
    if (e <= last) continue;
    out += text.slice(last, Math.max(s, last)) + MASK;
    last = e;
  }
  return out + text.slice(last);
}

// Tables (CSV, TSV, semicolon-separated or Markdown): a header row with an identifier column ("MRN", "Date of birth")
// masks every digit run in that column on the rows that follow, until a row without the separator.
function splitCells(line, sep) {
  const cells = [];
  let start = 0;
  let quote = false;
  for (let i = 0; i <= line.length; i++) {
    const c = line[i];
    if (c === '"') quote = !quote;
    else if ((c === sep && !quote) || i === line.length) { cells.push([start, i]); start = i + 1; }
  }
  return cells;
}
const cellText = (line, [s, e]) => line.slice(s, e).trim().replace(/^["']|["']$/g, '').trim();
function maskTableColumns(text) {
  if (!/[,;\t|]/.test(text) || !new RegExp(LABEL_RE.source, 'i').test(text)) return text;
  const lines = text.split('\n');
  let sep = '';
  let cols = null;
  let changed = false;
  for (let n = 0; n < lines.length; n++) {
    const line = lines[n];
    if (cols && line.includes(sep)) {
      const cells = splitCells(line, sep);
      let rebuilt = '';
      let last = 0;
      for (const c of cols) {
        if (!cells[c] || !/\d/.test(line.slice(...cells[c]))) continue;
        rebuilt += line.slice(last, cells[c][0]) + maskDigitRuns(line.slice(...cells[c]));
        last = cells[c][1];
      }
      if (last) { lines[n] = rebuilt + line.slice(last); changed = true; }
      continue;
    }
    cols = null;
    for (const s of ['\t', '|', ';', ',']) {
      if (!line.includes(s)) continue;
      const cells = splitCells(line, s);
      const hits = cells.map((c, i) => (LABEL_ONLY_RE.test(cellText(line, c).replace(/[#:]$/, '').trim()) ? i : -1)).filter((i) => i >= 0);
      if (hits.length) { sep = s; cols = hits; break; }
    }
  }
  return changed ? lines.join('\n') : text;
}

// Text that is itself JSON (an object or array) is parsed, masked field by field and written back in the same layout.
function maskJsonText(text, depth) {
  const trimmed = text.trim();
  if (!/^[[{]/.test(trimmed) || !/[\]}]$/.test(trimmed)) return text;
  let parsed;
  try { parsed = JSON.parse(trimmed); } catch { return text; }
  if (!parsed || typeof parsed !== 'object') return text;
  const indent = /^[[{]\s*\n([ \t]+)/.exec(trimmed)?.[1] || (/\n/.test(trimmed) ? 2 : undefined);
  const lead = text.slice(0, text.indexOf(trimmed[0]));
  const tail = text.slice(text.lastIndexOf(trimmed[trimmed.length - 1]) + 1);
  return lead + JSON.stringify(maskValue(parsed, '', depth + 1), null, indent) + tail;
}

/** Mask one piece of capture text. Never returns text that still holds a known identifier. */
export function maskCaptureText(text, depth = 0) {
  if (typeof text !== 'string' || !text) return text;
  if (depth > 64) return WITHHELD;
  text = maskNearLabels(maskTableColumns(maskKeyedText(maskJsonText(text, depth))));
  const named = redactObjectPatientData(text);
  let out = named.blocked ? MASK : named.changed ? named.value : text;
  out = redactPatientData(out, { tier: 'store_send', spec: SPEC, replacement: MASK }).text;
  return checkObjectPatientData(out, { tier: 'store_send', spec: SPEC }).blocked ? WITHHELD : out;
}

// FHIR-style pairs: an object whose type, system, code or label names an identifier (`{"type":"MRN","value":"…"}`,
// `{"system":"…/ihi/1.0","value":"…"}`, `{"type":{"coding":[{"code":"MR"}]},"value":"…"}`) has its value masked.
const PAIR_LABEL_KEY = /^(?:type|system|code|name|label|kind|use|text|display|key|field|id_?type|identifier_?type|coding)$/i;
const PAIR_VALUE_KEY = /^(?:value|values|number|no|num|identifier|id|data)$/i;
function namesIdentifier(value, depth = 0) {
  if (depth > 4) return false;
  if (typeof value === 'string') return isIdLabel(value);
  if (Array.isArray(value)) return value.some((v) => namesIdentifier(v, depth + 1));
  if (value && typeof value === 'object') {
    return Object.entries(value).some(([k, v]) =>
      (/^code$/i.test(k) && typeof v === 'string' && /^(?:MR|MC|MA|JHN)$/.test(v.trim())) ||
      (PAIR_LABEL_KEY.test(k) && namesIdentifier(v, depth + 1)));
  }
  return false;
}

function maskValue(value, key = '', depth = 0) {
  if (depth > 64) return WITHHELD;
  if (isIdKey(key)) return maskIdSubtree(value, depth);
  if (typeof value === 'string') return maskCaptureText(value, depth);
  if (Array.isArray(value)) return value.map((item) => maskValue(item, key, depth + 1));
  if (value && typeof value === 'object') {
    const pair = Object.entries(value).some(([k, v]) => PAIR_LABEL_KEY.test(k) && namesIdentifier(v));
    const out = {};
    for (const [k, v] of Object.entries(value)) {
      out[k] = pair && PAIR_VALUE_KEY.test(k) ? maskIdSubtree(v, depth + 1) : maskValue(v, k, depth + 1);
    }
    return out;
  }
  return value;
}

/** Mask a whole structured capture (an entry, or a list of entries). Returns null when it cannot be cleared. */
export function maskCaptureValue(value) {
  const out = maskValue(value);
  return checkObjectPatientData(out, { tier: 'store_send', spec: SPEC }).blocked ? null : out;
}

/**
 * Mask a v5 session payload: transcript records, one JSON object per line (lines that are not JSON are text).
 * All records are checked together, so a name and a number in different records or fields are never missed.
 * If anything is left that looks like an identifier, the whole payload is withheld.
 */
export function maskSessionRaw(raw) {
  if (typeof raw !== 'string') return WITHHELD;
  if (!raw) return raw;
  const parts = raw.split('\n').map((line) => {
    if (!line.trim()) return { kind: 'blank', value: line };
    try {
      return { kind: 'json', value: JSON.parse(line) };
    } catch {
      return { kind: 'text', value: line };
    }
  });
  const masked = maskCaptureValue(parts.map((p) => (p.kind === 'blank' ? '' : p.value)));
  if (!masked) return raw.endsWith('\n') ? `${WITHHELD}\n` : WITHHELD;
  return parts.map((p, i) => (p.kind === 'blank' ? p.value : p.kind === 'json' ? JSON.stringify(masked[i]) : masked[i])).join('\n');
}
