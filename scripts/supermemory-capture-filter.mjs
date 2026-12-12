// Patient-detail masking for Supermemory automatic captures. The patch that scripts/supermemory-patient-filter.mjs
// writes into the Claude Code Supermemory plugin loads this module (require of an ES module: Node 22.12+ / 20.19+).
//
// Fail closed (review of PR 326, 12 Dec 2026): the plugin's default v5 path hands `redactSecrets` one JSON string at a
// time, so a name in one field and a number in another are never seen together. So every identifier the shared filter
// knows is masked wherever it appears, with or without a name nearby: UMRN-shaped numbers, labelled UMRN/MRN/URN
// numbers, Medicare, IHI, NDIS, DVA, MHA order references and labelled dates of birth. A name next to a number is
// masked as well (the shared rule). Whole capture payloads are also walked field by field, so a bare number under an
// identifier key (`mrn: 1234567`) is masked too, and so is a value after such a key written inside text (JSON in a
// tool result, YAML, `mrn=1234567`). Anything that still looks like an identifier afterwards is withheld.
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
const ID_KEY_RE = new RegExp(`^(?:${ID_KEY})$`, 'i');

// The same keys inside text (review of PR 326: a tool result or file read reaches the capture as one JSON string, so
// `{"mrn":"1234567"}` was never parsed into an object). Matches JSON (compact or pretty-printed, and JSON escaped inside
// another JSON string: `\"mrn\":\"1234567\"`), YAML or plain `mrn: 1234567`, and `mrn=1234567`, any case.
//   1 quote before the key (with any backslashes)  2 the key  3 quote after it  4 separator
//   5,6 a quoted value: its backslashes and quote, the value in 7    8 an unquoted value (to the end of the line or field)
const TEXT_KEY_RE = new RegExp(
  `(?<![A-Za-z0-9_])(\\\\*["']?)(${ID_KEY})(?![A-Za-z0-9_])(\\\\*["']?)([ \\t]*[:=][ \\t]*(?:\\r?\\n[ \\t]*)?)` +
    `(?:(\\\\*)(["'])([^\\n]*?)(?<!\\\\)\\5\\6|([^\\s"'\\\\,;&}\\]<>][^\\n,;&}\\]<>"\\\\]*))`,
  'gi',
);

// Mask every value written after an identifier key in text, when the value holds a digit (as for parsed objects).
function maskKeyedText(text) {
  return text.replace(TEXT_KEY_RE, (all, q1, key, q2, sep, vq, vquote, quoted, bare) => {
    const value = quoted ?? bare ?? '';
    if (!/\d/.test(value)) return all;
    if (quoted !== undefined) return `${q1}${key}${q2}${sep}${vq}${vquote}${MASK}${vq}${vquote}`;
    // An unquoted value after a double-quoted key is a JSON number: quote the mask so the JSON still parses.
    const trailing = bare.match(/\s*$/)[0];
    const masked = q2.endsWith('"') ? `${q2}${MASK}${q2}` : MASK;
    return `${q1}${key}${q2}${sep}${masked}${trailing}`;
  });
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
  text = maskKeyedText(maskJsonText(text, depth));
  const named = redactObjectPatientData(text);
  let out = named.blocked ? MASK : named.changed ? named.value : text;
  out = redactPatientData(out, { tier: 'store_send', spec: SPEC, replacement: MASK }).text;
  return checkObjectPatientData(out, { tier: 'store_send', spec: SPEC }).blocked ? WITHHELD : out;
}

function maskValue(value, key = '', depth = 0) {
  if (depth > 64) return WITHHELD;
  if (ID_KEY_RE.test(key) && (typeof value === 'number' || typeof value === 'bigint' || (typeof value === 'string' && /\d/.test(value)))) {
    return MASK;
  }
  if (typeof value === 'string') return maskCaptureText(value, depth);
  if (Array.isArray(value)) return value.map((item) => maskValue(item, key, depth + 1));
  if (value && typeof value === 'object') {
    const out = {};
    for (const [k, v] of Object.entries(value)) out[k] = maskValue(v, k, depth + 1);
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
