#!/usr/bin/env node
import assert from 'node:assert/strict';
import { redactObjectPatientData, PATIENT_MASK } from './patient-filter.mjs';
import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import {
  checkCoreContent,
  checkObjectCoreContent,
  checkObjectPatientData,
  checkPatientData,
  loadPatientSpec,
  redactPatientData,
} from './patient-filter.mjs';
import { memoryDecision, memoryWritePhiDecision } from './memory-guard.mjs';
import { evaluateRouting } from './hooks-src/paperclip-router.mjs';
import { sanitizeText } from './precompact-capsule.mjs';

const fixturePath = fileURLToPath(new URL('./fixtures/patient-filter-canary.json', import.meta.url));
const fixtures = JSON.parse(readFileSync(fixturePath, 'utf8'));

let passed = 0;
function check(name, fn) {
  fn();
  passed += 1;
}
// Josh, 19 Dec 2026 13:51 AWST ("Keep mask and mail rule"): 'store_send' is now the one core filter. The older store_send
// patterns (clinical words, name+DOB, bare labelled UMRN, IHI/NDIS/DVA/MHA) come back only with HARDSTOPS_STRICT=1, the
// one-step undo, so the legacy fixtures below run under it.
delete process.env.HARDSTOPS_STRICT;
function strict(fn) {
  process.env.HARDSTOPS_STRICT = '1';
  try { return fn(); } finally { delete process.env.HARDSTOPS_STRICT; }
}

check('spec loads v2.0.0 with s1a_calibrated=true and degraded=false', () => {
  const spec = loadPatientSpec();
  assert.equal(spec.schema_version, '2.0.0');
  assert.equal(spec.s1a_umrn_slot.s1a_calibrated, true);
  assert.equal(spec.degraded, false);
});

check('fail-closed fallback activates on missing spec file', () => {
  const fb = loadPatientSpec('Z:\\nonexistent-path\\missing-sensitive-patterns.json');
  assert.equal(fb.degraded, true);
  const res = checkPatientData('Patient: Jane Citizen | UMRN: A1234567', { tier: 'read', spec: fb });
  assert.equal(res.blocked, true);
  assert.equal(res.degraded, true);
  for (const sample of [
    'UMRN: E123 4567',
    'MRN: 12-34-5678',
    'Patient Name: Smith clozapine chart',
    'DOB: 14/05/1982 clozapine inpatient ward',
  ]) {
    const sRes = strict(() => checkPatientData(sample, { tier: 'store_send', spec: fb }));

check('unlabelled Patient <Given> <Surname> next to an identifier blocks in read tier', () => {
  const cases = [
    ['Patient Jane Citizen UMRN G1234567', true],
    ['Pt John Smith MRN 7654321 reviewed', true],
    ['Patient Jane Citizen reviewed today, mood improved', false],
    ['Review UMRN G1234567 for the audit', false],
  ];
  for (const sp of [loadPatientSpec(), loadPatientSpec('Z:\\nonexistent-path\\missing.json')]) {
    for (const [txt, want] of cases) {
      assert.equal(checkPatientData(txt, { tier: 'read', spec: sp }).blocked, want, txt);
    }
  }
});
    assert.equal(sRes.blocked, true, `fallback must block ${sample}`);
  }
});

for (const c of fixtures.read_tier.must_block) {
  check(`read_tier must_block: ${c.id}`, () => {
    const res = c.object
      ? checkObjectPatientData(c.object, { tier: 'read' })
      : checkPatientData(c.text, { tier: 'read' });
    assert.equal(res.blocked, true, `${c.id} expected blocked=true`);
    assert.equal(res.tier, 'read');
    assert.equal(res.s1aCalibrated, true);
    if (c.expect_reason) {
      assert.ok(res.reasons.includes(c.expect_reason), `${c.id}: reasons=${res.reasons}`);
    }
  });
}

for (const c of fixtures.read_tier.must_pass) {
  check(`read_tier must_pass: ${c.id}`, () => {
    const res = c.object
      ? checkObjectPatientData(c.object, { tier: 'read' })
      : checkPatientData(c.text, { tier: 'read' });
    assert.equal(res.blocked, false, `${c.id} unexpectedly blocked: ${res.reasons}`);
  });
}

