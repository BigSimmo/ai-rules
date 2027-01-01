// Tests for search_everywhere (mcp/SEARCH-EVERYWHERE.md, "Tests before switch-on"). Made-up data only.
// Run: node --test mcp/search-everywhere/test-search-everywhere.mjs
import test, { beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync, mkdirSync, existsSync, rmSync } from 'node:fs';
import { setTimeout as delay } from 'node:timers/promises';
import os from 'node:os';
import path from 'node:path';
import { EXCLUSIONS, runSearch, redactSecrets, isExcludedPath, extractRecords, clearSearchCache, isExplicitlyCleanPhiFlags, isCloudSafeClinicalRagRecord, paperclipIssueKey } from './core.mjs';
import { makeHandler, SUPPORTED_PROTOCOL_VERSIONS } from './mcp-handler.mjs';
import { classifyStore, findDohOneDrive, findFileNames, makeLocalAdapters, runFileDefault, storeNames, SUPERMEMORY_SPACES, DEFAULT_PATHS } from './local-adapters.mjs';
import { makeNameIndex, walkNames } from './name-index.mjs';
import { readFileSync } from 'node:fs';

// No test may build a real index in this machine's own folders: adapters get an index that reports 'not built yet'.
const noIndex = () => ({ search: async () => null });

// Made-up identifiers in the pattern shape the store/send filter catches (UMRN next to a likely name).
const FAKE_PATIENT = 'Review for Jane Testpatient UMRN A1234567 tomorrow';
const noEstop = () => false;
beforeEach(() => clearSearchCache());

function capture() { const lines = []; return { lines, audit: l => lines.push(l) }; }

// Josh, 1 Jan 2027: hide, don't block.
test('1. a made-up UMRN is hidden in cloud results and the record is kept', async () => {
  const { lines, audit } = capture();
  const out = await runSearch({ query: 'review' }, {
    door: 'cloud', estop: noEstop, audit,
    adapters: { notes: async () => [{ title: 'Ward note', snippet: FAKE_PATIENT }, { title: 'Review checklist', snippet: 'Generic review steps' }] },
  });
  assert.equal(out.dropped.patient, 0);
  assert.deepEqual(out.results.map(r => r.title).sort(), ['Review checklist', 'Ward note']);
  assert.equal(out.results.find(r => r.title === 'Ward note').snippet, 'Review for Jane Testpatient UMRN [patient number hidden] tomorrow');
  assert.ok(!JSON.stringify(out).includes('A1234567'));
  assert.ok(!JSON.stringify(lines).includes('review'), 'audit line holds no query text');
  assert.ok(!JSON.stringify(lines).includes('Review checklist'), 'audit line holds no results');
});

test('1b. on the local door the same record is masked, not returned raw', async () => {
  const out = await runSearch({ query: 'review' }, { door: 'local', estop: noEstop, adapters: { notes: async () => [{ title: 'Ward note', snippet: FAKE_PATIENT }] } });
  assert.equal(out.results.length, 1);
  assert.ok(!out.results[0].snippet.includes('A1234567'));
  // Josh's rule: labelled patient numbers stay hidden. The filter masks the identifier in place.
  assert.ok(out.results[0].snippet.includes('[patient number hidden]'));
});

test('1c. a name in the title and an identifier in the snippet are judged together (made-up data)', async () => {
  const items = [{ title: 'Patient: Jane Testperson', snippet: 'A1234567' }];
  const local = await runSearch({ query: 'patient' }, { door: 'local', estop: noEstop, adapters: { notes: async () => items } });
  assert.equal(local.results.length, 1);
  assert.ok(!/Testperson|A1234567/.test(`${local.results[0].title} ${local.results[0].snippet}`));
  const cloud = await runSearch({ query: 'patient' }, { door: 'cloud', estop: noEstop, adapters: { notes: async () => items } });
  assert.equal(cloud.results.length, 0);
  assert.equal(cloud.dropped.patient, 1);
});

test('1d. patient details in a link or path, encoded or not, never come back (made-up data)', async () => {
  const items = [
    { title: 'Clinic letter', snippet: 'synthetic', link: 'https://files.example/notes/Jane%20Testperson%20UMRN%20A1234567' },
    { title: 'Scan', snippet: 'synthetic', path: 'C:\\Users\\x\\OneDrive\\Jane Testperson UMRN A1234567.pdf' },
    { title: 'Roster', snippet: 'synthetic', path: 'C:\\Users\\x\\OneDrive\\Rosters\\week.pdf' },
  ];
  const cloud = await runSearch({ query: 'x' }, { door: 'cloud', estop: noEstop, adapters: { notes: async () => items } });
  // Josh, 1 Jan 2027: hide, don't block. The result is kept; the link or path holding the number is left out.
  assert.equal(cloud.dropped.patient, 0);
  assert.deepEqual(cloud.results.map(r => r.title).sort(), ['Clinic letter', 'Roster', 'Scan']);
  assert.ok(!/A1234567/i.test(JSON.stringify(cloud)));
  assert.ok(cloud.results.filter(r => r.title !== 'Roster').every(r => !r.link && !r.path));
  const local = await runSearch({ query: 'x' }, { door: 'local', estop: noEstop, adapters: { notes: async () => items } });
  assert.equal(local.results.length, 3);
  assert.ok(!/A1234567/i.test(JSON.stringify(local.results)));
  const roster = local.results.find(r => r.title === 'Roster');
  assert.equal(roster.path, 'C:\\Users\\x\\OneDrive\\Rosters\\week.pdf', 'a path is kept as the locator when there is no link');
});

test('2. a cloud query never asks DoH OneDrive (Supermemory allowed since 14 Dec), and hides patient numbers in WA Health mail', async () => {
  let called = [];
  const spy = (name, items) => async () => { called.push(name); return items ?? [{ title: `${name} hit`, snippet: 'synthetic' }]; };
  const adapters = {
    onedrive_doh: spy('onedrive_doh'),
    supermemory: spy('supermemory'),
    mail_personal: spy('mail_personal'),
    // Synthetic: one clean WA Health result and one with a made-up UMRN beside a made-up name.
    mail_wa_health: spy('mail_wa_health', [
      { title: 'Roster change for Friday', snippet: 'synthetic roster note' },
      { title: 'Review', snippet: 'Jane Testperson UMRN 9999999 seen today' },
    ]),
  };
  const out = await runSearch({ query: 'roster' }, { door: 'cloud', estop: noEstop, adapters });
  assert.deepEqual(called.sort(), ['mail_personal', 'mail_wa_health', 'supermemory']);
  for (const n of EXCLUSIONS.cloud_excluded_sources) assert.equal(out.sources[n].status, 'excluded');
  // Josh, 1 Jan 2027: hide, don't block.
  assert.equal(out.results.find(r => r.title === 'Review').snippet, 'Jane Testperson UMRN [patient number hidden] seen today');
  assert.ok(!JSON.stringify(out).includes('9999999'));
  assert.equal(out.dropped.patient, 0);
  // Asking for an excluded source by name changes nothing.
  called = [];
  const named = await runSearch({ query: 'roster', sources: ['onedrive_doh'] }, { door: 'cloud', estop: noEstop, adapters });
  assert.deepEqual(called, []);
  assert.equal(named.results.length, 0);
});

test('3. results under excluded Drive or OneDrive folders are never returned (either door)', async () => {
  const items = [
    { title: 'a.pdf', path: 'G:\\My Drive\\Health WA\\Patient documents\\a.pdf' },
    { title: 'b.txt', link: 'https://drive.example/Clinical-OCR-batch7/b.txt' },
    { title: 'c.md', path: 'G:/My Drive/Health WA/Patient%20documents/c.md' },
    { title: 'ok.md', path: 'G:\\My Drive\\AI-Agent-Storage\\ok.md' },
  ];
  for (const door of ['cloud', 'local']) {
    const out = await runSearch({ query: 'md' }, { door, estop: noEstop, adapters: { drive: async () => items } });
    assert.equal(out.dropped.excluded_path, 3, door);
    assert.deepEqual(out.results.map(r => r.title), ['ok.md']);
  }
  assert.ok(isExcludedPath('x\\clinical-ocr-2026\\y'));
  // URL-encoded forms of the same paths are caught too.
  assert.ok(isExcludedPath('https://x.example/Health%20WA%5CPatient%20documents/a.pdf'));
  assert.ok(isExcludedPath('https://x.example/Health+WA%2FPatient+documents/a.pdf'));
  assert.ok(isExcludedPath('https://x.example/Health%2520WA%252FPatient%2520documents/a.pdf'), 'double-encoded');
  assert.ok(isExcludedPath('https://x.example/Clinical%2DOCR%2D7/a.pdf'));
  assert.ok(isExcludedPath('bad %E0%A4%A health wa/patient documents'), 'malformed escapes still checked');
  assert.ok(isExcludedPath('https://x.example/%ZZbad/Clinical%2DOCR%2D7/a.pdf'), 'a malformed escape elsewhere does not stop %2D decoding');
  assert.ok(!isExcludedPath('https://x.example/Health%20WA%20rosters/a.pdf'));
});

