// Red-team M1: the emergency stop must always have an end. Run: node --test test-estop-expiry.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, writeFileSync, utimesSync, rmSync, existsSync, readFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  estopDecision, parseEstopTime, normalizeActive, computeEstopDigest,
  ESTOP_DEFAULT_HOLD_MS, ESTOP_MAX_HOLD_MS, ESTOP_REMINDER_MS, ESTOP_OFFLINE_PAUSE_MS,
} from './protect-ward-flow.mjs';
import { main as estopMain, parseDuration, setStop } from './scripts/estop.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const fixtureDir = path.join(here, 'fixtures', 'emergency-stop');
// Josh, 10 Dec 2026: a clearly read-only call (such as ls) now runs while ESTOP is active, so the block checks below use a write.
const payload = { tool_name: 'Bash', tool_input: { command: 'touch out.txt' } };
const H = 3_600_000;
const D = 24 * H;
const CLEAN_ENV = Object.fromEntries(
  Object.entries(process.env).filter(([k]) => !['CLAUDECODE', 'CODEX_CI', 'CODEX_SANDBOX', 'ANTIGRAVITY_AGENT', 'HERMES_AGENT', 'OPENCLAW_AGENT', 'PAPERCLIP_RUN_ID'].includes(k))
);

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

test('A1: empty ESTOP holds until cleared (7 d hard max), does NOT lapse at 12 h', t => {
  const f = fixture(t);
  f.write(f.estopPath, '', 0);
  assert.match(f.decide(), /BLOCKED: Global emergency stop/);
  f.write(f.estopPath, '', 13 * H);
  assert.ok(f.decide(), 'still blocking at 13 h (no 12 h auto-lapse)');
  f.write(f.estopPath, '', 6 * D + 23 * H);
  assert.ok(f.decide(), 'still blocking at 6 d 23 h');
  f.write(f.estopPath, '', 7 * D + H);
  assert.equal(f.decide(), null, 'lapses only after the 7 d hard max');
  assert.ok(f.warnings.some(w => /7d hard maximum/.test(w)), 'hard max lapse is warned');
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

test('A1: unparseable expiry holds until 7 d hard max from file mtime', t => {
  const f = fixture(t);
  f.write(f.estopPath, { reason: 'x', expires_at: 'next tuesday-ish' }, 13 * H);
  assert.ok(f.decide(), 'blocks past 12 h');
  f.write(f.estopPath, { reason: 'x', expires_at: 'next tuesday-ish' }, 7 * D + 1000);
  assert.equal(f.decide(), null);
  f.write(f.estopPath, 'stop everything (expires someday)', 7 * D + H);
  assert.equal(f.decide(), null, 'plain text without a date also respects 7 d hard max');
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
  f.write(f.estopPath, '', 7 * D + H);
  assert.equal(f.decide(), null);
});

test('M1: a lapsed empty ESTOP does not hide a fresh active state file (Codex P1)', t => {
  const f = fixture(t);
  f.write(f.estopPath, '', 7 * D + H);
  f.write(f.statePath, { active: true }, 0);
  assert.match(f.decide(), /stop-all-agents/, 'fresh {"active":true} state still blocks after ESTOP reaches 7 d hard max');
  f.write(f.statePath, { active: true }, 7 * D + H);
  assert.equal(f.decide(), null, 'and that state file itself respects 7 d hard max');
});

test('M1: a live ESTOP still blocks when the state file has already lapsed', t => {
  const f = fixture(t);
  f.write(f.statePath, { active: true }, 7 * D + H);
  f.write(f.estopPath, { reason: 'live hold', expires_at: new Date(Date.now() + H).toISOString() }, 0);
  assert.match(f.decide(), /live hold/);
  assert.equal(f.decide(Date.now() + 2 * H), null, 'once ESTOP also expires, both have lapsed');
});

test('A1: corrupt ESTOP and corrupt stop-all-agents.json FAIL CLOSED indefinitely (zero 15m/12h/8d lapse)', t => {
  const f = fixture(t);
  const corruptRaw = readFileSync(path.join(fixtureDir, 'corrupt-estop.raw'), 'utf8');
  for (const age of [0, 20 * 60_000, 13 * H, 8 * D]) {
    f.write(f.estopPath, corruptRaw, age);
    assert.match(f.decide(), /corrupt or tampered/i, `corrupt ESTOP must stay BLOCKED at age=${age}`);
  }
  rmSync(f.estopPath);
  for (const age of [0, 20 * 60_000, 13 * H, 8 * D]) {
    f.write(f.statePath, '{not json', age);
    assert.match(f.decide(), /corrupt or tampered/i, `corrupt state must stay BLOCKED at age=${age}`);
  }
  f.write(f.statePath, '', 8 * D);
  assert.match(f.decide(), /corrupt or tampered/i, 'empty state file also fails closed indefinitely');
});

test('A1: tampered-checksum.json fails closed with integrity_mismatch', t => {
  const f = fixture(t);
  const tampered = readFileSync(path.join(fixtureDir, 'tampered-checksum.json'), 'utf8');
  f.write(f.estopPath, tampered, 0);
  assert.match(f.decide(), /integrity_mismatch/i);
  f.write(f.estopPath, tampered, 8 * D);
  assert.match(f.decide(), /integrity_mismatch/i, 'tampered ESTOP never lapses');
});

test('A1: state active:"true" (string) counts as true; garbage expiry respects 7 d hard max', t => {
  const f = fixture(t);
  f.write(f.statePath, { active: 'true' }, 0);
  assert.match(f.decide(), /stop-all-agents/);
  f.write(f.statePath, { active: true, expires_at: 'garbage' }, 13 * H);
  assert.ok(f.decide(), 'blocks past 12 h');
  f.write(f.statePath, { active: true, expires_at: 'garbage' }, 7 * D + H);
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
  assert.equal(ESTOP_DEFAULT_HOLD_MS, 7 * D);
  assert.equal(ESTOP_REMINDER_MS, 12 * H);
  assert.equal(ESTOP_OFFLINE_PAUSE_MS, 5 * 60_000);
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
  const io = { log: m => logs.push(m), err: m => errs.push(m), env: CLEAN_ENV };
  assert.equal(estopMain(['set', '--for', '2h', '--reason', 'unit test', '--path', f.estopPath], io), 0);
  const body = JSON.parse(readFileSync(f.estopPath, 'utf8'));
  assert.equal(body.schema_version, 2);
  assert.equal(body.mode, 'timed');
  assert.equal(body.active, true);
  assert.equal(body.reason, 'unit test');
  assert.equal(body.integrity.value, computeEstopDigest(body));
  assert.ok(Math.abs(Date.parse(body.expires_at) - (Date.now() + 2 * H)) < 5000, 'expiry is about 2 h out');
  assert.match(f.decide(), /unit test/);
  logs.length = 0;
  assert.equal(estopMain(['status', '--path', f.estopPath], io), 0);
  assert.match(logs.join('\n'), /BLOCKED/);
  f.write(f.statePath, { active: true });
  // Agent caller cannot release even directly via CLI
  assert.equal(estopMain(['release', '--path', f.estopPath], { ...io, env: { ...CLEAN_ENV, CLAUDECODE: '1' } }), 3);
  assert.equal(existsSync(f.estopPath), true, 'agent release refused');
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
  assert.equal(estopMain(['set', '--path', f.estopPath], io), 0, 'default until_cleared mode applies');
  const b = JSON.parse(readFileSync(f.estopPath, 'utf8'));
  assert.equal(b.mode, 'until_cleared');
  assert.equal(b.expires_at, null);
  assert.ok(Date.parse(b.hard_max_at) > Date.now() + 6 * D);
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

// Josh, 19 Dec 2026 (guard strip): the production-window switch refusal is kept only under HARDSTOPS_STRICT=1 (the
// one-step undo). The tests below exercise it in strict mode; the default is checked right after them.
function strictProd(t) {
  const prev = process.env.HARDSTOPS_STRICT;
  process.env.HARDSTOPS_STRICT = '1';
  t.after(() => { if (prev === undefined) delete process.env.HARDSTOPS_STRICT; else process.env.HARDSTOPS_STRICT = prev; });
}

test('prod switch default (19 Dec 2026 guard strip): agents may run prod.mjs on/open; ESTOP release stays refused', t => {
  const prev = process.env.HARDSTOPS_STRICT;
  delete process.env.HARDSTOPS_STRICT;
  t.after(() => { if (prev !== undefined) process.env.HARDSTOPS_STRICT = prev; });
  const f = fixture(t);
  const run = command => estopDecision({ tool_name: 'Bash', tool_input: { command } }, { estopPath: f.estopPath });
  for (const cmd of ['node scripts/prod.mjs on', 'node scripts/prod.mjs open --for 24h', 'node scripts/prod.mjs off', 'node scripts/prod.mjs status']) {
    assert.equal(run(cmd), null, cmd);
  }
  assert.match(run('node scripts/estop.mjs release') ?? '', /self-release/);
  assert.match(run('rm C:/Users/joshs/AppData/Local/hermes/ESTOP') ?? '', /ESTOP|self-release/);
});

test('prod window: agents cannot run prod.mjs open or close; status stays allowed', t => {
  strictProd(t);
  const f = fixture(t);
  const run = command => estopDecision({ tool_name: 'Bash', tool_input: { command } }, { estopPath: f.estopPath });
  for (const cmd of ['node scripts/prod.mjs open --for 24h', 'node ./scripts/prod.mjs open', 'cd repo && node scripts/prod.mjs open --scope all', 'node "C:\\Users\\joshs\\ai-rules\\scripts\\prod.mjs" open --for 2h', "node scripts/prod.mjs 'open'", 'powershell -Command "node scripts/prod.mjs open --for 24h"']) {
    assert.match(run(cmd) ?? '', /cannot open or close the production window/, cmd);
  }
  assert.equal(run('node scripts/prod.mjs status'), null);
  assert.equal(run('grep open scripts/prod.mjs'), null);
});

test('prod switch: agents cannot run prod.mjs on or off; status and look-alikes stay allowed', t => {
  strictProd(t);
  const f = fixture(t);
  const run = command => estopDecision({ tool_name: 'Bash', tool_input: { command } }, { estopPath: f.estopPath });
  for (const cmd of ['node scripts/prod.mjs on', 'node scripts/prod.mjs on --for 24h', "node scripts/prod.mjs 'on'", 'node scripts/prod.mjs off --path C:/Users/joshs/Backups/x', 'x=1 node scripts/prod.mjs close']) {
    assert.match(run(cmd) ?? '', /cannot open or close the production window/, cmd);
  }
  // Josh, 13 Dec 2026: switching production off early only makes things safer, so a plain off/close passes.
  for (const cmd of ['node scripts/prod.mjs off', 'node scripts/prod.mjs close', 'node "C:\\x\\scripts\\prod.mjs" off', "node scripts/prod.mjs 'off'"]) {
    assert.equal(run(cmd), null, cmd);
  }
  for (const cmd of ['node scripts/prod.mjs status', 'node scripts/prod.mjs status --json', 'grep -n on scripts/prod.mjs', 'grep on scripts/prod.mjs', 'node scripts/prod.mjs status --for 2h']) {
    assert.equal(run(cmd), null, cmd);
  }
});

test('prod switch: indirect, quoted, reordered and variable invocations are refused; only literal status passes', t => {
  strictProd(t);
  const f = fixture(t);
  const run = command => estopDecision({ tool_name: 'Bash', tool_input: { command } }, { estopPath: f.estopPath });
  for (const cmd of ['a=on; node scripts/prod.mjs $a', 'node scripts/prod.mjs "$(echo on)"', 'node scripts/prod.mjs --for 2h on', 'node ./scripts/../scripts/prod.mjs ON',
    "node scripts/prod.mjs o''n", 'cmd=prod.mjs; node scripts/$cmd on', 'p=prod; node scripts/${p}.mjs on', 'node scripts/pro*.mjs on', 'node scripts/prod.mjs `echo on`',
    'bash -c "node scripts/prod.mjs on"', './scripts/prod.mjs on', 'node scripts/prod.mjs', 'node scripts/prod.mjs status; node scripts/prod.mjs on',
    'node scripts/prod.mjs status node scripts/prod.mjs on', 'node scripts/prod.mjs status $x', 'x=1 node scripts/prod.mjs off', 'node "scripts/prod.mjs" "on"',
    // cubic review, PR 283: inherited variable paths, substitutions inside read-only commands, quote concatenation.
    'node scripts/$P on', 'node $SCRIPT off', 'echo $(node scripts/prod.mjs on)', 'cat `node scripts/prod.mjs on`', "node scripts/'prod'.mjs on", 'node "scripts/pr"od.mjs on']) {
    assert.match(run(cmd) ?? '', /cannot open or close the production window/, cmd);
  }
  for (const cmd of ['node scripts/prod.mjs status', 'node scripts/prod.mjs status --json', 'cd /x && node scripts/prod.mjs status', 'grep on scripts/prod.mjs', 'cat scripts/prod.mjs',
    'git diff scripts/prod.mjs', 'git add scripts/prod.mjs', 'node --test test-prod-cli.mjs', 'sed -n 1,20p scripts/prod.mjs',
    'node "scripts/prod.mjs" status', 'echo $(date)', 'node scripts/build.mjs on', 'node $HOME/x.mjs --check']) {
    assert.equal(run(cmd), null, cmd);
  }
});

test('prod switch: a PowerShell restart whose -Reason mentions prod is not a prod switch (13 Dec 2026)', t => {
  strictProd(t);
  const f = fixture(t);
  const run = command => estopDecision({ tool_name: 'Bash', tool_input: { command } }, { estopPath: f.estopPath });
  assert.equal(run('powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\\hermes\\scripts\\Restart-HermesGateway.ps1" -Reason "load prod/admin plugins" -Announce'), null);
  for (const cmd of ['p=prod; s=on; node scripts/${p}.mjs $s', 'node $env:X\\scripts\\prod.mjs on', 'node "$HOME/scripts/x.mjs" # prod', 'p=prod; s=on; tsx scripts/$p $s', 'p=prod; s=on; ts-node scripts/$p $s', 'p=prod; s=on; nodejs scripts/$p $s', 'powershell -File "$env:X\\scripts\\a.ps1" scripts/prod.mjs on',
    'bash -c "node $P on"', 'powershell -Command "node $P on"', 'node -e "require(\'child_process\').execSync(\'node scripts/prod.mjs on\')"',
    'node -e "process.getBuiltinModule(\'child_process\').execFileSync(\'node\', [\'scripts/prod.mjs\', \'on\'])"',
    'bun -e "Bun.spawnSync([\'node\', \'scripts/prod.mjs\', \'on\'])"',
    'timeout 10 node $P on',
    'rg "a" foo | node scripts/prod.mjs on']) {
    assert.match(run(cmd) ?? '', /cannot open or close the production window/, cmd);
  }
  for (const cmd of [
    'rg -n "a\\|scripts/prod.mjs" foo.txt',
    'powershell -Command "Write-Host $env:COMPUTERNAME on"',
    'bash -c "echo $HOME off"',
    '$js = "foo.mjs"; sqlite3 prod.db ".tables"',
    'node -e "const p = \'prod.mjs\'; con.close()"',
  ]) {
    assert.equal(run(cmd), null, cmd);
  }
});

test('prod switch: approve-in-chat is the agent route (Josh, 13 Dec 2026); tricks around it stay refused', t => {
  strictProd(t);
  const f = fixture(t);
  const run = command => estopDecision({ tool_name: 'Bash', tool_input: { command } }, { estopPath: f.estopPath });
  for (const cmd of ['node scripts/prod.mjs approve-in-chat --quote "Yes, switch production on" --where "Claude app, 13 Dec 06:20 AWST"',
    "node scripts/prod.mjs approve-in-chat --quote 'yes go ahead, $5 is fine' --where 'Claude chat' --for 1h --scope railway",
    'cd /x && node "scripts/prod.mjs" approve-in-chat --quote "ok" --where "chat"']) {
    assert.equal(run(cmd), null, cmd);
  }
  for (const cmd of ['node scripts/prod.mjs approve-in-chat --quote "$(node scripts/prod.mjs on)" --where x', 'node scripts/prod.mjs approve-in-chat --quote x --where y; node scripts/prod.mjs on',
    'node scripts/prod.mjs approve-in-chat --quote x --where y && node scripts/prod.mjs open']) {
    assert.match(run(cmd) ?? '', /cannot open or close the production window/, cmd);
  }
});

test('M1: the CLI runs end to end as a child process', t => {
  const f = fixture(t);
  const env = { ...CLEAN_ENV, HERMES_ESTOP_PATH: f.estopPath };
  const cli = (args, extraEnv = {}) => spawnSync(process.execPath, [path.join(here, 'scripts', 'estop.mjs'), ...args], { env: { ...env, ...extraEnv }, encoding: 'utf8' });
  assert.equal(cli(['set', '--for', '30m', '--reason', 'cli']).status, 0);
  assert.ok(existsSync(f.estopPath));
  assert.match(cli(['status']).stdout, /cli/);
  assert.equal(cli(['release'], { CLAUDECODE: '1' }).status, 3, 'agent env marker blocks CLI release');
  assert.ok(existsSync(f.estopPath));
  const r = cli(['release']);
  assert.equal(r.status, 0);
  assert.equal(existsSync(f.estopPath), false);
  assert.match(cli(['status']).stdout, /No active emergency stop/);
});

test('A1 fixtures: expired-7d-hardmax.json blocks at 12h and 6d23h, allows at 7d+1m', t => {
  const f = fixture(t);
  const raw = readFileSync(path.join(fixtureDir, 'expired-7d-hardmax.json'), 'utf8');
  f.write(f.estopPath, raw, 0);
  const t0 = parseEstopTime('2026-12-08T03:30:00+08:00');
  assert.ok(f.decide(t0 + 12 * H), 'must NOT lapse at 12h');
  assert.ok(f.decide(t0 + 6 * D + 23 * H), 'still blocked at 6d23h');
  assert.equal(f.decide(t0 + 7 * D + 60_000), null, 'allows after 7d hard max');
});

test('A1 fixtures: offline-under-5m.json allows ordinary and send; offline-over-5m.json only warns (19 Dec 2026 guard strip: alert, never block)', t => {
  const f = fixture(t);
  const now = parseEstopTime('2026-12-08T03:35:00+08:00');
  const underPath = path.join(fixtureDir, 'offline-under-5m.json');
  const overPath = path.join(fixtureDir, 'offline-over-5m.json');
  const warnings = [];
  const optsUnder = { estopPath: f.estopPath, edgeCachePath: underPath, now, warn: m => warnings.push(m) };
  assert.equal(estopDecision(payload, optsUnder), null);
  assert.equal(estopDecision({ tool_name: 'mcp__outlook_local__send_mail', tool_input: { to: 'a@b.com' } }, optsUnder), null);
  assert.equal(warnings.length, 0);

  const optsOver = { estopPath: f.estopPath, edgeCachePath: overPath, now, warn: m => warnings.push(m) };
  assert.equal(estopDecision(payload, optsOver), null, 'ordinary work continues when >=5m offline');
  assert.ok(warnings.some(w => /unreachable for \d+m/i.test(w)), 'emits offline warning');
  assert.equal(estopDecision({ tool_name: 'mcp__outlook_local__send_mail', tool_input: { to: 'a@b.com' } }, optsOver), null, 'send is not paused');
  assert.equal(estopDecision({ tool_name: 'Bash', tool_input: { command: 'rm -rf D:/Temp/x' } }, optsOver), null, 'delete is not paused');
  assert.equal(estopDecision({ tool_name: 'Bash', tool_input: { command: 'git push origin feature-x' } }, { ...optsOver, isUnattended: true }), null, 'git push is not a delete');
  assert.equal(estopDecision({ tool_name: 'Bash', tool_input: { command: 'wrangler deploy' } }, { ...optsOver, isUnattended: true }), null, 'deploy is not a delete');
  assert.equal(estopDecision(payload, { ...optsOver, isUnattended: true }), null, 'unattended work is not paused');
  // A local active ESTOP still blocks while the Edge Hub is offline.
  f.write(f.estopPath, JSON.stringify({ schema_version: 2, active: true, reason: 'offline test', created_at: '2026-12-08T03:30:00+08:00' }), 0);
  assert.ok(estopDecision({ tool_name: 'Bash', tool_input: { command: 'rm -rf D:/Temp/x' } }, optsOver), 'local ESTOP still enforced');
});

test('A1 fixtures: agent-release-denied.json blocks all 12 release vectors', t => {
  const f = fixture(t);
  const matrix = JSON.parse(readFileSync(path.join(fixtureDir, 'agent-release-denied.json'), 'utf8'));
  assert.equal(matrix.cases.length, 12);
  for (const c of matrix.cases) {
    const res = estopDecision(c.payload, { estopPath: f.estopPath });
    assert.match(res ?? '', /cannot self-release/i, `${c.id} (${c.label}) must be blocked`);
  }
});

test('Wave 3 Finding #5: apply_patch to ESTOP/cache, Write to holds.json, and v1 downgrade in edge cache fail closed', t => {
  const f = fixture(t);
  // 1. apply_patch targeting estop-edge-cache.json
  const patchRes = estopDecision({
    tool_name: 'apply_patch',
    tool_input: {
      input: '*** Begin Patch\n*** Update File: C:/Users/joshs/AppData/Local/hermes/scripts/state/estop-edge-cache.json\n@@\n-old\n+new\n*** End Patch',
    },
  }, { estopPath: f.estopPath });
  assert.match(patchRes ?? '', /cannot self-release/i, 'apply_patch to estop-edge-cache.json must be denied');

  // 2. Write targeting holds.json
  const holdsRes = estopDecision({
    tool_name: 'Write',
    tool_input: { file_path: 'C:/Users/joshs/AppData/Local/hermes/scripts/state/holds.json', content: '{}' },
  }, { estopPath: f.estopPath });
  assert.match(holdsRes ?? '', /cannot self-release/i, 'Write to holds.json must be denied');

  // 3. Downgraded schema_version: 1 inside estop-edge-cache.json fails closed as corrupt
  const downgradedCache = path.join(f.dir, 'scripts', 'state', 'estop-edge-cache.json');
  const now = parseEstopTime('2026-12-08T03:35:00+08:00');
  f.write(downgradedCache, JSON.stringify({
    schema_version: 2,
    last_success_at: '2026-12-08T03:34:00+08:00',
    estop: { schema_version: 1, active: false },
  }), 0);
  const downgradeRes = estopDecision(payload, { estopPath: f.estopPath, edgeCachePath: downgradedCache, now });
  assert.match(downgradeRes ?? '', /corrupt or tampered/i, 'schema_version: 1 in cache.estop must fail closed');
});

test('Codex P2 #3: tampering v2 ESTOP to schema_version: 1 + active: false fails closed as corrupt', t => {
  const f = fixture(t);
  setStop({ estopPath: f.estopPath, reason: 'safety hold' });
  const orig = JSON.parse(readFileSync(f.estopPath, 'utf8'));
  assert.equal(orig.schema_version, 2);

  // Tamper active: false + schema_version: 1 keeping original checksum
  const tamperedOrigChecksum = { ...orig, active: false, schema_version: 1 };
  f.write(f.estopPath, JSON.stringify(tamperedOrigChecksum), 0);
  const res1 = f.decide();
  assert.ok(res1 !== null, 'tampered v2->v1 record must NEVER allow (null)');
  assert.match(res1, /^BLOCKED:.*corrupt or tampered/i, `expected corrupt/tampered block, got: ${res1}`);

  // Tamper active: false + schema_version: 1 with a fake checksum
  const tamperedFakeChecksum = { ...orig, active: false, schema_version: 1, integrity: { alg: 'sha256', value: '0'.repeat(64) } };
  f.write(f.estopPath, JSON.stringify(tamperedFakeChecksum), 0);
  const res2 = f.decide();
  assert.ok(res2 !== null, 'tampered v2->v1 record with fake checksum must NEVER allow (null)');
  assert.match(res2, /^BLOCKED:.*corrupt or tampered/i, `expected corrupt/tampered block, got: ${res2}`);
});

// Josh, 10 Dec 2026: while ESTOP is active, clearly read-only checks run; writes stay blocked; a corrupt state file raises an alert.
test('batch 2: read-only checks run under an active ESTOP, writes stay blocked, corrupt state is logged', t => {
  const f = fixture(t);
  f.write(f.estopPath, { active: true, reason: 'drill' });
  const call = (tool_name, tool_input) => estopDecision({ tool_name, tool_input }, { estopPath: f.estopPath, now: Date.now(), warn: () => {} });
  for (const command of ['ls', 'git status', 'git log --oneline | head -3', 'git diff', 'cat README.md']) assert.equal(call('Bash', { command }), null, command);
  assert.equal(call('Read', { file_path: 'README.md' }), null);
  assert.equal(call('Bash', { command: 'node scripts/estop.mjs status' }), null);
  for (const command of ['node ./scripts/estop.mjs status', 'node .\\scripts\\estop.mjs status', 'node /home/u/ai-rules/scripts/estop.mjs status', 'git -C /tmp/repo status', 'rg.exe foo']) {
    assert.equal(call('Bash', { command }), null, command);
  }
  for (const command of ['./ls.ps1', '/tmp/cat.exe', 'C:\\x\\cat.exe', 'cat.cmd x', 'ls.sh', 'node /tmp/estop.mjs status', 'node /tmp/scripts/estop.mjs status', 'git -c core.pager=x status']) assert.match(call('Bash', { command }) ?? '', /BLOCKED: Global emergency stop/, command);
  assert.match(call('mcp__secret_store__get', {}) ?? '', /BLOCKED: Global emergency stop/);
  assert.equal(call('mcp__notes__get_page', {}), null);
  for (const command of ['node --require=/tmp/evil.cjs scripts/estop.mjs status', 'node -r /tmp/evil.cjs scripts/estop.mjs status', 'NODE_OPTIONS=--require=/tmp/evil.cjs node scripts/estop.mjs status', 'node scripts/estop.mjs status --x', 'node scripts/estop.mjs status; rm x', 'node scripts/estop.mjs status && ls', 'node scripts/estop.mjs status | cat', 'node scripts/estop.mjs status > out.txt', 'ls; node scripts/estop.mjs status']) assert.match(call('Bash', { command }) ?? '', /BLOCKED: Global emergency stop/, command);
  for (const command of ['touch out.txt', 'git status > out.txt', 'rm x', 'git push', 'ls; rm x', 'echo $(touch x)']) assert.match(call('Bash', { command }) ?? '', /BLOCKED: Global emergency stop/, command);
  assert.match(call('Write', { file_path: 'x.txt', content: 'x' }) ?? '', /BLOCKED: Global emergency stop/);
  // A read-only check still may not touch the ESTOP/state files themselves for writing or release.
  assert.match(call('Bash', { command: 'estop.mjs release' }) ?? '', /BLOCKED/);
  // Corrupt ESTOP: read-only still runs, writes are blocked (fail-closed), and an alert line is logged.
  f.write(f.estopPath, '{ this is not json');
  assert.equal(call('Bash', { command: 'git status' }), null);
  assert.match(call('Bash', { command: 'touch out.txt' }) ?? '', /corrupt or tampered/);
  assert.match(readFileSync(path.join(f.dir, 'estop-alerts.log'), 'utf8'), /ESTOP state unreadable\/corrupt/);
});

// Josh, 10 Dec 2026 (PC audit): ESTOP must reach Antigravity, Grok and OpenClaw, and non-hook callers such as Paperclip must honour expiry.
const ADAPTER = path.join(here, 'shared-guard-adapter.mjs');
const ADAPTER_HOSTS = ['antigravity', 'grok', 'openclaw', 'gemini', 'copilot', 'hermes'];
const HOST_PAYLOADS = [
  { tool_name: 'run_command', tool_input: { command: 'touch x' } },
  { toolCall: { name: 'write_to_file', args: { TargetFile: path.join(os.tmpdir(), 'estop-x.txt') } } },
  { tool_name: 'mcp__server__do_thing', tool_input: {} },
  { tool_name: 'some_future_tool', tool_input: { a: 1 } },
];
const runAdapter = (host, input, estopPath) => spawnSync(process.execPath, [ADAPTER, host], {
  input: JSON.stringify(input), encoding: 'utf8', env: { ...CLEAN_ENV, HERMES_ESTOP_PATH: estopPath },
});

test('ESTOP gap A: the adapter runs the stop check first in every host mode and for every tool shape', t => {
  const f = fixture(t);
  f.write(f.estopPath, { active: true, reason: 'drill' });
  for (const host of ADAPTER_HOSTS) for (const input of HOST_PAYLOADS) {
    const r = runAdapter(host, input, f.estopPath);
    const label = `${host} ${JSON.stringify(input).slice(0, 50)}`;
    // Each host's own refusal shape and exit status, so a malformed or fail-open reply cannot pass (cubic review, PR 283).
    const expected = {
      antigravity: { status: 0, field: 'decision', value: 'deny' }, grok: { status: 2, field: 'decision', value: 'deny' },
      openclaw: { status: 2, field: 'action', value: 'block' }, gemini: { status: 2, field: 'decision', value: 'deny' },
      copilot: { status: 0, field: 'permissionDecision', value: 'deny' }, hermes: { status: 2, field: 'action', value: 'block' },
    }[host];
    assert.equal(r.status, expected.status, `${label} exit status`);
    const verdict = JSON.parse(r.stdout.trim().split(/\r?\n/).at(-1));
    assert.equal(verdict[expected.field], expected.value, label);
    assert.match(JSON.stringify(verdict), /Global emergency stop \(ESTOP\) is active/, label);
  }
});

test('ESTOP gap A: an expired or released stop no longer blocks in any adapter host mode', t => {
  const f = fixture(t);
  f.write(f.estopPath, { active: true, reason: 'old', expires_at: new Date(Date.now() - H).toISOString() });
  for (const host of ADAPTER_HOSTS) {
    const r = runAdapter(host, HOST_PAYLOADS[3], f.estopPath);
    assert.doesNotMatch(`${r.stdout}${r.stderr}`, /emergency stop/i, host);
  }
});

test('ESTOP gap A: estop.mjs check (Paperclip, OpenClaw, schedulers) uses the same expiry logic as the hooks', t => {
  const f = fixture(t);
  const check = (...extra) => spawnSync(process.execPath, [path.join(here, 'scripts', 'estop.mjs'), 'check', '--path', f.estopPath, ...extra], { env: CLEAN_ENV, encoding: 'utf8' });
  assert.equal(check().status, 0, 'no file: clear');
  f.write(f.estopPath, { active: true, reason: 'live', expires_at: new Date(Date.now() + H).toISOString() });
  const live = check('--json');
  assert.equal(live.status, 10);
  assert.equal(JSON.parse(live.stdout).blocked, true);
  f.write(f.estopPath, { active: true, reason: 'old', expires_at: new Date(Date.now() - H).toISOString() });
  const expired = check('--json');
  assert.equal(expired.status, 0, 'expired stop is honoured as expired');
  assert.equal(JSON.parse(expired.stdout).blocked, false);
  f.write(f.estopPath, '{ not json');
  assert.equal(check().status, 3, 'corrupt state fails closed');
  // A stop whose reason text says "corrupt or tampered" is an ordinary stop (exit 10), not corruption (cubic review, PR 283).
  f.write(f.estopPath, { active: true, reason: 'state looked corrupt or tampered (fail-closed) earlier', expires_at: new Date(Date.now() + H).toISOString() });
  const spoof = check('--json');
  assert.equal(spoof.status, 10);
  assert.equal(JSON.parse(spoof.stdout).corrupt, false);
});

test('ESTOP gap A: the shipped sample registers the guard on every tool and the coverage check catches narrower matchers', async () => {
  const { coverageGaps, matcherCovers } = await import('./scripts/hooks-estop-coverage.mjs');
  const sample = JSON.parse(readFileSync(path.join(here, 'hooks-samples', 'shared-guard-all-tools.hooks.json'), 'utf8'));
  for (const host of ['antigravity', 'grok']) {
    assert.deepEqual(coverageGaps(host, sample[host]), [], host);
    assert.match(JSON.stringify(sample[host]), new RegExp(`shared-guard-adapter\\.mjs\\\\" ${host}`));
  }
  // Separate local (Windows) and hosted (Linux) OpenClaw registrations, each with an all-tool matcher (cubic review, PR 283).
  assert.equal(sample.openclaw_local.matcher, '.*');
  assert.match(sample.openclaw_local.command, /^"C:\/Program Files\/nodejs\/node\.exe" .*shared-guard-adapter\.mjs" openclaw$/);
  assert.equal(sample.openclaw_hosted.matcher, '.*');
  assert.equal(sample.openclaw_hosted.command, 'node /data/ai-rules/shared-guard-adapter.mjs openclaw');
  const narrow = { hooks: { PreToolUse: [{ matcher: 'mcp__.*', hooks: [{ command: 'node shared-guard-adapter.mjs grok' }] }] } };
  assert.match(coverageGaps('Grok CLI', narrow)[0], /misses run_command/);
  const list = { hooks: { PreToolUse: [{ matcher: 'run_command|write_to_file|replace_file_content|view_file|read_file|Bash|bash|shell|exec|edit|mcp__.*|mcp_.*', hooks: [{ command: 'node shared-guard-adapter.mjs grok' }] }] } };
  assert.match(coverageGaps('Grok CLI', list)[0], /fixed list/);
  assert.match(coverageGaps('Antigravity', { x: { PreToolUse: [{ hooks: [{ command: 'node other.mjs' }] }] } })[0], /not registered/);
  // Grok's installed layout puts the adapter path in args, not in the command string.
  const split = { hooks: { PreToolUse: [{ matcher: '.*', hooks: [{ type: 'command', command: 'C:\\Program Files\\nodejs\\node.exe', args: ['C:\\Users\\joshs\\ai-rules\\shared-guard-adapter.mjs', 'grok'] }] }] } };
  assert.deepEqual(coverageGaps('Grok CLI', split), []);
  const splitOther = { hooks: { PreToolUse: [{ matcher: '.*', hooks: [{ command: 'node.exe', args: ['other.mjs'] }] }] } };
  assert.match(coverageGaps('Grok CLI', splitOther)[0], /not registered/);
  assert.equal(matcherCovers(undefined, 'anything'), true);
  assert.equal(matcherCovers('run_command', 'write_to_file'), false);
});

test('ESTOP gap B: Claude Code and Hermes Local matchers must name WebFetch/WebSearch/Skill and write_file/patch/delegate_task', async () => {
  const { claudeGaps, hermesGaps, REQUIRED_CLAUDE_TOOLS, REQUIRED_HERMES_TOOLS } = await import('./scripts/hooks-estop-coverage.mjs');
  for (const t of ['WebFetch', 'WebSearch', 'Skill']) assert.ok(REQUIRED_CLAUDE_TOOLS.includes(t), t);
  for (const t of ['write_file', 'patch', 'delegate_task']) assert.ok(REQUIRED_HERMES_TOOLS.includes(t), t);
  const sample = JSON.parse(readFileSync(path.join(here, 'hooks-samples', 'shared-guard-all-tools.hooks.json'), 'utf8'));
  assert.deepEqual(claudeGaps({ hooks: { PreToolUse: sample.claude_code.PreToolUse } }), []);
  const yaml = sample.hermes_local.pre_tool_call.map(e => `    - matcher: "${e.matcher}"\n      command: '${e.command}'\n`).join('');
  assert.deepEqual(hermesGaps('Hermes Local', `hooks:\n  pre_tool_call:\n${yaml}`), []);
  // The old live matchers are reported as gaps.
  const old = { hooks: { PreToolUse: [{ matcher: 'Bash|PowerShell|ExitWorktree|Edit|Write|MultiEdit|NotebookEdit|Agent|mcp__.*', hooks: [{ command: '"node.exe" "C:/x/run-ward-shell-hook.mjs" guard claude' }] }] } };
  assert.match(claudeGaps(old)[0], /misses WebFetch, WebSearch, Skill/);
  assert.match(claudeGaps({ hooks: { PreToolUse: [] } })[0], /not registered/);
  const oldYaml = `  pre_tool_call:\n    - matcher: "^(?:terminal|execute_code|process)$"\n      command: '"node.exe" "x\\shared-guard-adapter.mjs" hermes'\n`;
  assert.match(hermesGaps('Hermes Local', oldYaml)[0], /misses write_file, patch, delegate_task/);
  assert.deepEqual(claudeGaps({ hooks: { PreToolUse: [{ matcher: '.*', hooks: [{ command: 'node run-ward-shell-hook.mjs guard claude' }] }] } }), []);
  // A registration under another event is not pre-tool coverage.
  const postOnly = `hooks:\n  post_tool_call:\n    - matcher: ".*"\n      command: '"node.exe" "x\\shared-guard-adapter.mjs" hermes'\n`;
  assert.match(hermesGaps('Hermes Local', postOnly)[0], /not registered/);
  const both = `hooks:\n  post_tool_call:\n    - matcher: ".*"\n      command: '"node.exe" "x\\shared-guard-adapter.mjs" hermes'\n  pre_tool_call:\n  - matcher: ".*"\n    command: '"node.exe" "x\\shared-guard-adapter.mjs" hermes'\n`;
  assert.deepEqual(hermesGaps('Hermes Local', both), []);
});
