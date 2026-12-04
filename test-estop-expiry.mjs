// Red-team M1: the emergency stop must always have an end. Run: node --test test-estop-expiry.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, writeFileSync, utimesSync, rmSync, existsSync, readFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  estopDecision, parseEstopTime, normalizeActive, ESTOP_DEFAULT_HOLD_MS, ESTOP_MAX_HOLD_MS, ESTOP_CORRUPT_GRACE_MS,
} from './protect-ward-flow.mjs';
import { main as estopMain, parseDuration } from './scripts/estop.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const payload = { tool_name: 'Bash', tool_input: { command: 'ls' } };
const H = 3_600_000;

function fixture(t) {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'estop-m1-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  mkdirSync(path.join(dir, 'scripts', 'state'), { recursive: true });
  const estopPath = path.join(dir, 'ESTOP');
  const statePath = path.join(dir, 'scripts', 'state', 'stop-all-agents.json');
  const warnings = [];
  const write = (file, content, ageMs = 0) => {
    writeFileSync(file, typeof content === 'string' ? content : JSON.stringify(content));
    const when = (Date.now() - ageMs) / 1000;
    utimesSync(file, when, when);
  };
  const decide = (now = Date.now()) => estopDecision(payload, { estopPath, now, warn: m => warnings.push(m) });
  return { dir, estopPath, statePath, write, decide, warnings };
}

test('M1: empty ESTOP blocks while fresh, lapses 12 h after it was written', t => {
  const f = fixture(t);
  f.write(f.estopPath, '', 0);
  assert.match(f.decide(), /BLOCKED: Global emergency stop/);
  f.write(f.estopPath, '', 11 * H);
  assert.ok(f.decide(), 'still blocking at 11 h');
  f.write(f.estopPath, '', 13 * H);
  assert.equal(f.decide(), null, 'lapsed after the 12 h default');
  assert.ok(f.warnings.some(w => /lapsed/.test(w)), 'lapse is warned');
});

test('M1: ESTOP {"active":false} (and "false") is released', t => {
  const f = fixture(t);
  f.write(f.estopPath, { active: false });
  assert.equal(f.decide(), null);
  f.write(f.estopPath, { active: 'false', expires_at: new Date(Date.now() + H).toISOString() });
  assert.equal(f.decide(), null);
  f.write(f.estopPath, { active: false, expires_at: '2020-01-01T00:00:00+08:00' });
  assert.equal(f.decide(), null);
});

test('M1: unparseable expiry defaults to 12 h from the file mtime', t => {
  const f = fixture(t);
  f.write(f.estopPath, { reason: 'x', expires_at: 'next tuesday-ish' }, H);
  assert.ok(f.decide(), 'blocks at 1 h');
  f.write(f.estopPath, { reason: 'x', expires_at: 'next tuesday-ish' }, 12 * H + 1000);
  assert.equal(f.decide(), null);
  f.write(f.estopPath, 'stop everything (expires someday)', 13 * H);
  assert.equal(f.decide(), null, 'plain text without a date also lapses');
});

test('M1: AWST and common date formats are accepted as the expiry', t => {
  const f = fixture(t);
  const at = Date.UTC(2026, 11, 3, 10, 0, 0); // 2026-12-03 18:00 AWST
  const before = at - 60_000; const after = at + 60_000;
  for (const s of ['2026-12-03 18:00 AWST', '2026-12-03T18:00:00+08:00', '2026-12-03T10:00:00Z', '2026-12-03 18:00', '03/12/2026 6:00pm AWST',
    '3 Dec 2026 18:00 AWST', 'Dec 3, 2026 6:00 PM AWST', '2026-12-03T18:00:00+0800', '2026-12-03 10:00 UTC', '2026-12-03 20:00 AEST']) {
    assert.equal(parseEstopTime(s), at, s);
    f.write(f.estopPath, { reason: 'x', expires_at: s }, 0);
    assert.ok(f.decide(before), `${s} blocks before expiry`);
    assert.equal(f.decide(after), null, `${s} allows after expiry`);
  }
  assert.equal(parseEstopTime('2026-12-03'), Date.UTC(2026, 11, 2, 16, 0, 0), 'date only = midnight AWST');
  assert.equal(parseEstopTime(at / 1000), at, 'epoch seconds');
  assert.equal(parseEstopTime(at), at, 'epoch ms');
  for (const bad of ['', 'garbage', '2026-02-31 10:00', '2026-13-01', '2026-12-03 25:00', null, undefined, {}]) assert.equal(parseEstopTime(bad), null, String(bad));
});

test('M1: an expired state file written long before ESTOP no longer locks up an empty ESTOP', t => {
  const f = fixture(t);
  f.write(f.statePath, { expires_at: new Date(Date.now() - 1000).toISOString() }, 2 * 60_000);
  f.write(f.estopPath, '', 13 * H);
  assert.equal(f.decide(), null);
});

