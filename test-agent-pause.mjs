// JOSA-979: per-agent pause + privacy-fails-closed / convenience-fails-open. Run: node --test test-agent-pause.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, writeFileSync, rmSync, existsSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { evaluateHardstops, checkAgentPause, normalizeAgentId } from './hardstops.mjs';
import { main as pauseMain } from './scripts/agent-pause.mjs';
import { main as estopMain, detectAgentCaller } from './scripts/estop.mjs';
import { decide, evaluateAgentPause } from './openclaw/estop-guard-plugin/estop-core.mjs';
import { nonSupermemoryMcpDecision } from './shared-guard-adapter.mjs';
import { estopDecision } from './protect-ward-flow.mjs';

// Tests run inside agent sessions, whose markers would make every CLI call look like an agent's; start clean.
for (const k of ['CLAUDECODE', 'CODEX_CI', 'CODEX_SANDBOX', 'ANTIGRAVITY_AGENT', 'HERMES_AGENT', 'OPENCLAW_AGENT', 'PAPERCLIP_RUN_ID', 'PAPERCLIP_WORKER_LEASE_ID', 'HERMES_AGENT_ID', 'PAPERCLIP_AGENT_ID', 'AGENT_ID']) delete process.env[k];
const WRITE = { toolName: 'Bash', command: 'touch out.txt' };
const READ = { toolName: 'Bash', command: 'ls' };
const CLEAN_ENV = Object.fromEntries(
  Object.entries(process.env).filter(([k]) => !['CLAUDECODE', 'CODEX_CI', 'CODEX_SANDBOX', 'ANTIGRAVITY_AGENT', 'HERMES_AGENT', 'OPENCLAW_AGENT', 'PAPERCLIP_RUN_ID', 'PAPERCLIP_WORKER_LEASE_ID', 'HERMES_AGENT_ID', 'PAPERCLIP_AGENT_ID', 'AGENT_ID'].includes(k)),
);

function sandbox(t) {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'agent-pause-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const pauseDir = path.join(dir, 'agent-pauses');
  const estopPath = path.join(dir, 'ESTOP'); // never created: global stop stays clear
  const env = { ...CLEAN_ENV, HERMES_AGENT_PAUSE_DIR: pauseDir, HERMES_ESTOP_PATH: estopPath };
  const out = [];
  const cli = (...argv) => pauseMain(argv, { env, log: m => out.push(m), err: m => out.push(m) });
  const ask = (agent, request = WRITE) => evaluateHardstops(request, { env: { ...env, HERMES_AGENT_ID: agent }, estopPath, agentPauseDir: pauseDir });
  return { dir, pauseDir, estopPath, env, out, cli, ask };
}

// (a) pausing agent X stops X only; others keep running; resume restores X.
test('pausing one agent stops that agent only; resume restores it', t => {
  const s = sandbox(t);
  assert.equal(s.ask('alpha').allowed, true);
  assert.equal(s.ask('beta').allowed, true);
  assert.equal(s.cli('pause', 'alpha', '--reason', 'testing'), 0);
  const a = s.ask('alpha');
  assert.equal(a.allowed, false);
  assert.equal(a.code, 'AGENT_PAUSED');
  assert.match(a.reason, /alpha is paused \(testing\)/);
  assert.equal(s.ask('beta').allowed, true, 'another agent keeps running');
  assert.equal(s.ask('gamma').allowed, true, 'an unrelated agent keeps running');
  assert.equal(s.ask('alpha', READ).allowed, true, 'a paused agent can still do clearly read-only checks (as under ESTOP)');
  assert.equal(s.cli('resume', 'alpha'), 0);
  assert.equal(s.ask('alpha').allowed, true, 'resume restores the agent');
});

test('agent id is case/format-insensitive and an agent with no identity is not paused individually', t => {
  const s = sandbox(t);
  s.cli('pause', 'Claude Code');
  assert.equal(normalizeAgentId('Claude Code'), 'claude-code');
  assert.equal(s.ask('CLAUDE code').allowed, false);
  assert.equal(evaluateHardstops(WRITE, { env: { ...s.env }, estopPath: s.estopPath, agentPauseDir: s.pauseDir }).allowed, true);
});

test('a path-shaped agent name cannot reach a different file', t => {
  const s = sandbox(t);
  s.cli('pause', 'victim');
  assert.equal(normalizeAgentId('../victim'), 'victim'); // collapses to a plain name, never a path
  assert.equal(checkAgentPause({ agentId: '../../etc/passwd', pauseDir: s.pauseDir }).blocked, false);
});

