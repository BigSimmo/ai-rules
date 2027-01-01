// JOSA-1083 tests for the admin audit trail. Run: node scripts/admin-broker/test-admin-audit.mjs
import assert from 'node:assert/strict';
import http from 'node:http';
import { mkdtempSync, readFileSync, writeFileSync, existsSync, statSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const tmp = mkdtempSync(path.join(os.tmpdir(), 'admin-audit-'));
const tokenFile = path.join(tmp, 'tok');
writeFileSync(tokenFile, 'fake-token-123\n');
const got = [];
const server = http.createServer((rq, rs) => {
  let b = ''; rq.on('data', c => b += c);
  rq.on('end', () => { got.push({ auth: rq.headers.authorization, body: JSON.parse(b) }); rs.end('{}'); });
});
await new Promise(r => server.listen(0, '127.0.0.1', r));
const url = `http://127.0.0.1:${server.address().port}/api/checkin`;
let n = 0;
const mk = extra => ({ HERMES_ADMIN_BROKER_DIR: path.join(tmp, `b${n++}`), HERMES_ADMIN_KEY_FILE: path.join(tmp, 'k'), SHARED_GUARD_TEST: '1',
  ADMIN_AUTO_APPROVE: '1', HERMES_ESTOP_PATH: path.join(tmp, 'no-estop'), ...extra });
Object.assign(process.env, mk({}));
const m = await import('./admin-core.mjs');
const hs = { estopPath: path.join(tmp, 'no-estop') };
let pass = 0;
const t = async (name, fn) => { try { await fn(); pass++; console.log('ok  ', name); } catch (e) { console.log('FAIL', name, '\n', e.message); process.exitCode = 1; } };
const file = e => path.join(e.HERMES_ADMIN_BROKER_DIR, 'audit', 'admin-audit.jsonl');
// A made-up command with a made-up secret-looking argument that must never leave the machine.
const CMD = 'Restart-Service -Name "FakeSvc SECRET-ARG-777"'; // an everyday command, so auto mode runs it
function runOne(e) {
  const r = m.createRequest(CMD, { by: 'tester-a', env: e });
  assert.ok(r.ok, r.reason);
  const ranCmds = [];
  const out = m.runApproved({ key: null, exec: c => { ranCmds.push(c); return { code: 0, stdout: 'x', stderr: '' }; }, env: e, hardstopOpts: hs });
  return { out, ranCmds };
}
await t('record is posted with the right fields, no args or env', async () => {
  const e = mk({ ADMIN_AUDIT_URL: url, ADMIN_AUDIT_TOKEN_FILE: tokenFile, FAKE_ENV_SECRET: 'ENVVAL-999' });
  Object.assign(process.env, e);
  const { out, ranCmds } = runOne(e);
  assert.equal(out[0].ran, true); assert.deepEqual(ranCmds, [CMD]);
  await m.flushAudit();
  assert.equal(got.length, 1);
  const { auth, body } = got[0];
  assert.equal(auth, 'Bearer fake-token-123');
  assert.deepEqual(Object.keys(body).sort(), ['agent', 'approver', 'args_sha256', 'command', 'host', 'kind', 'outcome', 'requester', 'tier', 'ts']);
  assert.equal(body.command, 'Restart-Service'); assert.equal(body.tier, 'routine'); assert.equal(body.requester, 'tester-a');
  assert.equal(body.outcome, 'ran-ok'); assert.equal(body.kind, 'admin-audit'); assert.match(body.args_sha256, /^[a-f0-9]{64}$/);
  const raw = JSON.stringify(got[0]);
  assert.ok(!raw.includes('SECRET-ARG-777') && !raw.includes('ENVVAL-999') && !raw.includes('FakeSvc'));
  assert.ok(!existsSync(file(e)), 'no local copy when the post succeeds');
});
await t('endpoint down: record goes to a mode-600 local file and the command still runs', async () => {
  const dead = http.createServer(); await new Promise(r => dead.listen(0, '127.0.0.1', r));
  const deadUrl = `http://127.0.0.1:${dead.address().port}/x`; await new Promise(r => dead.close(r));
  const e = mk({ ADMIN_AUDIT_URL: deadUrl, ADMIN_AUDIT_TOKEN_FILE: tokenFile });
  Object.assign(process.env, e);
  const { out, ranCmds } = runOne(e);
  assert.equal(out[0].ran, true); assert.deepEqual(ranCmds, [CMD]);
  await m.flushAudit();
  const lines = readFileSync(file(e), 'utf8').trim().split('\n').map(JSON.parse);
  assert.equal(lines.length, 1); assert.equal(lines[0].command, 'Restart-Service');
  assert.ok(!JSON.stringify(lines).includes('SECRET-ARG-777'));
  if (process.platform !== 'win32') assert.equal(statSync(file(e)).mode & 0o777, 0o600);
});
await t('slow endpoint does not delay the command (runApproved returns before the post ends)', async () => {
  const slow = http.createServer(() => {}); await new Promise(r => slow.listen(0, '127.0.0.1', r));
  const e = mk({ ADMIN_AUDIT_URL: `http://127.0.0.1:${slow.address().port}/x`, ADMIN_AUDIT_TOKEN_FILE: tokenFile });
  Object.assign(process.env, e);
  const t0 = Date.now(); const { out } = runOne(e);
  assert.equal(out[0].ran, true); assert.ok(Date.now() - t0 < 1500);
  await m.flushAudit(); // aborted at ~3 s, then written locally
  assert.ok(existsSync(file(e)));
  slow.closeAllConnections?.(); await new Promise(r => slow.close(r));
});
await t('no URL configured: local JSONL only', async () => {
  const e = mk({}); delete e.ADMIN_AUDIT_URL; Object.assign(process.env, e); delete process.env.ADMIN_AUDIT_URL;
  const before = got.length; runOne(e); await m.flushAudit();
  assert.equal(got.length, before); assert.ok(existsSync(file(e)));
});
await t('argument data before the first space never leaks as the command name', async () => {
  const { buildRecord } = await import('./admin-audit.mjs');
  const pw = ['Hunter', '2!'].join(''); // made-up value assembled at run time
  const cmd = `$p='${pw}';Set-LocalUser -Name x -Password $p`;
  const rec = buildRecord({ req: { command: cmd, by: 'tester-a' }, approval: { kind: 'auto' }, outcome: 'ran:ok' });
  assert.equal(rec.command, 'unparsed');
  assert.ok(!JSON.stringify(rec).includes(pw));
  assert.match(rec.args_sha256, /^[a-f0-9]{64}$/);
  assert.equal(buildRecord({ req: { command: 'Restart-Service -Name a' }, approval: {}, outcome: 'x' }).command, 'Restart-Service');
  assert.equal(buildRecord({ req: { command: 'C:\\tools\\a.exe /k' }, approval: {}, outcome: 'x' }).command, 'unparsed');
});
await t('non-https non-loopback URL: no post, no token sent, local JSONL only', async () => {
  let called = 0;
  const { emitAudit, buildRecord } = await import('./admin-audit.mjs');
  const e = mk({ ADMIN_AUDIT_URL: 'http://audit.example.invalid/x', ADMIN_AUDIT_TOKEN_FILE: tokenFile });
  const rec = buildRecord({ req: { command: 'Restart-Service -Name a' }, approval: {}, outcome: 'x' });
  emitAudit(rec, { env: e, localDir: path.dirname(file(e)), fetchImpl: async () => { called++; return { ok: true }; } });
  await m.flushAudit();
  assert.equal(called, 0); assert.ok(existsSync(file(e)));
});
await t('awkward inputs always produce schema-valid records', async () => {
  const { buildRecord, MAX_BODY_BYTES } = await import('./admin-audit.mjs');
  const ID = /^[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}$/, CM = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$/;
  const keys = ['agent', 'approver', 'args_sha256', 'command', 'host', 'kind', 'outcome', 'requester', 'tier', 'ts'];
  const long = 'a'.repeat(5000);
  const cases = [
    { host: 'my host name', by: 'tester a', kind: 'auto', outcome: 'ran:ok' },
    { host: '--weird', by: '@@bob', kind: 'chat', outcome: '!!' },
    { host: long, by: long, kind: 'agent', by2: long, outcome: long, command: long + ' arg' },
    { host: '', by: '', kind: 'mystery', outcome: '' },
    { host: 'h', by: 'x', kind: undefined, outcome: 'refused', approval: { kind: 'agent', by: null } },
    { host: 'h', by: 'x', kind: 'agent', outcome: 'o', approval: { kind: 'agent', by: '' } },
    { host: 'h', by: 'x', kind: 'agent', outcome: 'o', approval: { kind: 'agent', by: 'ünï cödé/ok' } },
    { host: 'h', by: 'x', outcome: 'o', command: 'Get-Thing SECRET-ARG', approval: { kind: 'auto' } },
  ];
  for (const c of cases) {
    const rec = buildRecord({ req: { command: c.command ?? 'Restart-Service -x', by: c.by }, approval: c.approval ?? { kind: c.kind, by: c.by2 }, outcome: c.outcome, host: c.host });
    assert.deepEqual(Object.keys(rec).sort(), keys);
    assert.equal(rec.kind, 'admin-audit');
    assert.match(rec.ts, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{3})?Z$/);
    for (const k of ['host', 'agent', 'requester', 'outcome']) assert.match(rec[k], ID, k);
    assert.ok(rec.approver === null || ID.test(rec.approver), 'approver');
    assert.match(rec.command, CM);
    assert.ok(['routine', 'risky'].includes(rec.tier));
    assert.match(rec.args_sha256, /^[a-f0-9]{64}$/);
    assert.ok(Buffer.byteLength(JSON.stringify(rec)) <= MAX_BODY_BYTES);
    assert.ok(!JSON.stringify(rec).includes('SECRET-ARG'));
  }
  const mk2 = (kind, by) => buildRecord({ req: { command: 'a', by: 'r' }, approval: { kind, by }, outcome: 'o' });
  assert.equal(mk2('auto').tier, 'routine'); assert.equal(mk2('mystery').tier, 'risky'); assert.equal(mk2('chat').tier, 'risky');
  assert.equal(mk2('agent', '').approver, null); assert.equal(mk2('agent', null).approver, null);
  assert.equal(buildRecord({ req: { command: 'a', by: 'bad host' }, approval: {}, outcome: 'o', host: 'my host' }).host, 'my-host');
});
server.close(); server.closeAllConnections?.();
console.log(`${pass} passed${process.exitCode ? ', FAILURES' : ''}`);
