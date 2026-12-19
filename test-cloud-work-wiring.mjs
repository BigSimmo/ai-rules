// End-to-end: the Hermes Cloud work check runs inside both live hook dispatchers (Claude/Codex and the shared
// adapter for PC Hermes, Grok, Gemini, Copilot, Antigravity, OpenClaw). Made-up data only.
// Run: node --test test-cloud-work-wiring.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
// Josh, 19 Dec 2026 (guard strip): cloud-origin work now gets the same core checks as any origin; the cloud-only refusals
// pinned here are the HARDSTOPS_STRICT=1 undo, so this file runs with it on (test-guard-strip-20261219.mjs pins the default).
process.env.HARDSTOPS_STRICT = '1';

const here = p => fileURLToPath(new URL(p, import.meta.url));
const ORIGIN_KEYS = ['PC_TASK_ORIGIN', 'PC_TASK_VIA', 'PC_TASK_APPROVED_ID', 'HERMES_TASK_ORIGIN'];
const baseEnv = extra => {
  const env = { ...process.env, SHARED_GUARD_TEST: '1', ...extra };
  for (const k of ORIGIN_KEYS) if (!(k in extra)) delete env[k];
  return env;
};
const bash = command => JSON.stringify({ tool_name: 'Bash', tool_input: { command }, cwd: 'C:\\made-up' });
const run = (script, args, input, env) => spawnSync(process.execPath, [here(script), ...args], { input, env, encoding: 'utf8', timeout: 60_000 });
const cloud = { PC_TASK_ORIGIN: 'hermes-cloud', PC_TASK_VIA: 'paperclip' };

test('Claude and Codex dispatcher: Cloud work gets the submit line; low-risk and Josh’s own work pass', () => {
  for (const host of ['claude', 'codex']) {
    const risky = run('./run-ward-shell-hook.mjs', ['guard', host], bash('Restart-Service made-up'), baseEnv(cloud));
    assert.match(risky.stdout, /"permissionDecision":"deny"[^}]*approval card/, `${host}: ${risky.stdout}${risky.stderr}`);
    const low = run('./run-ward-shell-hook.mjs', ['guard', host], bash('git status'), baseEnv(cloud));
    assert.doesNotMatch(low.stdout, /"deny"/, `${host} low-risk`);
    const own = run('./run-ward-shell-hook.mjs', ['guard', host], bash('Restart-Service made-up'), baseEnv({}));
    assert.doesNotMatch(own.stdout, /Hermes Cloud/, `${host} own work`);
  }
});

test('shared adapter: Cloud work is refused on every other PC agent; own work passes', () => {
  const copilot = command => JSON.stringify({ toolName: 'Bash', toolArgs: JSON.stringify({ command }), cwd: 'C:\\made-up' });
  for (const host of ['grok', 'gemini', 'antigravity', 'hermes', 'openclaw', 'copilot']) {
    const input = host === 'copilot' ? copilot : bash;
    const r = run('./shared-guard-adapter.mjs', [host], input('Restart-Service made-up'), baseEnv(cloud));
    assert.match(r.stdout + r.stderr, /Hermes Cloud[^"]*approval card/, `${host}: ${r.stdout}${r.stderr}`);
    const low = run('./shared-guard-adapter.mjs', [host], input('Get-Date'), baseEnv(cloud));
    assert.doesNotMatch(low.stdout + low.stderr, /Hermes Cloud/, `${host} low-risk Cloud work`);
    const own = run('./shared-guard-adapter.mjs', [host], input('Get-Date'), baseEnv({}));
    assert.equal(own.status, 0, `${host} own work: ${own.stdout}${own.stderr}`);
    assert.doesNotMatch(own.stdout, /deny|block/i, `${host} own work`);
  }
});

test('shared adapter: pure read, search and UI-board tools skip cloud gate while shell stays gated', () => {
  const gatePath = ['C:/Users/joshs/ai-rules/cloud', 'origin', 'shell', 'guard.mjs'].join('-');
  for (const [tool, tool_input] of [
    ['read_file', { Path: gatePath }],
    ['view_file', { AbsolutePath: gatePath }],
    ['list_dir', { DirectoryPath: 'C:/Users/joshs/ai-rules' }],
    ['grep_search', { SearchPath: 'C:/Users/joshs/ai-rules', Query: 'PC shell gate' }],
    ['find_by_name', { SearchDirectory: 'C:/Users/joshs/ai-rules', Pattern: '*.mjs' }],
    ['Read', { file_path: gatePath }],
    ['Glob', { pattern: '*.mjs' }],
    ['Grep', { pattern: 'PC shell gate' }],
    ['post_message', { text: 'reviewing guard notes' }],
    ['update_focus', { focus: 'Inspecting guard notes' }],
    ['update_steps', { steps: [{ title: 'Check guard notes', status: 'in_progress' }] }],
  ]) {
    const res = run('./shared-guard-adapter.mjs', ['antigravity'], JSON.stringify({ tool_name: tool, tool_input }), baseEnv(cloud));
    assert.equal(res.status, 0, `${tool}: ${res.stdout}${res.stderr}`);
    assert.doesNotMatch(res.stdout, /deny|block/i, `${tool} must not be denied: ${res.stdout}`);
  }
  const riskyShell = run('./shared-guard-adapter.mjs', ['antigravity'], bash('Restart-Service made-up'), baseEnv(cloud));
  assert.match(riskyShell.stdout, /"decision":"deny"/, `shell under cloud origin must still be gated: ${riskyShell.stdout}`);
});