test('a corrupt pause file fails closed for that agent only', t => {
  const s = sandbox(t);
  mkdirSync(s.pauseDir, { recursive: true });
  writeFileSync(path.join(s.pauseDir, 'alpha.json'), '{not json');
  writeFileSync(path.join(s.pauseDir, 'beta.json'), JSON.stringify({ active: 'yes' }));
  assert.equal(s.ask('alpha').allowed, false);
  assert.match(s.ask('alpha').reason, /corrupt/);
  assert.equal(s.ask('beta').allowed, false, 'wrong-typed record is malformed, so paused');
  assert.equal(s.ask('gamma').allowed, true);
});

test('timed pause lapses; active:false counts as resumed', t => {
  const s = sandbox(t);
  mkdirSync(s.pauseDir, { recursive: true });
  writeFileSync(path.join(s.pauseDir, 'alpha.json'), JSON.stringify({ active: true, reason: 'x', expires_at: '2026-01-01T00:00:00Z' }));
  writeFileSync(path.join(s.pauseDir, 'beta.json'), JSON.stringify({ active: false }));
  writeFileSync(path.join(s.pauseDir, 'gamma.json'), JSON.stringify({ active: true, reason: 'x', expires_at: 'soon' }));
  assert.equal(s.ask('alpha').allowed, true, 'expired');
  assert.equal(s.ask('beta').allowed, true, 'released');
  assert.equal(s.ask('gamma').allowed, false, 'unreadable expiry fails closed');
});

test('an agent caller cannot resume; check exits 0 running / 10 paused', t => {
  const s = sandbox(t);
  s.cli('pause', 'alpha');
  const out = [];
  const code = pauseMain(['resume', 'alpha'], { env: { ...s.env, CLAUDECODE: '1' }, log: m => out.push(m), err: m => out.push(m) });
  assert.equal(code, 3);
  assert.match(out.join(), /agent_resume_denied/);
  assert.equal(s.cli('check', 'alpha'), 10);
  assert.equal(s.cli('check', 'beta'), 0);
  assert.equal(s.cli('resume', 'alpha'), 0);
  assert.equal(s.cli('check', 'alpha'), 0);
});

test('estop.mjs check --agent reports the pause and leaves other agents clear', t => {
  const s = sandbox(t);
  s.cli('pause', 'alpha');
  const run = agent => estopMain(['check', '--agent', agent, '--path', s.estopPath], { env: s.env, log() {}, err() {} });
  assert.equal(run('alpha'), 10);
  assert.equal(run('beta'), 0);
});

test('the shell guard refuses an agent resuming or editing pause files', t => {
  const s = sandbox(t);
  const run = command => estopDecision({ tool_name: 'Bash', tool_input: { command } }, { estopPath: s.estopPath });
  for (const c of ['node scripts/agent-pause.mjs resume alpha', 'cd repo && node ./scripts/agent-pause.mjs resume alpha', 'rm ~/AppData/Local/hermes/agent-pauses/alpha.json']) {
    assert.match(run(c) ?? '', /cannot self-release/, c);
  }
  assert.equal(run('node scripts/agent-pause.mjs pause alpha --reason x'), null, 'any agent may pause');
  assert.equal(run('node scripts/agent-pause.mjs status'), null);
  assert.equal(run('grep resume scripts/agent-pause.mjs'), null);
});

test('OpenClaw plugin honours the same per-agent pause', async t => {
  const s = sandbox(t);
  s.cli('pause', 'alpha');
  const call = agentId => decide({ toolName: 'exec', files: [], agentId, pauseDir: s.pauseDir });
  const blocked = await call('alpha');
  assert.equal(blocked?.block, true);
  assert.match(blocked.blockReason, /alpha is paused/);
  assert.equal(await call('beta'), null);
  assert.equal(await decide({ toolName: 'read', files: [], agentId: 'alpha', pauseDir: s.pauseDir }), null, 'read-only still allowed');
  assert.equal(evaluateAgentPause({ agentId: 'alpha', pauseDir: path.join(s.dir, 'nope') }).active, false);
  s.cli('resume', 'alpha');
  assert.equal(await call('alpha'), null);
});

// (b) a forced privacy-check error blocks.
test('privacy check that throws refuses the write', () => {
  const call = checkObjectPatientData => nonSupermemoryMcpDecision(
    { tool_name: 'mcp__notion__API-post-page', tool_input: { title: 'note', body: 'hello' } }, '', { canAsk: true, checkObjectPatientData },
  );
  const thrown = call(() => { throw new Error('filter crashed'); });
  assert.equal(thrown?.decision, 'deny');
  assert.match(thrown.reason, /could not run.*fail closed/s);
  assert.notEqual(call(() => ({ blocked: false, reasons: [] }))?.decision, 'deny', 'a working filter that finds nothing still lets the write through');
});