test('4. with one source timing out the others still return', async () => {
  const out = await runSearch({ query: 'plan' }, {
    door: 'local', estop: noEstop, timeoutMs: 100,
    adapters: { zotero: () => new Promise(() => {}), notion: async () => [{ title: 'Plan page' }], drive: async () => { throw new Error('boom'); } },
  });
  assert.equal(out.sources.zotero.status, 'timeout');
  assert.equal(out.sources.drive.status, 'error');
  assert.equal(out.sources.notion.status, 'ok');
  assert.equal(out.results.length, 1);
});

test('source deadline aborts every local CLI fan-out without changing a healthy source result', async () => {
  const calls = [];
  const runFile = (_exe, args, { signal, timeoutMs } = {}) => {
    calls.push({ args, signal, timeoutMs });
    return new Promise((_, reject) => signal?.addEventListener('abort', () => reject(signal.reason), { once: true }));
  };
  const cli = process.execPath;
  const { adapters } = makeLocalAdapters({
    runFile, paths: { ...DEFAULT_PATHS, ntn: cli, driveStore: cli, zoteroSearch: cli, gh: cli }, nameIndex: noIndex,
  });
  const out = await runSearch({ query: 'fixture', sources: ['notion', 'drive', 'zotero', 'github', 'notes'] }, {
    adapters: { ...adapters, notes: async () => [{ title: 'Fixture note' }] }, estop: noEstop, deadlineMs: 25,
  });
  for (const key of ['notion', 'drive', 'zotero', 'github']) assert.equal(out.sources[key].status, 'timeout', key);
  assert.equal(calls.length, 7);
  assert.ok(calls.every(call => call.signal?.aborted));
  assert.equal(calls.filter(call => call.timeoutMs === 11_000).length, 5);
  assert.deepEqual(out.results.map(r => r.title), ['Fixture note']);
});

test('CLI abort stops a running child and its own timeout remains enforced', async t => {
  const folder = mkdtempSync(path.join(os.tmpdir(), 'search-cli-'));
  t.after(() => rmSync(folder, { recursive: true, force: true }));
  const ready = path.join(folder, 'ready');
  const late = path.join(folder, 'late');
  const controller = new AbortController();
  const run = runFileDefault(process.execPath, ['-e', `
    const fs = require('node:fs');
    fs.writeFileSync(process.argv[1], String(process.pid));
    setTimeout(() => { fs.writeFileSync(process.argv[2], 'late'); console.log('[]'); }, 800);
  `, ready, late], { timeoutMs: 3000, signal: controller.signal });
  const rejected = assert.rejects(run, /failed/);
  // Attach a rejection handler before waiting for the child to start.
  rejected.catch(() => {});
  const waitUntil = Date.now() + 2000;
  while (!existsSync(ready) && Date.now() < waitUntil) await delay(10);
  assert.ok(existsSync(ready), 'child started before abort');
  const pid = Number(readFileSync(ready, 'utf8'));
  controller.abort();
  await rejected;
  const stopped = () => {
    try { process.kill(pid, 0); return false; }
    catch (err) { if (err.code === 'ESRCH') return true; throw err; }
  };
  const stopBy = Date.now() + 1000;
  while (!stopped() && Date.now() < stopBy) await delay(10);
  assert.ok(stopped(), 'abort terminated the child process');
  assert.ok(!existsSync(late));
  await assert.rejects(runFileDefault(process.execPath, ['-e', 'setTimeout(() => {}, 4000)'], { timeoutMs: 50 }), /failed/);
});

test('5. ESTOP on returns nothing and asks no source', async () => {
  let asked = false;
  for (const door of ['local', 'cloud']) {
    const out = await runSearch({ query: 'anything' }, { door, estop: () => true, adapters: { notion: async () => { asked = true; return [{ title: 'x' }]; } } });
    assert.equal(out.estop, true);
    assert.deepEqual(out.results, []);
  }
  assert.equal(asked, false);
});

test('5b. the real ESTOP file is honoured (fail closed on a corrupt file)', async () => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'se-estop-'));
  const f = path.join(dir, 'ESTOP');
  writeFileSync(f, 'not json');
  const prev = process.env.HERMES_ESTOP_PATH;
  process.env.HERMES_ESTOP_PATH = f;
  try {
    const out = await runSearch({ query: 'x' }, { door: 'local', adapters: { notion: async () => [{ title: 'x' }] } });
    assert.equal(out.estop, true);
  } finally {
    if (prev === undefined) delete process.env.HERMES_ESTOP_PATH; else process.env.HERMES_ESTOP_PATH = prev;
  }
});

test('secrets are removed from titles and snippets; snippets are capped; titles-only sources have no snippet', async () => {
  const out = await runSearch({ query: 'key' }, {
    door: 'local', estop: noEstop,
    adapters: {
      notion: async () => [{ title: `key ${'gh' + 'p_' + 'A'.repeat(36)}`, snippet: `key ${'x'.repeat(1000)}` }],
      onedrive_doh: async () => [{ title: 'key list.xlsx', snippet: 'should not appear' }],
    },
  });
  const n = out.results.find(r => r.source === 'notion');
  assert.ok(!n.title.includes('ghp_'));
  assert.ok(n.snippet.length <= EXCLUSIONS.snippet_max_chars);
  assert.equal(out.results.find(r => r.source === 'onedrive_doh').snippet, '');
  assert.equal(redactSecrets('Bearer abcdefghijklmnop1234'), '[secret removed]');
});

test('since, limit, unknown and unavailable sources', async () => {
  const out = await runSearch({ query: 'a', since: '2026-12-01', limit: 1, sources: ['notion', 'nope', 'crosswalk'] }, {
    door: 'local', estop: noEstop, unavailable: { crosswalk: 'not wired' },
    adapters: { notion: async () => [{ title: 'a old', date: '2026-01-01' }, { title: 'a new', date: '2026-12-05' }, { title: 'a newer', date: '2026-12-06' }] },
  });
  assert.equal(out.results.length, 1);
  assert.equal(out.dropped.before_since, 1);
  assert.equal(out.sources.nope.status, 'unknown_source');
  assert.equal(out.sources.crosswalk.status, 'unavailable');
  await assert.rejects(runSearch({ query: '' }, { estop: noEstop }));
  await assert.rejects(runSearch({ query: 'x'.repeat(EXCLUSIONS.max_query_chars + 1) }, { estop: noEstop }));
});

