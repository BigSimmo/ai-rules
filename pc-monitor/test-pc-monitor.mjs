// Tests for pc-monitor (docs/pc-monitor-connector-spec.md). Made-up data only; no real Windows calls.
// Run: node --test pc-monitor/test-pc-monitor.mjs
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, writeFileSync, existsSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createMonitor } from './core.mjs';
import { createCard, readCard, recordDecision, setOff, paths, decisionFromWords, needsPhoneCode, readAnswer } from './approvals.mjs';
import { createPhoneCode, hotp, totp, stepAt, splitCode, base32Encode, base32Decode, checkCode, setup as phoneSetup, secretPath } from './phone-code.mjs';
import { handleRpc, filterReply, createHttpServer, PROTOCOL_VERSIONS, loadOrCreateToken, tokenPath } from './server.mjs';
import { run as approveCli } from './approve.mjs';

const FAKE_NAME = 'Jane Citizen';
const FAKE_UMRN = 'A1234567';
// A made-up authenticator key for the tests (RFC 6238's own test key). Josh's real key never leaves his PC's DPAPI file.
const PHONE_SECRET = Buffer.from('1234567890'.repeat(2)) // RFC 4226/6238 published test key;

function fakeSys(overrides = {}) {
  const calls = { graceful: [], force: [], launch: [], restart: [] };
  const procs = [
    // Extra fields a careless layer might add: none of them may reach a reply.
    { name: 'notepad', pid: 4242, memory: 20 * 1024 ** 2, cpu_pct: 0.5, start: '2026-12-12T01:00:00.000Z', title: `${FAKE_NAME} UMRN ${FAKE_UMRN} - Notepad`, commandLine: 'notepad.exe C:\\Patients\\secret.txt', path: 'C:\\Windows\\notepad.exe' },
    { name: 'chrome', pid: 5001, memory: 900 * 1024 ** 2, cpu_pct: 12, start: '2026-12-12T00:00:00.000Z', title: 'Inbox (3)' },
    { name: 'chrome', pid: 5002, memory: 300 * 1024 ** 2, cpu_pct: 2, start: '2026-12-12T00:00:01.000Z' },
    { name: 'node', pid: 6000, memory: 100 * 1024 ** 2, cpu_pct: 1, start: '2026-12-12T00:00:02.000Z' },
  ];
  const sys = {
    selfPid: 1, parentPid: 2, calls, procs,
    cpuPercent: () => 40,
    health: async () => ({ boot: '2026-12-10T00:00:00.000Z', mem_total: 32 * 1024 ** 3, mem_free: 2 * 1024 ** 3, commit_total: 48 * 1024 ** 3, commit_free: 6 * 1024 ** 3, disks: [{ id: 'C:', size: 1000 * 1024 ** 3, free: 50 * 1024 ** 3, label: `${FAKE_NAME} files` }], pending_restart: true, hostname: 'SECRET-HOST' }),
    processes: async () => procs.map(p => ({ ...p })),
    outlook: async () => ({ running: true, responding: false, memory: 400 * 1024 ** 2, events: [{ id: 1000, t: '2026-12-11T00:00:00Z', message: `Faulting module for ${FAKE_NAME}` }, { id: 1002, t: '2026-12-11T01:00:00Z' }] }),
    serviceState: async n => (n === 'sshd' ? 'Running' : 'Stopped'),
    portListening: async port => port !== 8642,
    healthOk: async () => true,
    launch: async exe => { calls.launch.push(exe); },
    closeGracefully: async pid => { calls.graceful.push(pid); if (sys.gracefulWorks) { const i = procs.findIndex(p => p.pid === pid); if (i >= 0) procs.splice(i, 1); } return true; },
    forceClose: async pid => { calls.force.push(pid); const i = procs.findIndex(p => p.pid === pid); if (i >= 0) procs.splice(i, 1); },
    restartConnector: async svc => { calls.restart.push(svc); return { ok: true }; },
    gracefulWorks: true,
    ...overrides,
  };
  return sys;
}

// strict: the card and phone-code flow, which since 19 Dec 2026 (full autonomy) runs only with HARDSTOPS_STRICT=1. Most tests
// below pin that flow (the one-step undo); the 'Full autonomy' tests use strict: false, the default on the PC.
function setup({ sysOverrides, clock, phoneSetUp = true, strict = true } = {}) {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'pcmon-test-'));
  const env = { ...process.env, PC_MONITOR_DIR: dir };
  if (strict) env.HARDSTOPS_STRICT = '1';
  else delete env.HARDSTOPS_STRICT;
  const estopPath = path.join(dir, 'ESTOP-test');
  const sys = fakeSys(sysOverrides);
  let t = Date.parse('2026-12-12T02:00:00Z');
  const now = clock || (() => t);
  if (phoneSetUp) writeFileSync(secretPath(env), 'stand-in for the DPAPI file');
  const phoneCode = createPhoneCode({ env, loadSecret: () => PHONE_SECRET });
  const mon = createMonitor({ sys, env, estopPath, now, gracefulWaitMs: 20_000, phoneCode });
  return { dir, env, estopPath, sys, mon, now, advance: ms => { t += ms; } };
}

const call = (mon, name, args = {}, ctx = { caller: 'Test agent' }) => mon.tools[name].fn(args, ctx);
// Passes on Josh's answer. For a close, the phone code his app would show at that moment goes with it, unless the test
// gives its own (phoneCode: null leaves it out).
const relay = (env, card, { by = 'claude', words = 'yes', at, phoneCode } = {}) => {
  const c = readCard(card.card_id ?? card.id, { env });
  const code = phoneCode === undefined ? (needsPhoneCode(c) ? totp(PHONE_SECRET, at ?? Date.now()) : undefined) : (phoneCode ?? undefined);
  return recordDecision({ id: c.id, code: c.code, by, words, chat: 'test chat', saidAt: at, phoneCode: code }, { env, now: at });
};

// ---------------------------------------------------------------------------------------------------------------
// Readings
// ---------------------------------------------------------------------------------------------------------------