// (c) a forced convenience-check error does not block.
test('a failing ESTOP alert write (nice-to-have) never changes the decision', t => {
  const s = sandbox(t);
  mkdirSync(s.pauseDir, { recursive: true });
  const badAlertPath = path.join(s.dir, 'alerts-is-a-dir');
  mkdirSync(badAlertPath); // appending to a directory throws
  writeFileSync(s.estopPath, '{corrupt'); // corrupt ESTOP -> alert attempted
  const req = READ;
  const readOnly = evaluateHardstops(req, { env: s.env, estopPath: s.estopPath, estopAlertPath: badAlertPath, agentPauseDir: s.pauseDir });
  assert.equal(readOnly.allowed, true, 'alert failure must not turn a read-only call into a block');
  const write = evaluateHardstops(WRITE, { env: s.env, estopPath: s.estopPath, estopAlertPath: badAlertPath, agentPauseDir: s.pauseDir });
  assert.equal(write.code, 'ESTOP_ACTIVE', 'the real safety block still holds');
  assert.equal(existsSync(badAlertPath), true);
});

test('a missing pause dir (nice-to-have state) does not block anyone', t => {
  const s = sandbox(t);
  assert.equal(existsSync(s.pauseDir), false);
  assert.equal(s.ask('alpha').allowed, true);
});

// ---- Review round 1 (independent reviewer, PR 629) ----
test('Write/Edit tools cannot change a pause file; ESTOP-style file protection covers agent-pauses', t => {
  const s = sandbox(t);
  for (const tool_name of ['Write', 'Edit']) {
    const r = estopDecision({ tool_name, tool_input: { file_path: 'C:/Users/x/AppData/Local/hermes/agent-pauses/alpha.json', content: '{"active":false}' } }, { estopPath: s.estopPath });
    assert.notEqual(r, null, tool_name);
  }
});

test('quoted, chained, globbed and in-process resume attempts are refused by the shell guard', t => {
  const s = sandbox(t);
  const run = command => estopDecision({ tool_name: 'Bash', tool_input: { command } }, { estopPath: s.estopPath });
  for (const c of [
    "node scripts/agent-pause.mjs 'resume' alpha",
    'node scripts/agent-pause.mjs "resume" alpha',
    'cd ~/AppData/Local/hermes/agent-pauses && rm alpha.json',
    'rm ~/AppData/Local/hermes/agent-pause*/alpha.json',
    `node -e "import('./scripts/agent-pause.mjs').then(m=>m.main(['resume','alpha'],{env:{}}))"`,
  ]) assert.notEqual(run(c), null, c);
});

test('an agent cannot re-pause an agent that is already paused (a short --for would be a resume)', t => {
  const s = sandbox(t);
  assert.equal(s.cli('pause', 'alpha', '--reason', 'josh'), 0); // Josh's own pause (clean env)
  const out = [];
  process.env.CLAUDECODE = '1';
  try {
    const code = pauseMain(['pause', 'alpha', '--for', '1s'], { env: s.env, log: m => out.push(m), err: m => out.push(m) });
    assert.equal(code, 3);
    assert.match(out.join(), /repause_denied/);
    assert.equal(pauseMain(['pause', 'delta'], { env: s.env, log() {}, err() {} }), 0, 'an agent may still start a new pause');
    const resume = pauseMain(['resume', 'alpha'], { env: {}, log() {}, err() {} }); // a clean env object cannot dodge the refusal
    assert.equal(resume, 3);
  } finally { delete process.env.CLAUDECODE; }
  assert.equal(s.ask('alpha').allowed, false);
});

test('a pause filed under the runtime name bites with no explicit agent id; _ and - are the same name', t => {
  const s = sandbox(t);
  s.cli('pause', 'claude_code');
  const asRuntime = evaluateHardstops(WRITE, { env: { ...s.env, CLAUDECODE: '1' }, estopPath: s.estopPath, agentPauseDir: s.pauseDir });
  assert.equal(asRuntime.code, 'AGENT_PAUSED');
  assert.equal(evaluateHardstops(WRITE, { env: { ...s.env, CODEX_CI: '1' }, estopPath: s.estopPath, agentPauseDir: s.pauseDir }).allowed, true);
  // a pause under the Paperclip id still bites when HERMES_AGENT_ID is also set
  s.cli('pause', 'uuid1');
  assert.equal(evaluateHardstops(WRITE, { env: { ...s.env, HERMES_AGENT_ID: 'main', PAPERCLIP_AGENT_ID: 'uuid1' }, estopPath: s.estopPath, agentPauseDir: s.pauseDir }).allowed, false);
});

