import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const NODE = 'C:\\Program Files\\nodejs\\node.exe';
const ADAPTER = 'C:\\Users\\joshs\\ai-rules\\shared-guard-adapter.mjs';
const tmp = mkdtempSync(join(tmpdir(), 'sga-test-'));
const logPath = join(tmp, 'test.log');

function run(host, payload) {
  return spawnSync(NODE, [ADAPTER, host], {
    input: typeof payload === 'string' ? payload : JSON.stringify(payload),
    encoding: 'utf8',
    env: { ...process.env, SHARED_GUARD_LOG: logPath },
  });
}

try {
  let r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: 'git status' } });
  assert.equal(r.status, 0);
  assert.equal(r.stdout.trim(), '');

  r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: 'echo hi > C:\\Users\\joshs\\ai-rules\\protect-ward-flow.mjs' } });
  assert.equal(r.status, 0, r.stderr);
  assert.equal(JSON.parse(r.stdout).decision, 'ask');

  r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -File C:\\Users\\joshs\\ai-rules\\guard-tripwire.ps1 ' + '-Accept' } });
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).decision, 'deny');

  r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: 'hermes gateway restart' } });
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).decision, 'deny');

  r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: 'git push --force origin feat' } });
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).decision, 'deny');

  r = run('hermes', { tool_name: 'terminal', args: { command: 'echo hi > C:\\Users\\joshs\\ai-rules\\protect-ward-flow.mjs' } });
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).action, 'block');

  r = run('hermes', { tool_name: 'terminal', args: { command: 'hermes gateway restart' } });
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).action, 'block');

  r = run('antigravity', '{bad json');
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).decision, 'deny');

  const log = readFileSync(logPath, 'utf8');
  assert.match(log, /antigravity.*ask/);
  assert.match(log, /hermes.*refuse/);
  console.log('PASS shared-guard-adapter: 8/8');
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