test('readings return only allowed fields and never titles, command lines, paths or event text', async () => {
  const { mon } = setup();
  const all = JSON.stringify([
    await call(mon, 'pc_health'),
    await call(mon, 'pc_top_programs', { top: 5 }),
    await call(mon, 'pc_outlook_status'),
    await call(mon, 'pc_connectors_status'),
  ]);
  for (const leak of [FAKE_NAME, FAKE_UMRN, 'Notepad"', 'secret.txt', 'C:\\\\Windows', 'Inbox (3)', 'Faulting', 'SECRET-HOST', 'title', 'commandLine', '"path"', 'message', 'label']) {
    assert.ok(!all.includes(leak), `leaked: ${leak}`);
  }
  const h = await call(mon, 'pc_health');
  assert.deepEqual(Object.keys(h).sort(), ['commit', 'cpu_pct', 'disks', 'last_restart', 'memory', 'pending_restart', 'uptime_hours', 'warnings'].sort());
  assert.deepEqual(Object.keys(h.disks[0]).sort(), ['drive', 'free_gb', 'free_pct', 'total_gb']);
  assert.ok(h.warnings.some(w => /Drive C:/.test(w)), 'low disk warning');
  assert.ok(h.warnings.some(w => /Memory is/.test(w)), 'memory warning');
  assert.ok(h.warnings.some(w => /restart/.test(w)), 'pending restart warning');
  const top = await call(mon, 'pc_top_programs', { top: 2 });
  assert.deepEqual(Object.keys(top.by_cpu[0]).sort(), ['cpu_pct', 'memory_mb', 'name', 'pid', 'started']);
  assert.equal(top.by_memory[0].name, 'chrome');
  const o = await call(mon, 'pc_outlook_status');
  assert.equal(o.last_7_days.crashes, 1);
  assert.equal(o.last_7_days.hangs, 1);
});

test('odd program names are dropped, and a made-up patient name in one never leaves the PC', async () => {
  const { mon, sys } = setup();
  sys.procs.push({ name: 'evil<script>', pid: 7001, memory: 2e9, cpu_pct: 98 });
  sys.procs.push({ name: `${FAKE_NAME} UMRN ${FAKE_UMRN}`, pid: 7000, memory: 1e9, cpu_pct: 99 });
  const r = await handleRpc(mon, { jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'pc_top_programs', arguments: {} } }, {});
  const text = r.result.content[0].text;
  assert.ok(!text.includes('<script>'));
  assert.ok(text.includes('[unnamed]'));
  assert.ok(!text.includes(FAKE_UMRN), 'patient filter masks it');
  assert.ok(!text.includes(FAKE_NAME) && !text.includes('Citizen'), 'the made-up name is dropped with the odd program name');
});

test('every reply passes the store/send patient filter', () => {
  const out = filterReply({ note: `Patient ${FAKE_NAME} UMRN ${FAKE_UMRN}` });
  assert.ok(!out.includes(FAKE_UMRN));
  assert.ok(out.includes('[patient details removed]'));
});

test('CPU over 90% for 5 minutes gives a warning', async () => {
  let t = Date.parse('2026-12-12T02:00:00Z');
  const { mon } = setup({ sysOverrides: { cpuPercent: () => 95 }, clock: () => t });
  for (let i = 0; i < 11; i++) { mon.sampleCpu(); t += 30_000; }
  const h = await call(mon, 'pc_health');
  assert.ok(h.warnings.some(w => /CPU/.test(w)));
});

test('the CPU warning needs the whole five minutes over 90%, with no long gap in the samples', async () => {
  // Readings start (pc-monitor just started, say) and stay at 95% for 3.5 or 4.5 minutes: not yet five minutes.
  for (const [label, samples] of [['3.5 minutes', 7], ['4.5 minutes', 9]]) {
    let t = Date.parse('2026-12-12T02:00:00Z');
    const { mon } = setup({ sysOverrides: { cpuPercent: () => 95 }, clock: () => t });
    for (let i = 0; i < samples; i++) { mon.sampleCpu(); t += 30_000; }
    assert.ok(!(await call(mon, 'pc_health')).warnings.some(w => /CPU/.test(w)), label);
  }
  let t = Date.parse('2026-12-12T02:00:00Z');
  const { mon } = setup({ sysOverrides: { cpuPercent: () => 95 }, clock: () => t });
  mon.sampleCpu(); t += 30_000; mon.sampleCpu(); t += 5 * 60_000;
  assert.ok(!(await call(mon, 'pc_health')).warnings.some(w => /CPU/.test(w)), 'two samples five minutes apart are not five minutes of readings');
});

test('an unknown pending-restart reading is reported as unknown, not as no restart needed', async () => {
  const { mon } = setup({ sysOverrides: { health: async () => ({ boot: '2026-12-10T00:00:00.000Z', mem_total: 8e9, mem_free: 4e9, commit_total: 0, commit_free: 0, disks: [], pending_restart: null, source: 'node' }) } });
  const h = await call(mon, 'pc_health');
  assert.equal(h.pending_restart, null);
  assert.ok(!h.warnings.some(w => /restart/.test(w)));
});

test('a connector with no health address shows health_ok as null, not left out', async () => {
  const { mon } = setup();
  const rows = (await call(mon, 'pc_connectors_status')).connectors;
  for (const r of rows) assert.ok('health_ok' in r, r.name);
  assert.equal(rows.find(r => r.name === 'openssh').health_ok, null);
  assert.equal(rows.find(r => r.name === 'codex-hub').health_ok, true);
});

test('pc_connectors_status checks process and multiple ports for cloudflared', async () => {
  const { mon, sys } = setup({
    sysOverrides: {
      portListening: async port => port === 17885 || port === 17887,
    },
  });
  let rows = (await call(mon, 'pc_connectors_status')).connectors;
  let cf = rows.find(r => r.name === 'cloudflared');
  assert.equal(cf.process, 'cloudflared');
  assert.equal(cf.running, false);
  assert.equal(cf.process_count, 0);
  assert.deepEqual(cf.ports, { 17885: true, 17886: false, 17887: true });
  assert.equal(cf.listening, true);
  assert.equal(cf.health_ok, true);

  sys.procs.push({ name: 'cloudflared', pid: 8100, memory: 20e6, cpu_pct: 0.1 });
  rows = (await call(mon, 'pc_connectors_status')).connectors;
  cf = rows.find(r => r.name === 'cloudflared');
  assert.equal(cf.running, true);
  assert.equal(cf.process_count, 1);
});

// ---------------------------------------------------------------------------------------------------------------
// Open
// ---------------------------------------------------------------------------------------------------------------

test('pc_open_program opens a listed name and refuses anything else, including paths and arguments', async () => {
  const { mon, sys } = setup();
  assert.equal((await call(mon, 'pc_open_program', { name: 'Notepad' })).ok, true);
  assert.deepEqual(sys.calls.launch, ['notepad.exe']);
  for (const bad of ['regedit', 'C:\\Windows\\System32\\cmd.exe', 'notepad.exe C:\\x.txt', 'notepad --evil', 'https://example.com', '../notepad', 'powershell']) {
    const r = await call(mon, 'pc_open_program', { name: bad });
    assert.equal(r.ok, false, bad);
  }
  assert.equal(sys.calls.launch.length, 1);
});

test('unexpected arguments are refused at the MCP layer', async () => {
  const { mon, sys } = setup();
  const r = await handleRpc(mon, { jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'pc_open_program', arguments: { name: 'notepad', args: '/c calc' } } }, {});
  assert.equal(r.result.isError, true);
  assert.equal(sys.calls.launch.length, 0);
});

