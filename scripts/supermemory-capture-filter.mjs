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
// `type: MRN` / `value` pair are masked. Third round: query-tool output (psql, MySQL boxes, pandas, `column -t`) has its
// identifier columns masked on every row, a list of numbers after one label is masked whole, and a label straight after
// a number, a bare `UR:` and a month-first date of birth count too. Fourth round: a block of lines (up to a blank line)
// that holds an identifier header, a bare identifier label line (a pandas index name) or a pandas `Name: mrn` footer has
// every six-plus-digit run and every date in it masked, whatever the layout (groupby, set_index, Series, polars).
// Anything that still looks like an identifier afterwards is withheld.
// Over-masking is accepted here; these captures are coding-session memory, never clinical records.
//
// Josh, 19 Dec 2026 13:51 AWST ("Keep mask and mail rule"): Supermemory captures get the one shared core filter like every
// other route. By default only what it flags is masked (secrets, card/bank numbers, TFN/Medicare/passport numbers, a
// UMRN/MRN next to a likely patient name); a bare UMRN, a date of birth and clinical wording are kept. All of the
// identifier-on-its-own masking described above comes back with HARDSTOPS_STRICT=1 (the one-step undo).
import { closeSync, existsSync, openSync, readdirSync, readSync, statSync } from 'node:fs';
import path from 'node:path';
import { StringDecoder } from 'node:string_decoder';
import { isFilterEnabled } from '../shared-safety/filter-switches.mjs';
import {
  checkPatientData,
  coreFilterStrict,
  loadPatientSpec,
  redactPatientData,
  redactObjectPatientData,
  checkObjectPatientData,
  CORE_FILTER_TIER,
  PATIENT_MASK,
  knownSpellingsSpec,
  restOfDose,
} from '../patient-filter.mjs';

// --- Default (core filter) path -----------------------------------------------------------------------------------
function resolveMemorySwitchState() {
  // Only the patient check has a switch. Secrets, card, bank and ID numbers are always masked (hard line).
  return { patient: isFilterEnabled('memory_patient_filter'), secret: true };
}
function coreMaskText(text, spec, switchState = resolveMemorySwitchState()) {
  if (typeof text !== 'string' || !text) return text;
  const mask = (spec) => {
    const out = redactPatientData(text, { tier: CORE_FILTER_TIER, replacement: PATIENT_MASK, spec, switchState }).text;
    return checkPatientData(out, { tier: CORE_FILTER_TIER, spec, switchState }).blocked ? WITHHELD : out;
  };
  const out = mask(spec);
  // Text that was withheld before more spellings of a number were read still is.
  return out === text || spec ? out : mask(knownSpellingsSpec()) === WITHHELD ? WITHHELD : out;
}
function coreMaskValue(value, depth = 0, spec = undefined, switchState = resolveMemorySwitchState()) {
  if (depth > 64) return WITHHELD;
  if (typeof value === 'string') return coreMaskText(value, spec, switchState);
  if (Array.isArray(value)) return value.map((v) => coreMaskValue(v, depth + 1, spec, switchState));
  if (value && typeof value === 'object') {
    const out = {};
    for (const [k, v] of Object.entries(value)) out[k] = coreMaskValue(v, depth + 1, spec, switchState);
    return out;
  }
  return value;
}
// `whole` is the same capture with any cut dose masked whole. It is used only if everything it shows, `older` shows too.
function showsNoMore(whole, older) {
  const [a, b] = [whole, older].map((v) => (typeof v === 'string' ? v : (JSON.stringify(v) ?? '')).replaceAll(PATIENT_MASK, ''));
  let i = 0;
  for (let j = 0; j < b.length && i < a.length; j += 1) if (a[i] === b[j]) i += 1;
  return i === a.length;
}
function coreCaptureValue(value, switchState = resolveMemorySwitchState()) {
  // Masking a newly read number can take the name with it, and then the number in the next field has no name beside it.
  // So whatever the older spellings alone would have masked across fields, or withheld, is dealt with first.
  const spec = knownSpellingsSpec();
  const known = coreMaskValue(value, 0, spec, switchState);
  if (checkObjectPatientData(known, { tier: CORE_FILTER_TIER, spec, switchState }).blocked) {
    const first = redactObjectPatientData(known, { switchState });
    if (first.blocked || checkObjectPatientData(first.value, { tier: CORE_FILTER_TIER, spec, switchState }).blocked) return null;
    // Judged on the older masking; written with any cut dose masked whole.
    const whole = redactObjectPatientData(coreMaskValue(value, 0, knownSpellingsSpec(undefined, { wholeDoses: true }), switchState), { switchState });
    value = !whole.blocked && showsNoMore(whole.value, first.value) ? whole.value : first.value;
  }
  let out = coreMaskValue(value, 0, undefined, switchState);
  if (!checkObjectPatientData(out, { tier: CORE_FILTER_TIER, switchState }).blocked) return out;
  // A name and a number in different fields: the shared masking step clears them, or the capture is withheld.
  const masked = redactObjectPatientData(out, { switchState });
  if (masked.blocked) return null;
  out = masked.value;
  return checkObjectPatientData(out, { tier: CORE_FILTER_TIER, switchState }).blocked ? null : out;
}

export const MASK = PATIENT_MASK;
export const WITHHELD = '[REDACTED:patient_filter_withheld]';
export const VERSION = 3;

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
// Strict mode reads with the older spellings of a number alone, and if all of them find more, reads what that left again.
// A newly read number can take a label or a name with it, and the next field was hidden only because of that label.
const OLDER_SPELLINGS = { names: knownSpellingsSpec(), ids: knownSpellingsSpec(SPEC) };
const OLDER_WHOLE_DOSES = { names: knownSpellingsSpec(undefined, { wholeDoses: true }), ids: knownSpellingsSpec(SPEC, { wholeDoses: true }) };
const ALL_SPELLINGS = { names: undefined, ids: SPEC };
let reading = null;
let foundMore = false; // the first reading met text that all the spellings together would mask differently
function readTwice(mask, value) {
  if (reading) return mask(value); // a text or field inside one that is being read
  try {
    reading = OLDER_SPELLINGS;
    foundMore = false;
    const older = mask(value);
    if (!foundMore || older === null || older === WITHHELD) return older;
    reading = OLDER_WHOLE_DOSES;
    const whole = mask(value);
    reading = ALL_SPELLINGS;
    return mask(showsNoMore(whole, older) ? whole : older);
  } finally {
    reading = null;
  }
}
const ZERO_WIDTH = /[\u200B-\u200F\u202A-\u202E\u2060\uFEFF]/g;
const GAP = ZERO_WIDTH.source + '*';
// Require an internal split. Invisible separators elsewhere must not turn a UUID into an ID.
const SPLIT_ID = new RegExp('\\b[A-Za-z](?=\\d{0,6}' + ZERO_WIDTH.source + ')(?:' + GAP + '\\d){7}\\b');
const SPLIT_LABEL = new RegExp('(?<![a-z0-9])(?:m' + GAP + 'r' + GAP + 'n|d' + GAP + 'o' + GAP + 'b)(?![a-z0-9])', 'gi');
const joinLabels = text => text.replace(SPLIT_LABEL, label => label.replace(ZERO_WIDTH, ''));

