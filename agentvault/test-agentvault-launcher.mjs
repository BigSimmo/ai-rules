#!/usr/bin/env node
// Offline tests for agentvault/launch-agentvault.mjs. No Credential Manager, PowerShell or op call is made.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { CREDENTIAL_TARGET, HELPER, readCredentialToken, resolveEnv } from './launch-agentvault.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FAKE = 'ops_' + 'launcher_fixture_'.repeat(4);
const OLD = 'ops_' + 'stale_environment_'.repeat(4);

test('windows: the credential wins over a stale inherited variable and only the copy carries it', () => {
  const env = { PATH: 'x', OP_SERVICE_ACCOUNT_TOKEN: OLD };
  const r = resolveEnv({ env, platform: 'win32', read: () => FAKE });
  assert.equal(r.env.OP_SERVICE_ACCOUNT_TOKEN, FAKE);
  assert.equal(r.source, 'credential-manager');
  assert.equal(env.OP_SERVICE_ACCOUNT_TOKEN, OLD, 'the caller env object is not mutated');
  assert.equal(r.env.PATH, 'x');
});

test('windows: no credential falls back to the inherited variable, and to nothing', () => {
  assert.deepEqual(resolveEnv({ env: { OP_SERVICE_ACCOUNT_TOKEN: OLD }, platform: 'win32', read: () => null }).source, 'environment');
  const none = resolveEnv({ env: {}, platform: 'win32', read: () => null });
  assert.equal(none.source, 'none');
  assert.equal(none.env.OP_SERVICE_ACCOUNT_TOKEN, undefined);
});

test('windows: a failed read warns and does not pass an inherited token to the server', () => {
  const warnings = [];
  const env = { PATH: 'x', OP_SERVICE_ACCOUNT_TOKEN: OLD, op_service_account_token: OLD };
  const r = resolveEnv({ env, platform: 'win32', read: () => { throw new Error('Credential Manager read failed (exit 1).'); }, warn: m => warnings.push(m) });
  assert.equal(r.source, 'none');
  assert.equal(r.env.OP_SERVICE_ACCOUNT_TOKEN, undefined);
  assert.equal(r.env.op_service_account_token, undefined);
  assert.equal(r.env.PATH, 'x');
  assert.equal(env.OP_SERVICE_ACCOUNT_TOKEN, OLD);
  assert.equal(env.op_service_account_token, OLD);
  assert.deepEqual(warnings, ['Credential Manager read failed (exit 1).']);
});

test('non-windows: Credential Manager is never consulted', () => {
  let called = false;
  const r = resolveEnv({ env: { OP_SERVICE_ACCOUNT_TOKEN: OLD }, platform: 'linux', read: () => { called = true; return FAKE; } });
  assert.equal(called, false);
  assert.equal(r.source, 'environment');
});

test('readCredentialToken: pinned PowerShell, hidden window, helper path, no shell; exit 3 means no entry', () => {
  let seen;
  const t = readCredentialToken({ env: { SystemRoot: 'C:\\Windows' }, exec: (file, args, opts) => { seen = { file, args, opts }; return `${FAKE}\r\n`; } });
  assert.equal(t, FAKE);
  assert.equal(seen.file, 'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe');
  assert.deepEqual(seen.args.slice(-4), ['-File', HELPER, '-Action', 'Read']);
  assert.ok(seen.args.includes('-NoProfile') && seen.args.includes('-NonInteractive'));
  assert.equal(seen.opts.windowsHide, true);
  assert.equal(seen.opts.stdio[0], 'ignore');
  assert.equal(seen.opts.shell, undefined);
  assert.equal(readCredentialToken({ exec: () => { const e = new Error('x'); e.status = 3; throw e; } }), null);
  assert.equal(readCredentialToken({ exec: () => '  \r\n' }), null);
});

test('readCredentialToken: an error never carries helper output', () => {
  try {
    readCredentialToken({ exec: () => { const e = new Error(`boom ${FAKE}`); e.status = 1; e.stdout = FAKE; e.stderr = FAKE; throw e; } });
    assert.fail('should throw');
  } catch (e) {
    assert.match(e.message, /Credential Manager read failed \(exit 1\)/);
    assert.ok(!e.message.includes(FAKE) && !JSON.stringify(e).includes(FAKE) && e.stdout === undefined && e.stderr === undefined);
  }
});

test('helper script: fixed target, value never written to a console or file, Read is the only action that emits it', () => {
  assert.equal(CREDENTIAL_TARGET, 'agentvault/OP_SERVICE_ACCOUNT_TOKEN');
  const ps = readFileSync(path.join(HERE, 'credman-token.ps1'), 'utf8');
  assert.ok(ps.includes(`$Target = '${CREDENTIAL_TARGET}'`));
  assert.equal((ps.match(/\[Console\]::Out\.Write/g) ?? []).length, 1);
  assert.ok(!/Write-Host|Write-Output|Out-File|Set-Content|Add-Content|ConvertFrom-SecureString|Start-Transcript/.test(ps));
  assert.ok(!/"[^"\n]*\$(plain|t)(?!\.Length)\b[^"\n]*"/.test(ps), 'the value is never interpolated into a string');
});

test('the launcher does not touch agentvault-mcp.mjs checks: it only calls serve({ env })', () => {
  const src = readFileSync(path.join(HERE, 'launch-agentvault.mjs'), 'utf8');
  assert.match(src, /serve\(\{ env \}\)/);
  assert.ok(!/process\.env\.OP_SERVICE_ACCOUNT_TOKEN\s*=/.test(src), 'the launcher must not put the token in its own environment');
});

test('desktop mode: no Credential Manager read and no inherited token', () => {
  let reads = 0;
  const { env, source } = resolveEnv({ env: { AGENTVAULT_AUTH: 'desktop', OP_SERVICE_ACCOUNT_TOKEN: 'ops_inherited_fixture_value' }, platform: 'win32', read: () => { reads++; return 'x'; } });
  assert.equal(reads, 0);
  assert.equal(source, 'desktop-app');
  assert.equal(env.OP_SERVICE_ACCOUNT_TOKEN, undefined);
});
