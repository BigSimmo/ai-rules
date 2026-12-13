#!/usr/bin/env node
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { spawn, spawnSync } from 'node:child_process';
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const NODE = process.execPath;
const HERE = path.dirname(fileURLToPath(import.meta.url));
const STAGED_ADAPTER = path.join(HERE, 'shared-guard-adapter.mjs');
const AI_RULES_DIR = process.env.AI_RULES_DIR || HERE;

const tmp = mkdtempSync(path.join(tmpdir(), 'lease-test-'));
const leaseDir = path.join(tmp, 'leases');
const logPath = path.join(tmp, 'shared-guard.log');
mkdirSync(leaseDir, { recursive: true });

function runAdapter(host, payload, extraEnv = {}, adapterPath = STAGED_ADAPTER) {
  return spawnSync(NODE, [adapterPath, host], {
    input: typeof payload === 'string' ? payload : JSON.stringify(payload),
    encoding: 'utf8',
    windowsHide: true,
    env: {
      ...process.env,
      SHARED_GUARD_LEASE_DIR: leaseDir,
      SHARED_GUARD_TEST: '1', SHARED_GUARD_LOG: logPath,
      SHARED_GUARD_LEASE_TTL_MS: '180000',
      ...extraEnv,
    },
  });
}

function runAdapterAsync(host, payload, extraEnv = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(NODE, [STAGED_ADAPTER, host], {
      windowsHide: true,
      env: {
        ...process.env,
        SHARED_GUARD_LEASE_DIR: leaseDir,
        SHARED_GUARD_TEST: '1', SHARED_GUARD_LOG: logPath,
        SHARED_GUARD_LEASE_TTL_MS: '180000',
        ...extraEnv,
      },
    });
    let stdout = '';
    let stderr = '';
    child.stdout.on('data', d => { stdout += d; });
    child.stderr.on('data', d => { stderr += d; });
    child.on('error', reject);
    child.on('close', status => resolve({ status, stdout, stderr }));
    child.stdin.end(JSON.stringify(payload));
  });
}

function leaseFileFor(absNormalizedLower) {
  const hash = createHash('sha256').update(absNormalizedLower.replaceAll('\\', '/').toLowerCase()).digest('hex');
  return path.join(leaseDir, `${hash}.json`);
}

async function spawnLiveSleeper() {
  const child = spawn(NODE, ['-e', 'setTimeout(() => {}, 20000)'], { windowsHide: true, stdio: 'ignore' });
  await new Promise(resolve => setTimeout(resolve, 60));
  return child;
}

async function killAndWait(child) {
  if (!child || child.exitCode !== null) return;
  child.kill();
  await new Promise(resolve => child.once('exit', resolve));
}