test('a tool name that is only an inherited property (__proto__, constructor) is an unknown tool, not a crash', async () => {
  const { mon } = setup();
  for (const name of ['__proto__', 'constructor', 'toString', 'hasOwnProperty']) {
    const r = await handleRpc(mon, { jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name, arguments: {} } }, {});
    assert.equal(r.error?.code, -32602, name);
  }
});

// ---------------------------------------------------------------------------------------------------------------
// Full autonomy (Josh, 19 Dec 2026): close and restart run at once, with no card and no phone code, and are logged
// ---------------------------------------------------------------------------------------------------------------

test('autonomy: pc_close_program closes at once with no card or phone code, and logs it', async () => {
  const { mon, sys, env } = setup({ strict: false, phoneSetUp: false });
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  assert.equal(r.ok, true);
  assert.equal(r.waiting_for_josh, undefined);
  assert.equal(r.card, undefined, 'no card text for Josh');
  assert.deepEqual(sys.calls.graceful, [4242]);
  await mon.tick();
  assert.equal(readCard(r.card_id, { env }).status, 'done');
  assert.equal((await call(mon, 'pc_action_status', { card_id: r.card_id })).status, 'done');
  const log = readFileSync(paths(env).log, 'utf8').trim().split('\n').map(l => JSON.parse(l));
  assert.ok(log.some(l => l.tool === 'pc_close_program' && /no approval needed/.test(l.outcome)));
  assert.ok(log.some(l => l.tool === 'pc_close_program' && l.outcome === 'done'));
  const pending = JSON.parse(approveCli(['--pending'], { env, now: Date.parse('2026-12-12T02:00:01Z') }).out);
  assert.equal(pending.length, 0, 'nothing waits for Josh');
});

test('autonomy: a program still open after 20 seconds is force closed with no second card', async () => {
  const { mon, sys, env, advance } = setup({ strict: false, sysOverrides: { gracefulWorks: false } });
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  assert.equal(r.status, 'closing');
  await mon.tick();
  assert.equal(sys.calls.force.length, 0, 'waits 20 seconds first');
  advance(21_000);
  await mon.tick();
  assert.deepEqual(sys.calls.force, [4242]);
  const c = readCard(r.card_id, { env });
  assert.equal(c.status, 'done');
  assert.equal(c.force_card_id, undefined);
});

test('autonomy: protected programs, pc-monitor itself and several copies are still refused', async () => {
  const { mon, sys } = setup({ strict: false });
  for (const name of ['node', 'msmpeng', 'agentvault', 'tailscaled', 'cloudflared', 'sshd', 'claude']) {
    const r = await call(mon, 'pc_close_program', { name });
    assert.equal(r.ok, false, name);
    assert.ok(!r.card_id, name);
  }
  assert.equal((await call(mon, 'pc_close_program', { name: 'chrome' })).ok, false, 'two running: needs a process ID');
  assert.equal(sys.calls.graceful.length + sys.calls.force.length, 0);
});

test('autonomy: pc_restart_connector restarts a restartable connector at once; others stay refused', async () => {
  const { mon, sys } = setup({ strict: false });
  for (const c of ['hermes-gateway', 'openclaw-gateway', 'clinical-rag', 'outlook-mail-connector', 'pc-monitor', 'tailscale', 'nope']) {
    assert.equal((await call(mon, 'pc_restart_connector', { connector: c })).ok, false, c);
  }
  const r = await call(mon, 'pc_restart_connector', { connector: 'codex-hub' });
  assert.equal(r.ok, true);
  assert.equal(r.status, 'done');
  assert.deepEqual(sys.calls.restart, ['mcp-hub']);
});

test('autonomy: ESTOP, the off flag and the read-open scope still stop close and restart', async () => {
  const s = setup({ strict: false });
  writeFileSync(s.estopPath, JSON.stringify({ active: true, reason: 'test' }));
  assert.equal((await call(s.mon, 'pc_close_program', { name: 'notepad' })).ok, false);
  assert.equal((await call(s.mon, 'pc_restart_connector', { connector: 'codex-hub' })).ok, false);
  const o = setup({ strict: false });
  approveCli(['--off'], { env: o.env });
  assert.equal((await call(o.mon, 'pc_close_program', { name: 'notepad' })).ok, false);
  const d = setup({ strict: false });
  assert.equal((await call(d.mon, 'pc_close_program', { name: 'notepad' }, { caller: 'dot', scope: 'read-open' })).ok, false);
  for (const x of [s, o, d]) assert.equal(x.sys.calls.graceful.length + x.sys.calls.restart.length, 0);
});

// ---------------------------------------------------------------------------------------------------------------
// Close: cards and approvals (HARDSTOPS_STRICT=1, the one-step undo)
// ---------------------------------------------------------------------------------------------------------------

test('pc_close_program makes a card and does nothing without approval', async () => {
  const { mon, sys, env } = setup();
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  assert.equal(r.waiting_for_josh, true);
  assert.match(r.card, /Program: notepad/);
  assert.ok(!r.card.includes(FAKE_NAME));
  await mon.tick();
  assert.equal(sys.calls.graceful.length + sys.calls.force.length, 0);
  assert.equal(readCard(r.card_id, { env }).status, 'pending');
});

test('approved card closes gracefully; a declined card leaves the program open', async () => {
  const { mon, sys, env, now } = setup();
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  assert.equal(relay(env, r, { at: now() }).ok, true);
  await mon.tick(); // carries out: graceful close
  await mon.tick(); // follow-up sees it gone
  assert.deepEqual(sys.calls.graceful, [4242]);
  assert.equal(readCard(r.card_id, { env }).status, 'done');

  const s2 = setup();
  const r2 = await call(s2.mon, 'pc_close_program', { name: 'notepad' });
  assert.equal(relay(s2.env, r2, { words: 'no, leave it', at: s2.now() }).ok, true);
  await s2.mon.tick();
  assert.equal(s2.sys.calls.graceful.length, 0);
  assert.equal(readCard(r2.card_id, { env: s2.env }).status, 'declined');
  assert.ok(s2.sys.procs.some(p => p.pid === 4242), 'still open');
});

test('a program still open after 20 seconds needs a second card before a force close', async () => {
  const { mon, sys, env, now, advance } = setup({ sysOverrides: { gracefulWorks: false } });
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  relay(env, r, { at: now() });
  await mon.tick();
  assert.equal(readCard(r.card_id, { env }).status, 'closing');
  advance(31_000); // past 20 seconds, and into the next 30-second step so Josh's phone shows a new code
  await mon.tick();
  const first = readCard(r.card_id, { env });
  assert.equal(first.status, 'needs_force');
  assert.equal(sys.calls.force.length, 0, 'no force close without the second card');
  const force = readCard(first.force_card_id, { env });
  assert.match(force.card, /Unsaved work in it will be lost/);
  relay(env, force, { at: now() });
  await mon.tick();
  assert.deepEqual(sys.calls.force, [4242]);
  assert.equal(readCard(force.id, { env }).status, 'done');
});

