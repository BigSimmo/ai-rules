// Copilot CLI MCP coverage for the shared guard (12 Dec 2026). Made-up payloads only; nothing is sent or deleted.
// Run: node --test test-copilot-mcp-guard.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { normaliseCopilotPayload } from './shared-guard-adapter.mjs';

const ADAPTER = fileURLToPath(new URL('./shared-guard-adapter.mjs', import.meta.url));
const copilotHome = mkdtempSync(path.join(os.tmpdir(), 'copilot-home-'));
writeFileSync(path.join(copilotHome, 'mcp-config.json'), JSON.stringify({ mcpServers: { 'outlook-local': {}, 'clinical-rag': {}, 'search-everywhere': {}, outlook: {} } }));

function decide(payload) {
  const r = spawnSync(process.execPath, [ADAPTER, 'copilot'], {
    input: JSON.stringify(payload),
    encoding: 'utf8',
    env: { ...process.env, COPILOT_HOME: copilotHome, HERMES_ESTOP_PATH: path.join(copilotHome, 'no-estop') },
    timeout: 60_000,
  });
  const out = (r.stdout || '').trim();
  return out ? JSON.parse(out.split('\n').pop()) : { permissionDecision: 'allow' };
}

test('normalise: string toolArgs are parsed and server-tool names become mcp__server__tool', () => {
  const servers = ['outlook', 'outlook-local'];
  const p = normaliseCopilotPayload({ toolName: 'outlook-local-outlook_send', toolArgs: '{"to":"a@example.com"}' }, servers);
  assert.equal(p.toolName, 'mcp__outlook-local__outlook_send', 'longest server name wins');
  assert.deepEqual(p.toolArgs, { to: 'a@example.com' });
  assert.deepEqual(normaliseCopilotPayload({ toolName: 'view', toolArgs: 'not json' }, servers), { toolName: 'view', toolArgs: { _raw: 'not json' } });
  assert.equal(normaliseCopilotPayload({ toolName: 'mcp__x__y' }, servers).toolName, 'mcp__x__y');
  assert.equal(normaliseCopilotPayload({ toolName: 'clinical-rag-' }, ['clinical-rag']).toolName, 'clinical-rag-', 'no empty tool name');
});

test('a Copilot-named Outlook send is now blocked like every other host', () => {
  const d = decide({ toolName: 'outlook-local-outlook_send', toolArgs: '{"to":"a@example.com"}' });
  assert.equal(d.permissionDecision, 'deny');
});

test('a read-only Copilot MCP search is still allowed', () => {
  for (const toolName of ['search-everywhere-search_everywhere', 'clinical-rag-search_clinical_library']) {
    const d = decide({ toolName, toolArgs: '{"query":"synthetic roster"}' });
    assert.notEqual(d.permissionDecision, 'deny', toolName);
  }
});

test('shell commands in string toolArgs are now seen by the guard', () => {
  // Synthetic: the guard refuses printing a 1Password secret; before this fix the string args were invisible.
  const d = decide({ toolName: 'powershell', toolArgs: JSON.stringify({ command: 'op read op://Vault/Item/password' }) });
  assert.equal(d.permissionDecision, 'deny');
});
