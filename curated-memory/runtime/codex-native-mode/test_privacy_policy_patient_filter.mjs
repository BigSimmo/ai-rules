// Focused test proving Codex native privacy-policy.cjs enforces the shared patient-filter.mjs (Item 24).
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { test } from 'node:test';

const require = createRequire(import.meta.url);
const pp = require('./privacy-policy.cjs');

const SYNTH_PATIENT = 'Synthetic note for Test Person, UMRN Z9999999. Follow up plan unchanged.';

test('blocks synthetic patient text and core non-patient identifiers across excludedContent, excludedArguments, and safeRecall', () => {
  assert.equal(pp.excludedContent(SYNTH_PATIENT), true);
  assert.equal(pp.excludedArguments({ content: SYNTH_PATIENT }), true);
  assert.equal(pp.safeRecall(SYNTH_PATIENT), '');

  // Cross-field name + UMRN pair must also be blocked.
  assert.equal(pp.excludedArguments({ name: 'Test Person', umrn: 'Z9999999' }), true);

  // Core non-patient identifiers remain blocked.
  assert.equal(pp.excludedContent('Medicare: 2123 45678 1'), true);
  assert.equal(pp.excludedContent('Transfer BSB 012-345'), true);
});

test('allows ordinary non-patient technical text unchanged', () => {
  const clean = 'Routine setup note: CI green and no patient details present.';
  assert.equal(pp.excludedContent(clean), false);
  assert.equal(pp.excludedArguments({ content: clean }), false);
  assert.equal(pp.safeRecall(clean), clean);
});
