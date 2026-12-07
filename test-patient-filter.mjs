#!/usr/bin/env node
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import {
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
  check(`store_send_tier must_block: ${c.id}`, () => {
    const res = c.object
      ? checkObjectPatientData(c.object, { tier: 'store_send' })
      : checkPatientData(c.text, { tier: 'store_send' });
    assert.equal(res.blocked, true, `${c.id} expected blocked=true`);
    assert.equal(res.tier, 'store_send');
    if (c.expect_reason) {
      assert.ok(res.reasons.includes(c.expect_reason), `${c.id}: reasons=${res.reasons}`);
    }
  });
}

for (const c of fixtures.store_send_tier.must_pass) {
  check(`store_send_tier must_pass: ${c.id}`, () => {
    const res = c.object
      ? checkObjectPatientData(c.object, { tier: 'store_send' })
      : checkPatientData(c.text, { tier: 'store_send' });
    assert.equal(res.blocked, false, `${c.id} unexpectedly blocked: ${res.reasons}`);
  });
}

check('redactPatientData redacts store_send spans and leaves non-patient WA Health SOP intact', () => {
  const red = redactPatientData('Review UMRN: A1234567 and Medicare 2950 12345 1 today.', {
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

check('memory-guard hard-denies memory writes with store_send patient data and allows WA Health SOP', () => {
  const deny = memoryWritePhiDecision({
    tool_name: 'mcp__supermemory__add_memory',
    tool_input: { content: 'Patient: Jane Citizen, DOB: 14/03/1988' },
  });
  assert.equal(deny?.hard, true);
  assert.ok(deny.reasons.includes('name_plus_dob'));

  const denyViaDecision = memoryDecision({
    tool_name: 'mcp__supermemory__memory',
    tool_input: { action: 'save', text: 'NDIS participant number: 430123456' },
  });
  assert.equal(denyViaDecision?.hard, true);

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
  assert.equal(skipPhi.reason, 'skip:wa_health_or_phi');

  const skipSecret = evaluateRouting('Have codex rotate our api key in Paperclip');
  assert.equal(skipSecret.trigger, false);
  assert.equal(skipSecret.reason, 'skip:wa_health_or_phi');
});

check('precompact-capsule sanitizeText uses patient-filter redaction without blanket WA Health block', () => {
  const s1 = sanitizeText('Fix UMRN: A1234567 and NDIS participant number: 430123456');
  assert.ok(!s1.includes('A1234567'));
  assert.ok(!s1.includes('430123456'));
  assert.ok(s1.includes('[PHI_REDACTED]'));

  const s2 = sanitizeText('WA Health SOP at guidelines@health.wa.gov.au');
  assert.ok(s2.includes('WA Health SOP'));
});

console.log(JSON.stringify({ ok: true, suite: 'test-patient-filter.mjs', passed }));