// Keys whose value is an identifier whatever it looks like (`mrn: "1234567"`, `dob: "1980-01-01"`, `umrn: 1234567`).
// One list, used both for parsed objects and for `key: value` pairs written inside text.
const ID_KEY =
  'u?mrns?|urn?s?|medicare|ihi|ndis|dva|mha|dob|d\\.o\\.b|date[-_ ]?of[-_ ]?birth|birth[-_ ]?date|' +
  '(?:patient|client|pt|hospital)[-_ ]?(?:id|ids|no|num|number|umrn|mrn|urn|dob)|' +
  '(?:u?mrn|urn|ur|medicare|ihi|ndis|dva|mha)[-_ ]?(?:no|num|number|id|ref|card)|medical[-_ ]?record[-_ ]?(?:no|num|number)';
// A parsed key counts when any run of its words is an identifier key: `mrn#`, `patientMrn`, `mrn_value`, `UR Number`.
const ID_KEY_WORDS_RE = new RegExp(`(?:^|_)(?:${ID_KEY})(?=_|$)`, 'i');
function isIdKey(key) {
  if (typeof key !== 'string' || !key) return false;
  const words = joinLabels(key).replace(/([a-z0-9])([A-Z])/g, '$1_$2').split(/[^A-Za-z0-9.]+/).filter(Boolean).join('_');
  return ID_KEY_WORDS_RE.test(words);
}

// An identifier label written in prose, a table, a tag or a key (review of PR 326, second round): the keys above and
// their spelled-out forms ("medical record number", "UR number", "date of birth"). Word-bounded, any case; a label
// straight after a URL escape (`%22mrn`) or a `\n`, `\r` or `\t` escape (`\nmrn`) also counts.
const LABEL =
  `${ID_KEY}|medical\\s+record(?:\\s+(?:no|num|number))?|u\\.?r\\.?\\s*(?:no|num|number)|` +
  'date\\s+of\\s+birth|birth\\s*date|(?:patient|client|hospital)\\s+(?:id|no|num|number)|national\\s+disability\\s+insurance';
const LABEL_RE = new RegExp(`(?:(?<=%[0-9A-Fa-f]{2})|(?<=\\\\[nrt])|(?<![A-Za-z0-9]))(?:${LABEL})(?![A-Za-z0-9])`, 'gi');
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
// NEAR characters after an identifier label is masked. Third round: a mask already written counts as six characters in
// that window (masks are longer than what they replace), and a list after one label (`MRNs: <n>, <n>, <n>, …`, one per
// line, or a bulleted list) is masked as one unit, however long.
const NEAR = 40;
const MASKED_WIDTH = 6; // a mask stands for at least a six-digit run when the window is measured
const MONTHS = '(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\\.?';
const MONTH_FIRST_DATE = `${MONTHS}\\s+\\d{1,2}(?:st|nd|rd|th)?,?\\s+\\d{2,4}`;
const RUN =
  `\\d{1,2}[/.\\-]\\d{1,2}[/.\\-]\\d{2,4}|\\d{1,2}\\s+${MONTHS}\\s+\\d{2,4}|${MONTH_FIRST_DATE}|\\d(?:[ .\\-/]?\\d){5,}`;
const MASK_SRC = PATIENT_MASK.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const NEAR_RUN_RE = new RegExp(`${MASK_SRC}|${RUN}`, 'gi');
const LIST_NEXT_RE = new RegExp(
  `[ \\t]*(?:[,;/&+]|\\band\\b|\\bor\\b)?[ \\t]*(?:\\r?\\n[ \\t]*(?:[-*\\u2022][ \\t]+)?)?(?:${MASK_SRC}|${RUN})`, 'iy');
function maskNearLabels(text) {
  const ranges = [];
  let covered = 0;
  LABEL_RE.lastIndex = 0;
  let m;
  while ((m = LABEL_RE.exec(text))) {
    const from = m.index + m[0].length;
    const windowText = text.slice(from, from + NEAR + 64 + 6 * MASK.length);
    NEAR_RUN_RE.lastIndex = 0;
    let shrink = 0;
    let r;
    while ((r = NEAR_RUN_RE.exec(windowText)) && r.index - shrink < NEAR) {
      const isMask = r[0] === MASK;
      if (isMask) shrink += MASK.length - MASKED_WIDTH;
      const start = from + r.index;
      if (start < covered) continue;
      let end = start + r[0].length;
      if (!isMask && r.index + r[0].length === windowText.length) {
        // The run reaches past the window: take all of it.
        const sticky = new RegExp(RUN, 'iy');
        sticky.lastIndex = start;
        end = start + (sticky.exec(text)?.[0].length ?? r[0].length);
      }
      // The rest of a list after the label: further runs separated by commas, semicolons, "and", spaces or one newline.
      for (let next; (LIST_NEXT_RE.lastIndex = end), (next = LIST_NEXT_RE.exec(text)) && next[0].length;) end += next[0].length;
      if (!isMask || end > start + r[0].length) ranges.push([start, end]);
      covered = Math.max(covered, end);
    }
  }
  return maskRanges(text, ranges, () => MASK);
}

// A number with an identifier label straight after it: `1234567 (MRN)`, `1234567 - UR`, `1980-01-02 [DOB]`.
const NUMBER_RE = /\d(?:[ .\-/]?\d)*/g;
const LABEL_AFTER_RE = new RegExp(`[ \\t]*[(\\[:\\-\u2013]?[ \\t]*(?:${LABEL})(?![A-Za-z0-9])`, 'iy');
function maskLabelAfter(text) {
  if (!new RegExp(LABEL_RE.source, 'i').test(text)) return text;
  const ranges = [];
  NUMBER_RE.lastIndex = 0;
  let m;
  while ((m = NUMBER_RE.exec(text))) {
    if ((m[0].match(/\d/g) || []).length < 4) continue;
    LABEL_AFTER_RE.lastIndex = m.index + m[0].length;
    if (LABEL_AFTER_RE.test(text)) ranges.push([m.index, m.index + m[0].length]);
  }
  return maskRanges(text, ranges, () => MASK);
}

