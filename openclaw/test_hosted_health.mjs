import test from 'node:test';
import assert from 'node:assert/strict';
import { projectSnapshot } from './hosted_health.mjs';

test('projects only fixed health metadata, never configuration secrets or skill text', () => {
  const result = projectSnapshot({
    health: { ok: true },
    config: { config: { plugins: { entries: { 'openclaw-supermemory': {
      enabled: true, config: { apiKey: 'PRIVATE_FIXTURE', autoRecall: false, autoCapture: false }
    } } } } },
    plugins: { plugins: [{ id: 'openclaw-supermemory', enabled: true, runtime: { state: 'active' }, version: '2.1.19' }] },
    skills: { skills: [{ eligible: true, description: 'PRIVATE_FIXTURE' }] },
    recall: { ok: true, output: { details: { memories: [{ content: 'Cedar4827 violet sprockets PRIVATE_FIXTURE' }] } } }
  });
  assert.equal(result.gateway_ok, true);
  assert.equal(result.supermemory_active, true);
  assert.equal(result.supermemory_auto_capture, false);
  assert.equal(result.eligible_skills, 1);
  assert.equal(result.supermemory_recall_ok, true);
  assert.doesNotMatch(JSON.stringify(result), /PRIVATE_FIXTURE|apiKey|description/);
});

test('unavailable responses stay unknown; disabled and empty stay observable', () => {
  assert.equal(projectSnapshot({}).supermemory_active, null);
  assert.equal(projectSnapshot({ plugins: { plugins: [] } }).supermemory_active, false);
  assert.equal(projectSnapshot({ skills: { skills: [] } }).eligible_skills, 0);
  assert.equal(projectSnapshot({}).eligible_skills, null);
});

test('retrieval recognises the existing marker without depending on sentence layout', () => {
  assert.equal(projectSnapshot({ recall: { ok: true, output: { details: { memories: [
    { content: 'Canary Cedar4827 has phrase violet sprockets.' }
  ] } } } }).supermemory_recall_ok, true);
});
