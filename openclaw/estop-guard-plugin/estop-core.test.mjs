import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync, utimesSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { decide, evaluateFile, parseAwst, createRemoteChecker, MAX_HOLD_MS } from './estop-core.mjs';

const dir = mkdtempSync(path.join(tmpdir(), 'estop-'));
const f = (name, body) => { const p = path.join(dir, name); writeFileSync(p, body); return p; };
const NOW = Date.parse('2026-12-11T08:00:00Z');

test('missing files allow everything', async () => {
  assert.equal(await decide({ toolName: 'exec', files: [path.join(dir, 'nope')], now: NOW }), null);
});

test('plain-text ESTOP blocks writes, allows reads', async () => {
  const p = f('ESTOP', 'stop now');
  utimesSync(p, NOW / 1000, NOW / 1000);
  const r = await decide({ toolName: 'exec', files: [p], now: NOW });
  assert.equal(r.block, true);
  assert.match(r.blockReason, /ESTOP/);
  assert.equal(await decide({ toolName: 'read', files: [p], now: NOW }), null);
});

test('active:false and past expiry release', () => {
  assert.equal(evaluateFile(f('a.json', '{"active":false}'), { now: NOW }).active, false);
  assert.equal(evaluateFile(f('b.json', '{"active":true,"expires_at":"2026-12-11T17:00:00"}'), { now: NOW }).active, true);
  assert.equal(evaluateFile(f('c.json', '{"active":true,"expires_at":"2026-12-11T15:59:00"}'), { now: NOW + 3600_000 }).active, false);
});

test('zone-less expiry is AWST', () => {
  assert.equal(parseAwst('2026-12-11T16:00:00'), Date.parse('2026-12-11T08:00:00Z'));
});

test('7-day ceiling applies without expiry', () => {
  const p = f('d.json', JSON.stringify({ active: true, created_at: '2026-12-01T00:00:00Z' }));
  assert.equal(evaluateFile(p, { now: Date.parse('2026-12-01T00:00:00Z') + MAX_HOLD_MS + 1 }).active, false);
});

test('corrupt json fails closed', () => {
  assert.equal(evaluateFile(f('e.json', '{nope'), { now: NOW }).active, true);
});

test('remote: active, inactive, and stale fail-closed', async () => {
  let body = { active: true, reason: 'telegram /stop' };
  let fail = false;
  const fetchImpl = async () => { if (fail) throw new Error('down'); return { ok: true, status: 200, json: async () => body }; };
  const check = createRemoteChecker({ url: 'https://x', cacheMs: 1000, staleMs: 60_000, fetchImpl });
  assert.equal((await decide({ toolName: 'exec', files: [], remoteCheck: check, now: NOW })).block, true);
  body = { active: false };
  assert.equal(await decide({ toolName: 'exec', files: [], remoteCheck: check, now: NOW + 2000 }), null);
  fail = true;
  assert.equal(await decide({ toolName: 'exec', files: [], remoteCheck: check, now: NOW + 30_000 }), null);
  assert.equal((await decide({ toolName: 'exec', files: [], remoteCheck: check, now: NOW + 120_000 })).block, true);
});

test('non-ISO expiry is ignored, not misread month-first (fail closed)', () => {
  assert.ok(Number.isNaN(parseAwst('03/12/2026 6:00pm')));
  const p = f('g.json', JSON.stringify({ active: true, created_at: '2026-12-11T00:00:00Z', expires_at: '03/12/2026 6:00pm' }));
  assert.equal(evaluateFile(p, { now: NOW }).active, true);
});

test('torn JSON in a non-.json marker fails closed; dangling symlink is active', async () => {
  assert.equal(evaluateFile(f('ESTOP2', '{"active": tru'), { now: NOW }).active, true);
  const { symlinkSync } = await import('node:fs');
  const link = path.join(dir, 'dangling');
  symlinkSync(path.join(dir, 'does-not-exist'), link);
  assert.equal(evaluateFile(link, { now: NOW }).active, true);
});

// --- v2 integrity (digest) ---
import { computeEstopDigest, integrityProblem, ESTOP_DEFAULT_HOLD_MS } from './estop-core.mjs';
const v2 = (over = {}, { sign = true } = {}) => {
  const o = {
    schema_version: 2, active: true, mode: 'until_cleared', stop_id: 'abc', reason: 'test', source: 'telegram',
    set_by: 'josh', created_at: '2026-12-11T10:00:00+08:00', expires_at: null,
    hard_max_at: '2026-12-18T10:00:00+08:00', reminder_interval_hours: 12, ...over,
  };
  if (sign) o.integrity = { alg: 'sha256', value: computeEstopDigest(o) };
  return o;
};

test('v2: valid digest + active:true blocks, valid digest + active:false releases', () => {
  assert.equal(evaluateFile(f('v2a.json', JSON.stringify(v2())), { now: NOW }).active, true);
  assert.equal(evaluateFile(f('v2b.json', JSON.stringify(v2({ active: false }))), { now: NOW }).active, false);
});

test('v2: tampered active:false (digest mismatch) stays ACTIVE', () => {
  const o = v2(); o.active = false;
  const r = evaluateFile(f('v2c.json', JSON.stringify(o)), { now: NOW });
  assert.equal(r.active, true);
  assert.match(r.reason, /integrity_mismatch/);
  // Corrupt never lapses, even long after the 7-day ceiling.
  assert.equal(evaluateFile(f('v2c.json', JSON.stringify(o)), { now: NOW + 30 * 86400_000 }).active, true);
});

test('v2: missing integrity on a file declaring schema_version 2 stays ACTIVE', () => {
  const r = evaluateFile(f('v2d.json', JSON.stringify(v2({ active: false }, { sign: false }))), { now: NOW });
  assert.equal(r.active, true);
  assert.match(r.reason, /invalid_schema/);
});

test('v2: v2 fields without schema_version 2, and malformed digests, stay ACTIVE', () => {
  assert.equal(integrityProblem({ active: false, hard_max_at: '2026-12-18T10:00:00+08:00' }), 'invalid_schema');
  const o = v2({ active: false }); o.integrity.value = 'ABC';
  assert.equal(integrityProblem(o), 'invalid_schema');
  assert.equal(integrityProblem(v2({ active: 'false' })), 'invalid_schema');
  assert.equal(integrityProblem({ active: false }), null); // plain v1 unaffected
});

test('default hold matches protect-ward-flow ESTOP_DEFAULT_HOLD_MS (7 days)', () => {
  assert.equal(ESTOP_DEFAULT_HOLD_MS, 7 * 24 * 3_600_000);
  assert.equal(ESTOP_DEFAULT_HOLD_MS, MAX_HOLD_MS);
});

test('concurrent checks wait for an in-flight remote refresh', async () => {
  let release;
  let calls = 0;
  const fetchImpl = () => {
    calls += 1;
    if (calls === 1) return Promise.resolve({ ok: true, status: 200, json: async () => ({ active: false }) });
    return new Promise((r) => { release = () => r({ ok: true, status: 200, json: async () => ({ active: true, reason: 'remote stop' }) }); });
  };
  const check = createRemoteChecker({ url: 'https://x', cacheMs: 1000, staleMs: 60_000, fetchImpl });
  assert.equal((await check(0)).active, false);
  const first = check(2000);
  const second = check(2001);
  await new Promise((r) => setImmediate(r));
  release();
  assert.equal((await first).active, true);
  assert.equal((await second).active, true);
});
