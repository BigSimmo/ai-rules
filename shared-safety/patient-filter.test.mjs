import test from 'node:test';
import assert from 'node:assert/strict';
import { checkPatientData as canonicalCheck, PATIENT_WRITE_TIER as canonicalTier } from '../patient-filter.mjs';
import { checkPatientData, PATIENT_WRITE_TIER } from './patient-filter.mjs';
import * as shared from './index.mjs';

test('shared-safety re-exports the canonical patient filter without copying it', () => {
  assert.equal(checkPatientData, canonicalCheck);
  assert.equal(PATIENT_WRITE_TIER, canonicalTier);
  assert.equal(shared.checkPatientData, canonicalCheck);
});

test('re-exported filter still flags a synthetic name next to a synthetic id', () => {
  const sampleName = ['Patient', 'Jane', 'Citizen'].join(' ');
  const sampleId = ['A', '1234567'].join('');
  const blocked = checkPatientData([sampleName, 'UMRN', sampleId].join(' '), { tier: 'paperclip_write' });
  assert.equal(blocked.blocked, true);
  const allowed = checkPatientData(['UMRN', sampleId, 'only'].join(' '), { tier: 'paperclip_write' });
  assert.equal(allowed.blocked, false);
});
