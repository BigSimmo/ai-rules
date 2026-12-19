// Offline route contracts. Only the repository hook runs in a child. No installed launcher,
// user environment or transport is used, even when a refusal fails. See implementation/cloud-origin-marking.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { runInNewContext } from 'node:vm';
import * as intake from './cloud-intake.mjs';
import { approvedRunEnv } from './pc-shell-gate.mjs';
// Josh, 19 Dec 2026 (guard strip): cloud-origin work now gets the same core checks as any origin; the cloud-only refusals
// pinned here are the HARDSTOPS_STRICT=1 undo, so this file runs with it on (test-guard-strip-20261219.mjs pins the default).
process.env.HARDSTOPS_STRICT = '1';

const here = p => fileURLToPath(new URL(p, import.meta.url));
const ordinary = 'Summarise the made-up README';
const deletion = 'Delete the made-up folder';
const cloud = { PC_TASK_ORIGIN: 'hermes-cloud', PC_TASK_VIA: 'paperclip' };
const masked = { PC_TASK_ORIGIN: 'josh', HERMES_TASK_ORIGIN: 'hermes-cloud' };

function additions(name) {
  return readFileSync(here('./implementation/cloud-origin-marking/' + name + '.patch'), 'utf8')
    .split(/\r?\n/).filter(line => line.startsWith('+') && !line.startsWith('+++')).map(line => line.slice(1)).join('\n');
}

// Exercise just the versioned JS policy functions. No process, fetch, imports or adapter entrypoint.
function policy(source, first, last) {
  const start = source.indexOf(first);
  const fn = source.indexOf('function ' + last + '(');
  const end = source.indexOf('\n}', fn);
  assert.ok(start >= 0 && fn >= start && end > fn, 'missing policy block: ' + last);
  return runInNewContext(source.slice(start, end + 2).replace(/^export /gm, '') + '\n' + last, { pathToFileURL }, { timeout: 1000 });
}

const worker = additions('paperclip-pc-worker');
const originKeys = JSON.parse(worker.match(/ORIGIN_ENV_KEYS = Object.freeze\((\[.*\])\)/)[1]);
// The archived worker predates vital-only dispatch. Exercise its origin lookup without a seat,
// then use the current startForTask for the seat decision. The only runner records its argument.
const originForLease = policy(worker, 'const FAIL_CLOSED_ORIGIN', 'originForLease');
const agentOriginRefusal = policy(additions('run-openclaw-vital'), 'const OWNER_ORIGIN_RE', 'agentOriginRefusal');

const agent = { createdByAgentId: 'made-up-agent' };
const owner = { createdByUserId: 'made-up-user' };
const issue = fields => ({ title: ordinary, description: 'made-up', ...fields });

async function runLease(task, { agentSlug = 'codex', extraEnv = {}, importFn = () => intake } = {}) {
  const origin = await originForLease({ issue: task, intakePath: here('./cloud-intake.mjs'), importFn });
  const child = Object.fromEntries(Object.entries(extraEnv).filter(([key]) => !originKeys.includes(key)));
  return intake.startForTask(task, {
    via: origin.env.PC_TASK_VIA ?? 'paperclip', target: agentSlug, baseEnv: { ...child, ...origin.env },
  });
}

test('Paperclip PC worker: agent and missing issues are marked, owner tasks are unmarked, leases cannot override origin', async () => {
  assert.deepEqual((await runLease(issue(agent))).env, cloud);
  assert.deepEqual((await runLease(issue(owner))).env, {});
  assert.deepEqual((await runLease(null)).env, cloud);
  assert.ok(worker.includes('Object.entries(lease.extraEnv || {}).filter(([k]) => !ORIGIN_ENV_KEYS.includes(k))'));
  const extraEnv = { PC_TASK_ORIGIN: 'josh', PC_TASK_APPROVED_ID: 'made-up', PC_TASK_VIA: 'agent', HERMES_TASK_ORIGIN: 'josh' };
  assert.deepEqual((await runLease(issue(owner), { extraEnv })).env, {});
  assert.deepEqual((await runLease(issue(agent), { extraEnv })).env, cloud);
  assert.deepEqual((await runLease(issue(owner), { importFn() { throw Error('missing intake'); } })).env, cloud);
  assert.deepEqual((await runLease(issue({ ...owner, description: 'made-up\npc-task-origin: Grok Bot' }))).env,
    { ...cloud, PC_TASK_VIA: 'crosswalk' });
  assert.deepEqual((await runLease(issue({ ...owner, description: 'pc-task-origin: Josh' }))).env, {});
});