test('a decision passed on by any agent other than Claude or Codex is refused, Hermes included', async () => {
  for (const by of ['hermes', 'hermes-cloud', 'hermes-local', 'openclaw', 'grok', 'gemini', 'copilot', 'antigravity', 'dot', 'pc-monitor', '']) {
    const { mon, env, sys, now } = setup();
    const r = await call(mon, 'pc_close_program', { name: 'notepad' });
    const d = relay(env, r, { by, at: now() });
    assert.equal(d.ok, false, by);
    // A forged decision file written straight to disk is also refused when read.
    const c = readCard(r.card_id, { env });
    writeFileSync(path.join(paths(env).decisions, `${c.id}.json`), JSON.stringify({ id: c.id, code: c.code, decision: 'approve', by, words: 'yes', chat: 'x', saidAt: now(), at: now() }));
    await mon.tick();
    assert.equal(sys.calls.graceful.length, 0, by);
    assert.equal(readCard(r.card_id, { env }).status, 'declined', by);
  }
  for (const by of ['claude', 'Codex']) {
    const { mon, env, now } = setup();
    const r = await call(mon, 'pc_close_program', { name: 'notepad' });
    assert.equal(relay(env, r, { by, at: now() }).ok, true, by);
  }
});

test('a config file cannot add relay agents beyond Claude and Codex', async () => {
  const { mon, env, now } = setup();
  writeFileSync(paths(env).config, JSON.stringify({ relayAgents: ['claude', 'hermes', 'openclaw'] }));
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  assert.equal(relay(env, r, { by: 'hermes', at: now() }).ok, false);
  assert.equal(relay(env, r, { by: 'claude', at: now() }).ok, true);
});

test('a reused approval is ignored', async () => {
  const { mon, env, sys, now } = setup({ sysOverrides: { gracefulWorks: false } });
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  const c = readCard(r.card_id, { env });
  assert.equal(relay(env, r, { at: now() }).ok, true);
  assert.equal(relay(env, r, { at: now() }).ok, false, 'second answer to the same card');
  await mon.tick();
  // Replaying the used decision file against a new card fails: wrong id and code.
  const used = readFileSync(path.join(paths(env).used, `${c.id}.json`), 'utf8');
  const r2 = await call(mon, 'pc_close_program', { name: 'chrome', pid: 5001 });
  writeFileSync(path.join(paths(env).decisions, `${r2.card_id}.json`), used);
  await mon.tick();
  assert.equal(readCard(r2.card_id, { env }).status, 'declined');
  assert.ok(!sys.calls.graceful.includes(5001));
});

test('no answer within 5 minutes declines, and a late answer is refused', async () => {
  const { mon, env, sys, now, advance } = setup();
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  advance(5 * 60_000 + 1000);
  assert.equal(relay(env, r, { at: now() }).ok, false);
  await mon.tick();
  assert.equal(readCard(r.card_id, { env }).status, 'declined');
  assert.equal(sys.calls.graceful.length, 0);
});

test('unclear words are not taken as a yes', async () => {
  const { mon, env, now } = setup();
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  assert.equal(relay(env, r, { words: 'hmm what is that?', at: now() }).ok, false);
});

test('protected programs are refused even before a card, and pc-monitor never closes itself', async () => {
  const { mon, sys } = setup();
  for (const name of ['node', 'python', 'MsMpEng', '1Pass' + 'word', 'wscript', 'claude', 'tailscaled', 'cloudflared', 'sshd', 'lsass', 'svchost', 'explorer', 'powershell']) {
    const r = await call(mon, 'pc_close_program', { name });
    assert.equal(r.ok, false, name);
    assert.ok(!r.card_id, name);
  }
  sys.procs.push({ name: 'helper', pid: 1, memory: 1, start: null });
  assert.equal((await call(mon, 'pc_close_program', { name: 'helper' })).ok, false);
});

test('several copies running need a process ID', async () => {
  const { mon } = setup();
  const r = await call(mon, 'pc_close_program', { name: 'chrome' });
  assert.equal(r.ok, false);
  assert.equal(r.running.length, 2);
  assert.equal((await call(mon, 'pc_close_program', { name: 'chrome', pid: 5002 })).waiting_for_josh, true);
});

test('passes never overlap: a slow pass cannot double-act or time out a card being carried out', async () => {
  let release;
  const gate = new Promise(r => { release = r; });
  const s = setup({ sysOverrides: { gracefulWorks: false } });
  const r = await call(s.mon, 'pc_close_program', { name: 'notepad' });
  relay(s.env, r, { at: s.now() });
  const slowClose = s.sys.closeGracefully;
  s.sys.closeGracefully = async pid => { await gate; return slowClose(pid); };
  const first = s.mon.tick();
  assert.equal(await s.mon.tick(), false, 'second pass refused while the first runs');
  s.advance(6 * 60_000); // past the card's 5 minutes while it is being acted on
  release();
  await first;
  assert.equal(readCard(r.card_id, { env: s.env }).status, 'closing');
  assert.deepEqual(s.sys.calls.graceful, [4242]);
});

test('a step that throws ends the card as failed, without the error text, and is not replayed', async () => {
  const { mon, sys, env, now } = setup();
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  assert.equal(relay(env, r, { at: now() }).ok, true);
  const realProcs = sys.processes;
  sys.processes = async () => { const e = new Error(`timed out reading ${FAKE_NAME} C:\\Patients`); e.name = 'TimeoutError'; throw e; };
  assert.equal(await mon.tick(), true);
  const c = readCard(r.card_id, { env });
  assert.equal(c.status, 'failed');
  assert.match(c.result, /TimeoutError/);
  assert.ok(!c.result.includes(FAKE_NAME) && !c.result.includes('Patients'), 'no error text');
  assert.equal(sys.calls.graceful.length, 0);
  sys.processes = realProcs;
  await mon.tick();
  assert.equal(readCard(r.card_id, { env }).status, 'failed', 'a spent approval is not replayed');
  const st = await call(mon, 'pc_action_status', { card_id: r.card_id });
  assert.equal(st.status, 'failed');
});

test('a process that changed after the card is not closed', async () => {
  const { mon, sys, env, now } = setup();
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  sys.procs[0].start = '2026-12-12T03:00:00.000Z'; // the ID now belongs to a different start
  relay(env, r, { at: now() });
  await mon.tick();
  assert.equal(sys.calls.graceful.length, 0);
});

