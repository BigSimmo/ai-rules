// The lighter patient filter for the PC guards (Josh typed this rule, 1 Jan 2027, 10:55 pm Perth): hide only labelled
// patient numbers, Medicare numbers and passwords, and let everything else through. Same names as patient-filter.mjs, so a
// guard only changes the file it imports. Mail, the library and public share links keep patient-filter.mjs itself.
//   check*  : for places that can only allow or refuse. Blocked only if patient-filter.mjs refuses AND one of the three
//             kinds is there, so nothing that passed before is refused now.
//   redact* : hides the three kinds and never refuses.
import * as full from './patient-filter.mjs';
import { lightFilter } from './light-filter.mjs';
export * from './patient-filter.mjs';

const WHY = { medicare: 'medicare_number', secret: 'secret' };
// Josh, 2 Jan 2027, 12:41 am: "remove it everywhere it is creating significant friction". The Hub hides patient numbers itself
// before it saves an inbox item, so a second refusal here only got in the way. A password is still refused. Paperclip is NOT
// on this list: it stores what Josh's own agents send in full, and his approval says patient numbers are hidden everywhere.
export const toOwnStore = (tool) => /^edge_inbox_enqueue$/.test(String(tool ?? '').split('__').at(-1));
// A web address can carry the same words as "UMRN%20A1234567", so it is also read decoded.
function decoded(value) {
  const text = typeof value === 'string' ? value : JSON.stringify(value) ?? '';
  if (!/%[0-9a-f]{2}/i.test(text)) return '';
  return text.replace(/\+/g, ' ').replace(/(?:%[0-9a-f]{2})+/gi, (run) => { try { return decodeURIComponent(run); } catch { return ' '; } });
}
function narrow(value, before, tool) {
  if (!before.blocked) return before;
  const kinds = new Set([value, decoded(value)].flatMap((v) => lightFilter(v).hits.map((h) => h.kind)));
  const reasons = before.reasons.filter((r) => (r === 'secret' ? kinds.has('secret')
    : /medicare/.test(r) ? kinds.has('medicare')
      : !/^(?:card_number|bank_account|tax_file_number|passport_number)$/.test(r) && kinds.has('number')));
  // The older rule gave another name to the same thing: still refused, under the plain name.
  if (!reasons.length) for (const k of kinds) if (WHY[k]) reasons.push(WHY[k]);
  const pass = tool && toOwnStore(tool) && !kinds.has('secret');
  return { ...before, blocked: !pass && reasons.length > 0, reasons: pass ? [] : reasons, notices: [] };
}
export const checkPatientData = (text, options) => narrow(typeof text === 'string' ? text : '', full.checkPatientData(text, options));
export const checkObjectPatientData = (value, options) => narrow(value, full.checkObjectPatientData(value, options), options?.tool);
export const checkCoreContent = (text) => checkPatientData(text, { tier: full.CORE_FILTER_TIER });
export const checkObjectCoreContent = (value, { spec } = {}) => checkObjectPatientData(value, { tier: full.CORE_FILTER_TIER, spec });
export function redactPatientData(text) {
  if (typeof text !== 'string' || !text) return { text: typeof text === 'string' ? text : '', redacted: false, reasons: [] };
  const { value, changed, hits } = lightFilter(text, { openJson: false });
  return { text: value, redacted: changed, reasons: [...new Set(hits.map((h) => WHY[h.kind] ?? 'labelled_patient_number'))] };
}
// maskCore is the route that rewrites a live tool call. A real setting must not be swapped for "[password hidden]", so a
// password is hidden there only where the older rule already hid it.
export function redactObjectPatientData(value, { maskCore = false } = {}) {
  const keep = maskCore && !full.checkObjectPatientData(value, { tier: full.PATIENT_WRITE_TIER }).reasons.includes('secret')
    ? (_path, kind) => kind === 'secret' : null;
  const { value: out, changed, hits } = lightFilter(value, { keep });
  const reasons = [...new Set(hits.filter((h) => !h.kept).map((h) => WHY[h.kind] ?? 'labelled_patient_number'))];
  if (!maskCore) return { value: out, changed, blocked: false, reasons };
  // `before` is what the older rule did with this very call, so a guard can tell a new change from one it already made.
  const old = full.redactObjectPatientData(value, { maskCore: true });
  return { value: out, changed, blocked: false, reasons, secret: hits.some((h) => h.kind === 'secret'), before: old.blocked ? (old.reasons.includes('secret') ? 'secret' : 'refused') : old.changed ? 'changed' : 'passed' };
}
// Calls that only write words for someone to read. Anywhere else a hidden password could be stored as the real one.
const parts = (tool) => String(tool).split('__').at(-1).replace(/([a-z])([A-Z])/g, '$1 $2').toLowerCase().split(/[^a-z]+/);
const WORDS = /^(?:memory|memories|comments?|issues?|tasks?|notes?|pages?|documents?|messages?|drafts?|posts?|reply|replies|events?)$/;
const SETTINGS = /^(?:variables?|secrets?|credentials?|passwords?|tokens?|env|config|settings?|webhooks?|users?|vault)$/;
export const savesSettings = (tool) => parts(tool).some((w) => SETTINGS.test(w));
export const writesWords = (tool) => parts(tool).some((w) => WORDS.test(w)) && !savesSettings(tool);
// Colab (Josh, 2 Jan 2027, 2:01 am: "Yes make the Colab check lighter too"). A host that can rewrite a call hides the three
// kinds with redactColab and lets the rest through. A host that can't uses colabPrivacyDecision: refused only if the older rule
// refuses it AND one of the three kinds is there. The PC's Colab server then hides what is left before anything is sent.
// "token = tokens[0]" or "password = args.password1" in a script is code, not a password: hiding it would break the script.
const CODE_VALUE = /^(?:[A-Za-z_]\w*(?:\.\w+)*(?:[[(][^\]()\n]*[\])])+(?:\.\w+)*[\])[(]{0,2}|(?:self|cls|args|opts|options|params|config|conf|cfg|settings|secrets|env|os|userdata)(?:\.[A-Za-z_]\w*)+)$/;
const NOT_TEXT = new Set(['script_path', 'local_path', 'remote_path', 'requirements_path', 'output_path', 'output_image_path', 'files_b64', 'payload_b64', 'session', 'session_name', 'job_id', 'drive_parent_id']);
// A list of Medicare numbers under one heading carries the word only once.
const MEDICARE_LIST = /(?<![\d.+])[2-6]\d{3}[ \t.-]?\d{5}[ \t.-]?\d(?:[ \t/-]?\d)?(?![\d.]*\d)/g;
function colabLight(value) {
  const old = full.checkObjectPatientData(value, { tier: full.PATIENT_WRITE_TIER }).reasons;
  const code = (_path, kind, text) => kind === 'secret' && (!old.includes('secret') || CODE_VALUE.test(text));
  const { value: out, hits } = lightFilter(value, { keep: code });
  const kinds = new Set(hits.filter((h) => !h.kept).map((h) => h.kind));
  const list = (v) => (typeof v === 'string' ? v.replace(MEDICARE_LIST, () => { kinds.add('medicare'); return '[Medicare number hidden]'; })
    : Array.isArray(v) ? v.map(list) : v && typeof v === 'object' ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, list(x)])) : v);
  const shown = old.some((r) => /medicare/.test(r)) || /\bmedicare\b[^\n]{0,25}?\d{4}[\s-]?\d{5}[\s-]?\d\b/i.test(typeof value === 'string' ? value : JSON.stringify(value).replace(/\\[nt]/g, (c) => (c === '\\n' ? '\n' : '\t'))) || (kinds.has('medicare') && /medicare/i.test(JSON.stringify(value))) ? list(out) : out;
  return { value: shown, kinds };
}
export function colabPrivacyDecision(value, options) {
  const before = full.colabPrivacyDecision(value, options);
  if (!before) return null;
  const kinds = new Set([value, decoded(value)].flatMap((v) => [...colabLight(v).kinds]));
  return (before.kind === 'held' ? kinds.has('number') : kinds.size > 0) ? before : null;
}
export function redactColab(value) {
  let changed = false;
  const out = {};
  for (const [k, v] of Object.entries(value)) {
    const shown = NOT_TEXT.has(k) ? null : colabLight({ [k]: v });
    out[k] = shown?.kinds.size ? Object.values(shown.value)[0] : v;
    changed ||= Boolean(shown?.kinds.size);
  }
  return { value: changed ? out : value, changed };
}