for (const c of fixtures.store_send_tier.must_block) {
  check(`store_send_tier must_block (HARDSTOPS_STRICT=1): ${c.id}`, () => strict(() => {
    const res = c.object
      ? checkObjectPatientData(c.object, { tier: 'store_send' })
      : checkPatientData(c.text, { tier: 'store_send' });
    assert.equal(res.blocked, true, `${c.id} expected blocked=true`);
    assert.equal(res.tier, 'store_send');
    if (c.expect_reason) {
      assert.ok(res.reasons.includes(c.expect_reason), `${c.id}: reasons=${res.reasons}`);
    }
  }));
}

for (const c of fixtures.store_send_tier.must_pass) {
  check(`store_send_tier must_pass: ${c.id}`, () => {
    const res = c.object
      ? checkObjectPatientData(c.object, { tier: 'store_send' })
      : checkPatientData(c.text, { tier: 'store_send' });
    assert.equal(res.blocked, false, `${c.id} unexpectedly blocked: ${res.reasons}`);
    const old = strict(() => (c.object
      ? checkObjectPatientData(c.object, { tier: 'store_send' })
      : checkPatientData(c.text, { tier: 'store_send' })));
    assert.equal(old.blocked, false, `${c.id} unexpectedly blocked under HARDSTOPS_STRICT=1: ${old.reasons}`);
  });
}

// The core filter (default store_send): only secrets, card/bank numbers, TFN/Medicare/passport and a UMRN next to a name.
check('core filter: store_send flags core items and lets clinical text, bare UMRN and name+DOB through', () => {
  for (const [text, reason] of [
    ['Medicare 2950 12345 1', 'medicare_number'],
    ['TFN 123 456 782', 'tax_file_number'],
    ['Passport number PA1234567', 'passport_number'],
    ['Card 4111 1111 1111 1111', 'card_number'],
    ['BSB 062-000 account no 12345678', 'bank_account'],
    ['John Smith UMRN 1234567', 'paperclip_umrn_and_name'],
  ]) {
    const r = checkPatientData(text, { tier: 'store_send' });
    assert.equal(r.blocked, true, text);
    assert.ok(r.reasons.includes(reason), `${text}: ${r.reasons}`);
  }
  for (const text of [
    'UMRN 1234567',
    'Clozapine titration: start 12.5 mg, check FBC weekly',
    'Patient: Jane Citizen DOB: 14/05/1982 clozapine',
    'IHI 8003 6012 3456 7890',
    'WA Health Mental Health Act 2014 Form 1A guideline',
    'Commit d6628497 by Service Store Access App owner',
    'patient: jane Garc\u00eda, see notes',
  ]) assert.equal(checkPatientData(text, { tier: 'store_send' }).blocked, false, text);
  // A lower-case hex id next to an unlabelled name guess is not a UMRN; next to a labelled name it still counts.
  assert.equal(checkPatientData('patient: jane Garc\u00eda, A9182736', { tier: 'store_send' }).blocked, true);
  assert.equal(checkPatientData('Patient: Jane Citizen d5872133', { tier: 'store_send' }).blocked, true);
  // A secret-store reference under a secret-named key is not a secret; the secret itself is.
  assert.equal(checkObjectPatientData({ secret: 'HermesSecrets/EDGE_HUB_KEY' }, { tier: 'store_send' }).blocked, false);
  assert.equal(checkObjectPatientData({ password: 'op://Agent API Keys/item/credential' }, { tier: 'store_send' }).blocked, false);
  assert.equal(checkObjectPatientData({ password: 'Hunter2-' + 'Example!' }, { tier: 'store_send' }).blocked, true);
});

check('redactPatientData redacts store_send spans and leaves non-patient WA Health SOP intact', () => {
  const red = redactPatientData('Review Jane Citizen UMRN: A1234567 and Medicare 2950 12345 1 today.', {
    tier: 'store_send',
    replacement: '[PHI_REDACTED]',
  });
  assert.equal(red.redacted, true);
  assert.ok(!red.text.includes('A1234567'));
  assert.ok(!red.text.includes('2950 12345 1'));
  assert.ok(red.text.includes('[PHI_REDACTED]'));

  const clean = redactPatientData('WA Health Mental Health Act 2014 Form 1A guideline', { tier: 'store_send' });
  assert.equal(clean.redacted, false);
  assert.equal(clean.text, 'WA Health Mental Health Act 2014 Form 1A guideline');
});

