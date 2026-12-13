import test from 'node:test';
import assert from 'node:assert/strict';
import { LEDGER_SWEEP_SCOPE_TAG as TAG, waHealthLedgerSweepAllowed as allowed } from './paperclip-ledger-sweep-scope.mjs';

const ok = (t) => assert.equal(allowed(t).allowed, true, `${t} -> ${allowed(t).reason}`);
const no = (t, reason) => {
  const r = allowed(t);
  assert.equal(r.allowed, false, t);
  if (reason) assert.equal(r.reason, reason, t);
};

test('ledger sweep with the scope tag may include rows labelled WA Health', () => {
  ok(`${TAG} Close ledger rows that are done, including rows labelled WA Health. Status, owner and dedupe fields only.`);
  ok(`${TAG} Include WA Health rows. Never copy patient or clinical content anywhere. Delete nothing.`);
});

test('without the scope tag nothing is relaxed', () => {
  no('Close ledger rows labelled WA Health.', 'no_ledger_sweep_scope_tag');
});

test('WA Health mail stays draft-only: any mail signal refuses the exception', () => {
  no(`${TAG} Include WA Health rows and send an email to the ward.`, 'wa_health_mail_signal');
  no(`${TAG} WA Health row: Subject: roster change`, 'wa_health_mail_signal');
  no(`${TAG} Copy the owner from someone@health.wa.gov.au`, 'wa_health_mail_signal');
  no(`${TAG} WA Health rows: reply all with the status.`, 'wa_health_mail_signal');
  no(`${TAG} Update WA Health rows from Outlook drafts.`, 'wa_health_mail_signal');
  no(`${TAG} Summarise WA Health mail and update the rows.`, 'wa_health_mail_signal');
  no(`${TAG} Read the WA Health inbox for owners.`, 'wa_health_mail_signal');
  no(`${TAG} Close WA Health rows using the e-mail thread.`, 'wa_health_mail_signal');
  no(`${TAG} Check the WA Health mailbox.`, 'wa_health_mail_signal');
});

test('patient-record signals refuse the exception', () => {
  no(`${TAG} WA Health row includes date of birth.`, 'patient_record_signal');
  no(`${TAG} WA Health rows: attach the discharge summary.`, 'patient_record_signal');
  no(`${TAG} WA Health row with a referral.`, 'patient_record_signal');
});

test('patient words are allowed only inside an exclusion rule', () => {
  no(`${TAG} Update the WA Health patient rows.`, 'patient_word');
  no(`${TAG} Copy the UMRN into the owner field.`, 'patient_umrn');
  no(`${TAG} Add the clinical summary to Evidence.`, 'clinical_word');
  ok(`${TAG} WA Health rows included. Never copy patient details.`);
  ok(`${TAG} WA Health rows included. Do not copy any UMRN or Medicare number.`);
  no(`${TAG} Never copy patient content - WA Health patient Jane follow-up`, 'patient_word');
  no(`${TAG} Never copy patient content, then update the patient rows`, 'patient_word');
  no(`${TAG} Do not copy clinical text; add the clinical summary`, 'clinical_word');
});

test('bad input is strict', () => {
  no(null, 'no_ledger_sweep_scope_tag');
  no(undefined, 'no_ledger_sweep_scope_tag');
});
