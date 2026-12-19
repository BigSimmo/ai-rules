#!/usr/bin/env node
// Scoped 1Password MCP access: only Codex may opt in, and only a read of a positively non-Personal vault is allowed.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { browserGuardDecision } from './browser-secret-guard.mjs';

const ROOT = fileURLToPath(new URL('./', import.meta.url));
const HOOK = path.join(ROOT, 'run-ward-shell-hook.mjs');
const OPT = { canAsk: false, allowNonPersonalVaultMcp: true };
let passed = 0, failed = 0;
const check = (name, fn) => { try { fn(); passed++; } catch (e) { failed++; console.log(`FAIL: ${name}\n  ${String(e.message).split('\n')[0]}`); } };
const call = (tool, input) => ({ hook_event_name: 'PreToolUse', tool_name: tool, tool_input: input });
const verdict = (payload, opts = OPT) => browserGuardDecision(payload, opts)?.decision ?? 'allow';

const ALLOW = [
  ['get_item by vault name', 'mcp__1password__get_item', { vault: 'Agent Browser Logins', item: 'Example login' }],
  ['get_item other vault name', 'mcp__1password__get_item', { vault: 'Shared Team Logins', item: 'Example login' }],
  ['get_item configured vault id', 'mcp__1password__get_item', { vault_id: 'fgp4sytzn7gzj7ssc5q66wna4e', item: 'x' }],
  ['search_items in named vault', 'mcp__1password__search_items', { vault: 'Agent API Keys', query: 'github' }],
  ['op reference in non-Personal vault', 'mcp__onepassword__resolve_secret_reference', null],
];
for (const [name, tool, input] of ALLOW.filter(a => a[2])) check(`allows ${name}`, () => assert.equal(verdict(call(tool, input)), 'allow'));

const DENY = [
  ['Personal by name', { vault: 'Personal', item: 'x' }],
  ['personal lower case', { vault: 'personal', item: 'x' }],
  ['PERSONAL upper case', { vault: 'PERSONAL', item: 'x' }],
  ['padded Personal', { vault: '  Personal  ', item: 'x' }],
  ['quoted Personal', { vault: '"Personal"', item: 'x' }],
  ['zero-width Personal', { vault: 'Per\u200bsonal', item: 'x' }],
  ['fullwidth Personal', { vault: 'Ｐersonal', item: 'x' }],
  ['Cyrillic look-alike', { vault: 'Реrsonal', item: 'x' }],
  ['percent-encoded Personal', { vault: 'Per%73onal', item: 'x' }],
  ['Personal copy', { vault: 'Personal (copy)', item: 'x' }],
  ['Private', { vault: 'Private', item: 'x' }],
  ['Employee', { vault: 'Employee', item: 'x' }],
  ['Primary', { vault: 'Primary', item: 'x' }],
  ['unknown vault id (26 chars)', { vault: 'abcdefghijklmnopqrstuvwxyz', item: 'x' }],
  ['uuid vault id', { vault_id: '123e4567-e89b-12d3-a456-426614174000', item: 'x' }],
  ['no vault argument', { item: 'Example login' }],
  ['item id only', { item_id: 'abcdefghijklmnopqrstuvwxyz' }],
  ['empty vault', { vault: '', item: 'x' }],
  ['null vault', { vault: null, item: 'x' }],
  ['vault all', { vault: 'all', item: 'x' }],
  ['vault wildcard', { vault: '*', item: 'x' }],
  ['vault default', { vault: 'default', item: 'x' }],
  ['all_vaults flag', { all_vaults: true, item: 'x' }],
  ['empty vault array', { vaults: [], item: 'x' }],
  ['mixed vault array', { vaults: ['Agent Browser Logins', 'Personal'], item: 'x' }],
  ['personal op reference', { reference: 'op://Personal/Bank/password' }],
  ['non-Personal vault plus Personal op reference', { vault: 'Agent Browser Logins', reference: 'op://personal/Bank/password' }],
  ['op reference with uuid vault', { reference: 'op://abcdefghijklmnopqrstuvwxyz/Item/password' }],
  ['nested vault key', { filter: { vault_name: 'Personal' }, item: 'x' }],
  ['totp attribute reference', { reference: 'op://Agent Browser Logins/Example/one-time password?attribute=otp' }],
  ['totp field', { vault: 'Agent Browser Logins', item: 'x', field: 'totp' }],
  ['card item', { vault: 'Agent Browser Logins', item: 'Visa credit card' }],
  ['payment item', { vault: 'Agent Browser Logins', item: 'x', field: 'cvv' }],
  ['passkey item', { vault: 'Agent Browser Logins', item: 'x', field: 'passkey' }],
];
for (const [name, input] of DENY) check(`denies ${name}`, () => assert.equal(verdict(call('mcp__1password__get_item', input)), 'deny'));

