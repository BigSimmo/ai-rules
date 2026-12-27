// Exclusion-aware check for the cloud dispatch label tripwires (Node twin of
// cloud_dispatch_labels.py; keep the two in step). A "UMRN"
// mention is let through only when it is a rule keeping that material out: an exclusion
// word comes shortly before it in the same clause and the clause carries no data.
// Every other mention, and every other pattern, still blocks. Spec: sensitive-patterns.json
// "cloud_dispatch_labels". Any error falls back to the strict check.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const SPEC_PATH = path.join(HERE, 'sensitive-patterns.json');

// Josh, 13 Dec 2026 (batch A): wa_health_label and patient_medicare removed (WA Health content may go to cloud agents; only identifiers are vital).
// Must equal sensitive-patterns.json "cloud_dispatch_labels" (test-cloud-dispatch-labels.mjs checks it).
export const DEFAULT_SPEC = Object.freeze({
  patterns: {
    patient_umrn: '\\bumrns?\\b',
  },
  pattern_flags: 'i',
  clause_boundary_regex: '[.;:!?\\n]',
  max_clause_chars: 240,
  cue_window_words: 8,
  exclusion_cue_regex: "\\b(?:no|never|not|nor|without|exclud(?:e|es|ed|ing)|except|avoid(?:s|ing)?|don['\u2019]t|do\\s+not|must\\s+not)\\b",
  exclusion_cue_flags: 'i',
  enforcement_predicate_regex: '\\b(?:is|are|be|gets?)\\s+(?:masked|redacted|refused|blocked|filtered|scrubbed|stripped)\\b',
  enforcement_predicate_flags: 'i',
  data_veto_regex: '\\d{4,}|@|https?://|["\u201c\u201d]|\\b(?:from|says|said|wrote|writes|subject|re|regarding|attached|dear)\\b',
  data_veto_flags: 'i',
  name_veto_regex: "\\b(?:Dr|Mr|Mrs|Ms|Miss|Prof)\\.?\\s+[A-Z]|\\b[A-Z][A-Za-z'\u2019-]*\\s+[A-Z][A-Za-z'\u2019-]*\\b",
  name_veto_flags: '',
});