check('memory-guard hard-denies memory writes with a UMRN/MRN next to a patient name and allows WA Health SOP', () => {
  const deny = memoryWritePhiDecision({
    tool_name: 'mcp__supermemory__add_memory',
    tool_input: { content: 'Review Mr Smith UMRN 1234567' },
  });
  assert.equal(deny?.hard, true);
  assert.ok(deny.reasons.includes('paperclip_umrn_and_name'));
  // Josh, 11 Dec 2026: one shared rule; a name with a DOB, or an identifier alone, is no longer refused.
  assert.equal(memoryWritePhiDecision({ tool_name: 'mcp__supermemory__add_memory', tool_input: { content: 'Patient: Jane Citizen, DOB: 14/03/1988' } }), null);

  const denyViaDecision = memoryDecision({
    tool_name: 'mcp__supermemory__memory',
    tool_input: { action: 'save', text: 'MRN: 123456\nJane Citizen' },
  });
  assert.equal(denyViaDecision?.hard, true);
  assert.equal(memoryDecision({ tool_name: 'mcp__supermemory__memory', tool_input: { action: 'save', text: 'MRN: 123456\nJane Citizen' } }, { skipPatientCheck: true }), null);

  const allowSop = memoryDecision({
    tool_name: 'mcp__supermemory__add_memory',
    tool_input: { content: 'WA Health clozapine SOP update for Mental Health Act 2014' },
  });
  assert.equal(allowSop, null);

  const deleteGate = memoryDecision({
    tool_name: 'mcp__supermemory__forget_memory',
    tool_input: { id: 'mem_123' },
  });
  assert.ok(deleteGate && !deleteGate.hard);
});

check('paperclip-router routes non-patient WA Health SOP prompt and skips patient data or secrets', () => {
  const routeWaSop = evaluateRouting('Have codex review our WA Health clozapine SOP summary');
  assert.equal(routeWaSop.trigger, true);

  const skipPhi = evaluateRouting('Have codex review Patient: Jane Citizen | UMRN: A1234567');
  assert.equal(skipPhi.trigger, false);
  assert.equal(skipPhi.reason, 'skip:secret_or_phi');

  const skipSecret = evaluateRouting('Have codex rotate our api key in Paperclip');
  assert.equal(skipSecret.trigger, false);
  assert.equal(skipSecret.reason, 'skip:secret_or_phi');

  for (const nearMiss of [
    'Have codex review Jane Citizen (UMRN A1234567)',
    'Have codex review Re Mrs Jane Citizen A1234567',
    'Have codex review Citizen_Jane_A1234567.pdf',
    'Have codex review Citizen-Jane-A1234567.pdf',
    'Have codex review Fwd: Re: jane citizen umrn a1234567',
    'Have codex review From: jane citizen <test@example.com>\nUMRN: a1234567',
    `Have codex review ${'x'.repeat(260)} Jane Citizen A1234567`,
    'Have codex review Jane\u200BCitizen A1234567',
  ]) {
    const res = evaluateRouting(nearMiss);
    assert.equal(res.trigger, false, `Expected near-miss block: ${nearMiss}`);
    assert.equal(res.reason, 'skip:secret_or_phi');
  }
  for (const allowedText of ['Have codex review UMRN A1234567', 'Have codex review Jane Citizen clinical pathway']) {
    assert.equal(evaluateRouting(allowedText).trigger, true, `Expected standalone allow: ${allowedText}`);
  }
});

check('precompact-capsule sanitizeText uses patient-filter redaction without blanket WA Health block', () => {
  const s1 = sanitizeText('Fix Jane Citizen UMRN: A1234567 and Medicare 2950 12345 1');
  assert.ok(!s1.includes('A1234567'));
  assert.ok(!s1.includes('2950 12345 1'));
  // A bare UMRN is left alone by the core filter (19 Dec 2026); HARDSTOPS_STRICT=1 masks it again.
  assert.ok(sanitizeText('Fix UMRN: A1234567').includes('A1234567'));
  assert.ok(!strict(() => sanitizeText('Fix UMRN: A1234567 and NDIS participant number: 430123456')).includes('430123456'));
  assert.ok(s1.includes('[PHI_REDACTED]'));

  const s2 = sanitizeText('WA Health SOP at guidelines@health.wa.gov.au');
  assert.ok(s2.includes('WA Health SOP'));
});