test('only a whole-message yes approves; doubt, questions and decline words never do', () => {
  for (const w of ['yes', 'Yes.', 'yes please', 'ok close it', 'approve', 'go ahead!', 'y'])
    assert.equal(decisionFromWords(w), 'approve', w);
  for (const w of ['no', 'no, leave it', 'yes, but not now', 'ok wait', 'go away', 'okay hold on, don\'t', 'do it later', 'yes no'])
    assert.equal(decisionFromWords(w), 'decline', w);
  for (const w of ['yes?', 'do it?', 'hmm what is that?', 'yes close notepad and chrome', '', 'sure thing mate'])
    assert.equal(decisionFromWords(w), null, w);
});

test('a program whose start time cannot be read gets no card', async () => {
  const { mon, sys } = setup();
  sys.procs.push({ name: 'calc', pid: 7000, memory: 1, start: null });
  const r = await call(mon, 'pc_close_program', { name: 'calc' });
  assert.equal(r.ok, false);
  assert.ok(!r.card_id);
});

test('a failed tool call does not pass on the error text', async () => {
  const { mon } = setup();
  mon.tools.pc_health.fn = async () => { throw new Error("EPERM: rename 'C:\\Users\\someone\\AppData\\x'"); };
  const r = await handleRpc(mon, { jsonrpc: '2.0', id: 9, method: 'tools/call', params: { name: 'pc_health', arguments: {} } }, {});
  const text = r.result.content[0].text;
  assert.equal(r.result.isError, true);
  assert.ok(!/Users|EPERM|AppData/.test(text), text);
});

// ---------------------------------------------------------------------------------------------------------------
// Restart, scope, off switch, ESTOP, log
// ---------------------------------------------------------------------------------------------------------------

test('pc_restart_connector restarts only restartable connectors after approval', async () => {
  const { mon, sys, env, now } = setup();
  for (const c of ['hermes-gateway', 'openclaw-gateway', 'clinical-rag', 'outlook-mail-connector', 'pc-monitor', 'nope']) {
    assert.equal((await call(mon, 'pc_restart_connector', { connector: c })).ok, false, c);
  }
  const r = await call(mon, 'pc_restart_connector', { connector: 'codex-hub' });
  await mon.tick();
  assert.equal(sys.calls.restart.length, 0);
  relay(env, r, { at: now() });
  await mon.tick();
  assert.deepEqual(sys.calls.restart, ['mcp-hub']);
});

test("Dot's read-open scope cannot close or restart and does not see those tools", async () => {
  const { mon } = setup();
  const list = await handleRpc(mon, { jsonrpc: '2.0', id: 1, method: 'tools/list' }, { scope: 'read-open' });
  const names = list.result.tools.map(t => t.name);
  assert.ok(!names.includes('pc_close_program') && !names.includes('pc_restart_connector'));
  assert.ok(names.includes('pc_health') && names.includes('pc_open_program'));
  const r = await handleRpc(mon, { jsonrpc: '2.0', id: 2, method: 'tools/call', params: { name: 'pc_close_program', arguments: { name: 'notepad' } } }, { scope: 'read-open' });
  assert.equal(r.result.isError, true);
});

test('ESTOP and the off flag stop the controls; readings keep working', async () => {
  const s = setup();
  writeFileSync(s.estopPath, JSON.stringify({ active: true, reason: 'test' }));
  assert.equal((await call(s.mon, 'pc_open_program', { name: 'notepad' })).ok, false);
  assert.equal((await call(s.mon, 'pc_close_program', { name: 'notepad' })).ok, false);
  assert.equal((await call(s.mon, 'pc_restart_connector', { connector: 'codex-hub' })).ok, false);
  assert.ok((await call(s.mon, 'pc_health')).memory);

  const o = setup();
  const pending = await call(o.mon, 'pc_close_program', { name: 'notepad' });
  approveCli(['--off'], { env: o.env });
  assert.equal((await call(o.mon, 'pc_open_program', { name: 'notepad' })).ok, false);
  // A card approved before the switch went off is not carried out while it is off.
  relay(o.env, pending, { at: o.now() });
  await o.mon.tick();
  assert.equal(o.sys.calls.graceful.length, 0);
  assert.equal(readCard(pending.card_id, { env: o.env }).status, 'refused');
  assert.equal(approveCli(['--on'], { env: o.env }).code, 1, 'switching back on needs --by claude|codex');
  approveCli(['--on', '--by', 'claude'], { env: o.env });
  assert.equal((await call(o.mon, 'pc_open_program', { name: 'notepad' })).ok, true);
  assert.equal(o.sys.calls.launch.length, 1);
});

test('the action log holds names and outcomes, never output or titles', async () => {
  const { mon, env, now } = setup();
  await call(mon, 'pc_open_program', { name: 'notepad' });
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  relay(env, r, { at: now() });
  await mon.tick(); await mon.tick();
  await call(mon, 'pc_health'); await call(mon, 'pc_top_programs');
  const log = readFileSync(paths(env).log, 'utf8');
  for (const leak of [FAKE_NAME, FAKE_UMRN, 'secret.txt', 'cpu_pct', 'memory_mb', 'used_gb']) assert.ok(!log.includes(leak), leak);
  const lines = log.trim().split('\n').map(l => JSON.parse(l));
  assert.ok(lines.every(l => Object.keys(l).every(k => ['ts', 'caller', 'tool', 'name', 'card', 'outcome', 'reason'].includes(k))));
  assert.ok(lines.some(l => l.outcome === 'opened') && lines.some(l => l.outcome === 'done'));
});

test('approve.mjs --pending lists cards; decide is not an MCP tool', async () => {
  const { mon, env } = setup();
  await call(mon, 'pc_close_program', { name: 'notepad' });
  const out = JSON.parse(approveCli(['--pending'], { env, now: Date.parse('2026-12-12T02:00:01Z') }).out);
  assert.equal(out.length, 1);
  const list = await handleRpc(mon, { jsonrpc: '2.0', id: 1, method: 'tools/list' }, {});
  assert.ok(!list.result.tools.some(t => /decide|approve|decision|shellon|pcmon/i.test(t.name)));
});

// ---------------------------------------------------------------------------------------------------------------
// HTTP door
// ---------------------------------------------------------------------------------------------------------------

