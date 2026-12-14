// node mcp/claude-hub-routes/test-apply-claude-hub-routes.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { main, planChanges, targetsFor, HUB_ROUTES, DEFAULT_HUB } from './apply-claude-hub-routes.mjs';

const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'hubroutes-'));
const cfg = path.join(dir, 'claude.json');
const bak = path.join(dir, 'bak');
const common = ['--config', cfg, '--backup-dir', bak];
const original = {
  numStartups: 7,
  projects: { 'C:/x': { allowedTools: [] } },
  mcpServers: {
    hermes: { type: 'stdio', command: 'python.exe', args: ['hermes-mcp-serve.py'] },
    paperclip: { type: 'stdio', command: 'node.exe', args: ['launch-paperclip-mcp.mjs', '--env-key', 'K'] },
    'outlook-local': { type: 'stdio', command: 'node.exe', args: ['launch-local-http-mcp.mjs'] },
    'clinical-rag': { type: 'stdio', command: 'python.exe', args: ['clinical_rag_mcp_shim.py'] },
    crosswalk: { type: 'stdio', command: 'node.exe', args: ['launch-static-mcp.mjs', '--env-key', 'CROSSWALK_AUTHORIZATION'] },
    'openclaw-tray': { type: 'stdio', command: 'python.exe', args: ['tray-mcp-bridge.py'] },
    'browser-use': { type: 'stdio', command: 'python.exe', args: ['bu_mcp_wrapper.py'] },
    'search-everywhere': { type: 'http', url: 'http://127.0.0.1:8746/search?client=claude-code' },
  },
};
fs.writeFileSync(cfg, JSON.stringify(original));
const out = [];
const log = (l) => out.push(l);

// Dry run writes nothing and installs nothing.
assert.equal(await main(common, log), 0);
assert.deepEqual(JSON.parse(fs.readFileSync(cfg, 'utf8')), original);
assert.ok(out.some((l) => l.includes('dry run: 5 entries')), out.join('\n'));
assert.ok(out.some((l) => l.startsWith('absent') && l.includes('pc-monitor')));
// Output never contains commands, args or credential references.
assert.ok(!/launch-paperclip-mcp|CROSSWALK_AUTHORIZATION/.test(out.join('\n')));

// Apply switches only target entries and keeps everything else.
out.length = 0;
assert.equal(await main([...common, '--apply', '--skip-health'], log), 0);
const after = JSON.parse(fs.readFileSync(cfg, 'utf8'));
assert.deepEqual(after.mcpServers.hermes, { type: 'http', url: `${DEFAULT_HUB}/hermes` });
assert.deepEqual(after.mcpServers.paperclip, { type: 'http', url: `${DEFAULT_HUB}/paperclip/claude` });
// The credential is stored only as an env reference, never a value.
assert.deepEqual(after.mcpServers.crosswalk.headers, { Authorization: '${CROSSWALK_AUTHORIZATION}' });
// The tray rejects Node's fetch (Sec-Fetch-* headers), so its stdio bridge stays.
assert.deepEqual(after.mcpServers['openclaw-tray'], original.mcpServers['openclaw-tray']);
assert.deepEqual(after.mcpServers['browser-use'], original.mcpServers['browser-use']);
assert.deepEqual(after.mcpServers['search-everywhere'], original.mcpServers['search-everywhere']);
assert.equal(after.mcpServers['pc-monitor'], undefined, 'absent entries are not added');
assert.equal(after.numStartups, 7);
assert.deepEqual(after.projects, original.projects);
const backups = fs.readdirSync(bak);
assert.equal(backups.length, 1);

// Idempotent.
const targets = targetsFor(DEFAULT_HUB);
assert.ok(planChanges(after, targets).every((s) => s.action !== 'switch'));
out.length = 0;
assert.equal(await main([...common, '--apply', '--skip-health'], log), 0);
assert.ok(out.includes('nothing to change'));
assert.equal(fs.readdirSync(bak).length, 1, 'no second backup when nothing changes');

// Undo restores the original entries exactly.
assert.equal(await main([...common, '--undo', path.join(bak, backups[0])], log), 0);
assert.deepEqual(JSON.parse(fs.readFileSync(cfg, 'utf8')), original);

// Unhealthy hub: nothing written.
assert.equal(await main([...common, '--apply', '--hub', 'http://127.0.0.1:9'], log), 2);
assert.deepEqual(JSON.parse(fs.readFileSync(cfg, 'utf8')), original);

// Bad arguments fail loudly.
await assert.rejects(main(['--config'], log), /missing value/);
await assert.rejects(main([...common, '--apply', '--undo', 'x'], log), /not both/);

assert.ok(Object.values(HUB_ROUTES).every((r) => r.startsWith('/')));
fs.rmSync(dir, { recursive: true, force: true });
console.log('ok - apply-claude-hub-routes');
