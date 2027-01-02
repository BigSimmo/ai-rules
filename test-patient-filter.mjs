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
  colabPatientNamed,
  findCoreSpans,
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
check('core filter: store_send blocks a patient identity and own-detail numbers and lets clinical text through', () => {
  // Josh, 31 Dec 2026: a card, bank, tax file, passport or Medicare number is held on its own, and listed in notices.
  for (const [text, reason] of [
    ['Medicare 2950 12345 1', 'medicare_number'],
    ['TFN 123 456 782', 'tax_file_number'],
    ['Passport number PA1234567', 'passport_number'],
    ['Card 4000 0566 5566 5556', 'card_number'],
    ['BSB 062-000 account no 12345678', 'bank_account'],
  ]) {
    const r = checkPatientData(text, { tier: 'store_send' });
    assert.equal(r.blocked, true, text);
    assert.ok(r.reasons.includes(reason), `${text}: ${r.reasons}`);
    assert.ok(r.notices.includes(reason), `${text}: ${r.notices}`);
  }
  for (const [text, reason] of [
    ['John Smith UMRN 1234567', 'paperclip_umrn_and_name'],
    ['Jane Citizen Medicare 2950 12345 1', 'medicare_and_name'],
  ]) {
    const r = checkPatientData(text, { tier: 'store_send' });
    assert.equal(r.blocked, true, text);
    assert.ok(r.reasons.includes(reason), `${text}: ${r.reasons}`);
  }
  // Josh's own tools and agents are never a person's name.
  for (const text of ['Claude Code Colab check UMRN: A1234567', 'Colab Pro UMRN: A1234567', 'Hub Daily UMRN A1234567'])
    assert.equal(checkPatientData(text, { tier: 'store_send' }).blocked, false, text);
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
    'Have codex review Re Mrs Jane Citizen MRN A1234567',
    'Have codex review Citizen_Jane_UMRN_A1234567.pdf',
    'Have codex review Citizen-Jane-UMRN-A1234567.pdf',
    'Have codex review Fwd: Re: jane citizen umrn a1234567',
    'Have codex review From: jane citizen <test@example.com>\nUMRN: a1234567',
    `Have codex review ${'x'.repeat(260)} Jane Citizen UMRN A1234567`,
    'Have codex review Jane\u200BCitizen UMRN A1234567',
  ]) {
    const res = evaluateRouting(nearMiss);
    assert.equal(res.trigger, false, `Expected near-miss block: ${nearMiss}`);
    assert.equal(res.reason, 'skip:secret_or_phi');
  }
  // Josh, 1 Jan 2027: hide, don't block. The same shapes with an unlabelled code are allowed.
  for (const allowedText of ['Have codex review UMRN A1234567', 'Have codex review Jane Citizen clinical pathway',
    'Have codex review Re Mrs Jane Citizen A1234567', 'Have codex review Citizen_Jane_A1234567.pdf', 'Have codex review Citizen-Jane-A1234567.pdf',
    `Have codex review ${'x'.repeat(260)} Jane Citizen A1234567`, 'Have codex review Jane\u200BCitizen A1234567']) {
    assert.equal(evaluateRouting(allowedText).trigger, true, `Expected standalone allow: ${allowedText}`);
  }
});