const sleepers = [];
try {
  const sleeperA = await spawnLiveSleeper();
  const sleeperB = await spawnLiveSleeper();
  sleepers.push(sleeperA, sleeperB);

  const targetPy = 'C:/Users/joshs/AppData/Local/hermes/bin/synthetic_lease_target.py';
  const targetPs1 = 'C:/Users/joshs/AppData/Local/hermes/pc-control/notify-josh.ps1';
  const targetDaily = 'C:/Users/joshs/Backups/claude-work/agent-estate/lanes/daily-watch.ps1';
  const targetPyLease = leaseFileFor(targetPy);

  // (1) Writer A acquires lease on shared critical file
  let r = runAdapter('antigravity', {
    toolCall: { name: 'edit_file', args: { Path: targetPy } },
    session_id: 'session-writer-a',
    writer: 'agent-writer-a',
    pid: sleeperA.pid,
  });
  assert.equal(r.status, 0, `Writer A should acquire lease: ${r.stderr}`);
  assert.equal(r.stdout.trim(), '');
  assert.ok(existsSync(targetPyLease), 'Lease JSON must be written on acquire');
  const leaseA = JSON.parse(readFileSync(targetPyLease, 'utf8'));
  assert.equal(leaseA.writer, 'agent-writer-a');
  assert.equal(leaseA.pid, sleeperA.pid);
  assert.equal(leaseA.session_id, 'session-writer-a');
  assert.ok(leaseA.acquired_at && leaseA.expires_at, 'Lease must include acquired_at and expires_at');
  const ttlMs = Date.parse(leaseA.expires_at) - Date.parse(leaseA.acquired_at);
  assert.ok(ttlMs >= 179_000 && ttlMs <= 181_000, `Expected 180s TTL, got ${ttlMs}ms`);
  console.log('PASS (1) writer A acquires 180s lease');

  // (2) Writer B with live PID is blocked (and same-PID different-session is also blocked)
  r = runAdapter('grok', {
    hookEventName: 'pre_tool_use',
    hook_event_name: 'PreToolUse',
    toolName: 'search_replace',
    toolInput: { file_path: targetPy },
    session_id: 'session-writer-b',
    writer: 'agent-writer-b',
    pid: sleeperB.pid,
  });
// Josh, 13 Dec 2026 (batch A): the lease is a warning now, not a refusal: the second writer passes (exit 0) with a one-line WARNING and the holder keeps the lease.
  assert.equal(r.status, 0, 'Writer B with live PID is warned, not blocked');
  assert.match(r.stderr, /WARNING/);
  assert.match(r.stderr, /agent-writer-a/);
  assert.match(r.stderr, new RegExp(String(sleeperA.pid)));
  assert.match(r.stderr, /180s|lease/i);
  assert.equal(JSON.parse(readFileSync(targetPyLease, 'utf8')).writer, 'agent-writer-a', 'holder keeps the lease');

  r = runAdapter('hermes', {
    tool_name: 'write_file',
    args: { path: targetPs1 },
    session_id: 'hermes-1',
    writer: 'hermes-writer-1',
    pid: sleeperA.pid,
  });
  assert.equal(r.status, 0, `Hermes writer 1 should acquire lease on notify-josh.ps1: ${r.stderr}`);
  r = runAdapter('hermes', {
    tool_name: 'write_file',
    args: { path: targetPs1 },
    session_id: 'hermes-2',
    writer: 'hermes-writer-2',
    pid: sleeperA.pid,
  });
  assert.equal(r.status, 0, 'Second Hermes session is warned, not blocked, even on same host PID');
  assert.match(r.stderr, /WARNING/);
  console.log('PASS (2) writer B with live PID (and different session) is warned, not blocked');

  // (3) Same writer/session/PID re-acquires cleanly and refreshes TTL
  const earlierExpiry = Date.parse(leaseA.expires_at);
  await new Promise(resolve => setTimeout(resolve, 30));
  r = runAdapter('antigravity', {
    toolCall: { name: 'write_file', args: { TargetFile: targetPy } },
    session_id: 'session-writer-a',
    writer: 'agent-writer-a',
    pid: sleeperA.pid,
  });
  assert.equal(r.status, 0, `Same writer re-entry must succeed: ${r.stderr}`);
  const refreshed = JSON.parse(readFileSync(targetPyLease, 'utf8'));
  assert.ok(Date.parse(refreshed.expires_at) > earlierExpiry, 'Re-entry must refresh expires_at');
  console.log('PASS (3) same writer/session/PID re-acquires and refreshes TTL');

  // (4) Expired lease (>180s) and malformed/unbounded leases break automatically
  const pastAcquired = new Date(Date.now() - 200_000).toISOString();
  const pastExpired = new Date(Date.now() - 20_000).toISOString();
  writeFileSync(targetPyLease, JSON.stringify({
    writer: 'agent-writer-a',
    pid: sleeperA.pid,
    session_id: 'session-writer-a',
    path: targetPy,
    acquired_at: pastAcquired,
    expires_at: pastExpired,
  }), 'utf8');
  r = runAdapter('antigravity', {
    toolCall: { name: 'edit_file', args: { Path: targetPy } },
    session_id: 'session-writer-b',
    writer: 'agent-writer-b',
    pid: sleeperB.pid,
  });
  assert.equal(r.status, 0, `Expired lease must break automatically: ${r.stderr}`);
  const afterExpiry = JSON.parse(readFileSync(targetPyLease, 'utf8'));
  assert.equal(afterExpiry.writer, 'agent-writer-b');

  writeFileSync(targetPyLease, JSON.stringify({
    writer: 'agent-writer-b',
    pid: sleeperB.pid,
    session_id: 'session-writer-b',
    path: targetPy,
    acquired_at: new Date(Date.now() - 185_000).toISOString(),
    expires_at: new Date(Date.now() + 600_000).toISOString(),
  }), 'utf8');
  r = runAdapter('antigravity', {
    toolCall: { name: 'edit_file', args: { Path: targetPy } },
    session_id: 'session-writer-a',
    writer: 'agent-writer-a',
    pid: sleeperA.pid,
  });
  assert.equal(r.status, 0, 'Lease older than 180s since acquired_at must break even with future expires_at');

  writeFileSync(targetPyLease, '{not valid json', 'utf8');
  r = runAdapter('antigravity', {
    toolCall: { name: 'edit_file', args: { Path: targetPy } },
    session_id: 'session-writer-a',
    writer: 'agent-writer-a',
    pid: sleeperA.pid,
  });
  assert.equal(r.status, 0, 'Corrupt lease JSON must break safely');

  writeFileSync(targetPyLease, JSON.stringify({
    writer: 'rogue-missing-acquired',
    pid: sleeperB.pid,
    session_id: 'session-rogue',
    path: targetPy,
    expires_at: '2099-01-01T00:00:00.000Z',
  }), 'utf8');
  r = runAdapter('antigravity', {
    toolCall: { name: 'edit_file', args: { Path: targetPy } },
    session_id: 'session-writer-a',
    writer: 'agent-writer-a',
    pid: sleeperA.pid,
  });
  assert.equal(r.status, 0, 'Missing acquired_at with far-future expires_at must break');

  writeFileSync(targetPyLease, JSON.stringify({
    writer: 'rogue-future-acquired',
    pid: sleeperB.pid,
    session_id: 'session-rogue-2',
    path: targetPy,
    acquired_at: new Date(Date.now() + 60_000).toISOString(),
    expires_at: new Date(Date.now() + 180_000).toISOString(),
  }), 'utf8');
  r = runAdapter('antigravity', {
    toolCall: { name: 'edit_file', args: { Path: targetPy } },
    session_id: 'session-writer-a',
    writer: 'agent-writer-a',
    pid: sleeperA.pid,
  });
  assert.equal(r.status, 0, 'Future-skewed acquired_at (>5s ahead) must break');

  const sharedHome = path.join(tmp, 'shared-home');
  const temp1 = path.join(tmp, 'temp-1');
  const temp2 = path.join(tmp, 'temp-2');
  mkdirSync(sharedHome, { recursive: true });
  mkdirSync(temp1, { recursive: true });
  mkdirSync(temp2, { recursive: true });
  const runWithTemp = (host, payload, tempDir) => spawnSync(NODE, [STAGED_ADAPTER, host], {
    input: JSON.stringify(payload),
    encoding: 'utf8',
    windowsHide: true,
    env: {
      ...process.env,
      SHARED_GUARD_LEASE_DIR: '',
      SHARED_GUARD_TEST: '1', SHARED_GUARD_LOG: logPath,
      SHARED_GUARD_LEASE_TTL_MS: '180000',
      HOME: sharedHome,
      USERPROFILE: sharedHome,
      TEMP: temp1 === tempDir ? temp1 : temp2,
      TMP: temp1 === tempDir ? temp1 : temp2,
    },
  });
  r = runWithTemp('antigravity', {
    toolCall: { name: 'edit_file', args: { Path: targetPy } },
    session_id: 'home-writer-a',
    writer: 'home-writer-a',
    pid: sleeperA.pid,
  }, temp1);
  assert.equal(r.status, 0, `Default leaseDir acquire failed: ${r.stderr}`);
  r = runWithTemp('grok', {
    hookEventName: 'pre_tool_use',
    hook_event_name: 'PreToolUse',
    toolName: 'search_replace',
    toolInput: { file_path: targetPy },
    session_id: 'home-writer-b',
    writer: 'home-writer-b',
    pid: sleeperB.pid,
  }, temp2);
  assert.equal(r.status, 0, 'Cross-client differing TEMP/TMP still hit the shared homedir leaseDir (warned, not blocked)');
  assert.match(r.stderr, /WARNING/);
  console.log('PASS (4) expired/corrupt/unbounded lease breaks & homedir leaseDir shared across TEMP envs');

  // (4b) A client with a short TTL must not overwrite another client's live 180s lease
  const targetShortTtl = 'C:/Users/joshs/AppData/Local/hermes/bin/synthetic_short_ttl_target.py';
  r = runAdapter('antigravity', {
    toolCall: { name: 'edit_file', args: { Path: targetShortTtl } },
    session_id: 'ttl-long-a',
    writer: 'ttl-long-a',
    pid: sleeperA.pid,
  });
  assert.equal(r.status, 0, `Default-TTL writer should acquire: ${r.stderr}`);
  r = runAdapter('antigravity', {
    toolCall: { name: 'edit_file', args: { Path: targetShortTtl } },
    session_id: 'ttl-short-b',
    writer: 'ttl-short-b',
    pid: sleeperB.pid,
  }, { SHARED_GUARD_LEASE_TTL_MS: '1000' });
  assert.equal(r.status, 0, '1s-TTL client is warned, not blocked, by a live 180s lease');
  assert.match(r.stderr, /WARNING/);
  assert.equal(JSON.parse(readFileSync(leaseFileFor(targetShortTtl), 'utf8')).writer, 'ttl-long-a');
  console.log('PASS (4b) short-TTL client cannot overwrite a live 180s lease');

  // (4c) Truly concurrent acquisitions: exactly one writer wins the per-file lock/lease
  const targetRace = 'C:/Users/joshs/AppData/Local/hermes/bin/synthetic_race_target.py';
  const raceResults = await Promise.all([
    runAdapterAsync('antigravity', {
      toolCall: { name: 'edit_file', args: { Path: targetRace } },
      session_id: 'race-a', writer: 'race-a', pid: sleeperA.pid,
    }),
    runAdapterAsync('antigravity', {
      toolCall: { name: 'edit_file', args: { Path: targetRace } },
      session_id: 'race-b', writer: 'race-b', pid: sleeperB.pid,
    }),
  ]);
  assert.ok(raceResults.every(x => x.status === 0 && !/"(?:deny|block)"|permissionDecision"\s*:\s*"deny/i.test(x.stdout || '')), `Both concurrent writers pass (exit 0, no deny on stdout): ${JSON.stringify(raceResults)}`);
  assert.equal(raceResults.filter(x => /WARNING/.test(x.stderr)).length, 1, 'Exactly one concurrent writer is warned');
  console.log('PASS (4c) concurrent acquisitions: one wins, the other is warned');

  // (4d) Shell-based writes to a shared critical file honour the same lease
  const targetShell = 'C:/Users/joshs/AppData/Local/hermes/bin/synthetic_shell_target.py';
  r = runAdapter('antigravity', {
    toolCall: { name: 'edit_file', args: { Path: targetShell } },
    session_id: 'shell-a', writer: 'shell-a', pid: sleeperA.pid,
  });
  assert.equal(r.status, 0, `Writer A should acquire shell target lease: ${r.stderr}`);
  r = runAdapter('hermes', {
    tool_name: 'terminal',
    args: { command: `powershell -NoProfile -Command "Set-Content -Path '${targetShell}' -Value x"` },
    session_id: 'shell-b', writer: 'shell-b', pid: sleeperB.pid,
  });
  assert.equal(r.status, 0, `Shell Set-Content on a leased file is warned, not blocked: ${r.stdout}${r.stderr}`);
  assert.match(r.stderr, /shell-a|lease/i);
  r = runAdapter('hermes', {
    tool_name: 'terminal',
    args: { command: `echo x > ${targetShell}` },
    session_id: 'shell-b', writer: 'shell-b', pid: sleeperB.pid,
  });
  assert.equal(r.status, 0, 'Shell redirect to a leased file is warned, not blocked');
  assert.match(r.stderr, /WARNING/);
  r = runAdapter('hermes', {
    tool_name: 'terminal',
    args: { command: `Get-Content '${targetShell}'` },
    session_id: 'shell-b', writer: 'shell-b', pid: sleeperB.pid,
  });
  assert.equal(r.status, 0, `Read-only shell access must not be blocked: ${r.stdout}${r.stderr}`);
  console.log('PASS (4d) shell-based writes see the lease (warning); reads do not');

  // (5) Dead PID lease breaks immediately
  const deadChild = await spawnLiveSleeper();
  const deadPid = deadChild.pid;
  await killAndWait(deadChild);
  writeFileSync(leaseFileFor(targetDaily), JSON.stringify({
    writer: 'crashed-agent',
    pid: deadPid,
    session_id: 'crashed-session',
    path: targetDaily,
    acquired_at: new Date().toISOString(),
    expires_at: new Date(Date.now() + 170_000).toISOString(),
  }), 'utf8');
  r = runAdapter('antigravity', {
    toolCall: { name: 'edit_file', args: { Path: targetDaily } },
    session_id: 'session-survivor',
    writer: 'survivor-agent',
    pid: sleeperB.pid,
  });
  assert.equal(r.status, 0, `Dead PID lease must break immediately: ${r.stderr}`);
  const afterDead = JSON.parse(readFileSync(leaseFileFor(targetDaily), 'utf8'));
  assert.equal(afterDead.writer, 'survivor-agent');
  assert.equal(afterDead.pid, sleeperB.pid);
  console.log('PASS (5) dead PID lease breaks immediately');

  // (6) Existing guard suite regressions pass against the adapter
  const sandbox = path.join(tmp, 'ai-rules-sandbox');
  mkdirSync(sandbox, { recursive: true });
  for (const fname of readdirSync(AI_RULES_DIR)) {
    if (/\.(?:mjs|json|py)$/i.test(fname)) {
      copyFileSync(path.join(AI_RULES_DIR, fname), path.join(sandbox, fname));
    }
  }
  const srcHookPy = path.join(AI_RULES_DIR, 'hooks-src', 'supermemory_hook.py');
  if (existsSync(srcHookPy)) {
    mkdirSync(path.join(sandbox, 'hooks-src'), { recursive: true });
    copyFileSync(srcHookPy, path.join(sandbox, 'hooks-src', 'supermemory_hook.py'));
  }
  copyFileSync(STAGED_ADAPTER, path.join(sandbox, 'shared-guard-adapter.mjs'));
  const sgaTest = spawnSync(NODE, [path.join(sandbox, 'test-shared-guard-adapter.mjs')], {
    encoding: 'utf8',
    windowsHide: true,
    env: { ...process.env, SHARED_GUARD_TEST: '1', SHARED_GUARD_LEASE_DIR: leaseDir, SHARED_GUARD_LEASE_TTL_MS: '180000' },
  });
  assert.equal(sgaTest.status, 0, `test-shared-guard-adapter.mjs failed:\n${sgaTest.stdout}\n${sgaTest.stderr}`);
  assert.match(sgaTest.stdout, /PASS shared-guard-adapter fixtures/);

  const laneD = spawnSync(NODE, ['--test', path.join(sandbox, 'test-lane-d-hook-fixes.mjs')], {
    encoding: 'utf8',
    windowsHide: true,
    env: { ...process.env, SHARED_GUARD_TEST: '1', SHARED_GUARD_LEASE_DIR: leaseDir, SHARED_GUARD_LEASE_TTL_MS: '180000' },
  });
  assert.equal(laneD.status, 0, `test-lane-d-hook-fixes.mjs failed:\n${laneD.stdout}\n${laneD.stderr}`);

  const browserGuards = spawnSync(NODE, [path.join(sandbox, 'test-browser-guards.mjs')], {
    encoding: 'utf8',
    windowsHide: true,
    env: { ...process.env, SHARED_GUARD_TEST: '1', SHARED_GUARD_LEASE_DIR: leaseDir, SHARED_GUARD_LEASE_TTL_MS: '180000' },
  });
  assert.equal(browserGuards.status, 0, `test-browser-guards.mjs failed:\n${browserGuards.stdout}\n${browserGuards.stderr}`);
  console.log('PASS (6) existing guard suite regressions pass against staged adapter');
  console.log('ALL ACTIVE-WRITER LEASE TESTS PASSED');
} finally {
  await Promise.all(sleepers.map(killAndWait));
  rmSync(tmp, { recursive: true, force: true });
}