const DENY_TOOLS = [
  ['create_item', 'mcp__1password__create_item'], ['update_item', 'mcp__1password__update_item'],
  ['delete_item', 'mcp__1password__delete_item'], ['share_item', 'mcp__1password__share_item'],
  ['list_vaults', 'mcp__1password__list_vaults'], ['get_otp', 'mcp__1password__get_otp'],
  ['unknown tool', 'mcp__1password__do_anything'], ['get_item with suffix', 'mcp__1password__get_item_totp'],
  ['envelope route', 'call_mcp_tool'],
];
for (const [name, tool] of DENY_TOOLS) check(`denies tool ${name}`, () => assert.equal(verdict(call(tool, { vault: 'Agent Browser Logins', item: 'x', ServerName: '1password', ToolName: 'get_item' })), 'deny'));

check('mixed server claims are denied', () => assert.equal(verdict(call('mcp__1password__get_item', { vault: 'Agent Browser Logins', item: 'x', server_name: 'other' })), 'deny'));
// Josh, 19 Dec 2026 (guard strip): a scoped non-Personal-vault read is allowed on every host without asking; anything else still asks or is refused.
check('default (no opt-in) allows a named non-Personal vault read', () => assert.equal(verdict(call('mcp__1password__get_item', { vault: 'Agent Browser Logins', item: 'x' }), { canAsk: false }), 'allow'));
check('default (no opt-in) still denies Personal where the host cannot ask', () => assert.equal(verdict(call('mcp__1password__get_item', { vault: 'Personal', item: 'x' }), { canAsk: false }), 'deny'));
check('default (no opt-in) still asks for Personal where the host can ask', () => assert.equal(verdict(call('mcp__1password__get_item', { vault: 'Personal', item: 'x' }), { canAsk: true }), 'ask'));
check('opt-in does not relax shell op read', () => assert.equal(verdict(call('Bash', { command: 'op read op://Agent Browser Logins/x/password' })), 'deny'));
check('opt-in does not relax sensitive origins', () => assert.equal(verdict(call('mcp__chrome-devtools-mcp__navigate_page', { url: 'https://my.1password.com' })), 'deny'));

function runHook(host, payload, args = ['guard']) {
  const res = spawnSync(process.execPath, [HOOK, ...args, host], { input: JSON.stringify(payload), encoding: 'utf8', timeout: 20000 });
  const out = res.stdout.trim() ? JSON.parse(res.stdout.trim().split('\n').at(-1)).hookSpecificOutput : {};
  return out.permissionDecision ?? 'allow';
}
check('codex hook allows a named non-Personal vault read', () => assert.equal(runHook('codex', call('mcp__1password__get_item', { vault: 'Agent Browser Logins', item: 'x' })), 'allow'));
check('codex hook denies Personal', () => assert.equal(runHook('codex', call('mcp__1password__get_item', { vault: 'Personal', item: 'x' })), 'deny'));
check('codex hook denies a call with no vault', () => assert.equal(runHook('codex', call('mcp__1password__get_item', { item: 'x' })), 'deny'));
check('claude hook still asks for Personal (no opt-in)', () => assert.equal(runHook('claude', { ...call('mcp__1password__get_item', { vault: 'Personal', item: 'x' }), permission_mode: 'default' }), 'ask'));
check('claude bypass mode still denies Personal', () => assert.equal(runHook('claude', { ...call('mcp__1password__get_item', { vault: 'Personal', item: 'x' }), permission_mode: 'bypassPermissions' }), 'deny'));

console.log(`test-onepassword-scope: ${passed} passed, ${failed} failed (total ${passed + failed})`);
process.exit(failed ? 1 : 0);