test('a non-ISO expiry is unreadable, so the agent stays paused (same in the Python mirror)', t => {
  const s = sandbox(t);
  mkdirSync(s.pauseDir, { recursive: true });
  writeFileSync(path.join(s.pauseDir, 'alpha.json'), JSON.stringify({ active: true, expires_at: '1' }));
  writeFileSync(path.join(s.pauseDir, 'beta.json'), JSON.stringify({ active: true, expires_at: 4102444800000 }));
  assert.equal(s.ask('alpha').allowed, false);
  assert.equal(s.ask('beta').allowed, false);
});

test('an impossible date does not end a pause; a real past date still does', t => {
  const s = sandbox(t);
  mkdirSync(s.pauseDir, { recursive: true });
  for (const [id, expires_at, allowed] of [['alpha', '2026-02-31T00:00:00Z', false], ['beta', '2026-02-29', false], ['gamma', '2024-02-29T00:00:00Z', true]]) {
    writeFileSync(path.join(s.pauseDir, `${id}.json`), JSON.stringify({ active: true, reason: 'x', expires_at }));
    assert.equal(s.ask(id).allowed, allowed, expires_at);
  }
});

// Review finding 1: agent-identity env vars (HERMES_AGENT_ID, PAPERCLIP_AGENT_ID, AGENT_ID) make the caller an agent too.
for (const key of ['HERMES_AGENT_ID', 'PAPERCLIP_AGENT_ID', 'AGENT_ID']) {
  test(`${key} alone marks an agent caller: cannot resume or shorten another agent's pause`, t => {
    const s = sandbox(t);
    assert.equal(s.cli('pause', 'alpha', '--reason', 'josh'), 0);
    const out = [];
    const env = { ...s.env, [key]: 'beta' };
    assert.equal(pauseMain(['resume', 'alpha'], { env, log: m => out.push(m), err: m => out.push(m) }), 3);
    assert.match(out.join(), /agent_resume_denied/);
    assert.equal(pauseMain(['pause', 'alpha', '--for', '1s'], { env, log: m => out.push(m), err: m => out.push(m) }), 3);
    assert.match(out.join(), /repause_denied/);
    assert.equal(s.cli('check', 'alpha'), 10, 'alpha is still paused');
    assert.equal(detectAgentCaller(env), key);
  });
}

// Review finding 2: inline quote-splitting must not hide pause tampering from the shell guard.
test('quote-split pause tampering is refused; plain forms still refused; unrelated commands unchanged', t => {
  const s = sandbox(t);
  const run = command => estopDecision({ tool_name: 'Bash', tool_input: { command } }, { estopPath: s.estopPath });
  for (const c of [
    "rm ~/AppData/Local/hermes/agent-'pauses'/alpha.json",
    'rm ~/AppData/Local/hermes/agent-"pauses"/alpha.json',
    "node scripts/'agent'-pause.mjs resume alpha",
    "node scripts/agent-pause.mjs re'su'me alpha",
    'node scripts/agent-pause.mjs re"su"me alpha',
    'node scripts/agent-pause.mjs resume alpha',
    'rm ~/AppData/Local/hermes/agent-pauses/alpha.json',
  ]) assert.match(run(c) ?? '', /cannot self-release/, c);
  assert.equal(run('node scripts/agent-pause.mjs pause alpha --for 1h'), null);
  assert.equal(run('node scripts/agent-pause.mjs status'), null);
  assert.equal(run('ls'), null);
});

// Review finding 3: global ESTOP is evaluated before the per-agent pause.
test('OpenClaw plugin: global ESTOP wins over a per-agent pause', async t => {
  const s = sandbox(t);
  s.cli('pause', 'alpha');
  const files = [path.join(s.dir, 'ESTOP-active.json')];
  writeFileSync(files[0], JSON.stringify({ active: true, reason: 'test stop' }));
  const r = await decide({ toolName: 'exec', files, agentId: 'alpha', pauseDir: s.pauseDir });
  assert.equal(r?.block, true);
  assert.match(r.blockReason, /Global emergency stop/);
  assert.doesNotMatch(r.blockReason, /Other agents are unaffected/);
  const viaRemote = await decide({ toolName: 'exec', files: [], remoteCheck: async () => ({ active: true, reason: 'remote stop' }), agentId: 'alpha', pauseDir: s.pauseDir });
  assert.match(viaRemote.blockReason, /Global emergency stop/);
});