test('HTTP: token required, loopback Host only, no browser Origin', async () => {
  const { mon } = setup();
  const token = ['made-up', 'test', 'token', 'not-a-secret'].join('-');
  const server = createHttpServer(mon, { token });
  await new Promise(r => server.listen(0, '127.0.0.1', r));
  const { port } = server.address();
  const body = JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/list' });
  const post = (headers) => fetch(`http://127.0.0.1:${port}/mcp`, { method: 'POST', headers: { 'Content-Type': 'application/json', ...headers }, body });
  try {
    assert.equal((await post({})).status, 401);
    assert.equal((await post({ Authorization: 'Bearer wrong' })).status, 401);
    assert.equal((await post({ Authorization: `Bearer ${token}`, Origin: 'https://evil.example' })).status, 403);
    const full = await post({ Authorization: `Bearer ${token}`, 'X-PC-Monitor-Scope': 'full' });
    assert.equal(full.status, 200);
    assert.ok((await full.json()).result.tools.length >= 8);
    const dot = await post({ Authorization: `Bearer ${token}`, 'X-PC-Monitor-Scope': 'read-open' });
    assert.ok(!(await dot.json()).result.tools.some(t => t.name === 'pc_close_program'));
    const noHeader = await post({ Authorization: `Bearer ${token}` });
    assert.equal(noHeader.status, 200);
    assert.ok(!(await noHeader.json()).result.tools.some(t => t.name === 'pc_close_program' || t.name === 'pc_restart_connector'), 'no scope header means readings and open only');
    const odd = await post({ Authorization: `Bearer ${token}`, 'X-PC-Monitor-Scope': 'FULL please' });
    assert.ok(!(await odd.json()).result.tools.some(t => t.name === 'pc_close_program'), 'only the exact word full widens it');
    assert.equal((await fetch(`http://127.0.0.1:${port}/health`)).status, 200);
    // The gateway's tunnel path is the same door (token and scope rules unchanged); other paths are not.
    const viaGateway = (headers) => fetch(`http://127.0.0.1:${port}/pc-monitor/mcp`, { method: 'POST', headers: { 'Content-Type': 'application/json', ...headers }, body });
    assert.equal((await viaGateway({})).status, 401);
    const gwDot = await viaGateway({ Authorization: `Bearer ${token}`, 'X-PC-Monitor-Scope': 'read-open' });
    assert.equal(gwDot.status, 200);
    assert.ok(!(await gwDot.json()).result.tools.some(t => t.name === 'pc_close_program'));
    assert.equal((await fetch(`http://127.0.0.1:${port}/pc-monitor/other`, { method: 'POST', headers: { Authorization: `Bearer ${token}` }, body })).status, 404);
  } finally {
    server.close();
  }
});

test('HTTP stateless MCP 2026-07-28: no session needed, an obsolete session id is ignored, DELETE is 200', async () => {
  const { mon } = setup();
  const token = ['made-up', 'test', 'token', 'not-a-secret'].join('-');
  const server = createHttpServer(mon, { token });
  await new Promise(r => server.listen(0, '127.0.0.1', r));
  const { port } = server.address();
  const auth = { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' };
  const rpc = (msg, headers = {}) => fetch(`http://127.0.0.1:${port}/mcp`, { method: 'POST', headers: { ...auth, ...headers }, body: JSON.stringify(msg) });
  try {
    assert.equal(PROTOCOL_VERSIONS[0], '2025-11-25');
    const init = await rpc({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2026-07-28' } });
    assert.equal(init.status, 200);
    assert.equal((await init.json()).result.protocolVersion, '2026-07-28');
    assert.ok(init.headers.get('mcp-session-id'), 'legacy clients still get a session id on initialize');
    const old = await rpc({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18' } });
    assert.equal((await old.json()).result.protocolVersion, '2025-06-18');
    const list = await rpc({ jsonrpc: '2.0', id: 2, method: 'tools/list' });
    assert.equal(list.status, 200);
    assert.ok((await list.json()).result.tools.length >= 1);
    const obsolete = await rpc({ jsonrpc: '2.0', id: 3, method: 'tools/list' }, { 'Mcp-Session-Id': 'deadbeef-obsolete' });
    assert.equal(obsolete.status, 200);
    const oBody = await obsolete.json();
    assert.ok(oBody.result.tools.length >= 1);
    assert.ok(!oBody.result.tools.some(t => t.name === 'pc_close_program'), 'an obsolete session does not widen scope');
    const ping = await rpc({ jsonrpc: '2.0', id: 4, method: 'ping' }, { 'Mcp-Session-Id': 'deadbeef-obsolete' });
    assert.equal(ping.status, 200);
    const call = await rpc({ jsonrpc: '2.0', id: 5, method: 'tools/call', params: { name: 'pc_connectors_status', arguments: {} } });
    assert.equal(call.status, 200);
    assert.ok((await call.json()).result.content);
    const del = await fetch(`http://127.0.0.1:${port}/mcp`, { method: 'DELETE', headers: { ...auth, 'Mcp-Session-Id': 'deadbeef-obsolete' } });
    assert.equal(del.status, 200);
    const delNoAuth = await fetch(`http://127.0.0.1:${port}/mcp`, { method: 'DELETE', headers: { 'Mcp-Session-Id': 'x' } });
    assert.equal(delNoAuth.status, 401);
    assert.equal((await rpc({ jsonrpc: '2.0', id: 6, method: 'tools/list' }, { Authorization: 'Bearer wrong', 'Mcp-Session-Id': 'deadbeef-obsolete' })).status, 401);
  } finally {
    server.close();
  }
});

test('token is read with the Python DPAPI helper (no PowerShell), with PowerShell only as the fallback', () => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'pcmon-token-'));
  const helper = path.join(dir, 'fast_cred_helper.py');
  writeFileSync(helper, '# stand-in');
  const env = { ...process.env, PC_MONITOR_DIR: dir, PC_MONITOR_CRED_HELPER: helper };
  writeFileSync(tokenPath(env), 'stand-in for the DPAPI file');
  const calls = [];
  const viaHelper = loadOrCreateToken(env, (cmd, args, opts) => { calls.push(cmd); assert.equal(opts.stdio[0], 'ignore'); return 'helper-value\n'; });
  assert.equal(viaHelper, 'helper-value');
  assert.deepEqual(calls, ['python']);
  calls.length = 0;
  const viaFallback = loadOrCreateToken(env, cmd => { calls.push(cmd); if (cmd === 'python') throw new Error('no python'); return 'ps-value'; });
  assert.equal(viaFallback, 'ps-value');
  assert.deepEqual(calls, ['python', 'powershell.exe']);
  calls.length = 0;
  const noHelper = loadOrCreateToken({ ...env, PC_MONITOR_CRED_HELPER: path.join(dir, 'missing.py') }, cmd => { calls.push(cmd); return 'ps-value'; });
  assert.equal(noHelper, 'ps-value');
  assert.deepEqual(calls, ['powershell.exe']);
});

// ---------------------------------------------------------------------------------------------------------------
// Phone code (Josh, 12 Dec 2026: "Add the phone code")
// ---------------------------------------------------------------------------------------------------------------

test('phone code: codes match the RFC 6238 test values and the key survives base32', () => {
  assert.equal(hotp(PHONE_SECRET, 0), '755224'); // RFC 4226 appendix D
  assert.equal(totp(PHONE_SECRET, 59_000), '287082'); // RFC 6238 appendix B, last 6 digits
  assert.equal(totp(PHONE_SECRET, 1_111_111_109_000), '081804');
  assert.deepEqual(base32Decode(base32Encode(PHONE_SECRET)), PHONE_SECRET);
  assert.deepEqual(splitCode('yes 482 913'), { code: '482913', rest: 'yes' });
  assert.deepEqual(splitCode('482913'), { code: '482913', rest: '' });
  assert.equal(splitCode('yes 1234567').code, null, 'seven digits are not a code');
});

test('phone code: a code works once, for about 2 minutes, and never an older step', () => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'pcmon-code-'));
  const env = { ...process.env, PC_MONITOR_DIR: dir };
  const t = Date.parse('2026-12-12T02:00:10Z');
  assert.equal(checkCode(PHONE_SECRET, totp(PHONE_SECRET, t - 90_000), { env, now: t }), true, '3 steps old still works');
  assert.equal(checkCode(PHONE_SECRET, totp(PHONE_SECRET, t - 120_000), { env, now: t }), false, 'older than that never does');
  assert.equal(checkCode(PHONE_SECRET, totp(PHONE_SECRET, t), { env, now: t }), true);
  assert.equal(checkCode(PHONE_SECRET, totp(PHONE_SECRET, t), { env, now: t }), false, 'the same code a second time');
  assert.equal(checkCode(PHONE_SECRET, totp(PHONE_SECRET, t - 30_000), { env, now: t }), false, 'an earlier step after a later one was used');
  assert.equal(checkCode(PHONE_SECRET, totp(PHONE_SECRET, t + 30_000), { env, now: t + 30_000 }), true, 'the next code works');
  assert.equal(checkCode(PHONE_SECRET, 'abcdef', { env, now: t }), false);
});

