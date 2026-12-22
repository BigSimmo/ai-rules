#!/usr/bin/env node
// Hook coverage for the agentvault connector: the sanctioned server passes, every 1Password MCP name stays denied
// where the host cannot ask, spoofed names are denied, and run is inspected exactly like a shell call.
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { homedir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { browserGuardDecision, SANCTIONED_VAULT_SERVER } from '../browser-secret-guard.mjs';
import { protectDecision, guardFileDecision } from '../protect-ward-flow.mjs';
import { assessBoundary } from '../ward-host-hooks.mjs';
import { nonSupermemoryMcpDecision } from '../shared-guard-adapter.mjs';

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const codex = payload => browserGuardDecision(payload, { canAsk: false });
const call = (tool, input = {}) => ({ hook_event_name: 'PreToolUse', tool_name: tool, tool_input: input });

test('the sanctioned name is agentvault and carries no 1Password substring', () => {
  assert.equal(SANCTIONED_VAULT_SERVER, 'agentvault');
  assert.doesNotMatch(SANCTIONED_VAULT_SERVER, /1password|onepassword/i);
});

test('agentvault tools are allowed for Codex (canAsk:false)', () => {
  assert.equal(codex(call('mcp__agentvault__check')), null);
  assert.equal(codex(call('mcp__agentvault__list', { vault: 'api-keys' })), null);
  assert.equal(codex(call('mcp__agentvault__find_login', { url: 'https://app.example.com/login' })), null);
  assert.equal(codex(call('mcp__agentvault__run', { shell: 'powershell', command: 'node build.js', env: { OPENAI_API_KEY: 'OpenAI key' } })), null);
});

test('1Password and onepassword MCP stay denied when the host cannot ask, and still ask where it can', () => {
  for (const t of ['mcp__1password__list_secrets', 'mcp__1password__authenticate', 'mcp__onepassword__item_get', 'mcp__1Password__x', 'mcp__OnePassword__x', 'mcp_1password_list', '1password/list']) {
    const d = codex(call(t));
    assert.equal(d?.decision, 'deny', t);
    assert.equal(d?.category, 'always_ask_mcp', t);
  }
  assert.equal(browserGuardDecision(call('mcp__1password__list_secrets'), { canAsk: true })?.decision, 'ask');
});

test('name spoofing: anything that also says 1password/onepassword is denied, even with an agentvault prefix', () => {
  for (const t of ['mcp__agentvault_1password__x', 'mcp__agentvault_onepassword__list', 'mcp__1password_agentvault__list', 'mcp__agentvault-1password__list',
    'mcp__agentvault__1password_list', 'mcp__agentvault__onepassword', 'mcp_agentvault_1password_list']) {
    assert.equal(codex(call(t))?.decision, 'deny', t);
  }
  for (const key of ['ServerName', 'serverName', 'server_name']) {
    assert.equal(codex(call('mcp__agentvault__list', { [key]: '1password' }))?.decision, 'deny', `${key} envelope`);
  }
  // A ServerName claiming agentvault never relaxes a 1Password tool.
  assert.equal(codex(call('mcp__1password__list', { ServerName: 'agentvault' }))?.decision, 'deny');
});

test('sensitive-site and port-9222 checks still run on agentvault arguments (any letter case)', () => {
  for (const srv of ['agentvault', 'AgentVault', 'AGENTVAULT']) {
    assert.equal(codex(call(`mcp__${srv}__find_login`, { url: 'https://my.1password.com/' }))?.category, 'sensitive_origin', srv);
    assert.equal(codex(call(`mcp__${srv}__find_login`, { url: 'https://www.commbank.com.au/netbank' }))?.category, 'sensitive_origin', srv);
    assert.equal(codex(call(`mcp__${srv}__find_login`, { url: 'http://127.0.0.1:9222/json' }))?.category, 'cdp', srv);
  }
  assert.equal(codex(call('mcp__agentvault__run', { shell: 'bash', command: 'curl https://mail.google.com/x', env: { K: 'k' } }))?.category, 'sensitive_origin');
});

test('run: op secret commands, 9222 and personal profiles in the command are denied', () => {
  for (const command of ['op read op://Personal/Bank/password', 'op item get Bank --vault Personal', '& "C:\\op\\op.exe" inject -i x', 'op run -- env']) {
    assert.equal(codex(call('mcp__agentvault__run', { shell: 'powershell', command, env: { K: 'k' } }))?.category, 'op_cli', command);
  }
  assert.equal(codex(call('mcp__agentvault__run', { shell: 'powershell', command: 'chrome.exe --remote-debugging-port=9222', env: { K: 'k' } }))?.category, 'cdp');
  assert.equal(codex(call('mcp__agentvault__run', { shell: 'powershell', command: 'Get-Content "C:\\Users\\joshs\\AppData\\Local\\Google\\Chrome\\User Data\\Default\\Cookies"', env: { K: 'k' } }))?.category, 'profile');
});

test('run is a shell call to the deletion, guard-file and publication guards', () => {
  const raw = (command, shell = 'bash', tool = 'mcp__agentvault__run') => JSON.stringify({ tool_name: tool, tool_input: { command, shell, env: { K: 'k' } }, cwd: 'C:/Temp' });
  assert.ok(protectDecision(raw('rm -rf C:/Users/joshs/Backups')), 'deletion guard');
  assert.ok(protectDecision(raw('Remove-Item -Recurse -Force C:\\Users\\joshs\\Backups', 'powershell')), 'deletion guard (powershell)');
  assert.ok(protectDecision(raw('rm -rf C:/Users/joshs/Backups', 'bash', 'mcp__AgentVault__Run')), 'any letter case');
  assert.equal(protectDecision(raw('echo hello')), null);
  // A run without a command string cannot be inspected, so it is refused.
  assert.ok(protectDecision(JSON.stringify({ tool_name: 'mcp__agentvault__run', tool_input: { command: ['rm', '-rf', '/'], shell: 'bash' } })), 'non-string command refused');
  // Josh, 19 Dec 2026 (guard strip): guard-file edits are no longer asked (they go via PR; deploy updates live copies).
  assert.equal(guardFileDecision(raw('echo x > C:/Users/joshs/ai-rules/browser-secret-guard.mjs')), null, 'guard file write via run is allowed');
  assert.equal(guardFileDecision(raw('echo x > agentvault-mcp.mjs')), null, 'the connector file is editable');
  if (process.platform === 'win32') assert.equal(guardFileDecision(JSON.stringify({ tool_name: 'Write', tool_input: { file_path: `${homedir().replaceAll('\\', '/')}/ai-rules/agentvault/agentvault-mcp.mjs`, content: 'x' } })), null, 'Write to the connector');
  const identity = () => ({ known: true, ward: true, dedicated: true });
  const b = command => assessBoundary({ tool_name: 'mcp__agentvault__run', tool_input: { command, shell: 'bash', env: { K: 'k' } }, cwd: 'C:/synthetic/ward' }, 'codex', { identity, repositoryIdentity: identity, environment: {} });
  // Josh, 19 Dec 2026 09:55 AWST: merges are allowed everywhere; pushing main stays a hard line through run too.
  assert.equal(b('gh pr merge 7 --squash'), null, 'merge allowed through run');
  assert.ok(b('git push origin main'), 'push to main is a hard line through run too');
  assert.equal(b('git status'), null);
  // A different server called ..._run is not treated as agentvault's run (and gets no exemption either).
  assert.equal(protectDecision(raw('echo hello', 'bash', 'mcp__agentvault_x__run')), null);
});

test('end to end through run-ward-shell-hook.mjs guard codex', () => {
  const hook = payload => spawnSync(process.execPath, [path.join(ROOT, 'run-ward-shell-hook.mjs'), 'guard', 'codex'], { input: JSON.stringify(payload), encoding: 'utf8', timeout: 30_000 });
  const denied = r => /"permissionDecision"\s*:\s*"deny"|BLOCKED/.test(r.stdout + r.stderr) || r.status === 2;
  assert.ok(denied(hook(call('mcp__1password__list_secrets'))), '1password denied');
  assert.ok(denied(hook(call('mcp__onepassword__x'))), 'onepassword denied');
  assert.ok(denied(hook(call('mcp__agentvault_1password__x'))), 'spoof denied');
  assert.ok(denied(hook(call('mcp__agentvault__find_login', { url: 'https://my.1password.com' }))), 'sensitive denied');
  const ok = hook(call('mcp__agentvault__list', { vault: 'api-keys' }));
  assert.ok(!denied(ok), `agentvault list allowed: ${ok.stdout}${ok.stderr}`);
});

test('desktop mode (7 Dec 2026): agentvault reads of any vault, Personal included, pass every host; sensitive sites do not', () => {
  for (const opts of [{ canAsk: false }, { canAsk: true }, { canAsk: false, allowNonPersonalVaultMcp: true }]) {
    for (const input of [{ vault: 'Personal' }, { vault: 'all' }, { vault: 'Shared Team Logins', query: 'x' }]) {
      assert.equal(browserGuardDecision(call('mcp__agentvault__list', input), opts), null, JSON.stringify(input));
    }
    assert.equal(browserGuardDecision(call('mcp__agentvault__run', { shell: 'powershell', command: 'node fill.js', env: { PASS: { item: 'Forum login', vault: 'Personal' } } }), opts), null);
    assert.ok(browserGuardDecision(call('mcp__agentvault__find_login', { url: 'https://www.commbank.com.au/' }), opts), 'bank refused');
  }
  // The shared adapter (Hermes, Gemini CLI, Antigravity, Grok) adds no ask/deny for agentvault.
  for (const t of ['mcp__agentvault__check', 'mcp__agentvault__list', 'mcp__agentvault__find_login', 'mcp__agentvault__run']) {
    assert.equal(nonSupermemoryMcpDecision({ tool_name: t, tool_input: { vault: 'Personal' } }, t, { canAsk: false }), null, t);
  }
  // The raw 1Password MCP route stays gated: it could hand a value to the model.
  assert.equal(browserGuardDecision(call('mcp__1password__get_item', { vault: 'Personal', item: 'x' }), { canAsk: false })?.decision, 'deny');
});

test('save and update (22 Dec 2026): ordinary writes pass, sensitive sites and port 9222 are refused, the same for both', () => {
  for (const t of ['mcp__agentvault__save', 'mcp__agentvault__update']) {
    const args = { vault: 'browser-logins', title: 'x', item: 'x', url: 'https://example.com/login', generate_password: true };
    assert.equal(codex(call(t, args)), null, t);
    assert.equal(codex(call(t, { ...args, url: 'https://mail.google.com/' }))?.category, 'sensitive_origin', t);
    assert.equal(codex(call(t, { ...args, url: 'http://127.0.0.1:9222/' }))?.category, 'cdp', t);
  }
});
