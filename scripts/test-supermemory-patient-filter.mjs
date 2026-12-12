// Tests for scripts/supermemory-patient-filter.mjs, run against a fake copy of the plugin's hooks.
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { findTargets, apply, remove, isPatched, filterLoads, patchedFilterPath } from './supermemory-patient-filter.mjs';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const FILTER = path.join(REPO, 'patient-filter.mjs');
const SCRIPT = path.join(REPO, 'scripts', 'supermemory-patient-filter.mjs');
const CLINICAL = 'Reviewed Mrs Jane Citizen UMRN 1234567 on the ward today';
const PLAIN = 'Fixed the deploy script; key sk-test-abc stays out';

const ORIGINAL = `'use strict';
function redactSecrets(text) { return String(text).replace(/sk-[a-z-]+/g, '[REDACTED:key]'); }
module.exports = { redactSecrets };
`;

function fakePlugin() {
  const root = mkdtempSync(path.join(tmpdir(), 'sm-plugins-'));
  const hooks = path.join(root, 'cache', 'supermemory-plugins', 'claude-supermemory', '0.4.0', 'plugin', 'hooks');
  mkdirSync(path.join(hooks, 'lib'), { recursive: true });
  writeFileSync(path.join(hooks, 'capture.js'), '// capture\n');
  writeFileSync(path.join(hooks, 'lib', 'redact.js'), ORIGINAL);
  return { root, redact: path.join(hooks, 'lib', 'redact.js') };
}

// Load the patched module in a fresh Node so require() caches don't leak between tests.
function run(file, text) {
  const r = spawnSync(process.execPath, ['-e',
    `process.stdout.write(require(${JSON.stringify(file)}).redactSecrets(${JSON.stringify(text)}))`], { encoding: 'utf8' });
  assert.equal(r.status, 0, r.stderr);
  return r.stdout;
}

test('finds the installed copy and nothing else', () => {
  const { root, redact } = fakePlugin();
  mkdirSync(path.join(root, 'other', 'hooks', 'lib'), { recursive: true });
  writeFileSync(path.join(root, 'other', 'hooks', 'lib', 'redact.js'), ORIGINAL);
  assert.deepEqual(findTargets(root), [redact]);
});

test('apply masks patient details, keeps secret redaction and is idempotent', { skip: !filterLoads(FILTER) && 'Node lacks require(esm)' }, () => {
  const { redact } = fakePlugin();
  assert.equal(apply(redact, FILTER), 'patched');
  assert.equal(apply(redact, FILTER), 'already patched');
  assert.equal(readFileSync(redact, 'utf8').split('ai-rules patient filter v1').length, 2);
  const out = run(redact, CLINICAL);
  assert.ok(!out.includes('1234567'), out);
  assert.ok(out.includes('[patient details removed]'), out);
  assert.equal(run(redact, PLAIN), 'Fixed the deploy script; key [REDACTED:key] stays out');
});

test('fails closed when the filter cannot load', () => {
  const { redact } = fakePlugin();
  apply(redact, path.join(tmpdir(), 'missing-patient-filter.mjs'));
  assert.equal(run(redact, PLAIN), '[REDACTED:patient_filter_unavailable]');
});

test('remove takes out only the block', () => {
  const { redact } = fakePlugin();
  apply(redact, FILTER);
  assert.equal(remove(redact), 'removed');
  assert.equal(readFileSync(redact, 'utf8'), ORIGINAL);
  assert.equal(isPatched(redact), false);
});

test('--check exits 1 when unpatched and 0 once applied', () => {
  const { root } = fakePlugin();
  const check = () => spawnSync(process.execPath, [SCRIPT, '--root', root], { encoding: 'utf8' }).status;
  assert.equal(check(), 1);
  assert.equal(spawnSync(process.execPath, [SCRIPT, '--apply', '--root', root], { encoding: 'utf8' }).status, 0);
  assert.equal(check(), filterLoads(FILTER) ? 0 : 1);
});

test('no installed plugin is not an error', () => {
  const root = mkdtempSync(path.join(tmpdir(), 'sm-empty-'));
  assert.equal(spawnSync(process.execPath, [SCRIPT, '--root', root], { encoding: 'utf8' }).status, 0);
  assert.ok(existsSync(root));
});

test('a plugin update keeps its new code through apply and remove', () => {
  const { redact } = fakePlugin();
  apply(redact, FILTER);
  const UPDATED = ORIGINAL.replace('[REDACTED:key]', '[REDACTED:secret]');
  writeFileSync(redact, UPDATED);
  assert.equal(apply(redact, FILTER), 'patched');
  assert.equal(readFileSync(redact + '.orig-ai-rules', 'utf8'), UPDATED);
  remove(redact);
  assert.equal(readFileSync(redact, 'utf8'), UPDATED);
});

test('--check flags a patch whose filter path is stale, and --apply repairs it', () => {
  const { root, redact } = fakePlugin();
  apply(redact, path.join(tmpdir(), 'moved-away', 'patient-filter.mjs'));
  const check = () => spawnSync(process.execPath, [SCRIPT, '--root', root], { encoding: 'utf8' });
  const r = check();
  assert.equal(r.status, 1);
  assert.match(r.stdout, /STALE FILTER PATH/);
  assert.equal(apply(redact, FILTER), 'repatched');
  assert.equal(patchedFilterPath(redact), FILTER);
  assert.equal(readFileSync(redact, 'utf8').split('ai-rules patient filter v1').length, 2);
  assert.equal(check().status, filterLoads(FILTER) ? 0 : 1);
});