check('Codex P1 #2: single-field and split nested clinical objects preserve key labels (HARDSTOPS_STRICT=1)', () => strict(() => {
  const singleUmrn = checkObjectPatientData({ umrn: 'A1234567' }, { tier: 'store_send' });
  assert.equal(singleUmrn.blocked, true, 'single-field { umrn } must block in store_send');
  assert.ok(singleUmrn.reasons.includes('labelled_umrn_mrn'), `reasons=${singleUmrn.reasons}`);

  const nestedSingleUmrn = checkObjectPatientData({ content: { umrn: 'A1234567' } }, { tier: 'store_send' });
  assert.equal(nestedSingleUmrn.blocked, true, 'nested single-field { content: { umrn } } must block in store_send');

  const splitNameDob = checkObjectPatientData(
    { patient: { name: 'Jane Citizen' }, meta: { dob: '01/02/1980' } },
    { tier: 'store_send' },
  );
  assert.equal(splitNameDob.blocked, true, 'split nested patient.name + meta.dob must block in store_send');
  assert.ok(splitNameDob.reasons.includes('name_plus_dob'), `reasons=${splitNameDob.reasons}`);

  const splitNameUmrnRead = checkObjectPatientData(
    { patient: { name: 'Jane Citizen' }, ref: { umrn: 'A1234567' } },
    { tier: 'read' },
  );
  assert.equal(splitNameUmrnRead.blocked, true, 'split nested patient.name + ref.umrn must block in read tier');
  assert.ok(splitNameUmrnRead.reasons.includes('read_umrn_and_name'), `reasons=${splitNameUmrnRead.reasons}`);

  const splitNameUmrnStore = checkObjectPatientData(
    { patient: { name: 'Jane Citizen' }, ref: { umrn: 'A1234567' } },
    { tier: 'store_send' },
  );
  assert.equal(splitNameUmrnStore.blocked, true, 'split nested patient.name + ref.umrn must block in store_send tier');

  const benignSingle = checkObjectPatientData({ title: 'WA Health Handover SOP' }, { tier: 'store_send' });
  assert.equal(benignSingle.blocked, false, 'benign single-field SOP object must pass');

  const memSingleUmrn = memoryDecision({
    tool_name: 'mcp__supermemory__add_memory',
    tool_input: { content: { umrn: 'A1234567' } },
  });
  // Josh, 11 Dec 2026: a bare UMRN on its own is allowed in memory (one shared rule: only a UMRN/MRN next to a name is refused).
  assert.equal(memSingleUmrn, null, 'memoryDecision allows a bare nested umrn');
}));

check('core filter: split objects get the core verdict by default', () => {
  assert.equal(checkObjectPatientData({ umrn: 'A1234567' }, { tier: 'store_send' }).blocked, false);
  assert.equal(checkObjectPatientData({ patient: { name: 'Jane Citizen' }, meta: { dob: '01/02/1980' } }, { tier: 'store_send' }).blocked, false);
  assert.equal(checkObjectPatientData({ patient: { name: 'Jane Citizen' }, ref: { umrn: 'A1234567' } }, { tier: 'store_send' }).blocked, true);
  assert.equal(checkObjectPatientData({ title: 'WA Health Handover SOP' }, { tier: 'store_send' }).blocked, false);
  assert.deepEqual(checkObjectPatientData({ password: 'Hunter2-' + 'Example!' }, { tier: 'store_send' }).reasons, ['secret']);
});

// Paperclip write tier (Josh, 10 Dec 2026): a bare UMRN/MRN is allowed; a UMRN/MRN near a likely patient name is not.
check('paperclip_write tier: shared cases agree with expectations and with the Python implementation', () => {
  const pw = JSON.parse(
    readFileSync(fileURLToPath(new URL('./fixtures/patient-filter-paperclip-write.json', import.meta.url)), 'utf8'),
  ).paperclip_write_tier;
  const js = {};
  for (const c of pw.text_cases) {
    const r = checkPatientData(c.text, { tier: 'paperclip_write' });
    assert.equal(r.blocked, c.blocked, `${c.id}: ${JSON.stringify(r)}`);
    assert.deepEqual(r.reasons, c.blocked ? ['paperclip_umrn_and_name'] : [], c.id);
    assert.equal(r.tier, 'paperclip_write');
    js[c.id] = { blocked: r.blocked, reasons: [...r.reasons] };
  }
  for (const c of pw.object_cases) {
    const r = checkObjectPatientData(c.object, { tier: 'paperclip_write' });
    assert.equal(r.blocked, c.blocked, `${c.id}: ${JSON.stringify(r)}`);
    js[c.id] = { blocked: r.blocked, reasons: [...r.reasons] };
  }
  const py = [
    'import json, sys, pathlib',
    'sys.path.insert(0, ".")',
    'import patient_filter as pf',
    'fx = json.loads(pathlib.Path("fixtures/patient-filter-paperclip-write.json").read_text(encoding="utf-8"))["paperclip_write_tier"]',
    'out = {}',
    'for c in fx["text_cases"]:',
    '    r = pf.check_patient_data(c["text"], tier="paperclip_write"); out[c["id"]] = {"blocked": r["blocked"], "reasons": r["reasons"]}',
    'for c in fx["object_cases"]:',
    '    r = pf.check_object_patient_data(c["object"], tier="paperclip_write"); out[c["id"]] = {"blocked": r["blocked"], "reasons": r["reasons"]}',
    'print(json.dumps(out))',
  ].join('\n');
  const proc = spawnSync('python3', ['-B', '-c', py], {
    cwd: fileURLToPath(new URL('.', import.meta.url)),
    encoding: 'utf8',
  });
  assert.equal(proc.status, 0, proc.stderr);
  assert.deepEqual(JSON.parse(proc.stdout), js, 'Python and JS paperclip_write verdicts must agree on every case');
});