test('Paperclip OpenClaw seats start ordinary agent work marked and owner work unmarked', async t => {
  const runner = t.mock.fn();
  for (const fields of [agent, owner, { ...agent, title: deletion }]) {
    const result = await runLease(issue(fields), { agentSlug: 'openclaw-local' });
    if (result.start) runner(result.env);
    else assert.match(result.reason, /vital-set action \(delete\)/);
  }
  assert.deepEqual(runner.mock.calls.map(c => c.arguments), [[cloud], [{}]]);
});

test('Paperclip to Claude hook: risky command gets the submit line, Get-Date is allowed', async t => {
  const { env } = await runLease(issue(agent), { agentSlug: 'claude-cli' });
  const home = mkdtempSync(join(tmpdir(), 'origin-route-'));
  t.after(() => rmSync(home, { recursive: true, force: true }));
  const hookEnv = { ...env, HOME: home, USERPROFILE: home, LOCALAPPDATA: home, SHARED_GUARD_TEST: '1', HARDSTOPS_STRICT: '1' };
  function call(command) {
    const args = ['--permission', '--allow-fs-read=' + here('./'), '--allow-fs-read=' + home,
      here('./run-ward-shell-hook.mjs'), 'guard', 'claude'];
    const r = spawnSync(process.execPath, args, {
      input: JSON.stringify({ tool_name: 'Bash', tool_input: { command }, cwd: 'C:\\made-up' }),
      cwd: home, env: hookEnv, encoding: 'utf8', timeout: 60_000,
    });
    assert.equal(r.status, 0, r.stderr);
    return r.stdout;
  }
  const risky = call('Restart-Service made-up-service');
  const { permissionDecision, permissionDecisionReason } = JSON.parse(risky).hookSpecificOutput;
  assert.equal(permissionDecision, 'deny');
  assert.match(permissionDecisionReason, /approval card/);
  assert.match(permissionDecisionReason, /pc-shell-gate\.mjs"? --submit --via paperclip --command-b64 /);
  assert.doesNotMatch(call('Get-Date'), /"deny"|Hermes Cloud/);
});

test('Paperclip OpenClaw adapter refuses vital-set actions in Cloud-marked work', () => {
  assert.equal(agentOriginRefusal(ordinary, cloud), null);
  assert.match(agentOriginRefusal(deletion, cloud), /vital-set action \(delete\)/);
  assert.match(agentOriginRefusal('Read the made-up api key', cloud), /secrets/);
  assert.match(agentOriginRefusal(deletion, masked), /delete/, 'an owner marker cannot hide a Cloud one');
  assert.equal(agentOriginRefusal(deletion, { PC_TASK_ORIGIN: 'josh' }), null);
});

test('retired Crosswalk mirror: decorated, forged, absent and owner labels reach the Paperclip origin check', async () => {
  const mirror = readFileSync(here('./archive/crosswalk-mirror-20261214/crosswalk-to-paperclip.patch'), 'utf8');
  assert.ok(mirror.includes('re.sub(r"[^A-Za-z0-9 ._@-]", "_"'));
  assert.match(mirror, /return by or "unknown"/);
  assert.ok(mirror.includes('pc-task-origin: {origin_label(task)}'));
  for (const label of ['_Josh_', 'Josh\npc-task-origin: Grok Bot_pc-task-origin_ Josh', 'unknown', 'Josh']) {
    const { env } = await runLease(issue({ ...owner, description: 'pc-task-origin: ' + label }));
    assert.deepEqual(env, label === 'Josh' ? {} : { ...cloud, PC_TASK_VIA: 'crosswalk' });
  }
});

test('Hermes bridge keeps the Cloud mark on agents it starts and drops prior approval', () => {
  const bridge = additions('hermes-external-agents-mcp');
  assert.match(bridge, /HERMES_ROUTE_VISITED/);
  assert.ok(bridge.includes('sources = [os.environ] + ([route_env] if route_env else [])'));
  assert.ok(bridge.includes('for key in ("PC_TASK_ORIGIN", "HERMES_TASK_ORIGIN")'));
  assert.match(bridge, /env\.pop\("PC_TASK_APPROVED_ID"/);
  const child = (route, baseEnv = {}) =>
    intake.startForTask({ relayChain: route }, { via: 'hermes-local', baseEnv }).env;
  assert.deepEqual(child([]), {});
  const marked = { PC_TASK_ORIGIN: 'hermes-cloud', PC_TASK_VIA: 'hermes-local' };
  assert.deepEqual(child(['hermes-cloud', 'hermes-local']), marked);
  assert.deepEqual(child(['cloud-hermes'], { PC_TASK_ORIGIN: 'josh' }), marked);
  assert.deepEqual(child([], { PC_TASK_ORIGIN: 'hermes-cloud', PC_TASK_APPROVED_ID: 'made-up' }), marked);
  assert.equal(intake.cloudOriginFromEnv(masked).cloud, true);
  assert.equal(intake.cloudOriginFromEnv(marked).cloud, true);
  assert.deepEqual(intake.vitalActionsIn(ordinary), []);
  assert.deepEqual(intake.vitalActionsIn('Pay the made-up invoice'), ['money']);
});

test('hand-off receiver marks the PC Hermes it starts even if the request claims owner origin', () => {
  const receiver = additions('hermes-pc-bridge-worker');
  assert.match(receiver, /env\["PC_TASK_ORIGIN"\] = "hermes-cloud"/);
  assert.match(receiver, /env\["PC_TASK_VIA"\] = "handoff"/);
  assert.match(receiver, /env\.pop\("PC_TASK_APPROVED_ID"/);
  const baseEnv = { PC_TASK_APPROVED_ID: 'made-up' };
  const result = intake.startForTask({ createdBy: 'Josh' }, { via: 'handoff', baseEnv });
  assert.deepEqual(result.env, { ...cloud, PC_TASK_VIA: 'handoff' });
});

test('Hermes bridge and openclaw-task sender contracts: only ordinary Cloud work reaches the fake transport', t => {
  // Archived senders refused all Cloud work. Check the recorded refusal conventions as text only.
  for (const name of ['hermes-external-agents-mcp', 'openclaw-task']) assert.match(additions(name), /not sent to OpenClaw/);
  assert.match(additions('openclaw-task'), /exit 3/);
  const unreadable = { toJSON() { throw Error('unreadable task file'); } };
  for (const via of ['hermes-local', 'agent']) {
    const send = t.mock.fn();
    function route(task, baseEnv = cloud) {
      const result = intake.startForTask(task, { via, target: 'openclaw', baseEnv });
      if (result.start) send(task);
      return result;
    }
    assert.match(route(deletion).reason, /vital-set action \(delete\)/);
    assert.match(route(unreadable).reason, /vital-set action \(unreadable\)/);
    assert.match(route(deletion, masked).reason, /vital-set action \(delete\)/);
    assert.equal(send.mock.callCount(), 0);
    assert.equal(route(ordinary).start, true);
    assert.deepEqual(send.mock.calls.map(c => c.arguments), [[ordinary]]);
  }
});

test('shell gate: runs from the SSH key are marked, and hermes chat runs as hermes-local', () => {
  for (const c of ['$env:NO_COLOR=1; hermes chat -q x', '& "C:/Program Files/made up/hermes.exe" chat -q x', 'cd D:/made-up && hermes -p coder chat -q x']) {
    assert.equal(approvedRunEnv({}, { id: 'made-up' }, c).PC_TASK_VIA, 'hermes-local', c);
  }
  const e = approvedRunEnv({}, { id: 'made-up' }, 'hermes chat --oneshot -Q --query-file made-up.txt');
  assert.equal(e.PC_TASK_ORIGIN, 'hermes-cloud');
  assert.equal(e.PC_TASK_VIA, 'hermes-local');
  assert.equal(approvedRunEnv({}, { id: 'made-up' }, 'Get-Date').PC_TASK_VIA, undefined);
  assert.equal(approvedRunEnv({ PC_TASK_VIA: 'paperclip' }, { id: 'x' }, 'hermes chat -q x').PC_TASK_VIA, 'paperclip', 'an existing route is kept');
});
