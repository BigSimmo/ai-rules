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

test('verify-loaded enforces --log, --require-log invocation boundaries, restart slicing, and remoteUrl validity', () => {
  const runArgs = (plugins, extraArgs) => {
    const cfg = path.join(dir, `c${Math.random().toString(36).slice(2)}.json`);
    writeFileSync(cfg, JSON.stringify({ plugins: { load: { paths: [here] }, ...plugins } }));
    return spawnSync(process.execPath, [script, cfg, ...extraArgs], { encoding: 'utf8' });
  };
  const enabled = { entries: { 'josh-estop-guard': { enabled: true } } };

  const okLog = path.join(dir, 'ok.log');
  writeFileSync(okLog, '2026-12-27T10:00:01Z pid=4201 [josh-estop-guard] ESTOP guard active. Watching files: /data/.openclaw/ESTOP\n');
  const badLog = path.join(dir, 'bad.log');
  writeFileSync(badLog, '2026-12-27T10:00:01Z gateway started normally\n');
  const errAfterLog = path.join(dir, 'err-after.log');
  writeFileSync(errAfterLog, '2026-12-27T10:00:01Z [josh-estop-guard] ESTOP guard active\n2026-12-27T10:00:02Z josh-estop-guard failed to load: boom\n');
  const restartLog = path.join(dir, 'restart.log');
  const prior = '2026-12-27T09:00:01Z pid=1001 [josh-estop-guard] ESTOP guard active. Watching files: /data/.openclaw/ESTOP\n';
  writeFileSync(restartLog, `${prior}2026-12-27T10:00:00Z gateway starting pid=2002\n2026-12-27T10:00:01Z gateway ready without plugin\n`);
  const wsRestartLog = path.join(dir, 'ws-restart.log');
  writeFileSync(wsRestartLog, '2026-12-27T10:00:01Z [josh-estop-guard] ESTOP guard active. Watching files: /data/.openclaw/ESTOP\n2026-12-27T10:00:05Z listening on ws://127.0.0.1:18789\n2026-12-27T10:00:06Z gateway started\n');

  // --require-log without a current-invocation boundary fails closed.
  assert.equal(runArgs(enabled, ['--log', okLog, '--require-log']).status, 1);
  // Valid current-invocation boundaries pass (including post-load listener/ready lines after plugin activation).
  assert.equal(runArgs(enabled, ['--log', okLog, '--after-byte', '0', '--require-log']).status, 0);
  assert.equal(runArgs(enabled, ['--log', okLog, '--since', '2026-12-27T10:00:00Z', '--require-log']).status, 0);
  assert.equal(runArgs(enabled, ['--log', okLog, '--pid', '4201', '--require-log']).status, 0);
  assert.equal(runArgs(enabled, ['--log', wsRestartLog, '--since', '2026-12-27T10:00:00Z', '--require-log']).status, 0);
  // Stale historical lines from prior invocations fail across --since, --after-byte, --pid, and restart slicing.
  assert.equal(runArgs(enabled, ['--log', okLog, '--since', '2026-12-27T10:05:00Z', '--require-log']).status, 1);
  assert.equal(runArgs(enabled, ['--log', okLog, '--pid', '9999', '--require-log']).status, 1);
  assert.equal(runArgs(enabled, ['--log', restartLog, '--after-byte', String(Buffer.byteLength(prior)), '--require-log']).status, 1);
  assert.equal(runArgs(enabled, ['--log', restartLog]).status, 1);
  assert.equal(runArgs(enabled, ['--log', okLog, '--after-byte', '999999', '--require-log']).status, 1);
  // Missing active line, load error after active line, missing log, bad remoteUrl all fail closed.
  assert.equal(runArgs(enabled, ['--log', badLog, '--after-byte', '0', '--require-log']).status, 1);
  assert.equal(runArgs(enabled, ['--log', errAfterLog, '--after-byte', '0', '--require-log']).status, 1);
  assert.equal(runArgs(enabled, ['--require-log']).status, 1);
  assert.equal(runArgs(enabled, ['--log', path.join(dir, 'missing.log'), '--after-byte', '0']).status, 1);
  assert.equal(runArgs({ entries: { 'josh-estop-guard': { enabled: true, config: { remoteUrl: 'not-a-url' } } } }, []).status, 1);
  assert.equal(runArgs({ entries: { 'josh-estop-guard': { enabled: true, config: { remoteUrl: 'https://edge.example.invalid/api/estop/state' } } } }, []).status, 0);
});