check('precompact-capsule sanitizeText uses patient-filter redaction without blanket WA Health block', () => {
  const s1 = sanitizeText('Fix Jane Citizen UMRN: A1234567 and Medicare 2950 12345 1');
  assert.ok(!s1.includes('A1234567'));
  assert.ok(!s1.includes('2950 12345 1'));
  // Josh, 1 Jan 2027: hide, don't block. A labelled UMRN is hidden; an unlabelled code and an NDIS number pass.
  assert.equal(sanitizeText('Fix UMRN: A1234567'), 'Fix UMRN: [patient number hidden]');
  assert.equal(sanitizeText('Fix A1234567'), 'Fix A1234567');
  assert.equal(strict(() => sanitizeText('Fix UMRN: A1234567 and NDIS participant number: 430123456')), 'Fix UMRN: [patient number hidden] and NDIS participant number: 430123456');
  assert.ok(s1.includes('[patient number hidden]') && s1.includes('[Medicare number hidden]'));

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
  // A bracket placeholder followed by punctuation and then more characters is not a placeholder: the secret after it is checked.
  for (const t of ['token=[REDACTED].' + 'Ab12Cd34Ef9x', '--password [REDACTED]:' + 'Hunter2-Example', 'password is [REDACTED].' + 'Hunter2-Example', 'password="Hunter2-Ex\rample!"']) {
    assert.equal(checkPatientData(t, { tier: 'store_send' }).blocked, true, JSON.stringify(t));
  }
  for (const t of ['token=[REDACTED] ok', 'token=[REDACTED].']) assert.equal(checkPatientData(t, { tier: 'store_send' }).blocked, false, t);
  // A value under a secret-named key is still scanned raw, so a token, card or ID after a newline is caught.
  for (const o of [{ authorization: 'line1\nBearer ' + 'abcdefghijklmnopqr' }, { pin: 'note\n' + 'ghp_' + 'abcdefghijklmnopqrstuvwxyz0123' }]) {
    assert.equal(checkObjectPatientData(o, { tier: 'store_send' }).blocked, true, JSON.stringify(o));
  }
  // A card number is held on its own (31 Dec 2026).
  const cardNote = checkObjectPatientData({ user_pin: 'card\n4000 0566 5566 5556' }, { tier: 'store_send' });
  assert.equal(cardNote.blocked, true);
  assert.ok(cardNote.reasons.includes('card_number'));
  // Long key names (5+ prefix parts) stay covered: the key-name prefix is not capped.
  assert.deepEqual(checkObjectPatientData({ my_app_prod_db_admin_password: 'Hunter2-' + 'Example!' }, { tier: 'store_send' }).reasons, ['secret']);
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

check('core secret filter catches prose credentials (password is, PIN, passcode, Authorization Bearer) and avoids false positives', () => {
  const mustBlock = [
    ['prose password is', 'pass' + 'word is ' + 'Hun' + 'ter2abc'],
    ['prose password is colon', 'Your pass' + 'word is: ' + 'Xy7!' + 'kQ9z'],
    ['prose password is quoted', 'The pass' + 'word is "' + 'mysecret' + 'phrase"'],
    ['prose passphrase is', 'Your pass' + 'phrase is: ' + 'correct-' + 'horse-99'],
    ['hyphenated words', 'The pass' + 'word is ' + 'blue' + '-horse-battery'],
    ['hyphenated words and number', 'The pass' + 'word is ' + 'blue' + '-horse-42'],
    ['capital before a description word', 'The pass' + 'word is ' + 'Blue' + '-protected'],
    ['words around a known pair', 'The pass' + 'word is ' + 'blue' + '-user-supplied'],
    ['digits before a description word', 'The pass' + 'word is ' + 'tige' + 'r7-protected'],
    ['ordinary word before a description word', 'The pass' + 'word is ' + 'hors' + 'e-protected'],
    ['four parts ending in a description word', 'The pass' + 'word is ' + 'my-b' + 'lue-horse-protected'],
    ['description word then more', 'The pass' + 'word is ' + 'user' + '-supplied-99'],
    ['description after a colon', 'The pass' + 'word is: ' + 'hors' + 'e-protected'],
    ['quoted description', 'The pass' + 'word is "' + 'hors' + 'e-protected"'],
    ['default account word', 'The pass' + 'word is ' + 'admi' + 'n-default'],
    ['passcode colon digits', 'Pass' + 'code: ' + '482' + '193'],
    ['passcode is digits', 'Your pass' + 'code is ' + '482' + '193.'],
    ['passcode colon mixed', 'Pass' + 'code: ' + 'Xy7!' + 'kQ9z'],
    ['pin colon 4 digits', 'P' + 'IN: ' + '48' + '21'],
    ['pin is 4 digits', 'Your P' + 'IN is ' + '48' + '21'],
    ['pin code colon', 'P' + 'IN code: ' + '482' + '193'],
    ['pin hash digits', 'P' + 'IN #' + '48' + '21'],
    ['auth bearer long', 'Authori' + 'zation: Bear' + 'er ' + 'm7KpQ2vX9' + 'rL4wN8zB3cF'],
    ['auth bearer short', 'Authori' + 'zation: Bear' + 'er ' + 'Ab12Cd' + '34Ef'],
    ['auth bearer quoted token', 'Authori' + 'zation: Bear' + 'er "' + 'm7KpQ2vX9' + 'rL4wN8zB3cF"'],
    ['auth bearer json header', '{"Authori' + 'zation": "Bear' + 'er ' + 'Ab12Cd' + '34Ef"}'],
    ['bracket prefix bypass token', 'to' + 'ken=[x]' + 'Ab12Cd' + '34Ef'],
    ['bracket prefix bypass prose', 'pass' + 'word is [REDACTED]' + 'Ab12Cd' + '34Ef'],
    ['object pin key', { pin: '48' + '21' }],
    ['object prefixed pin key', { user_pin: '48' + '21' }],
    ['object passcode key', { passcode: '482' + '193' }],
    ['object prefixed passcode key', { login_passcode: '482' + '193' }],
    ['object auth header key', { Authorization: 'Bear' + 'er ' + 'Ab12Cd' + '34Ef' }],
  ];
  for (const [label, sample] of mustBlock) {
    const res = typeof sample === 'string'
      ? checkPatientData(sample, { tier: 'paperclip_write' })
      : checkObjectPatientData(sample, { tier: 'paperclip_write' });
    assert.equal(res.blocked, true, `must block ${label}`);
    assert.ok(res.reasons.includes('secret'), `expected secret reason for ${label}, got ${res.reasons}`);
    const payload = typeof sample === 'string' ? { body: sample } : sample;
    if (typeof sample === 'string') {
      const masked = redactObjectPatientData(payload, { maskCore: true });
      assert.equal(masked.blocked, false, `maskCore should mask ${label}`);
      assert.equal(masked.changed, true, `maskCore should change ${label}`);
      assert.equal(checkObjectPatientData(masked.value, { tier: 'paperclip_write' }).blocked, false, `masked ${label} must re-screen clean`);
    }
  }

  const mustPass = [
    'password reset done',
    'your password was changed',
    'PIN code sent to your phone',
    'The password is required for login.',
    'The password is (optional).',
    'The password is (required)',
    'password is x\u00a0yz1234',
    'Your password is incorrect.',
    'Your password is expired.',
    'The password is encrypted in transit.',
    'The password is case-sensitive.',
    'The password is user-supplied.',
    'The password is bcrypt-hashed before storage.',
    'The staging password is operator-only.',
    'The password is sha-256-hashed, then stored.',
    'The passphrase is well-protected.',
    'The passcode is server-generated.',
    'The password is 12-character minimum.',
    'The password is [REDACTED]',
    'Your password is: [REDACTED]',
    'Your password is: [patient details removed]',
    'Passcode: [REDACTED]',
    'PIN: [REDACTED]',
    'PIN: required',
    'PIN: 12',
    'PIN code is sent to your phone',
    'Authorization: Bearer <token>',
    'Authorization: Bearer [REDACTED]',
    'Authorization: Bearer $API_TOKEN',
    'Authorization: Bearer your-token-here',
    'Authorization: Bearer process.env.API_TOKEN',
  ];
  for (const sample of mustPass) {
    const res = checkPatientData(sample, { tier: 'paperclip_write' });
    assert.equal(res.blocked, false, `must pass: ${sample} (reasons=${res.reasons})`);
  }
  assert.equal(checkObjectPatientData({ pin: 12 }, { tier: 'paperclip_write' }).blocked, false, 'short numeric pin key must pass');
  assert.equal(checkObjectPatientData({ authorization: 'required' }, { tier: 'paperclip_write' }).blocked, false, 'non-bearer authorization key must pass');
});

check('a 1 MB text full of labelled numbers does not cost more per line than a short one (24 Dec 2026)', () => {
  // Looking back through the whole text for every number made this take 16 s; it now takes about 0.7 s.
  const text = 'Jane Citizen MRN 1234567 | mrn: 7654321 | port 8742\n'.repeat(20_000);
  let ms = Infinity;
  for (let i = 0; i < 4 && ms >= 4000; i += 1) {
    const t0 = performance.now();
    assert.doesNotMatch(redactPatientData(text).text ?? '', /1234567|7654321/);
    ms = Math.min(ms, performance.now() - t0);
  }
  assert.ok(ms < 4000, `took ${ms.toFixed(0)} ms`);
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
    'repeated "password is "': rep('password is '),
    'password is + 100k spaces': 'password is' + ' '.repeat(K),
    'repeated "Passcode: "': rep('Passcode: '),
    'Passcode + 100k spaces': 'Passcode' + ' '.repeat(K) + '!',
    'repeated "PIN: "': rep('PIN: '),
    'PIN + 100k spaces': 'PIN' + ' '.repeat(K) + '!',
    'repeated "Authorization: Bearer \\n"': rep('Authorization: Bearer \n'),
    'Authorization: Bearer + 100k spaces': 'Authorization: Bearer' + ' '.repeat(K) + '!',
    'prose benign sentences 100 KB': rep('password reset done; your password was changed; PIN code sent to your phone. '),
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
        for (let i = 0; i < 3 && ms >= bound; i += 1) ms = Math.min(ms, timed(() => fn(text))); // up to three retries for a busy runner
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
    assert.equal(checkCoreContent(rep('password is ')).blocked, false);
    assert.equal(checkCoreContent('password is' + ' '.repeat(K)).blocked, false);
    assert.equal(checkCoreContent(rep('Passcode: ')).blocked, false);
    assert.equal(checkCoreContent(rep('PIN: ')).blocked, false);
    assert.equal(checkCoreContent(rep('Authorization: Bearer \n')).blocked, false);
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


check('core secret filter catches PIN and passcode keys in serialised JSON text, including escaped quotes', () => {
  const mustBlock = [
    ['json pin string', '{"p' + 'in":"48' + '21"}'],
    ['json pin number', '{"p' + 'in":48' + '21}'],
    ['json pin escaped', '{\\"p' + 'in\\":\\"48' + '21\\"}'],
    ['json passcode string', '{"pass' + 'code":"482' + '193"}'],
    ['json passcode escaped', '{\\"pass' + 'code\\":\\"482' + '193\\"}'],
    ['json prefixed pin', '{"user_p' + 'in":"48' + '21"}'],
  ];
  for (const [label, text] of mustBlock) {
    const res = checkPatientData(text, { tier: 'paperclip_write' });
    assert.equal(res.blocked, true, `must block ${label}`);
    assert.ok(res.reasons.includes('secret'), `expected secret reason for ${label}, got ${res.reasons}`);
  }
  const mustPass = [
    '{"pinned":true}',
    '{"spin":"x"}',
    '{"pinned":"1234"}',
    '{"pin":"x"}',
    '{"pin":null}',
    '{"pin_count":"1234"}',
  ];
  for (const text of mustPass) {
    assert.equal(checkPatientData(text, { tier: 'paperclip_write' }).blocked, false, `must pass ${text}`);
  }
});

check('core secret filter keeps a closing brace inside a plain-text passcode or PIN (brace stops only a JSON number)', () => {
  const blocked = [
    ['brace inside passcode', 'pass' + 'code=ab}Cd' + '1234'],
    ['brace then tail', 'pass' + 'code: hun' + 'ter2}tail'],
    ['json pin number spaced', '{"p' + 'in": 48' + '21 }'],
    ['json pin number then key', '{"p' + 'in":48' + '21,"x":1}'],
  ];
  for (const [label, text] of blocked) {
    const res = checkPatientData(text, { tier: 'paperclip_write' });
    assert.equal(res.blocked, true, `must block ${label}`);
    assert.ok(res.reasons.includes('secret'), `expected secret reason for ${label}, got ${res.reasons}`);
  }
  const red1 = redactPatientData('pass' + 'code: hun' + 'ter2}tail', { tier: 'store_send', replacement: '[X]' });
  assert.equal(red1.redacted, true);
  assert.ok(!red1.text.includes('tail') && !red1.text.includes('}'), `whole value must be masked, got ${red1.text}`);
  const red2 = redactPatientData('pass' + 'code=ab}Cd' + '1234', { tier: 'store_send', replacement: '[X]' });
  assert.ok(!red2.text.includes('Cd1234'), `whole value must be masked, got ${red2.text}`);
  const red3 = redactPatientData('{"p' + 'in":48' + '21}', { tier: 'store_send', replacement: '[X]' });
  assert.ok(red3.text.endsWith('}') && !red3.text.includes('4821'), `JSON brace kept, number masked, got ${red3.text}`);
});

check('core secret filter catches password and other secret keys in serialised JSON text, including escaped quotes', () => {
  const v = 'Made-Up-' + 'Value-1';
  const mustBlock = [
    ['json password plain', '{"pass' + 'word":"' + v + '"}'],
    ['json password escaped', '{\\"pass' + 'word\\":\\"' + v + '\\"}'],
    ['json password escaped, spaced', '{\\"pass' + 'word\\": \\"' + v + '\\", \\"x\\":1}'],
    ['json prefixed password escaped', '{\\"db_pass' + 'word\\":\\"' + v + '\\"}'],
    ['json api key escaped', '{\\"api_' + 'key\\":\\"' + v + '\\"}'],
    ['json token escaped', '{\\"to' + 'ken\\":\\"' + v + '\\"}'],
  ];
  for (const [label, text] of mustBlock) {
    const res = checkPatientData(text, { tier: 'paperclip_write' });
    assert.equal(res.blocked, true, `must block ${label}`);
    assert.ok(res.reasons.includes('secret'), `expected secret reason for ${label}, got ${res.reasons}`);
  }
  const mustPass = [
    '{\\"pass' + 'word_hint\\":\\"' + v + '\\"}',
    '{\\"pass' + 'word\\":\\"short\\"}',
    '{\\"pass' + 'word\\":\\"changeme\\"}',
    '{\\"pass' + 'word\\":\\"<redacted>\\"}',
    '{\\"pass' + 'word\\":null}',
    '{\\"pass' + 'word\\":\\"\\"}',
    '{\\"next_page_to' + 'ken\\":\\"' + v + '\\"}',
    '{"pass' + 'word_hint":"' + v + '"}',
  ];
  for (const text of mustPass) {
    assert.equal(checkPatientData(text, { tier: 'paperclip_write' }).blocked, false, `must pass ${text}`);
  }
});

// Every name and number here is made up.
check('a UMRN typed with a space or hyphen beside a name is masked; dates, phones and other ids pass', () => {
  const mustBlock = [
    "Jane Citizen UMRN A 1234567",
    "Jane Citizen UMRN A-1234567",
    "Jane Citizen, A 1234567",
    "Jane Citizen, A-1234567",
    "Jane Citizen UMRN A123 4567",
    "Jane Citizen UMRN A123-4567",
    "Jane Citizen A123-4567",
    "Jane Citizen A123 4567",
    "Jane Citizen UMRN 123 4567",
    "Jane Citizen UMRN 123-4567",
    "Jane Citizen MRN: 12 34 567",
    "Patient: Jane Citizen (A 1234567) reviewed",
    "Jane Citizen UMRN: A\u00a01234567",
    "Jane Citizen UMRN A\u20111234567",
    "A-1234567 Jane Citizen",
    "Re Jane Citizen\nUMRN A 123 4567",
    "Jane Citizen UMRN 1234567",
    "Jane Citizen A1234567",
    "Jane Citizen A - 1234567",
    "Jane Citizen A-123-4567",
    "Jane Citizen A 1234 567",
    "Jane Citizen A 12 34 567",
    "Jane Citizen A 1 2 3 4 5 6 7",
    "Jane Citizen UMRN A-123-4567",
    "Jane Citizen MRN: 12 34 56 78",
    "Jane Citizen URN no. 123 4567",
    "Jane Citizen UMRN 123 - 4567",
    '{"patient_name":"Jane Citizen","umrn":"a1234567"}',
    '{"patient_name":"Jane Citizen","mrn": 1234567}',
    '{\\"patient_name\\":\\"Jane Citizen\\",\\"umrn\\":\\"a1234567\\"}',
    "Jane Citizen UMRN A\u2009123\u20094567",
  ];
  const mustPass = [
    "Jane Citizen phone 9224 1234",
    "Jane Citizen T 9224 1234",
    "Jane Citizen M 0412 345 678",
    "Jane Citizen on 2026-12-22",
    "Jane Citizen MRN reviewed 2026-12-22",
    "Jane Citizen UMRN 2026-12-22",
    "Jane Citizen UMRN 2026 - 12 - 22",
    "Smith J 2019 234 Lancet",
    "Jane Citizen 3f2a1b4c-b123-4567-8abc-1234567890ab",
    "Jane Citizen vitamin B 12 dose 100 mg",
    "Jane Citizen Form 1A 2026",
    "UMRN A 1234567",
    "A-1234567 is a made up id",
    "Jane Citizen took lithium 450 mg at 8 am",
    "Jane Citizen Section A 100-200",
    "Plan B 2025-2026 Jane Citizen",
    "Jane Citizen PR 1234",
    "Jane Citizen paid a 1 200 000 grant",
    "Jane Citizen Q4 2026-27 roster",
    "Jane Citizen B 2026-12-22",
    "Jane Citizen order AB 1234567",
    "Jane Citizen A1234567890",
    "Jane Citizen ref 550e8400-e29b-41d4-a716-446655440000",
    "Jane Citizen INV-M1670-032",
    "Jane Citizen account S-1-5-32-544",
    "Jane Citizen account S-1-5-80-3139",
    "Perth WA 6000 Jane Citizen ph 08 9224 1234",
    "Jane Citizen ICD F 32.1, F 33.2",
    '{"name":"Jane Citizen","umrn":"2026-12-22"}',
    '{"name":"Jane Citizen","mrn":null,"pages":1234567}',
  ];
  for (const tier of ['paperclip_write', 'store_send']) {
    for (const text of mustBlock) {
      assert.equal(checkPatientData(text, { tier }).blocked, true, `must block ${text} on ${tier}`);
      assert.ok(!/\d{4,}/.test(redactPatientData(text, { tier }).text), `must mask ${text} on ${tier}`);
    }
    for (const text of mustPass) assert.equal(checkPatientData(text, { tier }).blocked, false, `must pass ${text} on ${tier}`);
  }
  const split = redactObjectPatientData({ name: 'Jane Citizen', mrn: 'A123 4567', note: 'lithium level' });
  assert.doesNotMatch(JSON.stringify(split), /123|4567/);
});

// Every number here is made up.
check('core filter catches tax file and Medicare numbers held as JSON keys and object fields', () => {
  const mustBlock = [
    "{\"medicare\":\"2123456701\"}",
    "{\"medicareNumber\":\"2123456701\"}",
    "{\"tfn\":\"123456782\"}",
    "{\"tfn\":\" 123456782\"}",
    "{\"tfn\":[\"123456782\",\"987654321\"]}",
    "{\"tfn\":[null, 123456782]}",
    '{"tfn":[{"n":1},"987654321"]}',
    '{"medicare":[["n/a"],["2123456701"]]}',
    '{"tfn":"\u202f123456782"}',
    "{\"tfn\":[\"123456782\",\"[unknown]\",\"987654321\"]}",
    "{\"tfn\":[\"[unknown]\",\"987654321\"]}",
    "{\"medicare\":[\"{none}\",\"2123456701\"]}",
    "{\\\"tfn\\\":[\\\"[unknown]\\\",\\\"987654321\\\"]}",
    "{\"tfn\":[\"a \\\"]\\\" b\",\"987654321\"]}",
    "{\"tfn\":[\"it's [x]\",\"987654321\"]}",
    "{'tfn':['[x]','987654321']}",
    "{\"tfn\":['open, 987654321 [x]",
    "{\"medicare\":[\"n/a\",\"2123456701\",\"3123456701\"]}",
    "{\"tfn\":\"\u00a0123456782\"}",
    "{\"medicare\": [ \"2123456701\" ]}",
    "{\\\"tfn\\\":[\\\" 123 456 782\\\"]}",
    "{\"taxFileNumber\":\"123 456 782\"}",
    "{\"tax_file_number\": 123456782}",
    "{\"medicare_no\":\"2123 45670 1\"}",
    "{\"medicareCardNumber\":\"2123456701\"}",
    "{\\\"tfn\\\":\\\"123456782\\\"}",
    "{'medicare': '2123456701'}",
  ];
  const mustPass = [
    "{\"id\":\"123456782\"}",
    "{\"run_id\":2123456701}",
    "{\"medicare\":true}",
    "{\"medicareItem\":\"80010\"}",
    "{\"medicare_item_count\":2123456701}",
    "{\"tfn\":null}",
    "{\"tfn_valid\":123456782}",
    "{\"tfn\":[null,\"redacted\"]}",
    "{\"tfn\":[],\"id\":123456782}",
    "{\"medicare\":[80010,80110]}",
    "{\"note \\\"tfn\":123456782}",
    "{\"note 'tfn\":123456782}",
    "{\"note 'medicare\":2123456701}",
    "{\"note 'tfn\":[\"123456782\"]}",
    "{\"tfn\":[\"[none]\"],\"id\":[\"123456782\"]}",
    "{\"note \\\"medicare\":\"2123456701\"}",
    "{\"has_tfn\":123456782}",
    "{\"previous tfn\":123456782}",
    "{\"item.medicare\":2123456701}",
    "{\"medicareUrl\":\"2123456701\"}",
    "{\"medicare\":\"https://x/2123456701\"}",
    "{\"tfn\":\"redacted\"}",
    "{\"tfn\":\"123\"}",
    "{\"medicare_rebate\":\"2123.45\"}",
    "{\"job\":\"2123456701\",\"note\":\"medicare rebate query\"}",
    "{\"phone\":\"0412345678\"}",
    "{\"tfn\":\"123456782-abc\"}",
    "{\"medicare_batch\":\"2123456701\"}",
    "{\"clinical\":\"Medicare item 291 needs a GP referral\"}",
  ];
  for (const text of mustBlock) {
    for (const tier of ['paperclip_write', 'store_send']) {
      const res = checkPatientData(text, { tier });
      assert.equal(res.blocked, true, `must block ${text} on ${tier}`);
    }
  }
  for (const text of mustPass) {
    assert.equal(checkPatientData(text, { tier: 'paperclip_write' }).blocked, false, `must pass ${text}`);
  }
  for (const value of [{ tfn: '123456782' }, { tfn: '\u00a0123456782' }, { medicare: ['2123456701'] }, { taxFileNumber: 123456782 }, { medicare: '2123456701' }, { medicareCardNumber: '2123456701' }, { 'medicare-number': '2123456701' }, { 'medicare number': '2123456701' }, { a: [{ medicare_no: '2123 45670 1' }] }]) {
    const res = checkObjectPatientData(value, { tier: 'paperclip_write' });
    assert.equal(res.blocked, true, `must block ${JSON.stringify(value)}`);
  }
  assert.equal(checkPatientData('Jane Citizen Medicare 2123 45670 1', { tier: 'paperclip_write' }).blocked, true);
  for (const value of [{ tfn: null }, { tfn: 'redacted' }, { id: 123456782 }, { medicareItem: '80010' }, { 'item.medicare': 2123456701 }, { medicare: true }]) {
    assert.equal(checkObjectPatientData(value, { tier: 'paperclip_write' }).blocked, false, `must pass ${JSON.stringify(value)}`);
  }
});

check('"hospital number" and "UMRN is" count as labels beside a name, not alone', () => {
  const mustBlock = [
    "Jane Citizen, hospital number 1234567",
    "Jane Citizen hospital no. 1234567",
    "Jane Citizen Hospital No: 1234567",
    "Jane Citizen UMRN is 1234567",
    "Jane Citizen, MRN is 1234567",
    "Jane Citizen's hospital number is 1234567",
    "Patient: Jane Citizen, Hospital Number: 123456",
    "{\"name\":\"Jane Citizen\",\"hospital_number\":\"1234567\"}",
    "Jane Citizen hospital ID 1234567",
    "JANE CITIZEN HOSPITAL NUMBER 1234567",
  ];
  const mustPass = [
    "hospital number 1234567",
    "Hospital Number 1234567",
    "HOSPITAL NUMBER 1234567",
    "The Hospital Number is 1234567",
    "UMRN is 1234567",
    "Dr Jane Citizen, hospital number 9224 2244",
    "Jane Citizen hospital number 08 9224 2244",
    "Jane Citizen works at the hospital, number 12",
    "Jane Citizen: the hospital number is unknown",
    "Royal Perth Hospital No 5 ward",
    "Jane Citizen, hospital no 12 bed",
    "Jane Citizen visited hospital 1234567",
    "MRN is the medical record number. Jane Citizen wrote this.",
    "HOSPITAL ID 1234567",
    "Royal Perth Hospital Number 1234567",
  ];
  for (const tier of ['paperclip_write', 'store_send', 'read']) {
    for (const text of mustBlock) assert.equal(checkPatientData(text, { tier }).blocked, true, `must block ${text} on ${tier}`);
    for (const text of mustPass) assert.equal(checkPatientData(text, { tier }).blocked, false, `must pass ${text} on ${tier}`);
  }
});

check('masking a patient keeps the medicine and the dose beside them', () => {
  const cases = [
    ["Jane Citizen A1234567 Lithium Carbonate 450 mg bd", "Lithium Carbonate 450 mg bd"],
    ["Sodium Valproate 500 mg bd, Jane Citizen, UMRN A1234567", "Sodium Valproate 500 mg bd"],
    ["Jane Citizen MRN 1234567 5 mg diazepam", " 5 mg diazepam"],
    ["Jane Citizen UMRN A1234567 2.5 mg", " 2.5 mg"],
    ["Jane Citizen MRN 1234567 50 000 IU", " 50 000 IU"],
    ["JANE CITIZEN ZUCLOPENTHIXOL DECANOATE 200 MG IM A1234567", "ZUCLOPENTHIXOL DECANOATE 200 MG IM"],
    ["Midazolam 5 mg IM Jane Citizen A1234567", "Midazolam 5 mg IM"],
  ];
  for (const tier of ['paperclip_write', 'store_send', 'read']) {
    for (const [text, kept] of cases) {
      const out = redactPatientData(text, { tier }).text;
      assert.ok(out.includes(kept), `${tier} lost "${kept}": ${out}`);
      assert.ok(!/citizen|1234567/i.test(out), `${tier} left a patient detail: ${out}`);
    }
  }
  for (const tier of ['paperclip_write', 'store_send']) {
    // A Medicare number is masked and the dose after it stays (31 Dec 2026).
    assert.equal(redactPatientData('Medicare 2345 67890 1 5 mg', { tier }).text, '[PATIENT_REDACTED] 5 mg');
  }
  // No digit of the number shows, and an unclear figure is never cut into a wrong dose.
  for (const [text, want] of [
    ["Patient: Jane Citizen, MRN 123456-78 500 mg", "[PATIENT_REDACTED], [PATIENT_REDACTED] 500 mg"],
    ["Patient: Jane Citizen, MRN 123456 78 500 mg", "[PATIENT_REDACTED], [PATIENT_REDACTED] 500 mg"],
    ["Patient: Jane Citizen, MRN 123456 7 500 units", "[PATIENT_REDACTED], [PATIENT_REDACTED]"],
  ]) {
    for (const tier of ['paperclip_write', 'store_send', 'read']) assert.equal(redactPatientData(text, { tier }).text, want);
  }
  // A dose in parts straight after the number is masked whole or kept whole, never cut to a part that reads as another dose.
  for (const text of [
    "Jane Citizen MRN 1234567 2.5-5 mg nocte",
    "Jane Citizen MRN 1234567 5-10 mg nocte",
    "Jane Citizen MRN 1234567 5 to 10 mg nocte",
    "Jane Citizen MRN 1234567 5 – 10 mg nocte",
    "Jane Citizen MRN 1234567 5 or 10 mg nocte",
    "Jane Citizen MRN 1234567 1/2 tab nocte",
    "Jane Citizen MRN 1234567 1 ½ tabs nocte",
    "Jane Citizen MRN 1234567 1 1/2 tabs nocte",
    "Jane Citizen MRN 1234567 2 × 5 mg nocte",
    "Jane Citizen MRN 1234567 2.5 nocte",
    "Jane Citizen MRN 1234567 1 500 mg nocte",
    "Jane Citizen MRN 1234567 2·5 mg nocte",
    "Jane Citizen MRN 1234567 1⁄2 tab nocte",
    "Jane Citizen MRN 1234567 1-½ tab nocte",
    "Jane Citizen MRN 1234567 5--10 mg nocte",
    "Jane Citizen MRN 1234567 5 mgs-10 mgs nocte",
    "Jane Citizen MRN 1234567 5 increasing to 10 mg nocte",
    "Jane Citizen MRN 1234567 5 and then 10 mg nocte",
    "Jane Citizen MRN 1234567 2 and a half tabs nocte",
    "Jane Citizen MRN 1234567 5, 10 or 15 mg nocte",
    "Jane Citizen MRN 1234567 5, 10, or 15 mg nocte",
    "Jane Citizen MRN 1234567 5 - to - 10 mg nocte",
    "Jane Citizen MRN 1234567 2 .5 mg nocte",
    "Jane Citizen MRN 1234567 5 titrated to 10 mg nocte",
    "Jane Citizen MRN 1234567 1&frac12; tabs nocte",
    "Jane Citizen MRN 123456 5-10 mg nocte",
    "Jane Citizen MRN 1234567 5, 10 mg nocte",
    "Jane Citizen MRN 1234567 5;10 mg nocte",
    "Jane Citizen MRN 1234567 5 ; 7.5 mg nocte",
    "Jane Citizen MRN 1234567 5, 10, 15 mg nocte",
    "Jane Citizen MRN 1234567 5, 10 mg/kg nocte",
    "Jane Citizen MRN 1234567 2 point 5 mg nocte",
    "Jane Citizen MRN 1234567 0 decimal 25 mg nocte",
    "Jane Citizen MRN 1234567 5 or possibly 10 mg nocte",
    "Jane Citizen MRN 1234567 5 to ten mg nocte",
    "Jane Citizen MRN 1234567 5(10) mg nocte",
    "Jane Citizen MRN 1234567 5 (five) mg nocte",
    "Jane Citizen MRN 1234567 5 (max 10) mg nocte",
    "Jane Citizen MRN 1234567 1 thousand units nocte",
    "Jane Citizen MRN 1234567 2 hundred and fifty mg nocte",
    "Jane Citizen MRN 1234567 0 point two five mg nocte",
    "Jane Citizen MRN 1234567 5 to twenty five mg nocte",
    "Jane Citizen MRN 1234567 5 to twenty-five mg nocte",
    "Jane Citizen MRN 1234567 5 to one hundred twenty mg nocte",
    "Jane Citizen MRN 1234567 5 to one hundred and twenty mg nocte",
    "Jane Citizen MRN 1234567 2 hundred fifty mg nocte",
    "Jane Citizen MRN 1234567 5 to eighteen mg nocte",
    "Jane Citizen MRN 1234567 5 (5-10) mg nocte",
    "Jane Citizen MRN 1234567 5 (max. 10) mg nocte",
    "Jane Citizen MRN 1234567 5 {10} mg nocte",
    "Jane Citizen MRN 1234567 5 vs 10 mg nocte",
    "Jane Citizen MRN 1234567 5 maybe 10 mg nocte",
    "Jane Citizen MRN 1234567 5, about 10 mg nocte",
    "Jane Citizen MRN 1234567 1'000 mg nocte",
    "Jane Citizen MRN 1234567 5|0 mg nocte",
    "Jane Citizen MRN 1234567 1 in 1000 1 mL nocte",
    "Jane Citizen MRN 1234567 1:1000 0.5 mL nocte",
    "Jane Citizen MRN 123456 10^6 units nocte",
    "Jane Citizen MRN 123456 10⁶ units nocte",
  ]) {
    for (const tier of ['paperclip_write', 'store_send', 'read']) assert.equal(redactPatientData(text, { tier }).text, '[PATIENT_REDACTED] [PATIENT_REDACTED] nocte', text);
    assert.equal(redactObjectPatientData({ name: 'Jane Citizen', note: text.slice(13) }).value.note, `${PATIENT_MASK} nocte`, text);
  }
  for (const [text, kept] of [
    ["Jane Citizen MRN 1234567 2 x 5 mg", " 2 x 5 mg"],
    ["Jane Citizen MRN 1234567 2.5 mg", " 2.5 mg"],
    ["Jane Citizen A1234567 5-10 mg", " 5-10 mg"],
    ["Jane Citizen MRN 123 4567 - 5 mg", " - 5 mg"],
    ["Jane Citizen MRN 1234567, 5-10 mg", ", 5-10 mg"],
    ["Jane Citizen MRN 1234567 5mg-10mg", " 5mg-10mg"],
    ["Jane Citizen MRN 123 456 7, 10 mg", ", 10 mg"],
    ["Jane Citizen MRN 123 456 7; 10 mg", "; 10 mg"],
    ["Jane Citizen MRN 1234567 5; 10 days", "; 10 days"],
    ["Jane Citizen MRN 1234567 5, seen (two) days later", ", seen (two) days later"],
    ["Jane Citizen MRN 1234567 (10) mg", " (10) mg"],
  ]) {
    for (const tier of ['paperclip_write', 'store_send', 'read']) assert.equal(redactPatientData(text, { tier }).text, `[PATIENT_REDACTED] [PATIENT_REDACTED]${kept}`);
  }
  // A long list of dose changes is never cut inside a figure.
  for (let k = 0; k < 40; k += 1) {
    const steps = Array.from({ length: 30 }, (_, i) => `to ${135 + 25 * i} mg`).join(' ');
    assert.equal(redactPatientData(`Jane Citizen MRN 1234567 5-10${'0'.repeat(k)} mg ${steps} nocte`).text, '[PATIENT_REDACTED] [PATIENT_REDACTED] nocte');
  }
  // A field that was hidden whole because of a long dose still is.
  for (const dose of ['1 000 000 units', '1-10 000 units', '5-10-000 mL']) {
    const value = { umrn: `Patient Jane Citizen MRN 1234567 ${dose}, sister mary ph 0412/345/678`, body: 'UMRN 299524', patient: 'Bob Smythe' };
    assert.equal(redactObjectPatientData(value).value.umrn, PATIENT_MASK, dose);
    assert.equal(redactObjectPatientData({ list: [value] }).value.list[0].umrn, PATIENT_MASK, dose);
  }
  // Masking the whole dose never lets a call through, or leaves a name, that was refused or masked with part of it left.
  assert.equal(redactObjectPatientData({ title: 'Jane Citizen ID 7654321', body: 'token=MRN 1234567 5-10 mg' }).blocked, true);
  assert.equal(redactObjectPatientData({ name: 'Jane Citizen ID 7654321', note: 'TFN 123 456 782 A1234567' }, { maskCore: true }).value.name, PATIENT_MASK);
  // Surnames that look like a dose word stay masked.
  for (const text of [
    "Patient: Jane Im, UMRN A1234567",
    "Midazolam 5 mg Im Jane, UMRN A1234567",
    "Patient: Jane May Lithium Carbonate 450 mg, UMRN A1234567",
    "Lithium Carbonate May Jane A1234567",
    "Patient: May West Lithium Carbonate, UMRN A1234567",
    "Jane May Lithium Carbonate West A1234567",
    "JANE IM A1234567",
    "A1234567 Im Jane",
    "MRN 1234567 Im Jane",
    "Jane Po UMRN A1234567",
    "Jane Consta A1234567",
    "Jane Depot A1234567 5 mg",
    "Jane Pr, 5 mg, UMRN A1234567",
    "Jane McCillin A1234567",
  ]) {
    for (const tier of ['paperclip_write', 'store_send', 'read']) {
      const out = redactPatientData(text, { tier }).text;
      assert.ok(!/\b(?:jane|may|west|im|po|consta|depot|pr|mccillin|1234567)\b/i.test(out), `${tier} left a name: ${out}`);
    }
  }
  assert.equal(redactPatientData('Mr Jane Citizen UMRN A1234567', { tier: 'read' }).text.includes('Citizen'), false);
});

check('hospital numbers split, dotted or web-encoded beside a name are hidden, and nothing hidden before is shown', () => {
  const { cases } = JSON.parse(readFileSync(new URL('./fixtures/patient-filter-number-formats.json', import.meta.url), 'utf8'));
  for (const tier of ['paperclip_write', 'store_send', 'read']) {
    for (const c of cases) {
      if (c.tiers && !c.tiers.includes(tier)) continue;
      const { text } = redactPatientData(c.text, { tier });
      const blocked = checkPatientData(c.text, { tier }).blocked;
      const label = `${c.id} on ${tier}: ${text}`;
      if (c.want === 'pass') assert.equal(blocked, false, label);
      if (c.want === 'hide') {
        assert.equal(blocked, true, label);
        // Every digit left must be one the case expects to see ("left": the dose or date after the number).
        assert.equal(text.replace(/[^0-9]/g, ''), c.left ?? '', label);
      }
      if (c.want === 'keep') assert.ok(text.includes(c.keep), label);
    }
  }
});

check('reading more spellings never leaves another field visible or lets a refused call through', () => {
  const { records } = JSON.parse(readFileSync(new URL('./fixtures/patient-filter-number-formats.json', import.meta.url), 'utf8'));
  for (const r of records) {
    const strict = process.env.HARDSTOPS_STRICT;
    if (r.strict) process.env.HARDSTOPS_STRICT = '1';
    const out = redactObjectPatientData(r.value, r.tier ? { tier: r.tier } : {});
    if (strict === undefined) delete process.env.HARDSTOPS_STRICT;
    else process.env.HARDSTOPS_STRICT = strict;
    assert.equal(out.blocked, r.refused === true, r.id);
    for (const part of r.gone ?? []) assert.ok(!JSON.stringify(out.value).includes(part), `${r.id}: ${JSON.stringify(out.value)}`);
  }
});

check('keys of other services are caught by shape, and ordinary technical text is not', () => {
  const { cases } = JSON.parse(readFileSync(new URL('./fixtures/patient-filter-key-formats.json', import.meta.url), 'utf8'));
  const sets = { a: 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789', U: 'ABCDEFGHJKMNPQRSTUVWXYZ23456789', h: '0123456789abcdef', d: '123456789', b: 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/', B: 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567' };
  const make = (set, n) => Array.from({ length: n }, (_, i) => sets[set][(i * 7 + 3) % sets[set].length]).join('');
  for (const c of cases) {
    const fill = (template) => template
      .replace(/\{uuid\}/g, () => [8, 4, 4, 4, 12].map((n) => make('h', n)).join('-'))
      .replace(/\{([aUhdbB])(\d+)\}/g, (_, set, n) => make(set, Number(n)));
    const text = fill(c.template.join(''));
    assert.equal(checkPatientData(text, { tier: 'store_send' }).blocked, c.want === 'hide', c.id);
    if (c.gone) {
      const at = text.indexOf(fill(c.gone));
      const covered = Object.values(findCoreSpans(text)).flat().some(([s, e]) => s <= at && e >= at + fill(c.gone).length);
      assert.ok(at >= 0 && covered, `${c.id}: the mask must cover all of it`);
    }
  }
});

check('a private key is masked to its own last line, whatever the lines inside look like', () => {
  const [open, close] = ['BEGIN', 'END'].map((w) => `-----${w} RSA PRIVATE ` + 'KEY-----');
  for (const inside of ['Private-' + 'MAC: 0a1b', close.replace('KEY', 'KEY BLOCK')]) {
    const { text } = redactPatientData(`${open}\nabc\n${inside}\nmadeUpBody\n${close} after`, { tier: 'store_send' });
    assert.ok(!text.includes('madeUpBody') && text.endsWith(' after'), text);
  }
});

check('a dose in web text is left whole or hidden whole, never cut', () => {
  for (const [text, want] of [
    ["MRN 1234567&nbsp;1&nbsp;000 units", "# #&nbsp;1&nbsp;000 units"],
    ["MRN 1234567&nbsp;5<b>-10</b> mg", "# #"],
    ["MRN 1234567</td><td>5 mg", "# #</td><td>5 mg"],
    ["MRN 1234567</td><td>2</td><td>5 mg", "# #</td><td>2</td><td>5 mg"],
    ["MRN 123&nbsp;4567&nbsp;2.5&nbsp;mg", "# #&nbsp;2.5&nbsp;mg"],
    ["MRN \uff11\uff12\uff13\uff14\uff15\uff16\uff17 5-10 mg", "# #"],
    ["MRN</td><td>1234567</td><td>2.5 mg", "# #</td><td>2.5 mg"],
    ["</td><td>Hosp No</td><td>1234567</td><td>5 mg", "#</td><td>5 mg"],
    ["</td><td>MRN =</td><td>1234567", "# </td><td>#"],
    ["</td><td>MRN</td><td>123/4567", "# </td><td>#"],
    ["</td><td>Hosp No</td><td>200-200-400 mg", "Jane Citizen </td><td>Hosp No</td><td>200-200-400 mg"],
    ["</td><td>Hosp No</td><td>200/200/400mg", "Jane Citizen </td><td>Hosp No</td><td>200/200/400mg"],
    ["</td><td>Hosp No</td><td>1000/125/5 mg", "Jane Citizen </td><td>Hosp No</td><td>1000/125/5 mg"],
    ["</td><td>Hosp No</td><td>1000-1500 mg", "Jane Citizen </td><td>Hosp No</td><td>1000-1500 mg"],
    ["</td><td>Hosp No</td><td>200000 units", "Jane Citizen </td><td>Hosp No</td><td>200000 units"],
    ["</td><td>Hosp No</td><td>200 000 units", "Jane Citizen </td><td>Hosp No</td><td>200 000 units"],
    ["</td><td>Hosp No</td><td>2500/125 mg", "Jane Citizen </td><td>Hosp No</td><td>2500/125 mg"],
    ["</td><td>Hosp No</td><td>200000 to 300000 units", "Jane Citizen </td><td>Hosp No</td><td>200000 to 300000 units"],
    ["</td><td>Hosp No</td><td>100-200-62.5 mg", "Jane Citizen </td><td>Hosp No</td><td>100-200-62.5 mg"],
    ["</td><td>MRN</td><td>1000000 units", "Jane Citizen </td><td>MRN</td><td>1000000 units"],
    ["</td><td>Hosp No</td><td>1234-567-5 mg", "#-5 mg"],
    ["</td><td>MRN</td><td>123-4567 Day 3", "# </td><td># Day 3"],
    ["</td><td>MRN</td><td>123-4567<br>Day 3", "# </td><td>#<br>Day 3"],
    ["</td><td>MRN</td><td>1234-567 L ward", "# </td><td># L ward"],
    ["</td><td>MRN</td><td>803-435<br>mL", "# </td><td>#<br>mL"],
    ["</td><td>MRN</td><td>1234/567 NG feeds", "# </td><td># NG feeds"],
    ["</td><td>MRN</td><td>123-4567 NG tube", "# </td><td># NG tube"],
    ["</td><td>MRN</td><td>803-435 unit record", "# </td><td># unit record"],
    ["</td><td>MRN</td><td>123/4567 daily obs", "# </td><td># daily obs"],
    ["</td><td>MRN</td><td>4000/500 mg", "Jane Citizen </td><td>MRN</td><td>4000/500 mg"],
    ["</td><td>MRN</td><td>1000-1500 units", "Jane Citizen </td><td>MRN</td><td>1000-1500 units"],
  ]) {
    for (const tier of ['store_send', 'paperclip_write']) assert.equal(redactPatientData(`Jane Citizen ${text}`, { tier, replacement: '#' }).text, want, text);
  }
});

check('colabPatientNamed stays fast on a line with many labelled numbers and still catches adjacent names', () => {
  const manyIds = 'UMRN 1234567 '.repeat(500);
  const t0 = performance.now();
  assert.equal(colabPatientNamed(manyIds), null);
  const ms = performance.now() - t0;
  assert.ok(ms < 500, `took ${ms.toFixed(1)} ms`);
  assert.match(colabPatientNamed(`Jane Testcase\n${manyIds}`) ?? '', /line 2/);
  assert.match(colabPatientNamed(`${manyIds}\nJane Testcase`) ?? '', /line 1/);
  assert.equal(colabPatientNamed(`Form example template:\n${manyIds}\nJane Testcase`), null);
});

check('maskNotices: a route that asks for it hides Josh\'s own numbers and passes; other routes refuse them (31 Dec 2026)', () => {
  const v = { body: 'Medicare 2345 67890 1 300 mg nocte' };
  assert.deepEqual(redactObjectPatientData(v), { value: v, changed: false, blocked: true, reasons: ['medicare_number'] });
  const hidden = redactObjectPatientData(v, { maskCore: true, maskNotices: true });
  assert.equal(hidden.blocked, false);
  assert.equal(hidden.changed, true);
  assert.ok(!hidden.value.body.includes('67890') && hidden.value.body.includes('300 mg nocte'), hidden.value.body);
  // A secret beside a lone number is still refused, and a patient beside one is still masked.
  assert.equal(redactObjectPatientData({ a: 'Card 4000 0566 5566 5556', b: 'db_password=' + 'Hunter2-Example!' }, { maskNotices: true }).blocked, true);
  const both = redactObjectPatientData({ a: 'Card 4000 0566 5566 5556', b: 'Jane Citizen UMRN A1234567', tfn: '123 456 782' }, { maskCore: true, maskNotices: true });
  assert.equal(both.blocked, false);
  assert.ok(!/4111|A1234567|456/.test(JSON.stringify(both.value)), JSON.stringify(both.value));
  assert.equal(redactPatientData('Card 4000 0566 5566 5556', { tier: 'store_send', maskNotices: true }).redacted, true);
});

check('deeply nested objects (>64) are scanned in full, not refused (30 Dec 2026)', () => {
  let deep = { leaf: 'safe' };
  for (let i = 0; i < 66; i += 1) deep = { nested: deep };
  const checked = checkObjectPatientData(deep, { tier: 'store_send' });
  assert.equal(checked.blocked, false, JSON.stringify(checked.reasons));
  const redacted = redactObjectPatientData(deep, { tier: 'store_send' });
  assert.equal(redacted.blocked, false);
  assert.equal(redacted.changed, false);
  let patient = { note: 'Jane Citizen UMRN A1234567' };
  for (let i = 0; i < 70; i += 1) patient = { nested: patient };
  assert.equal(checkObjectPatientData(patient, { tier: 'store_send' }).blocked, true);
  const masked = redactObjectPatientData(patient, { tier: 'store_send' });
  assert.equal(masked.blocked, false);
  assert.ok(!JSON.stringify(masked.value).includes('A1234567'));
});

check('maskNotices masks a field that is a number only by its label, string or number (30 Dec 2026 review)', () => {
  const out = redactObjectPatientData({ medicareNumber: 2123456781, tfn: '123 456 782', other: 'ward round at nine' }, { maskNotices: true });
  assert.equal(out.blocked, false);
  assert.equal(out.value.medicareNumber, '[patient details removed]');
  assert.equal(out.value.tfn, '[patient details removed]');
  assert.equal(out.value.other, 'ward round at nine');
});

check('a large deep part is scanned to the last leaf and never cut short (30 Dec 2026 review)', () => {
  const big = 'x'.repeat(600_000);
  let deep = { a: big, b: big, c: 'Jane Citizen UMRN A1234567' };
  for (let i = 0; i < 66; i += 1) deep = { nested: deep };
  const out = redactObjectPatientData(deep, { tier: 'store_send' });
  const text = JSON.stringify(out.value);
  assert.ok(!text.includes('A1234567'));
  assert.equal(out.changed, true);
  assert.ok(text.split(big).length - 1 >= 2, 'both large leaves are still there: nothing was cut short');
});

check('a Medicare number in its own field is masked with the name it belongs to (30 Dec 2026 review)', () => {
  for (const v of [{ name: 'Zorblat Quenneth', medicare: '2123 45670 1' }, { name: 'Zorblat Quenneth', medicareNumber: 2123456701 }, { name: 'Zorblat Quenneth', umrn: 'A7316482', medicare: '2123.45670.1' }, { name: 'Zorblat Quenneth', umrn: 'A7316482', note: 'Medicare 2123\u00a045670\u00a01' }]) {
    const out = redactObjectPatientData(v);
    assert.equal(out.blocked, false);
    assert.ok(!JSON.stringify(out.value).includes('2123') && !JSON.stringify(out.value).includes('Quenneth'), JSON.stringify(out.value));
  }
  assert.equal(redactObjectPatientData({ note: 'Medicare 2123 45670 1 only' }).blocked, true);
});

check('a name and a Medicare number in different fields are both masked, and a dose beside the number stays whole (31 Dec 2026 review)', () => {
  const M = '[patient details removed]';
  const N = '2950 12345 1';
  for (const maskNotices of [false, true]) {
    for (const [value, want] of [
      [{ name: 'Jane Citizen', medicareNumber: N }, { name: M, medicareNumber: M }],
      [{ name: 'Jane Citizen', medicareNumber: '2950.12345.1' }, { name: M, medicareNumber: M }],
      [{ name: 'Jane Citizen', note: `Medicare ${N}` }, { name: M, note: M }],
      [{ name: 'Jane Citizen', note: 'Medicare 2950.12345.1' }, { name: M, note: M }],
      ...['mg daily', '5 mg daily', '500 mg daily', '2.5 mg daily', '12.5 mg daily', '1 1/2 tablets', '1\u00bd tablets', '1 \u00bd tablets', '1 1\u20442 tablets', '5 or 10 mg', '5-10 mg'].map(
        (dose) => [{ name: 'Jane Citizen', note: `Medicare ${N} ${dose}` }, { name: M, note: `${M} ${dose}` }]),
    ]) assert.deepEqual(redactObjectPatientData(value, { maskNotices }).value, want, JSON.stringify(value));
  }
  // The card position is still part of the number.
  for (const n of [`${N}2`, `${N}/2`, `${N} 2`]) {
    assert.deepEqual(redactObjectPatientData({ note: `Medicare ${n}, lithium 450 mg` }, { maskNotices: true }).value, { note: `${M}, lithium 450 mg` });
  }
  assert.equal(redactObjectPatientData({ note: `Medicare ${N} 2.5 mg` }, { maskNotices: true }).value.note, `${M} 2.5 mg`);
  assert.equal(checkPatientData('Medicare rebate item 291 and 2.5 mg daily').blocked, false);
});

// Made-up test numbers belong to nobody (draft for Josh's approval, 31 Dec 2026). Anything that could be real still counts.
const MADE_UP = {
  pass: ['UMRN 0000000 Jane Citizen', 'Safety Gate Fixture UMRN: 00000000', 'Jane Citizen dummy UMRN 1234567', 'Case Fixture | placeholder MRN: 1234567',
    'pay with 4242 4242 4242 4242', 'Card 4111-1111-1111-1111 exp 12/29', '4242424242424242'],
  hold: ['Jane Citizen UMRN 1234567', 'Jane Citizen UMRN A0000000', 'Jane Citizen dummy UMRN A1234567', 'UMRN 0000001 Jane Citizen', 'Jane Citizen blood test UMRN 1234567', 'Jane Citizen urine sample MRN 1234567', 'dummy UMRN 2345678 Jane Citizen',
    'UMRN 0000000 7654321 Jane Citizen', 'UMRN 0000000, UMRN 7654321 Jane Citizen', 'UMRN 0000000 / A7654321 Jane Citizen', 'UMRN 0000000, really 76 54 321, Jane Citizen',
    'dummy\nUMRN 1234567 Jane Citizen', 'Patient: Jane Citizen UMRN 0000000', 'CITIZEN, Jane UMRN 0000000', 'Mrs Citizen dummy UMRN 1234567', 'jane citizen umrn 0000000',
    'Citizen DOB 01/02/1990 UMRN 0000000', 'Card 4000 0566 5566 5556', 'Card 4242 4242 4242 4242 or 5555 5555 5555 4444', 'Card 4242 4242 4242 4259'],
};
check('made-up test numbers do not count; real shapes, marked names and other cards still do', () => {
  for (const tier of ['paperclip_write', 'store_send']) {
    for (const text of MADE_UP.pass) assert.equal(checkPatientData(text, { tier }).blocked, false, `${tier}: ${text}`);
    for (const text of MADE_UP.hold) assert.equal(checkPatientData(text, { tier }).blocked, true, `${tier}: ${text}`);
  }
  assert.equal(checkObjectPatientData({ name: 'Jane Citizen', umrn: '0000000' }).blocked, true);
});
check('name plus number is unchanged for surnames that are places, words or like a medicine', () => {
  for (const name of ['Jane Citizen', 'John Perth', 'Jessica Ward', 'April Westlake', 'Paul Lithgow', 'Ada Valpro', 'Mark Albany']) {
    for (const text of [`${name} UMRN A1234567`, `UMRN 1234567 ${name}`, `Patient: ${name} MRN 7654321`, `${name} A1234567`, `Patient: ${name} DOB 01/02/1990 UMRN 0000000`])
      for (const tier of ['paperclip_write', 'store_send', 'read']) assert.equal(checkPatientData(text, { tier }).blocked, true, `${tier}: ${text}`);
  }
});

console.log(JSON.stringify({ ok: true, suite: 'test-patient-filter.mjs', passed }));
