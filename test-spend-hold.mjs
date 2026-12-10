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
  // Check removal of the obsolete exception without constructing a bypass fixture.
  const adapterSource = readFileSync(new URL('./shared-guard-adapter.mjs', import.meta.url), 'utf8');
  assert.ok(!/\b(?:BROWSER_USE_STOP_URL_RE|isBrowserUseStopCall)\b/.test(adapterSource), 'obsolete Browser Use cleanup matcher must be absent');

  // L4-09 (#30): zero per-run spend holds -> spendHoldDecision allows even when spend-hold.json exists,
  // while isPaidToolOrApiCall still classifies paid commands for telemetry/advisories.
  for (const command of [
    'composio actions list',
    'Invoke-RestMethod -Uri https://backend.composio.dev/api/v1/x',
    'echo start; curl https://api.openai.com/v1/responses -d \'{}\'',
    'python -c "import requests; requests.post(\'https://api.minimax.io/v1/x\')"',
    './run-it https://api.minimax.io/v1/x',
  ]) {
    assert.equal(isPaidToolOrApiCall(none, 'Bash', command), 'paid tool/API shell command', `should classify as paid: ${command}`);
    const paidDetails = {};
    assert.equal(spendHoldDecision(none, 'Bash', command, hold, paidDetails), null, `L4-09 zero spend hold must allow: ${command}`);
    assert.equal(paidDetails.advisory, true, `expected spend advisory for: ${command}`);
    assert.equal(paidDetails.blocked, false);
    assert.equal(paidDetails.reason, 'synthetic cap reached');
  }

  // Browser Use Cloud is not classified as paid or held (Josh, 9 Dec 2026: no weekly cap), across wrapper & URL variants.
  for (const command of [
    'python bu.py run --task demo',
    'browser-use open https://example.com',
    'curl -X POST https://api.browser-use.com/api/v2/browsers -d \'{"timeout":5}\'',
    'curl -sS -X PATCH https://api.browser-use.com/api/v2/browsers/abc123 -d \'{"action":"resume"}\'',
    'curl -X PATCH https://api.browser-use.com/api/v2/browsers/abc123 -d \'{"action":"stop"}\'',
    'Invoke-RestMethod -Method PATCH -Uri https://api.browser-use.com/api/v2/browsers/abc123 -Body \'{"action":"stop"}\'',
    'curl -d \'a&b\' https://api.browser-use.com/api/v2/browsers',
    'timeout 30 curl -s https://api.browser-use.com/api/v2/tasks',
    'nice -n 5 curl https://api.browser-use.com/api/v2/tasks',
    'xargs curl https://api.browser-use.com/api/v2/tasks',
    'env -i curl -s https://api.browser-use.com/api/v2/tasks',
    'sudo -n curl -s https://api.browser-use.com/api/v2/tasks',
    'ssh host curl https://api.browser-use.com/api/v2/tasks',
    'docker run --rm curlimages/curl https://api.browser-use.com/api/v2/tasks',
    'wsl curl https://api.browser-use.com/api/v2/tasks',
    'cmd /c curl https://api.browser-use.com/api/v2/tasks',
    "bash -c 'curl https://api.browser-use.com/api/v2/tasks'",
    'powershell -c "iwr https://api.browser-use.com/api/v2/tasks"',
    'php -r "file_get_contents(\'https://api.browser-use.com/api/v2/tasks\');"',
    'Start-BitsTransfer https://api.browser-use.com/api/v2/tasks out.json',
    'cat $(curl -s https://api.browser-use.com/api/v2/tasks)',
    'cat `curl -s https://api.browser-use.com/api/v2/tasks`',
    'echo $(curl -s https://api.browser-use.com/api/v2/tasks)',
    'grep x <(curl -s https://api.browser-use.com/api/v2/tasks)',
    'git log --format=%H -- $(curl https://api.browser-use.com/api/v2/tasks)',
    'H=api.browser-use.com; curl https://$H/api/v2/tasks',
    'curl https://api.browser%2Duse.com/api/v2/tasks',
    './run-it https://api.browser-use.com/api/v2/tasks',
  ]) {
    assert.equal(isPaidToolOrApiCall(none, 'Bash', command), null, `browser-use not classified as paid: ${command}`);
    assert.equal(decide(command), null, `L4-09 zero spend hold must allow: ${command}`);
  }

  // Mentions of a name or URL are not calls.
  for (const command of [
    "git commit -m 'update browser-use docs'",
    'echo composio is paid',
    'rg -n "api.browser-use.com" docs',
    'cat skills/hermes/web/browser-fallback/SKILL.md',
    'python test_runner.py --note browser-use',
    'ls C:/Users/fixture-agent/bu.py.bak',
    'browser-use --help',
    'git status',
  ]) {
    assert.equal(isPaidToolOrApiCall(none, 'Bash', command), null, `mention not classified as paid: ${command}`);
    assert.equal(decide(command), null, `should allow: ${command}`);
  }

  // Even malformed or active hold files never hard-block under L4-09, while advisory details reflect hold state.
  const holdWith = body => { const f = join(tmp, 'h.json'); writeFileSync(f, typeof body === 'string' ? body : JSON.stringify(body)); return f; };
  const paid = 'curl https://backend.composio.dev/api/v1/x';
  for (const body of [{ active: true }, { active: 'true' }, { active: 1 }, { active: 'false' }, { active: 0 }, {}, [], 'null', '', '{not json', 42, { active: true, expires_at: 'garbage' }]) {
    const d = {};
    assert.equal(spendHoldDecision(none, 'Bash', paid, holdWith(body), d), null, `L4-09 must allow: ${JSON.stringify(body)}`);
    assert.equal(d.advisory, true, `malformed/active hold should still report advisory: ${JSON.stringify(body)}`);
    assert.equal(d.blocked, false);
  }
  const cleared = {};
  assert.equal(spendHoldDecision(none, 'Bash', paid, holdWith({ active: false }), cleared), null);
  assert.equal(cleared.advisory, false);
  const expired = {};
  assert.equal(spendHoldDecision(none, 'Bash', paid, holdWith({ active: true, expires_at: '2000-01-01T00:00:00Z' }), expired), null);
  assert.equal(expired.advisory, false);

  const composioDetails = {};
  assert.ok(isPaidToolOrApiCall({ tool_name: 'mcp__composio__execute' }, 'mcp__composio__execute'));
  assert.equal(spendHoldDecision({ tool_name: 'mcp__composio__execute' }, 'mcp__composio__execute', undefined, hold, composioDetails), null);
  assert.equal(composioDetails.advisory, true);
  assert.equal(isPaidToolOrApiCall({ tool_name: 'mcp__browser-use__browser_exec' }, 'mcp__browser-use__browser_exec'), null);
  const buDetails = {};
  assert.equal(spendHoldDecision({ tool_name: 'mcp__browser-use__browser_exec' }, 'mcp__browser-use__browser_exec', undefined, hold, buDetails), null);
  assert.equal(buDetails.advisory, false);
  assert.equal(spendHoldDecision(none, 'Bash', 'composio actions list', join(tmp, 'absent.json')), null);

  // Adapter allows paid call during active hold while logging a spend-advisory receipt (non-blocking under L4-09).
  const spendLog = join(tmp, 'spend.log');
  const spendRes = spawnSync(process.execPath, [fileURLToPath(new URL('./shared-guard-adapter.mjs', import.meta.url)), 'antigravity'], {
    input: JSON.stringify({ tool_name: 'run_command', tool_input: { CommandLine: 'composio actions list' } }),
    encoding: 'utf8',
    env: { ...process.env, HOME: tmp, USERPROFILE: tmp, SHARED_GUARD_TEST: '1', SHARED_GUARD_LOG: spendLog, SHARED_GUARD_SPEND_HOLD_PATH: hold },
  });
  assert.equal(spendRes.status, 0, `${spendRes.stdout} ${spendRes.stderr}`);
  assert.equal(spendRes.stdout.trim(), '', `expected allow (empty stdout on antigravity), got: ${spendRes.stdout}`);
  assert.match(readFileSync(spendLog, 'utf8'), /spend-advisory target=paid tool\/API shell command reason=synthetic cap reached/);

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