check('read tier masks an unlabelled name next to a UMRN (owner rule 10 Dec 2026), bare UMRNs still show', () => {
  for (const t of ['UMRN 1234567 Jane Citizen', 'Jane Citizen A1234567 referral for involuntary bed.', 'Voluntary referral Jane Citizen-Smith E1234567', 'Re: jane citizen A1234567', 'Jane Citizen mrn 1234567', 'Jane Citizen umrn: 1234567', 'Jane_Citizen A1234567', 'Jane\u200bCitizen A1234567']) {
    assert.equal(checkPatientData(t, { tier: 'read' }).blocked, true, t);
  }
  for (const t of ['Voluntary Referral - C1234567', 'RE: Voluntary referral, UMRN E1234567', 'Weekend Shift A1234567', 'UMRN 1234567', 'Claude Code pushed e1234567 to main']) {
    assert.equal(checkPatientData(t, { tier: 'read' }).blocked, false, t);
  }
});

check('paperclip_write tier leaves store_send behaviour unchanged', () => {
  assert.equal(strict(() => checkPatientData('UMRN 1234567', { tier: 'store_send' })).blocked, true);
  assert.equal(checkPatientData('UMRN 1234567', { tier: 'store_send' }).blocked, false);
  assert.equal(checkPatientData('Patient: Jane Citizen | UMRN: A1234567', { tier: 'read' }).blocked, true);
  assert.equal(checkPatientData('Patient: Jane Citizen | UMRN: A1234567', { tier: 'paperclip_write' }).blocked, true);
  assert.equal(checkPatientData('Patient: Jane Citizen DOB: 14/05/1982 clozapine', { tier: 'paperclip_write' }).blocked, false);
  const fb = loadPatientSpec('/nonexistent/sensitive-patterns.json');
  assert.equal(checkPatientData('Jane Citizen UMRN 1234567', { tier: 'paperclip_write', spec: fb }).blocked, true);
});

check('structured checks add clinical labels only for explicit patient fields (HARDSTOPS_STRICT=1)', () => strict(() => {
  for (const key of ['name', 'client', 'pt']) {
    assert.equal(checkObjectPatientData({ [key]: 'Example Product', notes: 'diagnosis discussion' }).blocked, false, key);
  }
  for (const patient of [
    { patient_name: 'Jane Citizen', client_dob: '1980-01-01' },
    { patient: { name: 'Jane Citizen' }, notes: 'diagnosis discussion' },
    { client: { name: 'Jane Citizen' }, notes: 'diagnosis discussion' },
    { pt: { name: 'Jane Citizen' }, notes: 'diagnosis discussion' },
    { 'patient.name': 'Jane Citizen', notes: 'diagnosis discussion' },
    { given_name: 'Jane', notes: 'diagnosis discussion' },
  ]) assert.equal(checkObjectPatientData(patient).blocked, true);
}));

check('an explicit synthetic source path is scoped to local fixture checks', () => {
  const text = 'Patient: Jane Citizen | UMRN: A1234567';
  for (const sourcePath of ['src/guard.test.mjs', 'tests/sub/sample.json', 'C:\\repo\\fixtures\\sample.json']) {
    assert.equal(checkPatientData(text, { sourcePath }).blocked, false, sourcePath);
    assert.equal(checkObjectPatientData({ body: text }, { sourcePath }).blocked, false, sourcePath);
    assert.equal(checkObjectPatientData({ body: text }, { sourcePath, tier: 'paperclip_write' }).blocked, true);
    assert.equal(checkObjectPatientData({ body: text, path: sourcePath, sourcePath }).blocked, true);
  }
  for (const sourcePath of ['source/sample.json', 'fixtures/../patients/sample.json', 'src/guard.spec.mjs']) {
    assert.equal(checkPatientData(text, { sourcePath }).blocked, true, sourcePath);
  }
  const invalidSpec = { ...loadPatientSpec(), synthetic_fixture_path_regex: '[' };
  assert.equal(checkPatientData(text, { sourcePath: 'tests/fixture.json', spec: invalidSpec }).blocked, true);
});

