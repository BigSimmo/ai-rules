// Narrow scope for the PC Hermes Notion Task Ledger sweep (12 Dec 2026, JOSA-317..319).
//
// The PC Paperclip dispatch guard (adapters/paperclip-run-helper.mjs hasSensitiveContent) blocks any
// task text that mentions "WA Health" next to a patient/mail word. That stopped the ledger sweep,
// whose rows include ones labelled WA Health. Josh chose to include those rows. This module is the
// ONLY exception: it lets a WA Health label through for a task that carries the ledger-sweep scope
// tag and nothing that looks like mail or a patient record. Everything else stays as strict as before:
//   - the hard patterns (tokens, UMRN/MRN/Medicare/IHI with numbers) are checked first by the caller
//     and are never relaxed here;
//   - WA Health mail stays draft-only/never-send: any mail signal (a health.wa.gov.au address,
//     message headers, or any standalone mail/email/inbox/Outlook word, even in "never read mail")
//     refuses the exception, so the sweep prompt must not mention mail at all;
//   - patient-record signals (DOB, clinical note, referral, discharge summary) refuse it;
//   - the words "patient", "clinical", "UMRN", "MRN", "Medicare" are allowed only inside an exclusion
//     rule ("never copy patient content"), using the shared exclusion check in cloud-dispatch-labels.mjs.
// The scope is status/owner/dedupe fields only; the tag text says so and the sweep prompt must too.
// Any error falls back to "not allowed" (strict).
import { createLabelContext, loadSpec } from './cloud-dispatch-labels.mjs';

export const LEDGER_SWEEP_SCOPE_TAG = '[scope: notion-ledger-status-owner-dedupe]';
const TAG_RE = /\[scope:\s*notion-ledger-status-owner-dedupe\]/i;

const MAIL_SIGNAL_RE =
  /(?:[a-z0-9._%+-]+@health\.wa\.gov\.au\b|\b(?:e-?mails?|mail(?:s|box(?:es)?)?|inbox(?:es)?|outlook)\b|\b(?:subject|from|to|cc|bcc|message-?id)\s*:|\b(?:email\s+body|inbox\s+message|send\s+(?:an?\s+|the\s+)?(?:e-?mail|mail|message|reply)|reply\s+all|forward\s+(?:the\s+)?(?:e-?mail|mail)|outlook\s+drafts?)\b)/i;
const PATIENT_RECORD_RE =
  /\b(?:dob|date\s+of\s+birth|clinical\s+notes?|referrals?|discharge\s+summar(?:y|ies)|progress\s+notes?|diagnos(?:is|es)|medications?\s+list)\b/i;

// Words that may appear only inside an exclusion rule.
const EXCLUSION_ONLY = [
  ['patient_word', /\bpatients?\b/i],
  ['clinical_word', /\bclinical\b/i],
  ['patient_umrn', /\bu?mrns?\b/i],
  ['patient_medicare', /\bmedicare\b/i],
  ['patient_ihi', /\bihi\b/i],
];

let ctx = null;
function context() {
  if (!ctx) {
    const base = loadSpec();
    const patterns = { ...base.patterns };
    for (const [name, rx] of EXCLUSION_ONLY) patterns[name] = rx.source;
    ctx = createLabelContext({ ...base, patterns });
  }
  return ctx;
}

/** { allowed, reason } — whether a WA Health label hit may pass for this ledger-sweep task text. */
export function waHealthLedgerSweepAllowed(text) {
  try {
    const s = String(text ?? '');
    if (!TAG_RE.test(s)) return { allowed: false, reason: 'no_ledger_sweep_scope_tag' };
    if (MAIL_SIGNAL_RE.test(s)) return { allowed: false, reason: 'wa_health_mail_signal' };
    if (PATIENT_RECORD_RE.test(s)) return { allowed: false, reason: 'patient_record_signal' };
    // Check each clause on its own, so an exclusion cue in one clause cannot cover a patient word in
    // the next ("Never copy patient content - WA Health patient Jane"). Splits on sentence ends,
    // dashes, commas, semicolons, colons and new lines; stricter is fine for a status-only sweep.
    for (const clause of s.split(/[.!?;:,\n\r]+|\s[-\u2013\u2014]+\s|[\u2013\u2014]/)) {
      if (!clause.trim()) continue;
      const hit = context().firstBlocking(clause, EXCLUSION_ONLY);
      if (hit) return { allowed: false, reason: hit };
    }
    return { allowed: true, reason: 'notion_ledger_status_sweep' };
  } catch {
    return { allowed: false, reason: 'scope_check_error' };
  }
}