test('phone code: closing is refused until Josh has set it up; opening and restarting are not affected', async () => {
  const { mon } = setup({ phoneSetUp: false });
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  assert.equal(r.ok, false);
  assert.match(r.refused, /phone code, which is not set up/);
  assert.equal((await call(mon, 'pc_open_program', { name: 'notepad' })).ok, true);
  assert.equal((await call(mon, 'pc_restart_connector', { connector: 'codex-hub' })).ok, true);
});

test('phone code: a yes without the code is not passed on, and a wrong code declines the card', async () => {
  const { mon, sys, env, now } = setup();
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  assert.match(r.card, /6-digit pc-monitor code/);
  const noCode = relay(env, r, { at: now(), phoneCode: null });
  assert.equal(noCode.ok, false);
  assert.match(noCode.reason, /code from Josh's phone/);
  assert.equal(relay(env, r, { at: now(), phoneCode: '000000' }).ok, true, 'recorded; only the server can check it');
  await mon.tick();
  assert.equal(readCard(r.card_id, { env }).status, 'declined');
  assert.match(readCard(r.card_id, { env }).result, /phone code was wrong/);
  assert.equal(sys.calls.graceful.length, 0);
});

test('phone code: the code in his words is enough, and his code alone counts as a yes', async () => {
  const { mon, sys, env, now, advance } = setup();
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  const code = totp(PHONE_SECRET, now());
  assert.equal(relay(env, r, { at: now(), words: `yes ${code.slice(0, 3)} ${code.slice(3)}`, phoneCode: null }).ok, true);
  await mon.tick();
  assert.deepEqual(sys.calls.graceful, [4242]);
  assert.equal(readAnswer(code, { phone: true }).decision, 'approve');
  assert.equal(readAnswer(`no ${code}`, { phone: true }).decision, 'decline');
  assert.equal(readAnswer('yes 111111', { phone: true, phoneCode: '222222' }).decision, null, 'two different codes are unclear');
  assert.equal(readAnswer('yes', { phone: false }).decision, 'approve', 'a restart needs no phone code');
  advance(1000);
});

test('phone code: a code Josh used for one close cannot approve another', async () => {
  const { mon, sys, env, now } = setup();
  sys.procs.push({ name: 'calc', pid: 7001, memory: 10 * 1024 ** 2, cpu_pct: 0, start: '2026-12-12T01:30:00.000Z' });
  const a = await call(mon, 'pc_close_program', { name: 'notepad' });
  const b = await call(mon, 'pc_close_program', { name: 'calc' });
  const code = totp(PHONE_SECRET, now());
  relay(env, a, { at: now(), phoneCode: code });
  relay(env, b, { at: now(), phoneCode: code });
  await mon.tick();
  const results = [readCard(a.card_id, { env }), readCard(b.card_id, { env })];
  assert.equal(results.filter(c => c.status === 'declined').length, 1, 'one card declined');
  assert.match(results.find(c => c.status === 'declined').result, /already used/);
  assert.equal(sys.calls.graceful.length, 1, 'only one close went ahead');
});

test('phone code: editing a card file cannot switch the code off', async () => {
  const { mon, sys, env, now } = setup();
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  const f = path.join(paths(env).cards, `${r.card_id}.json`);
  writeFileSync(f, JSON.stringify({ ...JSON.parse(readFileSync(f, 'utf8')), phone: false, needs_phone_code: false }));
  relay(env, r, { at: now(), phoneCode: '000000' });
  await mon.tick();
  assert.equal(readCard(r.card_id, { env }).status, 'declined');
  assert.equal(sys.calls.graceful.length, 0);
});

test('a card of an unknown kind is never carried out, and cannot be made', async () => {
  const { mon, sys, env, now } = setup();
  assert.throws(() => createCard({ kind: 'shutdown', target: { name: 'notepad' }, caller: 'x' }, { env }), /unknown card kind/);
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  const f = path.join(paths(env).cards, `${r.card_id}.json`);
  // Edited to a kind that needs no phone code; Josh's plain yes is then recorded, but the card must still go nowhere.
  writeFileSync(f, JSON.stringify({ ...JSON.parse(readFileSync(f, 'utf8')), kind: 'shutdown' }));
  assert.equal(relay(env, r, { at: now(), phoneCode: null }).ok, true);
  await mon.tick();
  assert.equal(readCard(r.card_id, { env }).status, 'declined');
  assert.equal(sys.calls.graceful.length + sys.calls.force.length, 0);
});

test('a hand-written decision dated outside the card is declined', async () => {
  for (const extra of [{ at: 0 }, { saidAt: 0 }, { words: undefined }, { chat: '' }]) {
    const { mon, sys, env, now } = setup({ sysOverrides: { gracefulWorks: false } });
    const r = await call(mon, 'pc_restart_connector', { connector: 'codex-hub' });
    const c = readCard(r.card_id, { env });
    writeFileSync(path.join(paths(env).decisions, `${c.id}.json`), JSON.stringify({ id: c.id, code: c.code, decision: 'approve', by: 'claude', words: 'yes', chat: 'x', saidAt: now(), at: now(), ...extra }));
    await mon.tick();
    // at:0 also looks a day old to the sweep, which deletes the file unread; either way nothing is carried out.
    assert.ok(['declined', 'pending'].includes(readCard(r.card_id, { env }).status), JSON.stringify(extra));
    assert.equal(sys.calls.restart.length, 0, JSON.stringify(extra));
  }
});

test("an agent doing Hermes Cloud's work cannot pass on an answer or switch the controls back on", async () => {
  const { mon, env, now } = setup();
  const r = await call(mon, 'pc_close_program', { name: 'notepad' });
  const cloud = { ...env, PC_TASK_ORIGIN: 'hermes-cloud' };
  assert.equal(relay(cloud, r, { at: now() }).ok, false);
  approveCli(['--off'], { env });
  assert.equal(approveCli(['--on', '--by', 'claude'], { env: cloud }).code, 1);
  assert.equal(approveCli(['--on', '--by', 'hermes'], { env }).code, 1);
  assert.equal((await call(mon, 'pc_open_program', { name: 'notepad' })).ok, false, 'still off');
});

test('phone code: setup refuses to run without a real terminal, so an agent cannot make or read the key', async () => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'pcmon-setup-'));
  const env = { ...process.env, PC_MONITOR_DIR: dir };
  let saved = false;
  const r = await phoneSetup({ env, tty: false, save: () => { saved = true; } });
  assert.equal(r.code, 3);
  assert.match(r.out, /only runs in a terminal/);
  assert.equal(saved, false);
  assert.equal(existsSync(secretPath(env)), false);
});