check('redactObjectPatientData masks only the name and number (one shared rule, Josh 11 Dec 2026)', () => {
  const a = redactObjectPatientData({ title: 'Review bloods for Jane Citizen, UMRN 1234567', body: 'check lithium level' });
  assert.equal(a.changed, true);
  assert.equal(a.blocked, false);
  assert.equal(a.value.title, `Review bloods for ${PATIENT_MASK}, ${PATIENT_MASK}`);
  assert.equal(a.value.body, 'check lithium level');
  const b = redactObjectPatientData({ patient_name: 'Jane Citizen', umrn: '1234567' });
  assert.deepEqual(b.value, { patient_name: PATIENT_MASK, umrn: PATIENT_MASK });
  // A UMRN stored as a number is still read and masked.
  const n = redactObjectPatientData({ name: 'Jane Citizen', mrn: 1234567 });
  assert.deepEqual(n.value, { name: PATIENT_MASK, mrn: PATIENT_MASK });
  assert.equal(redactObjectPatientData({ mrn: 1234567 }).changed, false);
  const c = redactObjectPatientData({ title: 'UMRN 1234567 import' });
  assert.equal(c.changed, false);
  assert.deepEqual(c.value, { title: 'UMRN 1234567 import' });
  const d = redactObjectPatientData({ text: 'MRN: 123456\nJane Citizen' });
  assert.doesNotMatch(d.value.text, /123456|Citizen/);
});

check('UUID first group (letter + 7 digits) is not a UMRN; real UMRN still blocks', () => {
  const uuidText = 'Test note on task d5872133-18e1-40d4-8f1f-0cc9a6d479d2 for Jane Citizen';
  assert.equal(checkPatientData(uuidText).blocked, false);
  assert.equal(checkPatientData(uuidText, { tier: 'paperclip_write' }).blocked, false);
  const real = 'Patient: Jane Citizen, UMRN A1234567, task d5872133-18e1-40d4-8f1f-0cc9a6d479d2';
  assert.equal(checkPatientData(real).blocked, true);
  assert.equal(checkPatientData(real, { tier: 'paperclip_write' }).blocked, true);
  assert.equal(checkPatientData('Patient: Jane Citizen d5872133').blocked, true);
});

// Fake task ids with a letter-letter join at each inner hyphen (2nd, 3rd, 4th; the 1st follows a digit here).
const UUID_LETTER_JOINS = [
  'd5872133-18ea-b0d4-8f1f-0cc9a6d479d2',
  'd5872133-18e1-40da-bf1f-0cc9a6d479d2',
  'd5872133-18e1-40d4-8f1e-ecc9a6d479d2',
  'D5872133-18EA-B0DA-BF1E-ECC9A6D479D2',
  'a1234567-abcd-efab-cdef-abcdefabcdef',
  'f7654321-000a-b00c-d00e-f00000000000',
];
check('UUID with letter-letter joins is not a UMRN in the paperclip_write tier either', () => {
  for (const id of UUID_LETTER_JOINS) {
    const text = `Test note on task ${id} for Jane Citizen`;
    assert.equal(checkPatientData(text).blocked, false, id);
    assert.equal(checkPatientData(text, { tier: 'paperclip_write' }).blocked, false, id);
  }
});