// A month-first date of birth (`DOB: Jan 2, 1980`) is masked before `key: value` masking splits it at its comma.
const MONTH_FIRST_DOB_RE = new RegExp(
  `((?<![A-Za-z0-9])(?:dob|d\\.o\\.b\\.?|date\\s+of\\s+birth|birth\\s*date|date[-_]of[-_]birth|birth[-_]date)(?![A-Za-z0-9])[^\\n\\d]{0,${NEAR}}?)${MONTH_FIRST_DATE}`,
  'gi');
const maskMonthFirstDob = (text) => text.replace(MONTH_FIRST_DOB_RE, `$1${MASK}`);

// Replace each range (merged where they overlap) with what `replace` makes of its text.
function maskRanges(text, ranges, replace) {
  if (!ranges.length) return text;
  ranges.sort((a, b) => a[0] - b[0]);
  let out = '';
  let last = 0;
  for (let i = 0; i < ranges.length; i++) {
    let [s, e] = ranges[i];
    if (e <= last) continue;
    s = Math.max(s, last);
    while (i + 1 < ranges.length && ranges[i + 1][0] < e) e = Math.max(e, ranges[++i][1]);
    out += text.slice(last, s) + replace(text.slice(s, e));
    last = e;
  }
  return out + text.slice(last);
}

// Tables (CSV, TSV, semicolon-separated or Markdown): a header row with an identifier column ("MRN", "Date of birth")
// masks every digit run in that column on the rows that follow, until a row without the separator. Third round of
// review: query-tool output too. A rule or border line (psql `-----+-----`, MySQL `+-----+`, Markdown `|---|`, sqlite
// `----  ----`) keeps the table going, and the header just above a rule is mapped onto character offsets from the
// rule's segments, so rows without a separator (one-column psql) are masked by position. A whitespace-aligned header
// (pandas, `column -t`, `docker`-style listings) is mapped the same way from its own fields. Offset-mapped columns are
// masked on every following line until a blank line or a row-count footer: any field (text between runs of two or more
// spaces) that overlaps an identifier column has its digits masked, so right- or left-aligned values are both caught.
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
// Box-drawing tables (polars, rich, tabulate's fancy_grid): vertical strokes (`│ ┆ ║`) are cell separators, horizontal
// strokes (`─ ═`) are rule characters and corners and junctions (`╞ ╪ ╡ ┼ ┌ ┘ …`) are `+`. Each is one UTF-16 unit, so
// offsets in the normalised line are offsets in the original.
const BOX_VERTICAL = new Set([...'\u2502\u2503\u2506\u2507\u250A\u250B\u254E\u254F\u2551']);
const BOX_HORIZONTAL = new Set([...'\u2500\u2501\u2504\u2505\u2508\u2509\u254C\u254D\u2550']);
const BOX_RE = /[\u2500-\u257F]/g;
const normBox = (line) =>
  line.replace(BOX_RE, (c) => (BOX_VERTICAL.has(c) ? '|' : BOX_HORIZONTAL.has(c) ? '-' : '+'));
