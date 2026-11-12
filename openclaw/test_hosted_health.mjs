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

test('projects exact paired node connectivity and keeps absent or ambiguous evidence unknown', () => {
  const ids = { native: 'a'.repeat(64), browser: 'b'.repeat(64) };
  const native = { nodeId: ids.native, paired: true, connected: true, caps: ['system'], displayName: 'PRIVATE_NODE' };
  const browser = { nodeId: ids.browser, paired: true, connected: false, caps: ['browser'] };
  const project = nodes => projectSnapshot({ nodes: { nodes } }, ids);
  assert.equal(project([native, browser]).native_node, true);
  assert.equal(project([native, browser]).browser_node, false);
  assert.equal(project([native]).browser_node, null);
  assert.equal(project([native, { ...native, connected: false }]).native_node, null);
  assert.equal(project([{ ...native, connected: 'true' }]).native_node, null);
  assert.equal(project([{ ...native, caps: ['browser'] }]).native_node, null);
  assert.equal(project([{ ...native, paired: false }]).native_node, null);
  assert.equal(projectSnapshot({ nodes: [] }, ids).native_node, null);
  assert.doesNotMatch(JSON.stringify(project([native, browser])), /PRIVATE_NODE|nodeId|displayName/);
});