check('UMRN next to, inside or glued to a broken UUID still blocks (fail closed)', () => {
  const id = 'd5872133-18ea-b0da-bf1e-ecc9a6d479d2';
  const blocked = [
    'Patient: Jane Citizen A1234567',
    'Patient: Jane Citizen d5872133',
    `Patient: Jane Citizen, UMRN A1234567, task ${id}`,
    `Patient: Jane Citizen, UMRN ${id}`,
    `Patient: Jane Citizen A1234567 ${id}`,
    'Patient: Jane Citizen d5872133-18ea-b0da-bf1e-ecc9a6d479d',
    'Patient: Jane Citizen d5872133-18ea-b0da-bf1e',
    'Patient: Jane Citizen d5872133-18ea-b0da-bf1e-ecc9a6d479d2a',
    'Patient: Jane Citizen d5872133-18ea-b0da-bf1e-ecc9a6d479dz',
    'Patient: Jane Citizen d5872133-18ex-b0da-bf1e-ecc9a6d479d2',
    'Patient: Jane Citizen d5872133 -18ea-b0da-bf1e-ecc9a6d479d2',
    'Patient: Jane Citizen d5872133- 18ea-b0da-bf1e-ecc9a6d479d2',
  ];
  for (const text of blocked) {
    assert.equal(checkPatientData(text).blocked, true, text);
    assert.equal(checkPatientData(text, { tier: 'paperclip_write' }).blocked, true, text);
  }
  // Only A-F can start a UUID, so a G-Z letter plus seven digits blocks even with a UUID-shaped tail.
  for (const lead of ['Z1234567', 'g1234567']) {
    const text = `Test note on task ${lead}-18ea-b0da-bf1e-ecc9a6d479d2 for Jane Citizen`;
    assert.equal(checkPatientData(text, { tier: 'paperclip_write' }).blocked, true, text);
    assert.equal(checkPatientData(`Patient: Jane Citizen ${lead}-18ea-b0da-bf1e-ecc9a6d479d2`).blocked, true, lead);
  }
});

check('technical wording preserves neighbouring protected pairs in every tier', () => {
  const term = "client-side rendering for id A1234567";
  const protectedExample = "patient: jane doe, A9182736 follow up plan";
  const labelled = 'client: alex example ' + term.split(' ').at(-1);
  for (const tier of ['store_send', 'read', 'paperclip_write']) {
    assert.equal(checkObjectPatientData({content: term}, {tier}).blocked, false);
    const terminal = 'id ' + term.split(' ').at(-1) + ' client-side rendering';
    assert.equal(checkObjectPatientData({content: terminal}, {tier}).blocked, false);
    for (const ending of ['\n', '\r\n']) {
      assert.equal(checkObjectPatientData({content: terminal + ending}, {tier}).blocked, true);
    }
    for (const content of [
      protectedExample, term + '. ' + protectedExample, protectedExample + '. ' + term,
      labelled, term + '. ' + labelled, labelled + '. ' + term,
    ]) {
      assert.equal(checkObjectPatientData({content}, {tier}).blocked, true);
    }
  }
});

