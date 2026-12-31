import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync, utimesSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { decide, evaluateFile, parseAwst, createRemoteChecker } from './estop-core.mjs';

const dir = mkdtempSync(path.join(tmpdir(), 'estop-'));
const f = (name, body) => { const p = path.join(dir, name); writeFileSync(p, body); return p; };
const NOW = Date.parse('2026-12-11T08:00:00Z');
// One answer in the hub's public status shape.
const hub = (over = {}, at = NOW) => ({ stopped: false, corrupt: false, effective_expiry: null, server_time: new Date(at).toISOString(), ...over });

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

test('a stop without expiry has no automatic end, in v1 or v2 form', () => {
  const p = f('d.json', JSON.stringify({ active: true, created_at: '2026-12-01T00:00:00Z' }));
  assert.equal(evaluateFile(p, { now: NOW + 400 * 86400_000 }).active, true);
  assert.equal(evaluateFile(f('d2.json', JSON.stringify(v2())), { now: NOW + 400 * 86400_000 }).active, true);
  assert.equal(evaluateFile(f('D_ESTOP', ''), { now: NOW + 400 * 86400_000 }).active, true);
});

test('corrupt json fails closed', () => {
  assert.equal(evaluateFile(f('e.json', '{nope'), { now: NOW }).active, true);
});