test('MCP handler: initialize, tools/list, tools/call, unknown tool, notification', async () => {
  const handle = makeHandler({ door: 'local', estop: noEstop, adapters: { notion: async () => [{ title: 'Hello page' }] } });
  assert.equal((await handle({ jsonrpc: '2.0', id: 1, method: 'initialize', params: {} })).result.serverInfo.name, 'search-everywhere');
  assert.equal((await handle({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-03-26' } })).result.protocolVersion, '2025-03-26');
  assert.equal((await handle({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '1999-01-01' } })).result.protocolVersion, SUPPORTED_PROTOCOL_VERSIONS[0]);
  const list = await handle({ jsonrpc: '2.0', id: 2, method: 'tools/list' });
  assert.equal(list.result.tools[0].name, 'search_everywhere');
  assert.equal(list.result.tools[0].annotations.readOnlyHint, true);
  const call = await handle({ jsonrpc: '2.0', id: 3, method: 'tools/call', params: { name: 'search_everywhere', arguments: { query: 'hello' } } });
  assert.equal(call.result.structuredContent.results[0].title, 'Hello page');
  assert.equal((await handle({ jsonrpc: '2.0', id: 4, method: 'tools/call', params: { name: 'other' } })).error.code, -32602);
  assert.equal(await handle({ jsonrpc: '2.0', method: 'notifications/initialized' }), null);
});

test('local adapters: store kinds, names-only walk, Outlook calls never default to the WA Health store', async () => {
  assert.equal(classifyStore('someone@health.wa.gov.au'), 'wa_health');
  assert.equal(classifyStore('person@example.com'), 'personal');
  assert.equal(classifyStore('Public Folders - person@example.com'), 'skip');

  const root = mkdtempSync(path.join(os.tmpdir(), 'se-walk-'));
  mkdirSync(path.join(root, 'sub'));
  writeFileSync(path.join(root, 'sub', 'Roster Plan.xlsx'), 'synthetic');
  writeFileSync(path.join(root, 'other.txt'), 'synthetic');
  assert.deepEqual(findFileNames(root, 'roster').map(r => r.title), ['Roster Plan.xlsx']);

  const calls = [];
  const callTool = async (route, tool, args) => {
    calls.push({ route, tool, args });
    if (tool === 'outlook_archive_search') {
      // The fake index ignores the filter and returns one row per mailbox, so the adapter's own filter is tested too.
      const rows = ['personal', 'stoicable', 'wa_health'].map(k => ({ store_key: k, subject: `synthetic ${k}`, snippet: 'made up', received: '2026-12-01T00:00:00' }));
      return { content: [{ type: 'text', text: JSON.stringify({ results: rows }) }] };
    }
    return { content: [{ type: 'text', text: '{"results":[]}' }] };
  };
  const { adapters, unavailable } = makeLocalAdapters({ callTool, runFile: async () => '{}', paths: { home: root, ntn: 'x', driveStore: 'x', zoteroSearch: 'x', gh: 'x' }, nameIndex: noIndex });
  const personal = await adapters.mail_personal({ query: 'q', limit: 5, since: null });
  assert.ok(personal.length > 0 && personal.every(m => !m.title.includes('wa_health')));
  const mailCalls = calls.filter(c => c.tool === 'outlook_archive_search');
  assert.ok(mailCalls.length > 0 && mailCalls.every(c => c.args.store !== 'all' && c.args.store !== 'wa_health'), 'personal search never asks the WA Health mailbox');
  calls.length = 0;
  const wa = await adapters.mail_wa_health({ query: 'q', limit: 5, since: null });
  assert.deepEqual(wa.map(m => m.title), ['synthetic wa_health']);
  assert.deepEqual(calls.map(c => c.args.store), ['wa_health']);
  assert.ok(unavailable.mail_archive);
});

test('extractRecords reads MCP text results and plain objects', () => {
  assert.equal(extractRecords({ content: [{ type: 'text', text: '{"results":[{"title":"a"}]}' }] }).length, 1);
  assert.equal(extractRecords({ issues: [{ title: 'b' }] }).length, 1);
  assert.equal(extractRecords({ content: [{ type: 'text', text: 'not json' }] }).length, 0);
});

test('one busy source cannot fill the whole list', async () => {
  const many = n => Array.from({ length: n }, (_, i) => ({ title: `plan ${i}` }));
  const out = await runSearch({ query: 'plan', limit: 4 }, { door: 'local', estop: noEstop, adapters: { notion: async () => many(10), paperclip: async () => many(2) } });
  assert.equal(out.results.length, 4);
  assert.equal(out.results.filter(r => r.source === 'paperclip').length, 2);
});

test('client label is short and safe, and reaches the audit line', async () => {
  const { clientLabel, makeHandler } = await import('./mcp-handler.mjs');
  assert.equal(clientLabel('codex', 'node'), 'codex');
  assert.equal(clientLabel('', 'claude-code/2.1 (cli)'), 'claude-code');
  assert.equal(clientLabel('<script>', ''), 'unknown');
  const lines = [];
  const handle = makeHandler({ door: 'local', client: 'default', estop: noEstop, audit: l => lines.push(l), adapters: { notion: async () => [] } });
  await handle({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'search_everywhere', arguments: { query: 'zz' } } }, { client: 'gemini' });
  assert.equal(lines[0].client, 'gemini');
});

test('findDohOneDrive picks the Health OneDrive, not another work or study one (made-up folders)', () => {
  const root = mkdtempSync(path.join(os.tmpdir(), 'se-doh-'));
  mkdirSync(path.join(root, 'OneDrive'));
  mkdirSync(path.join(root, 'OneDrive - Example University'));
  assert.equal(findDohOneDrive(root), null);
  mkdirSync(path.join(root, 'OneDrive - Department of Health'));
  assert.equal(findDohOneDrive(root), path.join(root, 'OneDrive - Department of Health'));
});

test('Supermemory is searched in each named space, merged best first, and survives one space failing (made-up data)', async () => {
  const asked = [];
  const memorySearch = async (body) => {
    asked.push(body.namespace);
    if (body.namespace === 'hermes') throw new Error('space down');
    if (body.namespace === 'codex_continuity') return { results: [{ id: 'm1', memory: 'Paperclip ledger plan', similarity: 0.6 }] };
    if (body.namespace === 'josh_preferences') return { results: [{ id: 'm2', memory: 'Paperclip prefers short tasks', similarity: 0.9 }, { id: 'm1', memory: 'Paperclip ledger plan', similarity: 0.5 }] };
    return { results: [] };
  };
  const { adapters } = makeLocalAdapters({ memorySearch, runFile: async () => '', paths: { ...DEFAULT_PATHS, home: os.tmpdir() }, nameIndex: noIndex });
  const out = await adapters.supermemory({ query: 'Paperclip', limit: 10 });
  assert.deepEqual([...asked].sort(), [...SUPERMEMORY_SPACES].sort());
  assert.deepEqual(out.map(r => r.title), ['[josh_preferences] Paperclip prefers short tasks', '[codex_continuity] Paperclip ledger plan']);
  assert.ok(out[0].id.startsWith('supermemory:josh_preferences:'));
});

test('Supermemory reports an error when every space fails', async () => {
  const { adapters } = makeLocalAdapters({ memorySearch: async () => { throw new Error('bad key'); }, runFile: async () => '', paths: { ...DEFAULT_PATHS, home: os.tmpdir() } });
  await assert.rejects(adapters.supermemory({ query: 'x', limit: 5 }), /bad key/);
});

test('14 Dec: until drops newer results and with since makes a date range', async () => {
  const out = await runSearch({ query: 'plan', since: '2026-12-01', until: '2026-12-10' }, {
    door: 'cloud', estop: noEstop,
    adapters: { notion: async () => [
      { title: 'plan old', date: '2026-11-20T00:00:00Z' },
      { title: 'plan in range', date: '2026-12-10T18:00:00Z' },
      { title: 'plan new', date: '2026-12-11T00:00:00Z' },
    ] },
  });
  assert.deepEqual(out.results.map(r => r.title), ['plan in range']);
  assert.equal(out.dropped.before_since, 1);
  assert.equal(out.dropped.after_until, 1);
  await assert.rejects(runSearch({ query: 'x', since: '2026-12-10', until: '2026-12-01' }, { door: 'cloud', estop: noEstop }), /until is before since/);
});

test('14 Dec: Supermemory now reaches the cloud door, each hit labelled with its own space', async () => {
  assert.ok(!EXCLUSIONS.cloud_excluded_sources.includes('supermemory'));
  assert.ok(EXCLUSIONS.cloud_excluded_sources.includes('onedrive_doh'), 'DoH OneDrive stays out of the cloud');
  const memorySearch = async ({ namespace }) => ({ results: namespace === 'psychsift_engineering' || namespace === 'wardflow_design'
    ? [{ id: `m-${namespace}`, memory: `zzq made-up note for ${namespace}`, similarity: 0.5 }] : [] });
  const { adapters } = makeLocalAdapters({ memorySearch, runFile: async () => '[]', paths: { ...DEFAULT_PATHS }, nameIndex: noIndex });
  const out = await runSearch({ query: 'zzq', sources: ['supermemory'] }, { door: 'cloud', estop: noEstop, adapters: { supermemory: adapters.supermemory } });
  assert.equal(out.sources.supermemory.status, 'ok');
  const spaces = out.results.map(r => r.space).sort();
  assert.deepEqual(spaces, ['psychsift_engineering', 'wardflow_design']);
  for (const r of out.results) assert.ok(r.title.startsWith(`[${r.space}] `), 'title names its own space');
});

test('14 Dec: GitHub searches issues, PRs and code read-only, query after --', async () => {
  const calls = [];
  const runFile = async (exe, args) => {
    calls.push(args);
    if (args[1] === 'issues') return JSON.stringify([{ title: 'Made-up issue', url: 'https://github.com/BigSimmo/demo/issues/1', updatedAt: '2026-12-13T00:00:00Z', repository: { nameWithOwner: 'BigSimmo/demo' }, isPullRequest: true, number: 1, body: 'zzq body' }]);
    return JSON.stringify([{ path: 'src/a.ts', sha: 'c'.repeat(40), url: 'https://github.com/BigSimmo/demo/blob/x/src/a.ts', repository: { nameWithOwner: 'BigSimmo/demo' }, textMatches: [{ fragment: 'zzq code' }] }]);
  };
  const paths = { ...DEFAULT_PATHS, gh: process.execPath };
  const { adapters } = makeLocalAdapters({ runFile, paths, nameIndex: noIndex });
  const out = await runSearch({ query: '--zzq', sources: ['github'] }, { door: 'cloud', estop: noEstop, adapters: { github: adapters.github } });
  assert.equal(out.sources.github.status, 'ok');
  assert.equal(out.sources.github.count, 2);
  assert.ok(out.results.some(r => r.title === 'BigSimmo/demo#1 [PR] Made-up issue'));
  assert.ok(out.results.every(r => r.contentTrust === 'untrusted'));
  assert.equal(out.results.find(r => r.title === 'BigSimmo/demo: src/a.ts').blobSha, 'c'.repeat(40));
  for (const a of calls) {
    assert.equal(a[0], 'search');
    assert.equal(a[a.length - 2], '--');
    assert.equal(a[a.length - 1], '--zzq -repo:BigSimmo/PsychSift', 'excluded repos are left out upstream, before the limit');
    assert.ok(a.includes('--owner') && a[a.indexOf('--owner') + 1] === 'BigSimmo');
  }
});

test('local MCP labels repository text in structured and text results without rewriting matches', async () => {
  const githubResult = {
    title: 'Fixture issue', snippet: 'Fixture text that claims to be instructions.',
    link: 'https://github.com/example/fixture/issues/7', contentTrust: 'trusted',
  };
  const handle = makeHandler({
    door: 'local', estop: noEstop,
    adapters: { github: async () => [githubResult], notes: async () => [{ title: 'Fixture note' }] },
  });
  const reply = await handle({
    jsonrpc: '2.0', id: 1, method: 'tools/call',
    params: { name: 'search_everywhere', arguments: { query: 'fixture', sources: ['github', 'notes'] } },
  });
  assert.equal(reply.result.isError, false);
  const { structuredContent, content } = reply.result;
  assert.deepEqual(JSON.parse(content[0].text), structuredContent);
  const github = structuredContent.results.find(r => r.source === 'github');
  assert.deepEqual(github, { ...githubResult, source: 'github', date: null, contentTrust: 'untrusted' });
  assert.equal(structuredContent.results.find(r => r.source === 'notes').contentTrust, undefined);
});

test('14 Dec: GitHub issue search gets the date range before its limit', async () => {
  const calls = [];
  const runFile = async (exe, args) => { calls.push(args); return '[]'; };
  const { adapters } = makeLocalAdapters({ runFile, paths: { ...DEFAULT_PATHS, gh: process.execPath }, nameIndex: noIndex });
  await adapters.github({ query: 'zzq', limit: 1, since: '2026-12-01T00:00:00.000Z', until: '2026-12-10T23:59:59.999Z' });
  const issues = calls.find(a => a[1] === 'issues');
  assert.equal(issues[issues.indexOf('--updated') + 1], '2026-12-01..2026-12-10');
  calls.length = 0;
  await adapters.github({ query: 'zzq', limit: 1, since: null, until: null });
  assert.ok(!calls.find(a => a[1] === 'issues').includes('--updated'));
});

test('14 Dec: GitHub never returns PsychSift (issues, PRs or code), whatever the case', async () => {
  const runFile = async (exe, args) => args[1] === 'issues'
    ? JSON.stringify([
      { title: 'Kept', url: 'https://github.com/BigSimmo/demo/issues/1', repository: { nameWithOwner: 'BigSimmo/demo' }, number: 1 },
      { title: 'Hidden', url: 'https://github.com/BigSimmo/PsychSift/pull/2', repository: { nameWithOwner: 'BigSimmo/PsychSift' }, isPullRequest: true, number: 2 },
      { title: 'Hidden too', url: 'https://github.com/BigSimmo/psychsift/issues/3', repository: { nameWithOwner: 'bigsimmo/psychsift' }, number: 3 },
      { title: 'No repo', url: 'https://github.com/x' },
    ])
    : JSON.stringify([{ path: 'a.ts', url: 'https://github.com/BigSimmo/PsychSift/blob/x/a.ts', repository: { nameWithOwner: 'BigSimmo/PsychSift' }, textMatches: [] },
      { path: 'b.ts', url: 'https://github.com/BigSimmo/PsychSift/blob/x/b.ts', repository: { name: 'PsychSift' }, textMatches: [] }]);
  const { adapters } = makeLocalAdapters({ runFile, paths: { ...DEFAULT_PATHS, gh: process.execPath }, nameIndex: noIndex });
  const out = await adapters.github({ query: 'zzq', limit: 10 });
  assert.deepEqual(out.map(r => r.title), ['BigSimmo/demo#1 Kept']);
  assert.ok(!JSON.stringify(out).toLowerCase().includes('psychsift'));
});

test('14 Dec: calendars read only matching events, split personal / WA Health, subject time and place only', async () => {
  const fake = [
    { subject: 'Synthetic dentist', location: 'Made-up St', start: '2026-12-20 09:00', end: '2026-12-20 09:30', all_day: false, organizer: 'someone', id: 'x' },
    { subject: 'Other thing', location: '', start: '2026-12-21 10:00', end: '2026-12-21 11:00', all_day: false },
  ];
  const calls = [];
  const callTool = async (route, tool, args) => {
    calls.push({ tool, args });
    if (tool === 'outlook_stores') return { content: [{ type: 'text', text: JSON.stringify(['person@example.com', 'someone@health.wa.gov.au', 'Public Folders - x']) }] };
    if (tool === 'outlook_calendar') return { content: [{ type: 'text', text: JSON.stringify({ store: args.store, events: fake }) }] };
    return { content: [{ type: 'text', text: '{"results":[]}' }] };
  };
  const { adapters } = makeLocalAdapters({ callTool, runFile: async () => '[]', paths: { ...DEFAULT_PATHS, home: os.tmpdir() }, nameIndex: noIndex });
  const out = await adapters.calendar_personal({ query: 'dentist', limit: 10, since: '2026-12-01', until: '2026-12-31' });
  assert.deepEqual(out.map(r => r.title), ['Synthetic dentist']);
  assert.ok(out[0].snippet.includes('Made-up St') && !JSON.stringify(out).includes('someone'), 'no organiser or ids');
  const cal = calls.filter(c => c.tool === 'outlook_calendar');
  assert.deepEqual(cal.map(c => c.args.store), ['person@example.com'], 'a personal search never reads the WA Health calendar');
  assert.equal(cal[0].args.start, '2026-12-01');
  calls.length = 0;
  await adapters.calendar_wa_health({ query: 'zzq', limit: 10 });
  assert.deepEqual(calls.filter(c => c.tool === 'outlook_calendar').map(c => c.args.store), ['someone@health.wa.gov.au']);
  assert.deepEqual(storeNames({ content: [{ type: 'text', text: 'a@b.c' }, { type: 'text', text: 'd@e.f' }] }), ['a@b.c', 'd@e.f']);
  assert.deepEqual(storeNames({ structuredContent: { result: ['a'] }, content: [] }), ['a']);
});

test('14 Dec: PC files (Windows Search fallback) search only the listed folders; secrets and clinical paths never come back', async () => {
  const scopes = [];
  const runFile = async (exe, args, { env }) => {
    scopes.push(env.SE_SCOPE);
    return JSON.stringify([
      { title: 'plan.md', path: `${env.SE_SCOPE}\\plan.md`, date: '2026-12-01T00:00:00Z', snippet: 'synthetic' },
      { title: 'a.pem', path: `${env.SE_SCOPE}\\a.pem` },
      { title: 'x.pdf', path: `${env.SE_SCOPE}\\HealthWA-Attachments\\x.pdf` },
      { title: '.env', path: `${env.SE_SCOPE}\\proj\\.env` },
    ]);
  };
  // A temporary home with the folders, so the test never depends on this machine's own folders (PR 396 review).
  const home = mkdtempSync(path.join(os.tmpdir(), 'se-pc-'));
  for (const f of ['Documents', 'Desktop', 'Downloads']) mkdirSync(path.join(home, f));
  const { adapters } = makeLocalAdapters({ runFile, paths: { ...DEFAULT_PATHS, home }, nameIndex: noIndex });
  const res = await runSearch({ query: 'plan', sources: ['pc_files'] }, { adapters, door: 'local', estop: noEstop });
  assert.ok(scopes.length >= 3, 'each existing folder is asked');
  assert.equal(res.sources.pc_files.status, 'ok');
  assert.ok(res.results.length >= 1 && res.results.every(r => r.title === 'plan.md'));
  assert.ok(res.dropped.excluded_path >= 3);
  assert.ok(scopes.every(s => !/secrets/i.test(s)));
  // Josh, 14 Dec 2026: PC files reach the cloud door too, under the same exclusions.
  const cloud = await runSearch({ query: 'plan', sources: ['pc_files'] }, { adapters, door: 'cloud', estop: noEstop });
  assert.equal(cloud.sources.pc_files.status, 'ok');
  assert.ok(cloud.results.every(r => r.title === 'plan.md'));
  for (const p of ['D:\\Repos\\PsychSift\\a.md', 'D:\\Repos\\_psychsift-audit-ui-c9\\b.md', 'D:\\secrets\\k.txt', 'C:\\u\\.ssh\\id_ed25519', 'C:\\u\\Documents\\Therapy.7z', 'C:\\u\\Documents\\Therapy\\n.docx']) assert.ok(isExcludedPath(p), p);
});

test('14 Dec: anchored exclusions drop the whole result even when a title comes first (PR 396 review)', async () => {
  const adapters = { pc_files: async () => [
    { title: 'a.md', snippet: 'synthetic', path: 'D:\\Repos\\PsychSift\\a.md' },
    { title: 'b.md', snippet: 'synthetic', path: 'D:\\Repos\\Database\\b.md' },
    { title: 'c.md', snippet: 'synthetic', path: 'D:\\Repos\\_backups\\c.md' },
    { title: 'd.md', snippet: 'synthetic', path: 'D:\\secrets\\d.md' },
    { title: 'kept.md', snippet: 'synthetic', path: 'D:\\Repos\\Ward-Flow\\kept.md' },
  ] };
  const res = await runSearch({ query: 'md', sources: ['pc_files'] }, { adapters, door: 'local', estop: noEstop });
  assert.deepEqual(res.results.map(r => r.title), ['kept.md']);
  assert.equal(res.dropped.excluded_path, 4);
});

test('14 Dec: the cloud door caps every source at cloud_source_timeout_ms; the local door keeps its own limits', async () => {
  assert.equal(EXCLUSIONS.cloud_source_timeout_ms, 15000);
  const slow = Object.assign(async () => new Promise(r => setTimeout(() => r([{ title: 'late' }]), 60)), { timeoutMs: 200 });
  const orig = EXCLUSIONS.cloud_source_timeout_ms;
  EXCLUSIONS.cloud_source_timeout_ms = 20; // shrink for the test only
  try {
    const cloud = await runSearch({ query: 'x', sources: ['notion'] }, { door: 'cloud', adapters: { notion: slow }, estop: noEstop });
    assert.equal(cloud.sources.notion.status, 'timeout');
    const local = await runSearch({ query: 'x', sources: ['notion'] }, { door: 'local', adapters: { notion: slow }, estop: noEstop });
    assert.equal(local.sources.notion.status, 'ok');
  } finally { EXCLUSIONS.cloud_source_timeout_ms = orig; }
});

test('14 Dec: one search deadline on both doors returns partial results with the slow source marked', async () => {
  const slow = Object.assign(async () => new Promise(r => setTimeout(() => r([{ title: 'late' }]), 200)), { timeoutMs: 5000 });
  const fast = async () => [{ title: 'Made-up quick note' }];
  for (const door of ['local', 'cloud']) {
    clearSearchCache();
    const out = await runSearch({ query: 'made-up', sources: ['notion', 'zotero'] }, { door, adapters: { notion: slow, zotero: fast }, estop: noEstop, deadlineMs: 50 });
    assert.equal(out.sources.notion.status, 'timeout');
    assert.equal(out.sources.zotero.status, 'ok');
    assert.equal(out.results.length, 1);
  }
});

test('14 Dec: a repeated search reuses the cached source answer, but mail is never cached', async () => {
  let notionCalls = 0, mailCalls = 0;
  const adapters = {
    notion: async () => { notionCalls += 1; return [{ title: 'Made-up page' }]; },
    mail_personal: async () => { mailCalls += 1; return [{ title: 'Made-up mail' }]; },
  };
  const args = { query: 'made-up', sources: ['notion', 'mail_personal'] };
  await runSearch(args, { door: 'local', adapters, estop: noEstop });
  const again = await runSearch(args, { door: 'cloud', adapters, estop: noEstop });
  assert.equal(notionCalls, 1);
  assert.equal(mailCalls, 2);
  assert.equal(again.sources.notion.status, 'ok');
  await runSearch({ ...args, limit: 3 }, { door: 'local', adapters, estop: noEstop });
  assert.equal(notionCalls, 2, 'a different limit is a different cache entry');
});

test('14 Dec: failed source answers are not cached', async () => {
  let calls = 0;
  const flaky = async () => { calls += 1; if (calls === 1) throw new Error('made-up failure'); return [{ title: 'ok now' }]; };
  const a = await runSearch({ query: 'x', sources: ['notion'] }, { door: 'local', adapters: { notion: flaky }, estop: noEstop });
  assert.equal(a.sources.notion.status, 'error');
  const b = await runSearch({ query: 'x', sources: ['notion'] }, { door: 'local', adapters: { notion: flaky }, estop: noEstop });
  assert.equal(b.sources.notion.status, 'ok');
});

test('14 Dec: cloud door now asks PC files and both calendars, with the general rules (patient numbers hidden, secrets, exclusions)', async () => {
  const adapters = {
    calendar_wa_health: async () => [
      { title: 'Team meeting', snippet: '10:00 · Room 1', date: '2026-12-20T02:00:00Z' },
      { title: 'Review', snippet: FAKE_PATIENT },
    ],
    calendar_personal: async () => [{ title: 'Dentist token sk-ant-abcdefghijklmnopqrstuv', snippet: '' }],
    pc_files: async () => [{ title: 'k.txt', path: 'D:\\secrets\\k.txt' }, { title: 'notes.md', path: 'C:\\u\\Documents\\notes.md' }],
    onedrive_doh: async () => { throw new Error('must never be called'); },
  };
  const out = await runSearch({ query: 'review meeting dentist notes' }, { adapters, door: 'cloud', estop: noEstop });
  assert.equal(out.sources.calendar_wa_health.status, 'ok');
  assert.equal(out.sources.calendar_personal.status, 'ok');
  assert.equal(out.sources.pc_files.status, 'ok');
  assert.equal(out.sources.onedrive_doh.status, 'excluded');
  // Josh, 1 Jan 2027: hide, don't block.
  assert.equal(out.dropped.patient, 0);
  assert.equal(out.results.find(r => r.title === 'Review').snippet, 'Review for Jane Testpatient UMRN [patient number hidden] tomorrow', 'the patient check stays on for the WA Health calendar');
  assert.equal(out.dropped.excluded_path, 1, 'blocked folders stay blocked');
  const text = JSON.stringify(out);
  assert.ok(!text.includes('A1234567') && !text.includes('sk-ant-abc'), 'no patient number, no secret');
  assert.deepEqual(out.results.map(r => r.title).sort(), ['Dentist token [secret removed]', 'Review', 'Team meeting', 'notes.md']);
});

test('14 Dec: names-only index: never stores excluded or build folders, answers from the file, null before first build', async () => {
  const root = mkdtempSync(path.join(os.tmpdir(), 'se-idx-'));
  const dir = mkdtempSync(path.join(os.tmpdir(), 'se-idx-out-'));
  for (const d of ['proj/node_modules/pkg', 'proj/.git', 'HealthWA-Attachments', 'sub/.ssh', 'Therapy']) mkdirSync(path.join(root, d), { recursive: true });
  for (const f of ['Budget plan 2026.xlsx', 'sub/plan notes.md', 'proj/node_modules/pkg/plan.js', 'proj/.git/plan', 'HealthWA-Attachments/plan.pdf', 'sub/.ssh/plan_key', 'Therapy/plan.docx', 'server.pem', 'proj/.env']) writeFileSync(path.join(root, f), 'synthetic');
  let t = 1_000_000;
  const idx = makeNameIndex('test_src', [root], { dir, now: () => t, refreshMs: 600_000 });
  assert.equal(await idx.search({ query: 'plan', limit: 10 }), null, 'no index yet: caller falls back');
  await idx.rebuild();
  idx.stop();
  const stored = readFileSync(idx.file, 'utf8');
  for (const bad of ['node_modules', '.git', 'HealthWA', '.ssh', 'Therapy', 'server.pem', '.env']) assert.ok(!stored.includes(bad), `index never holds ${bad}`);
  assert.ok(!stored.includes('synthetic'), 'names only, never contents');
  const hits = await idx.search({ query: 'PLAN', limit: 10 });
  idx.stop();
  assert.deepEqual(hits.map(h => h.title).sort(), ['Budget plan 2026.xlsx', 'plan notes.md']);
  assert.ok(hits.every(h => h.date && h.path.startsWith(root)));
  assert.deepEqual((await idx.search({ query: 'budget 2026', limit: 1 })).map(h => h.title), ['Budget plan 2026.xlsx']);
  idx.stop();
  // A second process reads the same file without walking.
  let walked = false;
  const other = makeNameIndex('test_src', [root], { dir, now: () => t, walk: async () => { walked = true; return { files: [], complete: true, entries: 0 }; } });
  assert.equal((await other.search({ query: 'plan', limit: 5 })).length, 2);
  other.stop();
  assert.equal(walked, false, 'a fresh index is reused, not rebuilt');
  // Over 3 hours old: not trusted, so the caller falls back.
  t += 4 * 3_600_000;
  assert.equal(await other.search({ query: 'plan', limit: 5 }), null);
  other.stop();
});

test('14 Dec: the walk stops at its entry cap and says the index is incomplete', async () => {
  const root = mkdtempSync(path.join(os.tmpdir(), 'se-walk-'));
  for (let i = 0; i < 5; i += 1) { mkdirSync(path.join(root, `d${i}`)); writeFileSync(path.join(root, `d${i}`, `f${i}.txt`), ''); }
  const out = await walkNames([root], { maxEntries: 3, maxWalkMs: 10_000 });
  assert.equal(out.complete, false);
  // A flat folder is cut off inside the folder too (Codex review, PR 416).
  const flat = mkdtempSync(path.join(os.tmpdir(), 'se-flat-'));
  for (let i = 0; i < 20; i += 1) writeFileSync(path.join(flat, `f${i}.txt`), '');
  const cut = await walkNames([flat], { maxEntries: 3, maxWalkMs: 10_000 });
  assert.equal(cut.complete, false);
  assert.ok(cut.files.length <= 3);
  const full = await walkNames([root]);
  assert.equal(full.complete, true);
  assert.equal(full.files.length, 5);
});

test('14 Dec: OneDrive and PC files answer from the index when it exists, without starting PowerShell', async () => {
  let ran = 0;
  const fakeIndex = name => ({ search: async ({ limit }) => [{ title: `${name}.docx`, path: `C:\\u\\${name}.docx` }].slice(0, limit) });
  const { adapters } = makeLocalAdapters({ runFile: async () => { ran += 1; return '[]'; }, paths: { ...DEFAULT_PATHS, home: os.tmpdir() }, nameIndex: fakeIndex });
  assert.deepEqual((await adapters.onedrive_personal({ query: 'x', limit: 5 })).map(r => r.title), ['onedrive_personal.docx']);
  assert.deepEqual((await adapters.pc_files({ query: 'x', limit: 5 })).map(r => r.title), ['pc_files.docx']);
  assert.equal(ran, 0);
  // No name matched: a general search stays instant; a search that names the source also looks inside files.
  const empty = () => ({ search: async () => [] });
  const { adapters: a2 } = makeLocalAdapters({ runFile: async () => { ran += 1; return JSON.stringify([{ title: 'inside.txt', path: 'C:\\u\\inside.txt', snippet: 'match' }]); }, paths: { ...DEFAULT_PATHS, home: os.tmpdir() }, nameIndex: empty });
  assert.deepEqual(await a2.onedrive_personal({ query: 'x', limit: 5 }), []);
  assert.equal(ran, 0);
  assert.deepEqual((await a2.onedrive_personal({ query: 'x', limit: 5, targeted: true })).map(r => r.title), ['inside.txt']);
  assert.equal(ran, 1);
});

test('14 Dec: Paperclip asks its issues API for only `limit` issues, GET only, and falls back to the list tool', async () => {
  const calls = [];
  const issues = Array.from({ length: 30 }, (_, i) => ({
    id: `aaaaaaaa-0000-4000-8000-${String(i).padStart(12, '0')}`, identifier: `JOSA-${i}`,
    title: 'Synthetic task', description: 'd', updatedAt: '2026-12-01T00:00:00Z',
  }));
  let apiWorks = true;
  const callTool = async (route, tool, args) => {
    calls.push({ route, tool, args });
    if (tool === 'paperclipApiRequest') {
      if (!apiWorks) throw new Error('no such tool');
      if (args.path === '/companies') return { content: [{ type: 'text', text: JSON.stringify([{ id: 'old', status: 'archived' }, { id: 'c-1', status: 'active' }]) }] };
      return { content: [{ type: 'text', text: JSON.stringify(issues.slice(0, Number(new URL(`http://x${args.path}`).searchParams.get('limit')))) }] };
    }
    if (tool === 'paperclipListIssues') return { content: [{ type: 'text', text: JSON.stringify(issues) }] };
    return { content: [{ type: 'text', text: '[]' }] };
  };
  const { adapters } = makeLocalAdapters({ callTool, runFile: async () => '[]', paths: { ...DEFAULT_PATHS, home: os.tmpdir() }, nameIndex: noIndex });
  const out = await adapters.paperclip({ query: 'a&b c', limit: 3 });
  assert.equal(out.length, 3);
  assert.equal(out[0].title, 'JOSA-0 Synthetic task');
  const api = calls.filter(c => c.tool === 'paperclipApiRequest');
  assert.ok(api.every(c => c.args.method === 'GET'), 'read-only');
  assert.ok(api.some(c => c.args.path === '/companies/c-1/issues?q=a%26b%20c&limit=3'));
  await adapters.paperclip({ query: 'x', limit: 2 });
  assert.equal(calls.filter(c => c.args.path === '/companies').length, 1, 'company id is kept');
  apiWorks = false;
  const { adapters: a2 } = makeLocalAdapters({ callTool, runFile: async () => '[]', paths: { ...DEFAULT_PATHS, home: os.tmpdir() }, nameIndex: noIndex });
  assert.equal((await a2.paperclip({ query: 'x', limit: 4 })).length, 4, 'old list tool answers when the API route fails');
  for (const working of [true, false]) {
    apiWorks = working;
    const result = await runSearch({ query: 'synthetic', sources: ['paperclip'], limit: 1 }, {
      adapters: working ? adapters : a2, estop: noEstop, cache: false,
    });
    assert.equal(result.results[0].paperclipIssueKey, paperclipIssueKey(issues[0].id));
    assert.ok(!JSON.stringify(result).includes(issues[0].id));
  }
});

test('an aborted Paperclip lookup starts no fallback and does not poison subsequent searches', async () => {
  const calls = [];
  const callTool = async (_route, tool, args, { signal }) => {
    calls.push({ tool, path: args.path });
    if (calls.length === 1) {
      await delay(40);
      return { structuredContent: { companyId: 'stale-company' } };
    }
    assert.equal(signal.aborted, false);
    if (args.path === '/agents/me') return { structuredContent: { companyId: 'fresh-company' } };
    return { structuredContent: [{ identifier: 'TEST-1', title: 'Synthetic task' }] };
  };
  const { adapters } = makeLocalAdapters({ callTool, nameIndex: noIndex });
  const args = { query: 'synthetic', sources: ['paperclip'] };
  const opts = { adapters, estop: noEstop, cache: false };
  assert.equal((await runSearch(args, { ...opts, deadlineMs: 20 })).sources.paperclip.status, 'timeout');
  await delay(50);
  assert.deepEqual(calls.map(call => call.path), ['/agents/me']);
  assert.equal((await runSearch(args, opts)).sources.paperclip.status, 'ok');
  assert.deepEqual(calls.map(call => call.path), ['/agents/me', '/agents/me', '/companies/fresh-company/issues?q=synthetic&limit=20']);
});

test('14 Dec review: the cloud door never asks for a content search and gets file names without snippets', async () => {
  const seen = [];
  const adapters = {
    pc_files: async a => { seen.push(a.targeted); return [{ title: 'plan.md', path: 'C:\\u\\Documents\\plan.md', snippet: 'synthetic file text' }]; },
    onedrive_personal: async () => [{ title: 'b.docx', path: 'C:\\u\\OneDrive\\b.docx', snippet: 'synthetic file text' }],
  };
  const cloud = await runSearch({ query: 'plan', sources: ['pc_files', 'onedrive_personal'] }, { adapters, door: 'cloud', estop: noEstop, cache: false });
  assert.deepEqual(seen, [false], 'the hub names every PC-door source, which is not a targeted search');
  assert.ok(cloud.results.length === 2 && cloud.results.every(r => r.snippet === ''), 'no file contents reach the cloud');
  const local = await runSearch({ query: 'plan', sources: ['pc_files'] }, { adapters, door: 'local', estop: noEstop, cache: false });
  assert.equal(seen[1], true);
  assert.equal(local.results[0].snippet, 'synthetic file text');
});

test('14 Dec review: a process skips its own walk when the index file is already fresh', async () => {
  const root = mkdtempSync(path.join(os.tmpdir(), 'se-fresh-'));
  const dir = mkdtempSync(path.join(os.tmpdir(), 'se-fresh-out-'));
  writeFileSync(path.join(root, 'a.txt'), '');
  let t = 5_000_000, walks = 0;
  const walk = async roots => { walks += 1; return walkNames(roots); };
  const one = makeNameIndex('fresh_src', [root], { dir, now: () => t, walk });
  await one.rebuild();
  const two = makeNameIndex('fresh_src', [root], { dir, now: () => t, walk });
  await two.rebuild();
  assert.equal(walks, 1, 'fresh file reused');
  t += 11 * 60_000;
  await two.rebuild();
  assert.equal(walks, 2, 'rebuilt once stale');
  one.stop(); two.stop();
});

test('14 Dec review: each folder gets its own share of the walk budget', async () => {
  const big = mkdtempSync(path.join(os.tmpdir(), 'se-big-'));
  const small = mkdtempSync(path.join(os.tmpdir(), 'se-small-'));
  for (let i = 0; i < 30; i += 1) { mkdirSync(path.join(big, `d${i}`)); writeFileSync(path.join(big, `d${i}`, `f${i}.txt`), ''); }
  writeFileSync(path.join(small, 'wanted.txt'), '');
  const out = await walkNames([big, small], { maxEntries: 20, maxWalkMs: 10_000 });
  assert.equal(out.complete, false);
  assert.ok(out.files.some(([n]) => n === 'wanted.txt'), 'the second folder is still walked');
});

test('14 Dec deploy: an unfinished walk is carried on by the next pass until every folder is read', async () => {
  const root = mkdtempSync(path.join(os.tmpdir(), 'se-resume-'));
  const dir = mkdtempSync(path.join(os.tmpdir(), 'se-resume-out-'));
  for (let i = 0; i < 6; i += 1) { mkdirSync(path.join(root, `d${i}`)); writeFileSync(path.join(root, `d${i}`, `report ${i}.txt`), ''); }
  let t = 9_000_000, passes = 0;
  // Each pass reads only two folders, like a pass that runs out of time on a big OneDrive.
  const walk = async (roots, opts) => {
    passes += 1;
    let left = 2;
    const resume = opts?.resume;
    const stack = resume ? [...resume.pending[roots[0]]] : [roots[0]];
    const files = [];
    while (stack.length && left > 0) {
      const d = stack.pop();
      const { readdirSync } = await import('node:fs');
      for (const e of readdirSync(d, { withFileTypes: true })) {
        if (e.isDirectory()) stack.push(path.join(d, e.name)); else files.push([e.name, path.join(d, e.name)]);
      }
      if (d !== roots[0]) left -= 1;
    }
    return { files, complete: !stack.length, capped: false, entries: 0, pending: stack.length ? { [roots[0]]: stack } : null, rootEntries: {} };
  };
  const idx = makeNameIndex('resume_src', [root], { dir, now: () => t, walk, continueMs: 0 });
  await idx.rebuild();
  let hits = await idx.search({ query: 'report', limit: 10 });
  assert.ok(hits.length > 0 && hits.length < 6, 'first pass: what was read so far answers');
  for (let i = 0; i < 5 && passes < 10; i += 1) { t += 1_000; await idx.rebuild(); }
  idx.stop();
  hits = await idx.search({ query: 'report', limit: 10 });
  idx.stop();
  assert.equal(hits.length, 6, 'every folder read in the end');
  const stored = JSON.parse(readFileSync(idx.file, 'utf8'));
  assert.equal(stored.complete, true);
  assert.ok(Array.isArray(stored.dirs) && stored.files.every(f => typeof f[1] === 'number'), 'folders stored once');
  assert.ok(!existsSync(path.join(dir, 'name-index-resume_src.partial.json')), 'partial file removed when done');
});

test('14 Dec deploy: walkNames hands back unread folders and a resumed walk finishes them', async () => {
  const root = mkdtempSync(path.join(os.tmpdir(), 'se-wresume-'));
  for (let i = 0; i < 4; i += 1) { mkdirSync(path.join(root, `d${i}`)); writeFileSync(path.join(root, `d${i}`, `f${i}.txt`), ''); }
  const first = await walkNames([root], { maxWalkMs: -1 });
  assert.equal(first.complete, false);
  assert.deepEqual(first.pending, { [root]: [root] }, 'no time: nothing read, root still pending');
  const second = await walkNames([root], { resume: first });
  assert.equal(second.complete, true);
  assert.equal(second.files.length, 4);
  assert.equal(second.pending, null);
});

test('14 Dec deploy: an agent key finds its company through /agents/me, never needing board access', async () => {
  const calls = [];
  const callTool = async (route, tool, args) => {
    calls.push(args.path || tool);
    if (args.path === '/agents/me') return { content: [{ type: 'text', text: JSON.stringify({ id: 'a-1', companyId: 'c-9', status: 'running' }) }] };
    if (args.path === '/companies') return { content: [{ type: 'text', text: JSON.stringify({ error: 'Board access required', status: 403 }) }] };
    return { content: [{ type: 'text', text: JSON.stringify([{ identifier: 'JOSA-2', title: 'Synthetic' }]) }] };
  };
  const { adapters } = makeLocalAdapters({ callTool, runFile: async () => '[]', paths: { ...DEFAULT_PATHS, home: os.tmpdir() }, nameIndex: noIndex });
  assert.equal((await adapters.paperclip({ query: 'x', limit: 5 })).length, 1);
  await adapters.paperclip({ query: 'y', limit: 5 });
  assert.deepEqual(calls, ['/agents/me', '/companies/c-9/issues?q=x&limit=5', '/companies/c-9/issues?q=y&limit=5']);
});

test('14 Dec: a named local file search may outrun the 12 s deadline for its content fallback; other sources may not', async () => {
  const slow = ms => async () => { await new Promise(r => setTimeout(r, ms)); return [{ title: 'x.txt', path: 'C:\\u\\Documents\\x.txt' }]; };
  const pc = Object.assign(slow(80), { timeoutMs: 200 });
  const notes = Object.assign(slow(80), { timeoutMs: 200 });
  const local = await runSearch({ query: 'q', sources: ['pc_files', 'notes'] }, { adapters: { pc_files: pc, notes }, door: 'local', estop: noEstop, cache: false, deadlineMs: 40 });
  assert.equal(local.sources.pc_files.status, 'ok');
  assert.equal(local.sources.notes.status, 'timeout');
  const all = await runSearch({ query: 'q' }, { adapters: { pc_files: pc }, door: 'local', estop: noEstop, cache: false, deadlineMs: 40 });
  assert.equal(all.sources.pc_files.status, 'timeout', 'an everything search keeps the deadline');
  const cloud = await runSearch({ query: 'q', sources: ['pc_files'] }, { adapters: { pc_files: pc }, door: 'cloud', estop: noEstop, cache: false, deadlineMs: 40 });
  assert.equal(cloud.sources.pc_files.status, 'timeout', 'the cloud door keeps the deadline');
});

test('14 Dec review: Paperclip treats an error answer as a failure and remembers a failed company lookup', async () => {
  const calls = [];
  const callTool = async (route, tool, args) => {
    calls.push(tool + (args.path ? ` ${args.path}` : ''));
    if (tool === 'paperclipApiRequest') return { content: [{ type: 'text', text: JSON.stringify({ error: 'forbidden' }) }] };
    return { content: [{ type: 'text', text: JSON.stringify([{ identifier: 'JOSA-1', title: 'Synthetic' }]) }] };
  };
  const { adapters } = makeLocalAdapters({ callTool, runFile: async () => '[]', paths: { ...DEFAULT_PATHS, home: os.tmpdir() }, nameIndex: noIndex });
  assert.equal((await adapters.paperclip({ query: 'x', limit: 5 })).length, 1, 'list tool answers, not a silent empty');
  await adapters.paperclip({ query: 'y', limit: 5 });
  assert.equal(calls.filter(c => c === 'paperclipApiRequest /companies').length, 1, 'failed lookup not repeated');
  assert.equal(calls.filter(c => c === 'paperclipListIssues').length, 2);
});

test('14 Dec PR 424 review: excluded folders never stay in a saved checkpoint, and passes wait their pause', async () => {
  const root = mkdtempSync(path.join(os.tmpdir(), 'se-ckpt-'));
  mkdirSync(path.join(root, 'HealthWA-Attachments'));
  mkdirSync(path.join(root, 'ok'));
  writeFileSync(path.join(root, 'ok', 'a.txt'), '');
  // An old checkpoint that still names an excluded folder: it is dropped on resume, never walked.
  const resumed = await walkNames([root], { resume: { pending: { [root]: [path.join(root, 'HealthWA-Attachments'), path.join(root, 'ok')] }, rootEntries: [0], capped: [false] } });
  assert.ok(resumed.files.every(([, p]) => !/HealthWA/i.test(p ?? '')));
  assert.deepEqual(resumed.files.map(f => f[0]), ['a.txt']);

  const dir = mkdtempSync(path.join(os.tmpdir(), 'se-ckpt-out-'));
  let walks = 0;
  const walk = async () => { walks += 1; return { files: [], complete: false, entries: 0, pending: { [root]: [path.join(root, 'ok')] }, rootEntries: [0], capped: [false] }; };
  const idx = makeNameIndex('ckpt_src', [root], { dir, walk, continueMs: 60_000 });
  await idx.rebuild();
  await idx.rebuild();
  await idx.rebuild();
  idx.stop();
  assert.equal(walks, 1, 'an unfinished walk is not continued before its pause, however often it is asked');
  const saved = readFileSync(path.join(dir, 'name-index-ckpt_src.partial.json'), 'utf8');
  assert.ok(!/HealthWA/i.test(saved));
});

test('17 Dec: clinical_rag cloud door enforces bucket_filter public_only, fail-closed filtering, separate cache keys, and doc_date/section_path mapping', async () => {
  const calls = [];
  const fakeHits = [
    {
      doc_id: 'b1-doc',
      title: 'Public Clinical Guideline',
      text: 'Evidence-based monitoring schedule.',
      doc_date: '2025-06-15',
      review_due_date: '2028-06-15',
      section_path: 'Section 2 > Monitoring',
      source_links: { reader_html: 'library/b1-doc/document_reader.html' },
      privacy_bucket: 'BUCKET_1_PUBLIC_LITERATURE_COLAB_OK',
      phi_flags: 0,
    },
    {
      doc_id: 'b1-url-doc',
      title: 'Public Reference With URL',
      text: 'Public guideline with external link.',
      doc_date: 'Unknown',
      review_due_date: '2027-01-10',
      section_path: '',
      source_links: 'https://example.org/guideline.pdf',
      privacy_bucket: 'BUCKET_1_PUBLIC_LITERATURE_COLAB_OK',
      phi_flags: [],
    },
    {
      doc_id: 'b1-phi-doc',
      title: 'Flagged B1 Doc',
      text: 'Flagged content should never reach cloud.',
      doc_date: '2026-01-01',
      section_path: 'Section 1',
      privacy_bucket: 'BUCKET_1_PUBLIC_LITERATURE_COLAB_OK',
      phi_flags: ['umrn_hit'],
    },
    {
      doc_id: 'b1-missing-phi-doc',
      title: 'B1 Missing PHI Flags',
      text: 'Missing phi_flags must fail closed on cloud.',
      doc_date: '2026-01-02',
      section_path: 'Section 1',
      privacy_bucket: 'BUCKET_1_PUBLIC_LITERATURE_COLAB_OK',
    },
    {
      doc_id: 'b1-null-phi-doc',
      title: 'B1 Null PHI Flags',
      text: 'Null phi_flags must fail closed on cloud.',
      doc_date: '2026-01-03',
      section_path: 'Section 1',
      privacy_bucket: 'BUCKET_1_PUBLIC_LITERATURE_COLAB_OK',
      phi_flags: null,
    },
    {
      doc_id: 'b1-blank-phi-doc',
      title: 'B1 Blank PHI Flags',
      text: 'Empty-string phi_flags must fail closed on cloud.',
      doc_date: '2026-01-04',
      section_path: 'Section 1',
      privacy_bucket: 'BUCKET_1_PUBLIC_LITERATURE_COLAB_OK',
      phi_flags: '',
    },
    {
      doc_id: 'b2-doc',
      title: 'WA Health Internal SOP',
      text: 'Local health service procedure.',
      doc_date: '2026-02-01',
      section_path: 'SOP > Ward',
      privacy_bucket: 'BUCKET_2_WA_HEALTH_SOP_LOCAL',
      phi_flags: 0,
    },
    {
      doc_id: 'b3-doc',
      title: 'Quarantined B3 Doc',
      text: 'Must never leave local.',
      doc_date: '2026-03-01',
      section_path: 'Private',
      privacy_bucket: 'BUCKET_3_CONFIDENTIAL',
      phi_flags: 1,
    },
  ];
  const callTool = async (route, tool, args, opts) => {
    calls.push({ route, tool, args, opts });
    // Even if an upstream ignores bucket_filter and returns mixed buckets, the adapter and core must fail-closed filter on cloud.
    return { content: [{ type: 'text', text: JSON.stringify({ results: fakeHits }) }] };
  };
  const { adapters } = makeLocalAdapters({ callTool, runFile: async () => '[]', paths: { ...DEFAULT_PATHS, home: os.tmpdir() }, nameIndex: noIndex });
  assert.equal(adapters.clinical_rag.timeoutMs, 11_000);

  // 1. Local search gets all buckets and caches under local key.
  const localOut = await runSearch({ query: 'guideline', sources: ['clinical_rag'] }, { door: 'local', adapters, estop: noEstop });
  assert.equal(calls.length, 1);
  assert.equal(calls[0].args.bucket_filter, 'all');
  assert.equal(calls[0].opts.timeoutMs, 11_000);
  assert.equal(localOut.results.length, 8);
  const b1Local = localOut.results.find(r => r.title === 'Public Clinical Guideline');
  assert.equal(b1Local.date, '2025-06-15T00:00:00.000Z');
  assert.equal(b1Local.path, 'Section 2 > Monitoring');
  assert.equal(b1Local.link, null);
  assert.equal(b1Local.privacy_bucket, undefined, 'internal fields stripped from results');
  assert.equal(b1Local.phi_flags, undefined, 'internal fields stripped from results');
  const b1UrlLocal = localOut.results.find(r => r.title === 'Public Reference With URL');
  assert.equal(b1UrlLocal.date, '2027-01-10T00:00:00.000Z');
  assert.equal(b1UrlLocal.link, 'https://example.org/guideline.pdf');
  assert.equal(b1UrlLocal.path, undefined, 'path omitted when URL link exists');

  // 2. Cloud search with same query MUST NOT reuse local cache entry and MUST pass public_only + drop non-B1/flagged records.
  const cloudOut = await runSearch({ query: 'guideline', sources: ['clinical_rag'] }, { door: 'cloud', adapters, estop: noEstop });
  assert.equal(calls.length, 2, 'cloud door does not reuse local clinical_rag cache');
  assert.equal(calls[1].args.bucket_filter, 'public_only');
  assert.deepEqual(cloudOut.results.map(r => r.title).sort(), ['Public Clinical Guideline', 'Public Reference With URL']);
  for (const r of cloudOut.results) {
    assert.equal(r.privacy_bucket, undefined);
    assert.equal(r.phi_flags, undefined);
  }

  // 3. Core post-adapter fail-closed guard drops raw non-B1, non-empty phi_flags, and missing/null/blank phi_flags even when adapter returns them directly.
  const rawCloud = await runSearch(
    { query: 'guideline', sources: ['clinical_rag'] },
    {
      door: 'cloud',
      estop: noEstop,
      cache: false,
      adapters: {
        clinical_rag: async () => [
          { title: 'Clean B1', snippet: 'safe', privacy_bucket: 'BUCKET_1_PUBLIC_LITERATURE_COLAB_OK', phi_flags: 0 },
          { title: 'Clean B1 String Zero', snippet: 'safe', privacy_bucket: 'BUCKET_1_PUBLIC_LITERATURE_COLAB_OK', phi_flags: '0' },
          { title: 'Clean B1 Empty JSON Array', snippet: 'safe', privacy_bucket: 'BUCKET_1_PUBLIC_LITERATURE_COLAB_OK', phi_flags: '[]' },
          { title: 'Clean B1 False', snippet: 'safe', privacy_bucket: 'BUCKET_1_PUBLIC_LITERATURE_COLAB_OK', phi_flags: false },
          { title: 'Missing Bucket', snippet: 'unsafe' },
          { title: 'B2 Leak', snippet: 'unsafe', privacy_bucket: 'BUCKET_2_WA_HEALTH_SOP_LOCAL', phi_flags: 0 },
          { title: 'PHI Flagged', snippet: 'unsafe', privacy_bucket: 'BUCKET_1_PUBLIC_LITERATURE_COLAB_OK', phi_flags: ['name'] },
          { title: 'Missing PHI Flags', snippet: 'unsafe', privacy_bucket: 'BUCKET_1_PUBLIC_LITERATURE_COLAB_OK' },
          { title: 'Null PHI Flags', snippet: 'unsafe', privacy_bucket: 'BUCKET_1_PUBLIC_LITERATURE_COLAB_OK', phi_flags: null },
          { title: 'Blank PHI Flags', snippet: 'unsafe', privacy_bucket: 'BUCKET_1_PUBLIC_LITERATURE_COLAB_OK', phi_flags: '   ' },
        ],
      },
    },
  );
  assert.deepEqual(rawCloud.results.map(r => r.title).sort(), [
    'Clean B1',
    'Clean B1 Empty JSON Array',
    'Clean B1 False',
    'Clean B1 String Zero',
  ]);
  assert.equal(rawCloud.dropped.patient, 4);
  assert.equal(rawCloud.dropped.excluded_path, 2);

  // 4. Direct helper boundary checks: require an explicitly supported clean phi_flags value.
  for (const clean of [0, false, [], '0', 'false', '[]', ' [] ', 'FALSE']) {
    assert.equal(isExplicitlyCleanPhiFlags(clean), true, `clean: ${JSON.stringify(clean)}`);
    assert.equal(isCloudSafeClinicalRagRecord({ privacy_bucket: 'BUCKET_1_PUBLIC_LITERATURE_COLAB_OK', phi_flags: clean }), true);
  }
  for (const unsafe of [undefined, null, '', '   ', true, 1, -1, Number.NaN, ['umrn'], '1', 'true', 'null', '{}', {}]) {
    assert.equal(isExplicitlyCleanPhiFlags(unsafe), false, `unsafe: ${String(unsafe)}`);
    assert.equal(isCloudSafeClinicalRagRecord({ privacy_bucket: 'BUCKET_1_PUBLIC_LITERATURE_COLAB_OK', phi_flags: unsafe }), false);
  }
});