// B3 (19 Dec 2026): slow-regex (ReDoS) inputs. Each pattern below once took seconds to hours on 100 KB of text, which
// rolled back the hub. Every call must stay fast. The bound is 200 ms, or 25 times an ordinary 100 KB text on a slow
// machine, whichever is larger; the old code took 7 s to well over a minute on these inputs, so a regression still fails.
{
  const K = 100_000;
  const rep = (piece, n = K) => piece.repeat(Math.ceil(n / piece.length)).slice(0, n);
  const ID = ' UMRN A1234567 ';
  const timed = (fn) => { const t0 = performance.now(); fn(); return performance.now() - t0; };
  const plain = rep('The weekly review covers the release checklist and the handover notes. ');
  checkCoreContent(plain);
  const baseline = Math.min(timed(() => checkCoreContent(plain)), timed(() => checkCoreContent(plain)));
  const bound = Math.max(200, 25 * baseline);
  const adversarial = {
    'name-value run "a-b-..."': rep('a-b-'),
    'scheme-like run "a.a.a..."': rep('a.'),
    'scheme-like run "a+a+..."': rep('a+'),
    'token-like run "sk-sk-..."': rep('sk-'),
    'hex-like run': rep('aaaaaaaa-'),
    'UMRN-like run': rep('A1234567-'),
    'JWT-like run': rep('eyJaaaaaaaa.'),
    'capital word run before DOB "Ab\'Ab\'..."': ID + rep("Ab'"),
    'capital word run "A-A-..."': rep('A-') + ID,
    'caps word run "AB\'AB\'..."': ID + rep("AB'"),
    'repeated name-like words': ID + rep('Avery Example '),
    'repeated short words "Aa "': ID + rep('Aa '),
    'repeated initials "A. "': ID + rep('A. '),
    'repeated "UMRN "': rep('UMRN '),
    'repeated "Patient: "': ID + rep('Patient: '),
    'repeated "MRN:"': rep('MRN:'),
    'long digit run': rep('1'),
    'alternating case': rep('aA'),
    'near-miss name and short id': rep('Avery Example A123456 '),
    'many names next to many ids': rep('Avery Example A1234567 '),
    'many PEM BEGIN lines, no END': rep('-----BEGIN PRIVATE KEY-----\n'),
    'zero-width joins': ID + rep('A\u200bb '),
  };
  for (const label of ['UMRN', 'MRN', 'URN', 'BSB', 'TFN', 'tax file no', 'medicare', 'passport', 'account no', 'IBAN', 'IHI', 'NDIS', 'DVA', 'MHA order', 'DOB']) {
    for (const ws of [' ', '\t', '\n']) adversarial[`"${label}" then ${JSON.stringify(ws)} x 100k`] = `x ${label}${ws.repeat(K)}!`;
  }
  const routes = {
    checkCoreContent: (t) => checkCoreContent(t),
    read: (t) => checkPatientData(t, { tier: 'read' }),
    store_send: (t) => checkPatientData(t, { tier: 'store_send' }),
    'store_send (HARDSTOPS_STRICT=1)': (t) => strict(() => checkPatientData(t, { tier: 'store_send' })),
    'redactObjectPatientData (maskCore)': (t) => redactObjectPatientData({ text: t }, { maskCore: true }),
  };
  check(`each 100 KB slow-regex input finishes in under ${Math.round(bound)} ms on every route (B3)`, () => {
    for (const [name, text] of Object.entries(adversarial)) {
      assert.ok(text.length >= K, name);
      for (const [route, fn] of Object.entries(routes)) {
        let ms = timed(() => fn(text));
        if (ms >= bound) ms = Math.min(ms, timed(() => fn(text))); // one retry for a busy runner
        assert.ok(ms < bound, `${route} took ${ms.toFixed(0)} ms on ${name} (bound ${bound.toFixed(0)} ms)`);
      }
    }
  });

  check('slow-regex inputs keep their verdicts: a real secret or a name next to a UMRN still blocks (B3)', () => {
    assert.equal(checkCoreContent(rep('a-b-') + ' db-password=hunter2hunter2').blocked, true);
    assert.equal(checkCoreContent(rep('a.') + ' x.y+z://user:pass1234@host').blocked, true);
    assert.equal(checkCoreContent(rep('-----BEGIN PRIVATE KEY-----\n')).blocked, true);
    assert.equal(checkCoreContent(rep('Avery Example A1234567 ')).blocked, true);
    assert.equal(checkCoreContent(`${rep("Ab'")} Example DOB UMRN A1234567`).blocked, true);
    assert.equal(checkCoreContent(`Patient: Avery Example UMRN${' '.repeat(K)}A1234567`).blocked, true);
    assert.equal(checkCoreContent(`BSB${' '.repeat(K)}062-000`).blocked, true);
    assert.equal(checkCoreContent(`medicare${'\t'.repeat(K)}2123 45678 1`).blocked, true);
    assert.equal(checkCoreContent(`passport no${' '.repeat(K)}PA1234567`).blocked, true);
    assert.equal(strict(() => checkPatientData(`DOB${' '.repeat(K)}01/02/1990 admitted to ward`, { tier: 'store_send' }).blocked), true);
    assert.equal(checkCoreContent(rep('a-b-')).blocked, false);
    assert.equal(checkCoreContent('UMRN' + ' '.repeat(K) + '!').blocked, false);
  });

  check('a 1 MB object with many fields finishes in under 2 s (B3)', () => {
    const pieces = [
      (i) => `Avery Example note ${i}`, (i) => 'a-b-'.repeat(12), (i) => "Ab'".repeat(15), (i) => 'UMRN' + ' '.repeat(40),
      (i) => `x.y+z${i}`, (i) => 'token', (i) => `Jordan Sample A${1000000 + (i % 9000000)}`.slice(0, 22),
    ];
    const obj = {};
    let size = 0;
    let i = 0;
    while (size < 1_000_000) {
      const v = pieces[i % pieces.length](i);
      obj[`field_${i}`] = { text: v, tag: `n${i}` };
      size += v.length + 16;
      i += 1;
    }
    const bound1mb = Math.max(2000, 200 * baseline);
    let ms = timed(() => checkObjectCoreContent(obj));
    if (ms >= bound1mb) ms = Math.min(ms, timed(() => checkObjectCoreContent(obj)));
    assert.ok(ms < bound1mb, `checkObjectCoreContent took ${ms.toFixed(0)} ms on a 1 MB object (bound ${bound1mb.toFixed(0)} ms)`);
    assert.equal(checkObjectCoreContent(obj).blocked, true); // the "Jordan Sample A1..." fields are a name next to a UMRN
  });
}

console.log(JSON.stringify({ ok: true, suite: 'test-patient-filter.mjs', passed }));