test('remote: active, inactive, and stale fail-closed', async () => {
  let body = hub({ stopped: true });
  let fail = false;
  const fetchImpl = async () => { if (fail) throw new Error('down'); return { ok: true, status: 200, json: async () => body }; };
  const check = createRemoteChecker({ url: 'https://x', cacheMs: 1000, staleMs: 60_000, fetchImpl });
  assert.equal((await decide({ toolName: 'exec', files: [], remoteCheck: check, now: NOW })).block, true);
  body = hub({}, NOW + 100_000);
  assert.equal(await decide({ toolName: 'exec', files: [], remoteCheck: check, now: NOW + 100_000 }), null);
  fail = true;
  assert.equal(await decide({ toolName: 'exec', files: [], remoteCheck: check, now: NOW + 130_000 }), null);
  assert.equal((await decide({ toolName: 'exec', files: [], remoteCheck: check, now: NOW + 220_000 })).block, true);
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
import { computeEstopDigest, integrityProblem } from './estop-core.mjs';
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
  // Corrupt never lapses, however old it is.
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

test('concurrent checks wait for an in-flight remote refresh', async () => {
  let release;
  let calls = 0;
  const fetchImpl = () => {
    calls += 1;
    if (calls === 1) return Promise.resolve({ ok: true, status: 200, json: async () => hub({}, 0) });
    return new Promise((r) => { release = () => r({ ok: true, status: 200, json: async () => hub({ stopped: true }, 2000) }); });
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

// --- review-thread regressions ---
import { startupMessage, MAX_REMOTE_STALE_MS } from './estop-core.mjs';

test('digest matches a fixed vector computed by protect-ward-flow.mjs computeEstopDigest', () => {
  const o = v2({}, { sign: false });
  assert.equal(computeEstopDigest(o), 'a403e22cbd330b55c99ee1aa9544a3446188d7900331d066c03f8754689915e8');
});

test('parseAwst rejects impossible calendar dates instead of normalizing them', () => {
  for (const bad of ['2026-02-31T00:00:00', '2026-13-01T00:00:00', '2026-12-11T25:00:00', '2026-12-11T10:61:00', '2026-02-30', '2026-12-11T10:00:00+08:00x']) {
    assert.ok(Number.isNaN(parseAwst(bad)), bad);
  }
  assert.ok(Number.isNaN(parseAwst('2026-02-31T00:00:00Z')));
  assert.equal(parseAwst('2028-02-29T00:00:00+08:00'), Date.parse('2028-02-28T16:00:00Z'));
  // Malformed past-looking expiry must not release the stop.
  const p = f('cal.json', JSON.stringify({ active: true, created_at: '2026-12-11T00:00:00Z', expires_at: '2026-02-31T00:00:00' }));
  assert.equal(evaluateFile(p, { now: NOW }).active, true);
});

test('empty .json state file is corrupt and never lapses; empty plain marker is a normal hold', () => {
  const p = f('empty.json', '');
  assert.equal(evaluateFile(p, { now: NOW }).active, true);
  assert.equal(evaluateFile(p, { now: NOW + 30 * 86400_000 }).active, true);
  const m = f('EMPTY_ESTOP', '');
  utimesSync(m, NOW / 1000, NOW / 1000);
  assert.equal(evaluateFile(m, { now: NOW }).active, true);
});

test('non-object JSON state ([], null, 5) is corrupt and never lapses', () => {
  for (const body of ['[]', 'null', '5', '"x"', '[{"active":false}]']) {
    const p = f('nonobj.json', body);
    assert.equal(evaluateFile(p, { now: NOW + 30 * 86400_000 }).active, true, body);
  }
  const m = f('ESTOP_ARR', '[]');
  assert.equal(evaluateFile(m, { now: NOW + 30 * 86400_000 }).active, true);
});

test('remote: never-verified endpoint blocks immediately', async () => {
  const fetchImpl = async () => { throw new Error('down'); };
  const check = createRemoteChecker({ url: 'https://x', fetchImpl });
  assert.equal((await check(NOW)).active, true);
});

test('remote: staleMs is capped at ten minutes', async () => {
  let fail = false;
  const fetchImpl = async () => { if (fail) throw new Error('down'); return { ok: true, status: 200, json: async () => hub() }; };
  const check = createRemoteChecker({ url: 'https://x', cacheMs: 1000, staleMs: 24 * 3600_000, fetchImpl });
  assert.equal((await check(NOW)).active, false);
  fail = true;
  assert.equal((await check(NOW + MAX_REMOTE_STALE_MS - 1000)).active, false);
  assert.equal((await check(NOW + MAX_REMOTE_STALE_MS + 2000)).active, true);
});

test('remote: a backwards clock step forces a refresh and blocks when unverified', async () => {
  let fail = false;
  let calls = 0;
  const fetchImpl = async () => { calls += 1; if (fail) throw new Error('down'); return { ok: true, status: 200, json: async () => hub() }; };
  const check = createRemoteChecker({ url: 'https://x', cacheMs: 1000, staleMs: 60_000, fetchImpl });
  assert.equal((await check(NOW)).active, false);
  fail = true;
  const before = calls;
  assert.equal((await check(NOW - 3600_000)).active, true);
  assert.ok(calls > before);
});

test('startup log never includes the remote URL', () => {
  const msg = startupMessage(['/a'], { remoteUrl: 'https://hub.example/estop?token=SECRET' });
  assert.doesNotMatch(msg, /SECRET|hub\.example/);
  assert.match(msg, /remote: configured/);
  assert.match(startupMessage(['/a'], {}), /remote: none/);
});

// --- the hub's public status shape ---
import { MAX_REMOTE_SKEW_MS } from './estop-core.mjs';
const hubCheck = (state) => createRemoteChecker({
  url: 'https://x', cacheMs: 1000,
  fetchImpl: async () => { if (state.fail) throw new Error('down'); return { ok: true, status: 200, json: async () => state.body }; },
});

test('hub status: stopped blocks writes, allows reads, and only a clear answer releases', async () => {
  const state = { body: hub({ stopped: true }) };
  const check = hubCheck(state);
  const call = (toolName, now) => decide({ toolName, files: [], remoteCheck: check, now });
  assert.match((await call('exec', NOW)).blockReason, /stopped at the hub/);
  assert.equal(await call('read', NOW), null);
  state.body = hub({}, NOW + 90_000);
  assert.equal(await call('exec', NOW + 90_000), null);
});

test('hub status: an older or too early clear never replaces a stop', async () => {
  for (const stop of [hub({ stopped: true }), hub({ corrupt: true }), hub({ stopped: true, server_time: null })]) {
    const state = { body: stop };
    const check = hubCheck(state);
    assert.equal((await check(NOW)).active, true);
    for (const [i, age] of [-60_000, 0, 1, 89_999].entries()) {
      state.body = hub({}, NOW + age);
      assert.equal((await check(NOW + 60_000 + i * 2000)).active, true, String(age));
    }
    state.body = { ...stop, server_time: new Date(NOW - 30_000).toISOString() }; // a late stop does not move the time back
    assert.equal((await check(NOW + 80_000)).active, true);
    state.body = hub({}, NOW + 89_000);
    assert.equal((await check(NOW + 89_000)).active, true);
    state.body = hub({}, NOW + 90_000);
    assert.equal((await check(NOW + 90_000)).active, false);
  }
});

test('hub status: a delayed stop after a clear cannot move the last stop time back', async () => {
  const state = { body: hub({ stopped: true }, NOW + 60_000) };
  const check = hubCheck(state);
  assert.equal((await check(NOW + 60_000)).active, true);
  state.body = hub({}, NOW + 150_000);
  assert.equal((await check(NOW + 150_000)).active, false);
  state.body = hub({ stopped: true }, NOW + 40_000);
  assert.equal((await check(NOW + 152_000)).active, true);
  state.body = hub({}, NOW + 149_000);
  assert.equal((await check(NOW + 154_000)).active, true);
  state.body = hub({}, NOW + 156_000);
  assert.equal((await check(NOW + 156_000)).active, false);
});

test('hub status: corrupt is a stop, and a hub stop is never expired locally', async () => {
  assert.equal((await hubCheck({ body: hub({ corrupt: true }) })(NOW)).active, true);
  assert.equal((await hubCheck({ body: hub({ stopped: true, effective_expiry: '2020-01-01T00:00:00Z' }) })(NOW)).active, true);
});

test('hub status: incomplete, odd or old answers never release a stop', async () => {
  const later = NOW + 200_000;
  const bad = [{ stopped: false }, { corrupt: false }, hub({ stopped: 'false' }, later), hub({ corrupt: null }, later), hub({ server_time: null }, later), hub({ server_time: later }, later),
    hub({ server_time: new Date(later).toISOString().slice(0, 19) }, later), hub({ server_time: new Date(later).toISOString().replace('T', ' ') }, later),
    ...['+00:00', '+08:00', '+00:60', '+99:99'].map(zone => hub({ server_time: new Date(later).toISOString().replace('Z', zone) }, later)),
    hub({}, later - MAX_REMOTE_SKEW_MS - 1000), hub({}, later + MAX_REMOTE_SKEW_MS + 1000), { ...hub({}, later), stopped: undefined, active: false }, { active: false },
    { active: false, server_time: new Date(later).toISOString() }, { active: true, expires_at: '2020-01-01T00:00:00Z' }, [], null];
  for (const body of bad) {
    const state = { body: hub({ stopped: true }) };
    const check = hubCheck(state);
    assert.equal((await check(NOW)).active, true);
    state.body = body;
    assert.equal((await check(later)).active, true, JSON.stringify(body));
  }
});

test('remote: the older active:false answer cannot vouch for a clear', async () => {
  assert.equal((await hubCheck({ body: { active: false } })(NOW)).active, true);
});

test('hub status: an outage keeps the last answer for ten minutes, then blocks', async () => {
  const state = { body: hub() };
  const check = hubCheck(state);
  assert.equal((await check(NOW)).active, false);
  state.fail = true;
  assert.equal((await check(NOW + 60_000)).active, false);
  assert.equal((await check(NOW + MAX_REMOTE_STALE_MS + 2000)).active, true);
});

import { evaluateAgentPause, remoteState } from './estop-core.mjs';

test('evaluateAgentPause rejects impossible dates and never ends a zone-less pause early', () => {
  const pauseDir = path.join(dir, 'pauses');
  const writePause = (id, rec) => {
    const file = path.join(pauseDir, `${id}.json`);
    const body = JSON.stringify(rec);
    return {
      statSync: (p) => { if (p === file) return { isFile: () => true }; const e = new Error('ENOENT'); e.code = 'ENOENT'; throw e; },
      readFileSync: (p) => { if (p === file) return body; throw new Error('unexpected'); },
    };
  };
  const rolled = evaluateAgentPause({
    agentId: 'alpha',
    pauseDir,
    now: Date.parse('2026-04-01T00:00:00Z'),
    fs: writePause('alpha', { active: true, expires_at: '2026-02-31T00:00:00Z', reason: 'bad date' }),
  });
  assert.equal(rolled.active, true);
  assert.match(rolled.reason, /expiry unreadable/);

  const badText = evaluateAgentPause({
    agentId: 'beta',
    pauseDir,
    now: NOW,
    fs: writePause('beta', { active: true, expires_at: '03/12/2026 6:00pm' }),
  });
  assert.equal(badText.active, true);

  for (const expires_at of [' 2026-01-01 00:00', ' 2026-01-01', ' 2026-01-01T00:00:00Z']) {
    const spaced = writePause('epsilon', { active: true, expires_at });
    assert.equal(evaluateAgentPause({ agentId: 'epsilon', pauseDir, now: NOW, fs: spaced }).active, true, expires_at);
  }

  // No zone: 16:00 is 08:00Z read as Perth time (NOW), 16:00Z on a UTC server, 06:00Z on a Brisbane one. The later of
  // Perth and the server's own zone applies.
  const zoneLess = writePause('gamma', { active: true, expires_at: '2026-12-11T16:00:00' });
  const savedTz = process.env.TZ;
  try {
    for (const [tz, end] of [['UTC', NOW + 8 * 3_600_000], ['Australia/Perth', NOW], ['Australia/Brisbane', NOW]]) {
      process.env.TZ = tz;
      assert.equal(evaluateAgentPause({ agentId: 'gamma', pauseDir, now: end - 1000, fs: zoneLess }).active, true, tz);
      assert.equal(evaluateAgentPause({ agentId: 'gamma', pauseDir, now: end, fs: zoneLess }).active, false, tz);
    }
  } finally {
    if (savedTz === undefined) delete process.env.TZ; else process.env.TZ = savedTz;
  }

  const leap = writePause('delta', { active: true, expires_at: '2028-02-29T00:00:00+08:00' });
  assert.equal(evaluateAgentPause({ agentId: 'delta', pauseDir, now: Date.parse('2028-02-28T15:59:59Z'), fs: leap }).active, true);
  assert.equal(evaluateAgentPause({ agentId: 'delta', pauseDir, now: Date.parse('2028-02-28T16:00:00Z'), fs: leap }).active, false);
});

test('hub status: impossible calendar date in server_time is rejected by hubTime', async () => {
  assert.throws(
    () => remoteState({ stopped: false, corrupt: false, effective_expiry: null, server_time: '2026-02-31T08:00:00Z' }, Date.parse('2026-03-03T08:00:00Z')),
    /server_time_untrusted/,
  );
  const state = { body: hub({ stopped: true }, Date.parse('2026-03-03T07:55:00Z')) };
  const check = hubCheck(state);
  assert.equal((await check(Date.parse('2026-03-03T07:55:00Z'))).active, true);
  state.body = { stopped: false, corrupt: false, effective_expiry: null, server_time: '2026-02-31T08:00:00Z' };
  assert.equal((await check(Date.parse('2026-03-03T08:00:00Z'))).active, true);
});
