// node mcp/claude-hub-routes/test-apply-claude-hub-routes.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { main, planChanges, targetsFor, restorableNames, HUB_ROUTES, DEFAULT_HUB } from './apply-claude-hub-routes.mjs';

// Even if a stale CROSSWALK_AUTHORIZATION env var is present, retired Crosswalk is never switched.
process.env.CROSSWALK_AUTHORIZATION = 'Bearer test-placeholder-123';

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
    'outlook-local': { type: 'stdio', command: 'node.exe', args: ['launch-local-http-mcp.mjs'], env: { X: '1' } },
    'pc-monitor': { type: 'stdio', command: 'node.exe', args: ['launch-local-http-mcp.mjs', '--url', 'http://127.0.0.1:8752/mcp'] },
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
assert.ok(out.some((l) => l.includes('dry run: 3 entries')), out.join('\n'));
assert.ok(!out.some((l) => l.includes('pc-monitor')), 'pc-monitor is not a target');
assert.ok(!out.some((l) => l.includes('crosswalk')), 'retired crosswalk is neither targeted nor logged');
// Output never contains commands, args or credential references.
assert.ok(!/launch-paperclip-mcp|CROSSWALK_AUTHORIZATION/.test(out.join('\n')));

// Apply switches only target entries and keeps everything else.
out.length = 0;
assert.equal(await main([...common, '--apply', '--skip-health'], log), 0);
const after = JSON.parse(fs.readFileSync(cfg, 'utf8'));
assert.deepEqual(after.mcpServers.hermes, { type: 'http', url: `${DEFAULT_HUB}/hermes` });
// Extra fields on a switched entry (env) are dropped: the hub owns the credential now.
assert.deepEqual(after.mcpServers['outlook-local'], { type: 'http', url: `${DEFAULT_HUB}/outlook-local` });
// Not switched on review: pc-monitor (hub raises scope) and paperclip (per-run identity).
assert.deepEqual(after.mcpServers['pc-monitor'], original.mcpServers['pc-monitor']);
assert.deepEqual(after.mcpServers.paperclip, original.mcpServers.paperclip);
// Crosswalk is retired and left untouched even when CROSSWALK_AUTHORIZATION is present.
assert.deepEqual(after.mcpServers.crosswalk, original.mcpServers.crosswalk);
// The tray rejects Node's fetch (Sec-Fetch-* headers), so its stdio bridge stays.
assert.deepEqual(after.mcpServers['openclaw-tray'], original.mcpServers['openclaw-tray']);
assert.deepEqual(after.mcpServers['browser-use'], original.mcpServers['browser-use']);
assert.deepEqual(after.mcpServers['search-everywhere'], original.mcpServers['search-everywhere']);
assert.equal(after.mcpServers['clinical-rag'].url, `${DEFAULT_HUB}/clinical-rag`);
assert.ok(!fs.readdirSync(dir).some((f) => f.includes('.hubroutes-')), 'no temp file left behind');
assert.equal(after.numStartups, 7);
assert.deepEqual(after.projects, original.projects);
const backups = fs.readdirSync(bak);
assert.equal(backups.length, 1);

// Idempotent.
const targets = targetsFor(DEFAULT_HUB);
assert.equal(targets.crosswalk, undefined);
assert.ok(planChanges(after, targets).every((s) => s.action !== 'switch'));
out.length = 0;
assert.equal(await main([...common, '--apply', '--skip-health'], log), 0);
assert.ok(out.includes('nothing to change'));
assert.equal(fs.readdirSync(bak).length, 1, 'no second backup when nothing changes');

// Undo restores the original entries exactly, and keeps a pre-undo copy.
assert.equal(await main([...common, '--undo', path.join(bak, backups[0])], log), 0);
assert.deepEqual(JSON.parse(fs.readFileSync(cfg, 'utf8')), original);
assert.equal(fs.readdirSync(bak).filter((f) => f.includes('pre-undo')).length, 1);

// Absent entries are never added.
fs.writeFileSync(cfg, JSON.stringify({ mcpServers: { hermes: original.mcpServers.hermes } }));
assert.equal(await main([...common, '--apply', '--skip-health'], log), 0);
assert.deepEqual(Object.keys(JSON.parse(fs.readFileSync(cfg, 'utf8')).mcpServers), ['hermes']);
fs.writeFileSync(cfg, JSON.stringify(original));

// Retired Crosswalk stays out of targetsFor regardless of env, while --undo still restores historical backups.
assert.equal(targetsFor(DEFAULT_HUB).crosswalk, undefined);
assert.ok(restorableNames().includes('crosswalk'));
const historicalBackup = path.join(bak, 'claude.json.historical.bak');
fs.writeFileSync(historicalBackup, JSON.stringify(original));
const mutated = structuredClone(original);
mutated.mcpServers.crosswalk = { type: 'http', url: 'https://mcp.crosswalk.to' };
fs.writeFileSync(cfg, JSON.stringify(mutated));
assert.equal(await main([...common, '--undo', historicalBackup], log), 0);
assert.deepEqual(JSON.parse(fs.readFileSync(cfg, 'utf8')).mcpServers.crosswalk, original.mcpServers.crosswalk);
fs.writeFileSync(cfg, JSON.stringify(original));

// Unhealthy hub: nothing written.
assert.equal(await main([...common, '--apply', '--hub', 'http://127.0.0.1:9'], log), 2);
assert.deepEqual(JSON.parse(fs.readFileSync(cfg, 'utf8')), original);

// Bad arguments fail loudly.
await assert.rejects(main(['--config'], log), /missing value/);
await assert.rejects(main([...common, '--apply', '--undo', 'x'], log), /not both/);

assert.ok(Object.values(HUB_ROUTES).every((r) => r.startsWith('/')));
fs.rmSync(dir, { recursive: true, force: true });
console.log('ok - apply-claude-hub-routes');