test('M1: a lapsed empty ESTOP does not hide a fresh active state file (Codex P1)', t => {
  const f = fixture(t);
  f.write(f.estopPath, '', 13 * H);
  f.write(f.statePath, { active: true }, 0);
  assert.match(f.decide(), /stop-all-agents/, 'fresh {"active":true} state still blocks after ESTOP lapses');
  f.write(f.statePath, { active: true }, 13 * H);
  assert.equal(f.decide(), null, 'and that state file itself still lapses after 12 h');
});

test('M1: a live ESTOP still blocks when the state file has already lapsed', t => {
  const f = fixture(t);
  f.write(f.statePath, { active: true }, 13 * H);
  f.write(f.estopPath, { reason: 'live hold', expires_at: new Date(Date.now() + H).toISOString() }, 0);
  assert.match(f.decide(), /live hold/);
  assert.equal(f.decide(Date.now() + 2 * H), null, 'once ESTOP also expires, both have lapsed');
});

test('M1: a lapsed malformed ESTOP still honours a fresh active state file', t => {
  const f = fixture(t);
  f.write(f.estopPath, '{not json', 13 * H);
  f.write(f.statePath, { active: true }, 0);
  assert.match(f.decide(), /stop-all-agents/);
  f.write(f.estopPath, { expires_at: '2020-01-01T00:00:00+08:00' }, 60_000);
  f.write(f.statePath, { active: true, reason: 'fresh state' }, 0);
  assert.match(f.decide(), /fresh state/, 'explicitly expired ESTOP also falls through');
});

test('M1: corrupt stop-all-agents.json without ESTOP warns, holds briefly, then expires', t => {
  const f = fixture(t);
  f.write(f.statePath, '{not json', 0);
  assert.match(f.decide(), /unreadable or corrupt/);
  assert.ok(f.warnings.some(w => /corrupt/.test(w)));
  f.write(f.statePath, '{not json', ESTOP_CORRUPT_GRACE_MS + 60_000);
  assert.equal(f.decide(), null, 'lapses after the grace period');
  f.write(f.statePath, '', ESTOP_CORRUPT_GRACE_MS + 60_000);
  assert.equal(f.decide(), null, 'empty state file also lapses');
});

test('M1: state active:"true" (string) counts as true; garbage expiry defaults to 12 h', t => {
  const f = fixture(t);
  f.write(f.statePath, { active: 'true' }, 0);
  assert.match(f.decide(), /stop-all-agents/);
  f.write(f.statePath, { active: true, expires_at: 'garbage' }, 2 * H);
  assert.ok(f.decide(), 'blocks inside the default window');
  f.write(f.statePath, { active: true, expires_at: 'garbage' }, 13 * H);
  assert.equal(f.decide(), null);
  f.write(f.statePath, { active: 'false' }, 0);
  assert.equal(f.decide(), null);
  f.write(f.statePath, { reason: 'no active key', expires_at: new Date(Date.now() + H).toISOString() }, 0);
  assert.equal(f.decide(), null, 'unchanged: a state file with no active flag is not a stop');
});

test('M1: fail safe - a valid, unexpired stop still blocks (ESTOP and state file)', t => {
  const f = fixture(t);
  f.write(f.estopPath, { reason: 'maintenance hold', expires_at: new Date(Date.now() + 30 * 60_000).toISOString() });
  const msg = f.decide();
  assert.match(msg, /maintenance hold/);
  assert.match(msg, /node scripts\/estop\.mjs release/);
  rmSync(f.estopPath);
  f.write(f.statePath, { active: true, reason: 'state hold', expires_at: new Date(Date.now() + 30 * 60_000).toISOString() });
  assert.match(f.decide(), /state hold/);
  // ESTOP with active:true and future expiry; and absent active key means active
  f.write(f.estopPath, { active: true, expires_at: new Date(Date.now() + H).toISOString() });
  assert.ok(f.decide());
  assert.equal(f.decide(Date.now() + 2 * H), null, 'and lapses once expired');
});

test('M1: no stop outlives 7 days, even with a far-future expiry', t => {
  const f = fixture(t);
  f.write(f.estopPath, { expires_at: '2999-01-01T00:00:00Z' }, 0);
  assert.ok(f.decide());
  f.write(f.estopPath, { expires_at: '2999-01-01T00:00:00Z' }, ESTOP_MAX_HOLD_MS + H);
  assert.equal(f.decide(), null);
  assert.equal(ESTOP_DEFAULT_HOLD_MS, 12 * H);
});

