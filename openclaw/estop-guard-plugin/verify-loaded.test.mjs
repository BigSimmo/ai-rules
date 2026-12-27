import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const script = path.join(here, 'verify-loaded.mjs');
const dir = mkdtempSync(path.join(tmpdir(), 'verify-'));
const run = (plugins) => {
  const cfg = path.join(dir, `c${Math.random().toString(36).slice(2)}.json`);
  writeFileSync(cfg, JSON.stringify({ plugins: { load: { paths: [here] }, ...plugins } }));
  return spawnSync(process.execPath, [script, cfg], { encoding: 'utf8' }).status;
};

test('verify-loaded accepts only absent/true enabled', () => {
  assert.equal(run({ entries: { 'josh-estop-guard': {} } }), 0);
  assert.equal(run({ entries: { 'josh-estop-guard': { enabled: true } } }), 0);
  assert.equal(run({ enabled: ['josh-estop-guard'] }), 0);
});

test('verify-loaded rejects malformed or disabled entries', () => {
  for (const entry of [{ enabled: false }, { enabled: 'false' }, { enabled: 0 }, { enabled: null }, null, 'yes', true, []]) {
    assert.equal(run({ entries: { 'josh-estop-guard': entry } }), 1, JSON.stringify(entry));
  }
  assert.equal(run({}), 1);
});

test('verify-loaded enforces --log, --require-log, and remoteUrl validity', () => {
  const runArgs = (plugins, extraArgs) => {
    const cfg = path.join(dir, `c${Math.random().toString(36).slice(2)}.json`);
    writeFileSync(cfg, JSON.stringify({ plugins: { load: { paths: [here] }, ...plugins } }));
    return spawnSync(process.execPath, [script, cfg, ...extraArgs], { encoding: 'utf8' });
  };
  const okLog = path.join(dir, 'ok.log');
  writeFileSync(okLog, '[josh-estop-guard] ESTOP guard active. Watching files: /data/.openclaw/ESTOP\n');
  const badLog = path.join(dir, 'bad.log');
  writeFileSync(badLog, 'gateway started normally\n');
  const errAfterLog = path.join(dir, 'err-after.log');
  writeFileSync(errAfterLog, '[josh-estop-guard] ESTOP guard active\njosh-estop-guard failed to load: boom\n');

  assert.equal(runArgs({ entries: { 'josh-estop-guard': { enabled: true } } }, ['--log', okLog, '--require-log']).status, 0);
  assert.equal(runArgs({ entries: { 'josh-estop-guard': { enabled: true } } }, ['--log', badLog, '--require-log']).status, 1);
  assert.equal(runArgs({ entries: { 'josh-estop-guard': { enabled: true } } }, ['--log', errAfterLog, '--require-log']).status, 1);
  assert.equal(runArgs({ entries: { 'josh-estop-guard': { enabled: true } } }, ['--require-log']).status, 1);
  assert.equal(runArgs({ entries: { 'josh-estop-guard': { enabled: true } } }, ['--log', path.join(dir, 'missing.log')]).status, 1);
  assert.equal(runArgs({ entries: { 'josh-estop-guard': { enabled: true, config: { remoteUrl: 'not-a-url' } } } }, []).status, 1);
  assert.equal(runArgs({ entries: { 'josh-estop-guard': { enabled: true, config: { remoteUrl: 'https://edge.example.invalid/api/estop/state' } } } }, []).status, 0);
});