const cellText = (line, [s, e]) => line.slice(s, e).trim().replace(/^["']|["']$/g, '').trim();
const isLabelCell = (t) => LABEL_ONLY_RE.test(t.replace(/[#:]$/, '').trim());
const RULE_LINE_RE = /^[ \t]*[-+=:|][-+=:| \t]*$/;
const isRuleLine = (line) => RULE_LINE_RE.test(line) && /[-=]/.test(line);
const FOOTER_RE = /^\s*(?:\(\d+ rows?\)|\d+ rows? in set\b.*|Empty set\b.*)$/i;
const LABEL_TEST_RE = new RegExp(LABEL_RE.source, 'i');
const ALL_WORDS_RE = /^[ \t]*[A-Za-z_][\w#.]*(?:[ \t]+[A-Za-z_][\w#.]*)+[ \t]*$/;
// Fields of a whitespace-aligned line: text between runs of two or more spaces, or tabs.
function wsFields(line) {
  const out = [];
  const re = /\S+(?: \S+)*/g;
  let m;
  while ((m = re.exec(line))) out.push([m.index, m.index + m[0].length]);
  return out;
}
// Identifier columns of the header just above a rule line, as character spans taken from the rule's segments.
function ruleSpans(rule, header) {
  if (!header || !LABEL_TEST_RE.test(header)) return [];
  const spans = [];
  const re = /[-=:]+/g;
  let m;
  while ((m = re.exec(rule))) {
    const span = [m.index, m.index + m[0].length];
    if (isLabelCell(header.slice(...span).replace(/^[\s|]+|[\s|]+$/g, ''))) spans.push(span);
  }
  return spans;
}
// Identifier columns of a whitespace-aligned header line (`name  mrn  dob`, or single-spaced words only).
function headerSpans(line) {
  const fields = wsFields(line);
  if (fields.length >= 2) {
    const spans = fields.filter((f) => isLabelCell(line.slice(...f)));
    if (spans.length) return spans;
  }
  if (!ALL_WORDS_RE.test(line)) return [];
  const spans = [];
  const re = new RegExp(LABEL_RE.source, 'gi');
  let m;
  while ((m = re.exec(line))) spans.push([m.index, m.index + m[0].length]);
  return spans;
}
function maskTableColumns(text) {
  if (!LABEL_TEST_RE.test(text)) return text;
  const lines = text.split('\n');
  let sep = '';
  let cols = null;
  let spans = null;
  let prev = '';
  let changed = false;
  for (let n = 0; n < lines.length; n++) {
    const original = lines[n];
    const line = normBox(original);
    if (isRuleLine(line)) {
      const ruled = ruleSpans(line, prev);
      for (const r of ruled) {
        if (!spans) spans = [];
        if (!spans.some(([s, e]) => s === r[0] && e === r[1])) spans.push(r);
      }
      // Many different rules in one table: cover them all with one span (masks more, stays linear).
      if (spans && spans.length > 32) spans = [[Math.min(...spans.map((x) => x[0])), Math.max(...spans.map((x) => x[1]))]];
      prev = line;
      continue;
    }
    if (cols || spans) {
      const ranges = [];
      let row = false;
      if (cols && line.includes(sep)) {
        row = true;
        const cells = splitCells(line, sep);
        for (const c of cols) if (cells[c]) ranges.push(cells[c]);
      } else if (spans && line.trim() && !FOOTER_RE.test(line)) {
        row = true;
        for (const f of wsFields(line)) if (spans.some(([s, e]) => f[0] < e && f[1] > s)) ranges.push(f);
      }
      if (row) {
        const masked = maskRanges(original, ranges, maskDigitRuns);
        if (masked !== original) { lines[n] = masked; changed = true; }
        prev = line;
        continue;
      }
      cols = null;
      spans = null;
    }
    prev = line;
    if (!LABEL_TEST_RE.test(line)) continue;
    for (const s of ['\t', '|', ';', ',']) {
      if (!line.includes(s)) continue;
      const cells = splitCells(line, s);
      const hits = cells.map((c, i) => (isLabelCell(cellText(line, c)) ? i : -1)).filter((i) => i >= 0);
      if (hits.length) { sep = s; cols = hits; break; }
    }
    if (!cols) {
      const found = headerSpans(line);
      if (found.length) spans = found;
    }
  }
  return changed ? lines.join('\n') : text;
}

// Identifier blocks (review of PR 326, fourth round). pandas puts an identifier where no column logic sees it: as the
// index (`df.groupby('mrn')`, `df.set_index('mrn')`: an index-name line `mrn` under the header) or as a Series whose
// `Name: mrn, dtype: int64` footer comes after the values. So a block of lines up to a blank line that holds an
// identifier header (a table or aligned header with an identifier column), a bare identifier label line or such a
// footer has every six-plus-digit run (spaces, dashes, dots or slashes allowed between digit groups) and every date in
// it masked, wherever they sit in the block. Lines also break at a `\n` written as an escape (JSON text that could not
// be parsed), and a line-number prefix from a file read (`    12→`) is ignored when the lines are looked at.
const BREAK_RE = /\r?\n|\\+(?:r\\+)?n/g;
const LINE_NO_RE = /^(?: *\d+\u2192| +\d+\t)/;
const FOOTER_NAME_RE = /^Name:\s*([^,]+?)\s*(?:,|$)/;
const BLOCK_RUN_RE = new RegExp(RUN, 'gi');
function isIdBlockLine(raw) {
  const line = normBox(raw.replace(LINE_NO_RE, ''));
  if (!LABEL_TEST_RE.test(line)) return false;
  const t = line.trim();
  if (isLabelCell(t)) return true;
  const footer = FOOTER_NAME_RE.exec(t);
  if (footer && (isLabelCell(footer[1]) || isIdKey(footer[1]))) return true;
  for (const s of ['\t', '|', ';', ',']) {
    if (line.includes(s) && splitCells(line, s).some((c) => isLabelCell(cellText(line, c)))) return true;
  }
  return headerSpans(line).length > 0;
}
function maskIdBlocks(text) {
  if (!LABEL_TEST_RE.test(text)) return text;
  const ranges = [];
  let blockStart = -1;
  let blockEnd = 0;
  let hit = false;
  const close = () => { if (hit) ranges.push([blockStart, blockEnd]); blockStart = -1; hit = false; };
  BREAK_RE.lastIndex = 0;
  for (let start = 0; start <= text.length;) {
    const br = BREAK_RE.exec(text);
    const end = br ? br.index : text.length;
    const line = text.slice(start, end);
    if (!line.replace(LINE_NO_RE, '').trim()) close();
    else {
      if (blockStart < 0) blockStart = start;
      blockEnd = end;
      if (!hit && isIdBlockLine(line)) hit = true;
    }
    if (!br) break;
    start = br.index + br[0].length;
  }
  close();
  return maskRanges(text, ranges, (block) => block.replace(BLOCK_RUN_RE, MASK));
}

// Text that is itself JSON (an object or array) is parsed, masked field by field and written back in the same layout.
function maskJsonText(text, depth, switchState) {
  const trimmed = text.trim();
  if (!/^[[{]/.test(trimmed) || !/[\]}]$/.test(trimmed)) return text;
  let parsed;
  try { parsed = JSON.parse(trimmed); } catch { return text; }
  if (!parsed || typeof parsed !== 'object') return text;
  const indent = /^[[{]\s*\n([ \t]+)/.exec(trimmed)?.[1] || (/\n/.test(trimmed) ? 2 : undefined);
  const lead = text.slice(0, text.indexOf(trimmed[0]));
  const tail = text.slice(text.lastIndexOf(trimmed[trimmed.length - 1]) + 1);
  return lead + JSON.stringify(maskValue(parsed, '', depth + 1, switchState), null, indent) + tail;
}

/** Mask one piece of capture text. Never returns text that still holds a known identifier. */
export function maskCaptureText(text, depth = 0) {
  if (typeof text !== 'string' || !text) return text;
  const switchState = resolveMemorySwitchState();
  if (!switchState.patient) return depth > 64 ? WITHHELD : coreMaskText(text, undefined, switchState);
  if (!coreFilterStrict()) return depth > 64 ? WITHHELD : coreMaskText(text, undefined, switchState);
  return hideDoseRests(readTwice((t) => strictText(t, depth, switchState), text), text);
}

// The digit masks above can take the first figure of a dose with the number ("MRN 1234567 5-10 mg" kept "-10 mg", which
// reads as another dose). The rest of such a dose is hidden too. This runs on the finished result and only takes text
// away, so nothing that was masked or withheld can come back.
const DOSE_START_RE = /(?:(?<!\d|\d[.,/])\d+(?:[.,]\d+)?[ \t\u00a0]?[-:/x\u00d7\u2013]|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten)[ \t]+point)[ \t\u00a0]?$/i;
function hideDoseRests(masked, original) {
  if (typeof masked === 'string') {
    if (masked === original || masked === WITHHELD) return masked;
    const parts = masked.split(MASK);
    const known = new Map(); // each different piece is looked up in the original once
    const followsFigure = typeof original === 'string' ? doseLookup(original) : () => true;
    const out = [parts[0]];
    for (let i = 1; i < parts.length; i += 1) {
      const lead = /^(?:[)\]}]| ?-?&gt;|e(?=\d))/.exec(parts[i])?.[0] ?? '';
      const after = parts[i].slice(lead.length);
      let rest = lead.endsWith('&gt;') ? restOfDose(`>${after}`) - 1 : restOfDose(after);
      if (rest > 0) {
        rest += lead.length;
        const piece = parts[i].slice(0, rest);
        // "MRN 1234567, 10 mg" and "MRN 1234567 Dose reduced": no figure went with the number, so the words stay.
        if (!known.has(piece)) known.set(piece, followsFigure(piece));
        if (!known.get(piece)) rest = 0;
      } else rest = 0;
      if (rest) {
        // Only the end of the piece before the mask is looked at, so that long notes stay fast.
        const last = out[i - 1];
        const from = Math.max(0, last.length - 40);
        out[i - 1] = last.slice(0, from) + last.slice(from).replace(DOSE_START_RE, '');
      }
      out.push(parts[i].slice(rest));
    }
    return out.join(MASK);
  }
  if (Array.isArray(masked)) return masked.map((v, i) => hideDoseRests(v, Array.isArray(original) ? original[i] : undefined));
  if (masked && typeof masked === 'object') {
    return Object.fromEntries(Object.entries(masked).map(([k, v]) => [k, hideDoseRests(v, original?.[k])]));
  }
  return masked;
}
// Whether `piece` somewhere stands straight after a figure that is not needed for the number: five digits or more come
// before that figure ("1234567 5", "123 4567 25000", but not "123 4567").
const FIGURES_BEFORE_RE = /(?:\d+[^\dA-Za-z]{1,4})*\d+(?=[^\dA-Za-z]{0,3}$)/;
// "URN: 12345678 5 mg, 30 mg": the value was masked up to its comma, and the first dose with it.
const UNIT_WORDS = '(?:m?c?g|\\u00b5g|\\u03bcg|units?|iu|ml|tab(?:let)?s?|cap(?:sule)?s?|puffs?|drops?|%)';
const DOSE_BEFORE_RE = new RegExp(`\\d[ \\t\\u00a0]?${UNIT_WORDS}$`, 'i');
// "heparin 5000-10000 units then 1000 units": the first figures were masked, and a second dose follows their unit.
const SECOND_DOSE_RE = new RegExp(`^[ \\t\\u00a0]?${UNIT_WORDS}(?![A-Za-z])[^\\d]*\\d`, 'i');
function followsDoseAt(original, at) {
  const before = original.slice(Math.max(0, at - 40), at);
  if (DOSE_BEFORE_RE.test(before)) return true;
  const figures = FIGURES_BEFORE_RE.exec(before)?.[0].match(/\d+/g);
  // A figure of up to four digits that stands alone is no number either ("5 to 10 mg", with the "10" masked).
  return Boolean(figures && (figures.slice(0, -1).join('').length >= 5 || (figures.length === 1 && figures[0].length <= 4)));
}
// Says whether a piece follows such a figure anywhere in the original, or isn't in the original at all. The places are
// listed once for each first character, so that a long note doesn't take the square of its length.
const LOOKUP_LENGTH = 40; // longer pieces are compared by their start
const LOOKUP_BUDGET = 50_000_000; // characters searched before an unplaced piece is simply hidden
function doseLookup(original) {
  const places = new Map();
  const starts = new Map();
  let from = 0;
  let budget = LOOKUP_BUDGET;
  const startsAfterFigure = (piece) => {
    const first = piece[0];
    if (!places.has(first)) {
      const found = [];
      for (let at = original.indexOf(first); at >= 0; at = original.indexOf(first, at + 1)) {
        if (/[\dA-Za-z%]/.test(original.slice(Math.max(0, at - 4), at)) && followsDoseAt(original, at)) found.push(at);
      }
      places.set(first, found);
    }
    const start = piece.slice(0, LOOKUP_LENGTH);
    const key = first + start.length;
    if (!starts.has(key)) starts.set(key, new Set(places.get(first).map((at) => original.slice(at, at + start.length))));
    return starts.get(key).has(start);
  };
  return (piece) => {
    if (SECOND_DOSE_RE.test(piece) || startsAfterFigure(piece)) return true;
    // The pieces come in order, so the search goes on from the last one before it starts again at the top.
    let at = original.indexOf(piece, from);
    budget -= (at < 0 ? original.length : at) - from;
    if (at < 0 && budget > 0) {
      at = original.indexOf(piece);
      budget -= at < 0 ? original.length : at;
    }
    if (at < 0) return true;
    from = at;
    return budget <= 0;
  };
}

function strictText(text, depth, switchState) {
  if (depth > 64) return WITHHELD;
  const masked = maskText(text, depth, switchState);
  // Finish the original name and identifier scan before suppressing a record.
  // Nested strings are screened at their enclosing record boundary.
  if (masked === WITHHELD || !mayHaveKey(text)) return masked;
  const parsed = decodeRecord(text);
  if (parsed !== undefined) {
    if (!hasIdentifierKey(parsed)) return masked;
    const out = decodeRecord(masked);
    if (!alignedRecords(parsed, out)) return WITHHELD;
    return JSON.stringify(screenRecords(parsed, out));
  }
  if (!text.includes('\n')) return masked;
  const lines = text.split('\n');
  const out = masked.split('\n');
  for (const [start, end] of keyedBlocks(lines)) {
    if (lines.length !== out.length) return WITHHELD;
    out.fill(JSON.stringify(WITHHELD), start, end);
  }
  for (let i = 0; i < lines.length; i++) {
    if (!hasIdentifierKey(lines[i])) continue;
    if (lines.length !== out.length) return WITHHELD;
    out[i] = JSON.stringify(WITHHELD);
  }
  return out.join('\n');
}

function maskText(text, depth, switchState = resolveMemorySwitchState()) {
  text = maskLabelAfter(maskNearLabels(maskIdBlocks(maskTableColumns(maskKeyedText(maskMonthFirstDob(maskJsonText(text, depth, switchState)))))));
  const out = maskIdentifiersOrWithhold(text, reading, switchState);
  if (reading === OLDER_SPELLINGS && !foundMore) foundMore = maskIdentifiersOrWithhold(text, ALL_SPELLINGS, switchState) !== out;
  return out;
}

function maskIdentifiersOrWithhold(text, { names, ids }, switchState) {
  const named = redactObjectPatientData(text, { spec: names, switchState });
  let out = named.blocked ? MASK : named.changed ? named.value : text;
  out = redactPatientData(out, { tier: 'store_send', spec: ids, replacement: MASK, switchState }).text;
  const blocked = value => checkObjectPatientData(value, { tier: 'store_send', spec: ids, switchState }).blocked;
  if (blocked(out)) return WITHHELD;
  // Check joined and separated zero-width characters without rewriting safe text.
  const spaced = out.replace(/_/g, ' ');
  const joined = spaced.replace(ZERO_WIDTH, '');
  if (joined !== out && blocked(joined)) return WITHHELD;
  if (joined === spaced) return out;
  if (SPLIT_ID.test(spaced) || blocked(spaced.replace(ZERO_WIDTH, ' '))) return WITHHELD;
  const labels = joinLabels(out);
  return labels !== out && maskKeyedText(labels) !== labels ? WITHHELD : out;
}

// FHIR-style pairs: an object whose type, system, code or label names an identifier (`{"type":"MRN","value":"…"}`,
// `{"system":"…/ihi/1.0","value":"…"}`, `{"type":{"coding":[{"code":"MR"}]},"value":"…"}`) has its value masked.
const PAIR_LABEL_KEY = /^(?:type|system|code|name|label|kind|use|text|display|key|field|id_?type|identifier_?type|coding)$/i;
const PAIR_VALUE_KEY = /^(?:value|values|number|no|num|identifier|id|data)$/i;
function namesIdentifier(value, depth = 0) {
  if (depth > 4) return false;
  if (typeof value === 'string') return isIdLabel(value) || isIdLabel(joinLabels(value));
  if (Array.isArray(value)) return value.some((v) => namesIdentifier(v, depth + 1));
  if (value && typeof value === 'object') {
    return Object.entries(value).some(([k, v]) =>
      (/^code$/i.test(k) && typeof v === 'string' && /^(?:MR|MC|MA|JHN)$/.test(v.trim())) ||
      (PAIR_LABEL_KEY.test(k) && namesIdentifier(v, depth + 1)));
  }
  return false;
}

// A list of text lines, each but the last ending in a newline (a Jupyter notebook's outputs and sources), is one text:
// it is masked as a whole, so a pandas table split across the list keeps its header and footer, and split back into lines.
const isLineList = (value) =>
  value.length > 1 && value.every((v, i) => typeof v === 'string' && (i === value.length - 1 || v.endsWith('\n')));

function maskValue(value, key = '', depth = 0, switchState = resolveMemorySwitchState()) {
  if (depth > 64) return WITHHELD;
  if (isIdKey(key)) return maskIdSubtree(value, depth);
  if (typeof value === 'string') return maskText(value, depth, switchState);
  if (Array.isArray(value) && isLineList(value)) {
    const masked = depth >= 64 ? WITHHELD : maskText(value.join(''), depth + 1, switchState);
    return masked === WITHHELD ? [WITHHELD] : masked.split(/(?<=\n)/);
  }
  if (Array.isArray(value)) return value.map((item) => maskValue(item, key, depth + 1, switchState));
  if (value && typeof value === 'object') {
    const pair = Object.entries(value).some(([k, v]) => PAIR_LABEL_KEY.test(k) && namesIdentifier(v));
    const out = {};
    for (const [k, v] of Object.entries(value)) {
      out[k] = pair && PAIR_VALUE_KEY.test(k) ? maskIdSubtree(v, depth + 1) : maskValue(v, k, depth + 1, switchState);
    }
    return out;
  }
  return value;
}

// An object needs an opening brace (possibly Unicode-escaped in a string).
const mayHaveKey = text => (text.includes('{') || text.includes('\\u')) && /\d/.test(text);

function decodeRecord(text, scalar = false) {
  const s = text.trim();
  if (!s) return undefined;
  const end = s[0] === '{' ? '}' : s[0] === '[' ? ']' : s[0] === '"' ? '"' : '';
  if (end ? !s.endsWith(end) : !scalar || !/^(?:-?\d|true$|false$|null$)/.test(s)) return undefined;
  // Keep C's JSONL framing for lines with a BOM. Key detection still trims it.
  try { return JSON.parse(scalar ? text : s); } catch { return undefined; }
}

// A pretty-printed object after a preamble can span several notebook lines.
// Require standalone outer braces at column zero and a complete JSON parse.
// An array can hold independent records, so don't infer a boundary around it.
function keyedBlocks(lines, depth = 0) {
  const ranges = [];
  let start = -1;
  for (let i = 0; i < lines.length; i++) {
    const token = lines[i].trimEnd();
    if (token === '{' || token === '\uFEFF{') start = i;
    if (start < 0 || token !== '}') continue;
    const block = lines.slice(start, i + 1).join('\n');
    const doc = mayHaveKey(block) && decodeRecord(block);
    if (doc && hasIdentifierKey(doc, depth + 1)) ranges.push([start, i + 1]);
    start = -1;
  }
  return ranges;
}

// Match only a whole identifier key, never a business field containing one.
function hasIdentifierKey(value, depth = 0) {
  if (depth > 64) return true;
  if (typeof value === 'string') {
    if (!mayHaveKey(value)) return false;
    const decoded = decodeRecord(value);
    if (decoded !== undefined) return hasIdentifierKey(decoded, depth + 1);
    if (!value.includes('\n')) return false;
    const lines = value.split('\n');
    return lines.some(line => hasIdentifierKey(line, depth + 1)) || keyedBlocks(lines, depth).length > 0;
  }
  if (Array.isArray(value)) {
    return value.some(item => hasIdentifierKey(item, depth + 1)) ||
      (isLineList(value) && hasIdentifierKey(value.join(''), depth + 1));
  }
  if (!value || typeof value !== 'object') return false;
  return Object.entries(value).some(([key, item]) =>
    /^[\s_]*[a-z]\d{7}[\s_]*$/i.test(key.replace(ZERO_WIDTH, '')) ||
    (/^\s*[[{"]/.test(key) && hasIdentifierKey(key, depth + 1)) || hasIdentifierKey(item, depth + 1));
}

// A notebook list is joined and split into physical lines during masking.
// Equal lengths alone do not prove that those lines still match input elements.
function alignedRecords(rows, out) {
  if (!Array.isArray(rows) || !Array.isArray(out) || rows.length !== out.length) return false;
  if (!isLineList(rows)) return true;
  return rows.every(row => row.length && !row.slice(0, -1).includes('\n')) &&
    decodeRecord(rows.join('')) === undefined;
}

function screenRecords(rows, out) {
  const records = out.map((record, i) => hasIdentifierKey(rows[i]) ? WITHHELD : record);
  if (isLineList(rows)) {
    for (const [start, end] of keyedBlocks(rows)) records.fill(WITHHELD, start, end);
  }
  return records;
}

/** Mask a whole structured capture (an entry, or a list of entries). Returns null when it cannot be cleared. */
export function maskCaptureValue(value) {
  const switchState = resolveMemorySwitchState();
  if (!switchState.patient) return coreCaptureValue(value, switchState);
  if (!coreFilterStrict()) return coreCaptureValue(value, switchState);
  return hideDoseRests(readTwice((v) => strictValue(v, switchState), value), value);
}

function strictValue(value, switchState) {
  const out = maskValue(value, '', 0, switchState);
  if (checkObjectPatientData(out, { tier: 'store_send', spec: reading.ids, switchState }).blocked) return null;
  if (alignedRecords(value, out)) return screenRecords(value, out);
  return hasIdentifierKey(value) ? null : out;
}

/**
 * Mask a v5 session payload: transcript records, one JSON object per line (lines that are not JSON are text).
 * All records are checked together, so a name and a number in different records or fields are never missed.
 * If anything is left that looks like an identifier, the whole payload is withheld.
 */
export function maskSessionRaw(raw) {
  if (typeof raw !== 'string') return WITHHELD;
  if (!raw) return raw;
  const lines = raw.split('\n');
  const parts = lines.map((line) => {
    if (!line.trim()) return { kind: 'blank', value: line };
    const value = decodeRecord(line, true);
    return value === undefined ? { kind: 'text', value: line } : { kind: 'json', value };
  });
  const masked = maskCaptureValue(parts.map((p) => (p.kind === 'blank' ? '' : p.value)));
  if (!Array.isArray(masked) || masked.length !== parts.length) return raw.endsWith('\n') ? `${WITHHELD}\n` : WITHHELD;
  if (coreFilterStrict() && mayHaveKey(raw)) {
    for (const [start, end] of keyedBlocks(lines)) masked.fill(WITHHELD, start, end);
  }
  return parts.map((p, i) => (p.kind === 'blank' ? p.value : p.kind === 'json' ? JSON.stringify(masked[i]) : masked[i])).join('\n');
}

// --- Work-mail and patient-lookup hold --------------------------------------------------------------------------------
// WA Health mail is never saved to Supermemory. Once a session has used a mail or patient tool, nothing more from it is
// saved or searched for automatically. The transcript on disk is read, not only the new records, because the plugin sends
// each record once and leaves out <private> turns. Talking about these tools, or reading code that names them, is no use.
const MAIL_TOOL_RE = /outlook|gmail|josh[-_ ]?mail|(?:^|__)mail_|patient|documents_search|health[-_]?wa|wa[-_]?health/i;
// Counts, health checks and Crosswalk's own mail: they return no message.
const NO_MESSAGE_RE = /(?:^|_)(?:status|notifications)$|mail_send_and_manage_subscriptions$/i;
const RESOURCE_TOOL_RE = /^(?:Read|List)McpResource/;
// Tools that reach many places. search_everywhere labels each result with its source, and always lists every source it
// asked, so only a result's own label counts. The others are a use when the request or the answer looks like mail.
const SEARCH_TOOL_RE = /search_everywhere$/i;
const SEARCH_MAIL_RE = /\\*"source\\*"\s*:\s*\\*"[^"\\]*(?:mail|outlook|patient|referral|calendar)/i;
const AGENT_TOOL_RE = /^mcp__[\w-]*(?:composio|hermes|openclaw)/i;
// Josh, 24 Dec 2026 ("significantly less sensitive"): only a mail or patient-lookup action counts, not the words
// "patient", "email" or "MRN" anywhere in a request or answer (Ward Flow work names patients all the time).
// Hermes and OpenClaw read Josh's mail, so a mention of email in their request or answer still counts. Composio is a
// general tool router: only a mail or patient-lookup tool in its request counts, never words in its answer.
const AGENT_MAIL_RE = /wa[-_ ]?health|health[-_. ]wa|outlook|gmail|e-?mail|mailbox|inbox|patient|u?mrn/i;
// A compaction summary that mentions any of these holds the chat (the turns it stands for can't be read).
const SUMMARY_MAIL_RE = /wa[-_ ]?health|health[-_. ]wa|outlook|gmail|e-?mails?\b|mailbox|inbox|patient[-_ ]?lookup|mail_(?:read|search|triage)|u?mrn\b/i;
const COMPOSIO_TOOL_RE = /^mcp__[\w-]*composio/i;
const COMPOSIO_MAIL_RE = /wa[-_ ]?health|health[-_. ]wa|outlook|gmail|mailbox|inbox|patient[-_ ]?lookup|graph\.microsoft|\/me\/messages/i;
// A Composio answer that carries mail fields (Microsoft Graph, Gmail) holds the chat; plain mentions of email do not.
const COMPOSIO_ANSWER_MAIL_RE = /emailAddress|toRecipients|ccRecipients|receivedDateTime|internetMessageId|"labelIds"|wa[-_ ]?health|health[-_. ]wa/i;

const isMailTool = (name) => MAIL_TOOL_RE.test(name) && !NO_MESSAGE_RE.test(name);
const dependsOnUse = (name) => RESOURCE_TOOL_RE.test(name) || SEARCH_TOOL_RE.test(name) || AGENT_TOOL_RE.test(name);

const textOf = (value) => JSON.stringify(value) ?? '';

function readLines(file, onLine) {
  const fd = openSync(file, 'r');
  try {
    const buf = Buffer.alloc(1 << 20);
    const decoder = new StringDecoder('utf8');
    let parts = [];
    for (let n; (n = readSync(fd, buf, 0, buf.length, null)) > 0;) {
      const pieces = decoder.write(buf.subarray(0, n)).split('\n');
      parts.push(pieces[0]);
      for (let i = 1; i < pieces.length; i++) {
        if (onLine(parts.join(''))) return true;
        parts = [pieces[i]];
      }
    }
    const last = parts.join('') + decoder.end();
    return Boolean(last && onLine(last));
  } finally { closeSync(fd); }
}

/**
 * A function that takes transcript lines in order and answers true once a mail or patient tool has been used.
 * `seen.listed` collects the tools of uncertain reach that Claude Code says the chat used, `seen.called` those whose call was read.
 */
export function mailToolWatcher(seen = { listed: new Set(), called: new Set() }) {
  const pending = new Map(); // calls whose answer decides: id -> what to look for
  return (line) => {
    // Claude Code's own list of the tools a chat and its subagents used. A copied chat carries it.
    if (line.includes('"tools-used"')) {
      let entry = null;
      try { entry = JSON.parse(line); } catch { // a damaged list counts only when it names a mail tool (Josh, 24 Dec 2026)
        return (line.match(/"[^"]*"/g) || []).some((q) => isMailTool(q.slice(1, -1)));
      }
      if (entry?.type === 'tools-used' && Array.isArray(entry.tools)) {
        const names = entry.tools.filter((name) => typeof name === 'string');
        names.filter(dependsOnUse).forEach((name) => seen.listed.add(name));
        return names.some(isMailTool);
      }
    }
    if (!line.includes('"tool_use"') && !(pending.size && line.includes('"tool_result"'))) return false;
    let entry;
    // A damaged line: a mail tool's name still counts. Without one it is skipped (Josh, 24 Dec 2026).
    try { entry = JSON.parse(line); } catch {
      // A damaged tool call whose name can't be read, or that names a mail tool, still holds the chat.
      return /"name"\s*:\s*"[^"]*(?:mail|outlook|patient)/i.test(line) || (line.includes('"tool_use"') && !/"name"\s*:\s*"[^"]+"/.test(line));
    }
    const content = entry?.message?.content;
    if (!Array.isArray(content)) return false;
    for (const block of content) {
      if (block?.type === 'tool_use' && typeof block.name === 'string') {
        const { name } = block;
        if (isMailTool(name)) return true;
        seen.called.add(name);
        if (RESOURCE_TOOL_RE.test(name) && MAIL_TOOL_RE.test(textOf(block.input))) return true;
        if (SEARCH_TOOL_RE.test(name)) pending.set(block.id, SEARCH_MAIL_RE);
        if (COMPOSIO_TOOL_RE.test(name)) {
          if (COMPOSIO_MAIL_RE.test(name + textOf(block.input))) return true;
          pending.set(block.id, COMPOSIO_ANSWER_MAIL_RE);
        } else if (AGENT_TOOL_RE.test(name)) {
          if (AGENT_MAIL_RE.test(name + textOf(block.input))) return true;
          pending.set(block.id, AGENT_MAIL_RE);
        }
      } else if (block?.type === 'tool_result' && pending.has(block.tool_use_id)) {
        if (pending.get(block.tool_use_id).test(textOf([block.content, entry.toolUseResult]))) return true;
      }
    }
    return false;
  };
}

function jsonlUnder(dir, depth = 0) {
  if (depth > 8) throw new Error('folders too deep');
  let entries;
  try { entries = readdirSync(dir, { withFileTypes: true }); } catch (err) { if (err?.code === 'ENOENT') return []; throw err; }
  return entries.flatMap((e) => {
    const full = path.join(dir, e.name);
    return e.isDirectory() ? jsonlUnder(full, depth + 1) : e.name.endsWith('.jsonl') ? [full] : [];
  });
}

// Watches a chat's own transcript for what it leaves out. A copied (forked) chat can start at a compaction, without the
// turns the summary came from, and its subagents' transcripts stay under the chat it was copied from.
function gapWatcher() {
  const found = { cut: false, agents: new Set(), summary: '' };
  let started = false;
  const onLine = (line) => {
    if (!line.trim() || (started && !line.includes('"agentId"'))) return false;
    let entry;
    try { entry = JSON.parse(line); } catch { return false; } // a damaged line is skipped (Josh, 24 Dec 2026)
    if (!started && entry?.subtype === 'compact_boundary') { found.cut = true; return false; }
    // The summary that stands in for the turns before a compaction is the first message after it.
    if (!started && found.cut && entry?.type === 'user') found.summary = textOf(entry.message);
    started ||= entry?.type === 'user' || entry?.type === 'assistant';
    if (typeof entry?.toolUseResult?.agentId === 'string') found.agents.add(entry.toolUseResult.agentId);
    return false;
  };
  return { found, onLine };
}

// Transcripts to read for subagents that are not under this chat's own folder: every one in the folder that holds them.
function borrowedTranscripts(projectDir, ids) {
  const wanted = new Set([...ids].map((id) => `agent-${id}.jsonl`));
  const files = [];
  for (const entry of readdirSync(projectDir, { withFileTypes: true })) {
    if (!wanted.size) break;
    const here = entry.isDirectory() ? jsonlUnder(path.join(projectDir, entry.name)) : [path.join(projectDir, entry.name)];
    const hits = here.filter((file) => wanted.has(path.basename(file)));
    if (!hits.length) continue;
    hits.forEach((file) => wanted.delete(path.basename(file)));
    files.push(...here);
  }
  if (wanted.size) throw new Error('a subagent transcript is missing');
  return files;
}

/** True when the session with this transcript, or a subagent of it, used a mail or patient tool. Throws when that can't be told. */
export function sessionUsedMail(transcriptPath) {
  statSync(transcriptPath); // ENOENT when there is none
  const own = transcriptPath.replace(/\.jsonl$/i, '');
  const subagents = own === transcriptPath ? [] : jsonlUnder(own);
  const seen = { listed: new Set(), called: new Set() };
  const usedMail = (file) => readLines(file, mailToolWatcher(seen));
  if (usedMail(transcriptPath) || subagents.some(usedMail)) return true;
  const { found, onLine } = gapWatcher();
  readLines(transcriptPath, onLine);
  // Josh, 24 Dec 2026 ("significantly less sensitive"): a chat that starts from a summary is no longer held for that
  // alone. The summary is read instead, and wording that points at work mail or a patient lookup still holds it.
  if (found.cut && SUMMARY_MAIL_RE.test(found.summary)) return true;
  const names = new Set(subagents.map((file) => path.basename(file)));
  const missing = [...found.agents].filter((id) => !names.has(`agent-${id}.jsonl`));
  if (missing.length && borrowedTranscripts(path.dirname(transcriptPath), missing).some(usedMail)) return true;
  if ([...seen.listed].some((name) => !seen.called.has(name))) throw new Error('a tool call is missing');
  return false;
}

/** Why the plugin must skip this hook run, or null. `input` is what Claude Code hands the hook. */
export function mailHoldReason(input) {
  const event = input?.hook_event_name;
  if (event === 'SessionStart') return null; // sends the project name only
  if (!input?.transcript_path) return 'no-transcript';
  try {
    return sessionUsedMail(input.transcript_path) ? 'work-mail' : null;
  } catch (err) {
    // The first prompt of a new chat comes before its transcript exists: nothing has been read yet.
    return err?.code === 'ENOENT' && event === 'UserPromptSubmit' && !existsSync(input.transcript_path) ? null : 'work-mail-check-failed';
  }
}