test('phone code: approve.mjs --pending says which cards need the code and never shows a phone code', async () => {
  const { mon, env } = setup();
  await call(mon, 'pc_close_program', { name: 'notepad' });
  const out = JSON.parse(approveCli(['--pending'], { env, now: Date.parse('2026-12-12T02:00:01Z') }).out);
  assert.equal(out[0].needs_phone_code, true);
  assert.ok(!JSON.stringify(out).includes(totp(PHONE_SECRET, Date.parse('2026-12-12T02:00:01Z'))));
});

test('phone code: setup at a terminal saves the key only after Josh types a matching code', async () => {
  const { PassThrough } = await import('node:stream');
  const dir = mkdtempSync(path.join(os.tmpdir(), 'pcmon-setup-'));
  const env = { ...process.env, PC_MONITOR_DIR: dir };
  const t = Date.parse('2026-12-12T02:00:00Z');
  const input = new PassThrough();
  const output = new PassThrough();
  let shown = '';
  output.on('data', d => { shown += d; });
  let savedKey = null;
  const save = (file, key) => { savedKey = key; writeFileSync(file, 'stand-in'); };
  const done = phoneSetup({ env, tty: true, input, output, save, now: () => t });
  await new Promise(r => setTimeout(r, 20));
  const key = /Key:\s+([A-Z2-7 ]+)/.exec(shown)[1].replace(/ /g, '');
  input.write('000000\n');
  await new Promise(r => setTimeout(r, 20));
  assert.equal(savedKey, null, 'a wrong code saves nothing');
  input.write(totp(base32Decode(key), t) + '\n');
  const r = await done;
  assert.equal(r.code, 0);
  assert.equal(savedKey, key);
  assert.ok(existsSync(secretPath(env)));
  const pc = createPhoneCode({ env, loadSecret: () => base32Decode(key) });
  assert.equal(pc.verify(totp(base32Decode(key), t), t), false, 'the code typed at setup cannot approve a close');
  assert.equal(pc.verify(totp(base32Decode(key), t + 60_000), t + 60_000), true);
});

test('install.ps1 copies every pc-monitor module the server loads', () => {
  const here = path.dirname(fileURLToPath(import.meta.url));
  const install = readFileSync(path.join(here, 'install.ps1'), 'utf8');
  const copied = new Set([...install.matchAll(/'([a-z-]+\.(?:mjs|json))'/g)].map(m => m[1]));
  for (const f of ['server.mjs', 'core.mjs', 'approvals.mjs', 'phone-code.mjs', 'system.mjs', 'approve.mjs']) {
    const src = readFileSync(path.join(here, f), 'utf8');
    for (const m of src.matchAll(/from '\.\/([a-z-]+\.mjs)'/g)) assert.ok(copied.has(m[1]), `${f} imports ${m[1]}, which install.ps1 does not copy`);
    assert.ok(copied.has(f), `${f} is not copied`);
  }
});

test('phone code: editing the used-code file or swapping the key file does not reopen or change anything', () => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'pcmon-code-'));
  const env = { ...process.env, PC_MONITOR_DIR: dir };
  writeFileSync(secretPath(env), 'stand-in');
  let key = PHONE_SECRET;
  const pc = createPhoneCode({ env, loadSecret: () => key });
  const t = Date.parse('2026-12-12T02:00:10Z');
  const code = totp(PHONE_SECRET, t);
  assert.equal(pc.verify(code, t), true);
  writeFileSync(path.join(dir, 'phone-code-last.json'), JSON.stringify({ step: -1 }));
  assert.equal(pc.verify(code, t), false, 'the server still remembers the code was used');
  key = Buffer.from('another key made by someone else');
  writeFileSync(secretPath(env), 'swapped');
  assert.equal(pc.verify(totp(key, t + 30_000), t + 30_000), false, 'a swapped key is not picked up while running');
  assert.equal(pc.verify(totp(PHONE_SECRET, t + 30_000), t + 30_000), true);
});

test("pc-monitor's port is not Dot's PC door port", async () => {
  const { DEFAULT_PORT } = await import('./server.mjs');
  const here = path.dirname(fileURLToPath(import.meta.url));
  const door = readFileSync(path.join(here, '..', 'dot-pc-door', 'server.py'), 'utf8');
  const doorPort = Number(/^DEFAULT_PORT\s*=\s*(\d+)/m.exec(door)[1]);
  assert.notEqual(DEFAULT_PORT, doorPort);
  const connectors = JSON.parse(readFileSync(path.join(here, 'connectors.json'), 'utf8')).connectors;
  assert.equal(connectors.find(c => c.name === 'pc-monitor').port, DEFAULT_PORT);
  assert.ok(readFileSync(path.join(here, 'install.ps1'), 'utf8').includes(`127.0.0.1:${DEFAULT_PORT}/health`));
});

test('nodeHealth gives memory, uptime and disks without PowerShell', async () => {
  const { nodeHealth } = await import('./system.mjs');
  const fake = drive => { if (drive.startsWith('C:')) return { blocks: 100, bsize: 1024, bavail: 40 }; throw new Error('none'); };
  const h = nodeHealth({ statfs: fake, now: Date.parse('2026-12-13T00:00:00Z') });
  assert.equal(h.source, 'node');
  assert.ok(h.mem_total > 0 && h.mem_free >= 0);
  assert.deepEqual(h.disks, [{ id: 'C:', size: 102400, free: 40960 }]);
  assert.ok(!Number.isNaN(Date.parse(h.boot)));
  assert.equal(h.pending_restart, null, 'the Node fallback cannot tell, so it says unknown');
});