const WORD_RE = /[\p{L}\p{N}_'\u2019-]+/gu;
const SYSTEM_PHRASE_RE = /\b(?:WA Health|Edge Hub|Hermes Cloud|OpenClaw Cloud|Paperclip Hub|Google Drive|Agent Ops)\b/g;
const NAME_WORD_RUN_RE = /[A-Za-z'\u2019-]+/g;
const NAME_WORD_RUN_AT_RE = /[A-Za-z'\u2019-]+/y;
const WS_AT_RE = /\s+/y;
const WORD_CHAR_RE = /\w/;
const TITLE_VETO_RE = /\b(?:Dr|Mr|Mrs|Ms|Miss|Prof)\.?\s+[A-Z]/;
const fl = (f) => ((f || '').includes('i') ? 'i' : '');

function isWordAt(text, i) {
  return i >= 0 && i < text.length && WORD_CHAR_RE.test(text[i]);
}

function isAsciiUpper(ch) {
  return ch >= 'A' && ch <= 'Z';
}

function secondWordEnds(text, j) {
  NAME_WORD_RUN_AT_RE.lastIndex = j + 1;
  const m = NAME_WORD_RUN_AT_RE.exec(text);
  const last = m ? j + 1 + m[0].length : j + 1;
  for (let q = j + 1; q <= last; q += 1) {
    if (isWordAt(text, q - 1) !== isWordAt(text, q)) return true;
  }
  return false;
}

/** Linear-time port of _NameVeto from cloud_dispatch_labels.py (JOSA-1166). */
function createNameVeto(regex, flagsText) {
  const rx = new RegExp(regex, fl(flagsText));
  const fast = regex === DEFAULT_SPEC.name_veto_regex && !fl(flagsText);
  return {
    test(text) {
      if (!fast) return rx.test(text);
      if (TITLE_VETO_RE.test(text)) return true;
      NAME_WORD_RUN_RE.lastIndex = 0;
      let run;
      while ((run = NAME_WORD_RUN_RE.exec(text)) !== null) {
        const r = run.index;
        const e = r + run[0].length;
        WS_AT_RE.lastIndex = e;
        const ws = WS_AT_RE.exec(text);
        if (!ws) continue;
        const j = e + ws[0].length;
        if (j >= text.length || !isAsciiUpper(text[j])) continue;
        if (!secondWordEnds(text, j)) continue;
        for (let i = r; i < e; i += 1) {
          if (isAsciiUpper(text[i]) && !isWordAt(text, i - 1)) return true;
        }
      }
      return false;
    },
  };
}

export function loadSpec(specPath = SPEC_PATH) {
  try {
    const data = JSON.parse(fs.readFileSync(specPath, 'utf8'));
    const spec = data && data.cloud_dispatch_labels;
    if (spec && typeof spec === 'object' && spec.patterns && typeof spec.patterns === 'object') {
      return { ...DEFAULT_SPEC, ...spec };
    }
  } catch {
    // fall through to the built-in copy
  }
  return { ...DEFAULT_SPEC };
}

export function createLabelContext(spec = loadSpec()) {
  const names = new Set(Object.keys(spec.patterns));
  const labelRes = Object.values(spec.patterns).map((src) => new RegExp(src, `${fl(spec.pattern_flags)}g`));
  const boundary = new RegExp(spec.clause_boundary_regex, 'g');
  const cue = new RegExp(spec.exclusion_cue_regex, fl(spec.exclusion_cue_flags));
  const enforcement = new RegExp(
    spec.enforcement_predicate_regex ?? DEFAULT_SPEC.enforcement_predicate_regex,
    fl(spec.enforcement_predicate_flags ?? DEFAULT_SPEC.enforcement_predicate_flags),
  );
  const dataVeto = new RegExp(spec.data_veto_regex, fl(spec.data_veto_flags));
  const nameVeto = createNameVeto(spec.name_veto_regex, spec.name_veto_flags);
  const maxClause = Number(spec.max_clause_chars);
  const windowWords = Number(spec.cue_window_words);

  function clauseAround(text, start, end) {
    let left = 0;
    let right = text.length;
    boundary.lastIndex = 0;
    let m;
    while ((m = boundary.exec(text)) !== null) {
      if (m.index + m[0].length <= start) left = m.index + m[0].length;
      else if (m.index >= end) { right = m.index; break; }
      if (m[0].length === 0) boundary.lastIndex += 1;
    }
    return [text.slice(left, right), left];
  }

  function isExclusionMention(text, start, end) {
    const [clause, offset] = clauseAround(text, start, end);
    if (!clause.trim() || clause.length > maxClause) return false;
    let stripped = clause;
    for (const rx of labelRes) stripped = stripped.replace(rx, ' ');
    // Keep dataVeto (including \bfrom\b) intact; allowlist fixed system phrases only for nameVeto.
    const nameStripped = stripped.replace(SYSTEM_PHRASE_RE, ' ');
    if (dataVeto.test(stripped) || nameVeto.test(nameStripped)) return false;
    const leadWords = clause.slice(0, start - offset).match(WORD_RE) || [];
    if (leadWords.length && cue.test(leadWords.slice(-windowWords).join(' '))) return true;
    const trailWords = clause.slice(end - offset).match(WORD_RE) || [];
    if (!trailWords.length) return false;
    if (cue.test(trailWords.slice(0, windowWords).join(' '))) return true;
    return enforcement.test(trailWords.slice(0, windowWords + 4).join(' '));
  }

  function blockingHit(name, rx, text) {
    const s = String(text ?? '');
    const g = new RegExp(rx.source, rx.flags.includes('g') ? rx.flags : `${rx.flags}g`);
    let m;
    while ((m = g.exec(s)) !== null) {
      if (m[0].length === 0) g.lastIndex += 1;
      if (names.has(name) && isExclusionMention(s, m.index, m.index + m[0].length)) continue;
      return true;
    }
    return false;
  }

  function firstBlocking(text, patterns) {
    for (const [name, rx] of patterns) if (blockingHit(name, rx, text)) return name;
    return null;
  }

  return { names, isExclusionMention, blockingHit, firstBlocking };
}

let cached = null;

/** Name of the first [name, RegExp] pattern that blocks text, or null. Strict on any error. */
export function firstBlocking(text, patterns) {
  const list = [...patterns];
  try {
    cached = cached || createLabelContext();
    return cached.firstBlocking(text, list);
  } catch {
    for (const [name, rx] of list) {
      if (new RegExp(rx.source, rx.flags.replace('g', '')).test(String(text ?? ''))) return name;
    }
    return null;
  }
}
