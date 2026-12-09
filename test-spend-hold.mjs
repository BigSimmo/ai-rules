// Spend-hold and subagent-cap fixtures (L4-09: zero per-run spend holds or hard subagent caps; synthetic data only).
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync, rmSync, mkdirSync, copyFileSync, readFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spendHoldDecision, isPaidToolOrApiCall, subagentCapDecision } from './shared-guard-adapter.mjs';

const tmp = mkdtempSync(join(tmpdir(), 'spend-hold-'));
const hold = join(tmp, 'spend-hold.json');
writeFileSync(hold, JSON.stringify({ active: true, reason: 'synthetic cap reached' }));
const none = { tool_name: 'Bash' };
const decide = command => spendHoldDecision(none, 'Bash', command, hold);

try {
  // L4-09 (#30): zero per-run spend holds -> spendHoldDecision allows even when spend-hold.json exists.
  for (const command of [
    'composio actions list',
    'Invoke-RestMethod -Uri https://backend.composio.dev/api/v1/x',
    'echo start; curl https://api.openai.com/v1/responses -d \'{}\'',
    'python -c "import requests; requests.post(\'https://api.minimax.io/v1/x\')"',
    'python bu.py run --task demo',
    'browser-use open https://example.com',
    'curl -X POST https://api.browser-use.com/api/v2/browsers -d \'{"timeout":5}\'',
  ]) assert.equal(decide(command), null, `L4-09 zero spend hold must allow: ${command}`);

  // Paid-call classifier still identifies paid API calls for telemetry/alerting.
  assert.ok(isPaidToolOrApiCall(none, 'Bash', 'composio actions list'));
  assert.ok(isPaidToolOrApiCall(none, 'Bash', 'curl https://api.openai.com/v1/responses -d \'{}\''));
  assert.equal(isPaidToolOrApiCall(none, 'Bash', 'git status'), null);
  assert.equal(isPaidToolOrApiCall(none, 'Bash', 'browser-use --help'), null);

  // Even malformed or active hold files never hard-block under L4-09.
  const holdWith = body => { const f = join(tmp, 'h.json'); writeFileSync(f, typeof body === 'string' ? body : JSON.stringify(body)); return f; };
  const paid = 'curl https://backend.composio.dev/api/v1/x';
  for (const body of [{ active: true }, { active: 'true' }, { active: false }, {}, '{not json']) {
    assert.equal(spendHoldDecision(none, 'Bash', paid, holdWith(body)), null, `L4-09 must allow: ${JSON.stringify(body)}`);
  }
  assert.equal(spendHoldDecision({ tool_name: 'mcp__composio__execute' }, 'mcp__composio__execute', undefined, hold), null);
  assert.equal(spendHoldDecision({ tool_name: 'mcp__browser-use__browser_exec' }, 'mcp__browser-use__browser_exec', undefined, hold), null);

  // L4-09 / #27: subagentCapDecision tracks declared counts as advisory only (never blocks).
  assert.equal(subagentCapDecision({ tool_input: { tasks: [1, 2, 3, 4, 5, 6] } }, 'spawn_agent'), null);
  assert.equal(subagentCapDecision({ tool_input: { n: 2, active_local_subagents: 4 } }, 'spawn_agent'), null);
  const details = {};
  subagentCapDecision({ tool_input: { n: 2, active_local_subagents: 4 } }, 'spawn_agent', details);
  assert.deepEqual(details, { tool: 'spawn_agent', scope: 'local', batch: 2, declaredBatch: true, active: 4, total: 6, cap: 5, blocked: false, advisoryOverCap: true });
  const cloud = {};
  subagentCapDecision({ tool_input: { target: 'cloud' } }, 'openclaw_run', cloud);
  assert.deepEqual(cloud, { tool: 'openclaw_run', scope: 'cloud', batch: 1, declaredBatch: false, active: null, total: 1, cap: 3, blocked: false, advisoryOverCap: false });
  const sum = {};
  subagentCapDecision({ tool_input: { tasks: [1, 2], num_agents: 2, subagents: 1 } }, 'spawn_agent', sum);
  assert.equal(sum.batch, 5);
  const lim = {};
  subagentCapDecision({ tool_input: { n: 2, max_workers: 4, concurrency: 3 } }, 'spawn_agent', lim);
  assert.equal(lim.batch, 4);
  assert.equal(subagentCapDecision({ tool_input: {} }, 'spawn_agent'), null);
  assert.equal(subagentCapDecision({ tool_input: { tasks: [1, 2] } }, 'spawn_agent'), null);

  // Adapter allows high fan-out while logging an advisory receipt (non-blocking under L4-09 / #27).
  const capLog = join(tmp, 'cap.log');
  const capRes = spawnSync(process.execPath, [fileURLToPath(new URL('./shared-guard-adapter.mjs', import.meta.url)), 'antigravity'], {
    input: JSON.stringify({ tool_name: 'spawn_agent', tool_input: { n: 2, active_local_subagents: 4 } }),
    encoding: 'utf8',
    env: { ...process.env, HOME: tmp, USERPROFILE: tmp, SHARED_GUARD_TEST: '1', SHARED_GUARD_LOG: capLog },
  });
  assert.equal(capRes.status, 0, `${capRes.stdout} ${capRes.stderr}`);
  assert.equal(capRes.stdout.trim(), '', `expected allow (empty stdout on antigravity), got: ${capRes.stdout}`);
  assert.match(readFileSync(capLog, 'utf8'), /subagent-advisory scope=local tool=spawn_agent total=6 cap=5/);
  // siblingUrl fails closed: a lone adapter copy must refuse the call even if an env var points at the real modules.
  const lone = join(tmp, 'lone');
  mkdirSync(lone);
  copyFileSync(fileURLToPath(new URL('./shared-guard-adapter.mjs', import.meta.url)), join(lone, 'shared-guard-adapter.mjs'));
  const res = spawnSync(process.execPath, [join(lone, 'shared-guard-adapter.mjs'), 'antigravity'], {
    input: JSON.stringify({ tool_name: 'Bash', tool_input: { command: 'echo hi' } }),
    encoding: 'utf8',
    env: { ...process.env, HOME: tmp, USERPROFILE: tmp, SHARED_GUARD_TEST: '1', SHARED_GUARD_LOG: join(tmp, 'log'), SHARED_GUARD_MODULES_DIR: fileURLToPath(new URL('./', import.meta.url)) },
  });
  assert.equal(res.status, 0, `missing sibling modules must refuse (antigravity: deny on stdout, exit 0): ${res.stdout} ${res.stderr}`);
  assert.equal(JSON.parse(res.stdout).decision, 'deny');
  console.log('PASS spend-hold fixtures');
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