test('M1: no ESTOP and no state file allows; normalizeActive table', t => {
  const f = fixture(t);
  assert.equal(f.decide(), null);
  for (const [v, want] of [[true, true], ['true', true], ['TRUE', true], ['yes', true], [1, true], [false, false], ['false', false], [0, false], ['off', false], ['maybe', undefined], [undefined, undefined], [null, undefined]]) {
    assert.equal(normalizeActive(v), want, String(v));
  }
});

test('M1: estop.mjs set / status / release round trip, and the guard sees it', t => {
  const f = fixture(t);
  const logs = []; const errs = [];
  const io = { log: m => logs.push(m), err: m => errs.push(m) };
  assert.equal(estopMain(['set', '--for', '2h', '--reason', 'unit test', '--path', f.estopPath], io), 0);
  const body = JSON.parse(readFileSync(f.estopPath, 'utf8'));
  assert.equal(body.active, true);
  assert.equal(body.reason, 'unit test');
  assert.ok(Math.abs(Date.parse(body.expires_at) - (Date.now() + 2 * H)) < 5000, 'expiry is about 2 h out');
  assert.match(f.decide(), /unit test/);
  logs.length = 0;
  assert.equal(estopMain(['status', '--path', f.estopPath], io), 0);
  assert.match(logs.join('\n'), /BLOCKED/);
  f.write(f.statePath, { active: true });
  assert.equal(estopMain(['release', '--path', f.estopPath], io), 0);
  assert.equal(existsSync(f.estopPath), false);
  assert.equal(existsSync(f.statePath), false, 'release also clears stop-all-agents.json');
  assert.equal(f.decide(), null);
  logs.length = 0;
  assert.equal(estopMain(['release', '--path', f.estopPath], io), 0, 'release with nothing active is a no-op');
  assert.match(logs.join('\n'), /nothing to release/);
});

test('M1: estop.mjs set validates its input', t => {
  const f = fixture(t);
  const errs = []; const io = { log() {}, err: m => errs.push(m) };
  assert.equal(estopMain(['set', '--for', 'soon', '--path', f.estopPath], io), 2);
  assert.equal(estopMain(['set', '--until', 'whenever', '--path', f.estopPath], io), 2);
  assert.equal(estopMain(['set', '--for', '8d', '--path', f.estopPath], io), 2, 'longer than 7 days refused');
  assert.equal(estopMain(['set', '--for', '1h', '--until', '2999-01-01', '--path', f.estopPath], io), 2);
  assert.equal(estopMain(['set', '--until', '2020-01-01 00:00 AWST', '--path', f.estopPath], io), 2, 'past expiry refused');
  assert.equal(estopMain(['set', '--bogus', 'x'], io), 2);
  assert.equal(estopMain(['nonsense'], io), 2);
  assert.equal(existsSync(f.estopPath), false, 'nothing written on error');
  assert.equal(estopMain(['set', '--path', f.estopPath], io), 0, 'default expiry applies');
  const b = JSON.parse(readFileSync(f.estopPath, 'utf8'));
  assert.ok(Date.parse(b.expires_at) > Date.now());
  assert.equal(estopMain(['set', '--until', '2999-01-01 00:00 AWST', '--path', f.estopPath], io), 2);
  assert.equal(parseDuration('1h30m'), 5_400_000);
  assert.equal(parseDuration('90m'), 5_400_000);
  assert.equal(parseDuration('2'), null);
});

test('M1: agents cannot self-release with estop.mjs release; set and status stay allowed', t => {
  const f = fixture(t); // no stop active
  const run = command => estopDecision({ tool_name: 'Bash', tool_input: { command } }, { estopPath: f.estopPath });
  for (const cmd of ['node scripts/estop.mjs release', 'node ./scripts/estop.mjs release --path x', 'cd repo && node scripts/estop.mjs release', 'node "C:\\Users\\joshs\\ai-rules\\scripts\\estop.mjs" release']) {
    assert.match(run(cmd) ?? '', /cannot self-release/, cmd);
  }
  assert.equal(run('node scripts/estop.mjs status'), null);
  assert.equal(run('node scripts/estop.mjs set --for 1h --reason test'), null);
  assert.equal(run('grep release scripts/estop.mjs'), null);
});

test('M1: the CLI runs end to end as a child process', t => {
  const f = fixture(t);
  const env = { ...process.env, HERMES_ESTOP_PATH: f.estopPath };
  const cli = args => spawnSync(process.execPath, [path.join(here, 'scripts', 'estop.mjs'), ...args], { env, encoding: 'utf8' });
  assert.equal(cli(['set', '--for', '30m', '--reason', 'cli']).status, 0);
  assert.ok(existsSync(f.estopPath));
  assert.match(cli(['status']).stdout, /cli/);
  const r = cli(['release']);
  assert.equal(r.status, 0);
  assert.equal(existsSync(f.estopPath), false);
  assert.match(cli(['status']).stdout, /No active emergency stop/);
});
