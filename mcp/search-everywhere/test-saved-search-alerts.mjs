// Saved-search alerts: made-up results only.
import assert from 'node:assert/strict';
import test from 'node:test';
import { AGENT_OPS_PROJECT_ID, PAPERCLIP_COMPANY_ID, SAVED_SEARCHES, UNCONFIRMED_CREATE, checkpointAlerts, awstDate, makeHubClient, recordAlertReceipt, runAlerts } from './saved-search-alerts.mjs';
import { paperclipIssueKey } from './core.mjs';

const fakeClient = (rows) => {
  const calls = [];
  return {
    calls,
    search: async (args) => {
      calls.push(args);
      return { sources: Object.fromEntries(args.sources.map(s => [s, { status: 'ok' }])), results: rows.filter(r => args.sources.includes(r.source) && r.q === args.query) };
    },
  };
};

test('renewals never ask WA Health; Crosswalk is never an output', () => {
  const all = SAVED_SEARCHES.flatMap(s => s.sources);
  assert.ok(!all.some(s => /wa_health/.test(s)));
  assert.deepEqual(SAVED_SEARCHES.find(s => s.key === 'renewals').sources, ['mail_personal', 'calendar_personal']);
});

test('first run records a baseline and creates no task', async () => {
  const c = fakeClient([{ q: 'renewal', source: 'mail_personal', title: 'Made-up renewal' }]);
  const res = await runAlerts({ client: c, state: {}, now: new Date('2026-12-14T23:30:00Z') });
  assert.equal(res.create, null);
  assert.equal(res.first, true);
  assert.equal(res.nextState.seen.length, 1);
});

test('only new results make one task, titles only, in Agent Ops, dated in AWST', async () => {
  const rows = [
    { q: 'renewal', source: 'mail_personal', title: 'Made-up renewal', snippet: 'SECRET BODY', date: '2026-12-14T01:00:00Z' },
    { q: 'ghp_', source: 'github', title: 'BigSimmo/demo: x.env.example', snippet: 'ghp_made_up_value', link: 'https://github.com/BigSimmo/demo/blob/x/x.env.example' },
    { q: 'failed', source: 'paperclip', title: 'Made-up agent run failed', id: 'JOSA-1' },
  ];
  const c = fakeClient(rows);
  const base = await runAlerts({ client: c, state: {}, now: new Date('2026-12-13T23:30:00Z') });
  const c2 = fakeClient([...rows, { q: 'timeout', source: 'notes', title: 'Made-up timeout note' }]);
  const res = await runAlerts({ client: c2, state: base.nextState, now: new Date('2026-12-14T23:30:00Z') });
  assert.equal(res.total, 1);
  assert.equal(res.create.title, 'Saved-search alerts, 2026-12-15');
  assert.equal(res.create.companyId, PAPERCLIP_COMPANY_ID);
  assert.equal(res.create.projectId, AGENT_OPS_PROJECT_ID);
  assert.ok(!('assigneeAgentId' in res.create) && !('assigneeUserId' in res.create), 'unassigned');
  assert.ok(res.create.description.includes('Made-up timeout note'));
  assert.ok(!res.create.description.includes('SECRET BODY') && !res.create.description.includes('ghp_made_up_value'));
  // Searches after the first use the last run as since (key leaks excepted: code has no date).
  assert.ok(c2.calls.filter(a => a.sources.includes('paperclip')).every(a => a.since === '2026-12-13'));
  assert.ok(c2.calls.filter(a => a.sources.includes('github')).every(a => a.since === undefined));
});

test('key-leak lines name the pattern and path, never a value', async () => {
  const leak = { q: 'sk-ant-', source: 'pc_files', title: 'notes.txt', path: 'C:\\Users\\x\\Documents\\notes.txt', snippet: 'sk-ant-made-up' };
  const res = await runAlerts({ client: fakeClient([leak]), state: { lastRun: '2026-12-13T23:30:00Z', seen: [] }, now: new Date('2026-12-14T23:30:00Z') });
  const line = res.create.description.split('\n').find(l => l.includes('notes.txt'));
  assert.ok(line.includes('matched "sk-ant-"') && line.includes('Documents'));
  assert.ok(!res.create.description.includes('sk-ant-made-up'));
});

test('saved-search tasks label GitHub titles even when the hub omits the trust field', async () => {
  const row = {
    q: 'api_key', source: 'github', title: 'Fixture repository title',
    link: 'https://github.com/example/fixture/issues/7', snippet: 'Fixture body must not appear',
  };
  const state = { lastRun: '2026-12-13T23:30:00Z', seen: [] };
  const res = await runAlerts({ client: fakeClient([row]), state, now: new Date('2026-12-14T23:30:00Z') });
  assert.ok(res.create.description.includes('[github] Untrusted source text: Fixture repository title'));
  assert.ok(res.create.description.includes(row.link));
  assert.ok(!res.create.description.includes(row.snippet));
  const repeat = await runAlerts({
    client: fakeClient([{ ...row, contentTrust: 'untrusted' }]),
    state: res.nextState, now: new Date('2026-12-15T23:30:00Z'),
  });
  assert.equal(repeat.create, null);
});

test('own alert receipts suppress only matching Paperclip issues across edits and searches', async () => {
  const ownId = 'aaaaaaaa-0000-4000-8000-000000000001';
  const organicId = 'aaaaaaaa-0000-4000-8000-000000000002';
  const title = 'Saved-search alerts, 2026-12-14';
  const hub = makeHubClient({ fetchImpl: async (_url, init) => {
    assert.equal(JSON.parse(init.body).params.name, 'paperclipCreateIssue');
    return Response.json({ result: { structuredContent: { id: ownId.toUpperCase(), identifier: 'TEST-1' } } });
  } });
  const state = { lastRun: '2026-12-13T23:30:00Z', seen: [] };
  assert.strictEqual(recordAlertReceipt(state, { identifier: 'TEST-1', title }), state);
  const recorded = recordAlertReceipt(state, await hub.createTask({ title }));
  assert.ok(!JSON.stringify(recorded).includes(ownId));
  const rows = [
    { q: 'failed', source: 'paperclip', title: 'Edited aggregate alert', paperclipIssueKey: paperclipIssueKey(ownId) },
    { q: 'timeout', source: 'paperclip', title: 'Renamed aggregate alert', paperclipIssueKey: paperclipIssueKey(ownId) },
    { q: 'failed', source: 'paperclip', title, paperclipIssueKey: paperclipIssueKey(organicId) },
    { q: 'failed', source: 'paperclip', title: 'Legacy alert without receipt' },
    { q: 'timeout', source: 'notes', title: 'Original incident', paperclipIssueKey: paperclipIssueKey(ownId) },
  ];
  const result = await runAlerts({ client: fakeClient(rows), state: recorded, now: new Date('2026-12-14T23:30:00Z') });
  assert.equal(result.total, 3);
  assert.ok(result.create.description.includes(title));
  assert.ok(result.create.description.includes('Legacy alert without receipt'));
  assert.ok(result.create.description.includes('Original incident'));
  assert.ok(!result.create.description.includes('aggregate alert'));
  assert.deepEqual(result.nextState.ownAlertKeys, recorded.ownAlertKeys);
});

test('distinguishes explicit wrapper success without an identity from ambiguous creation', async () => {
  const result = await runAlerts({
    client: fakeClient([{ q: 'failed', source: 'notes', title: 'Fixture incident' }]),
    state: { lastRun: '2026-12-13T23:30:00Z', seen: [] },
  });
  const responses = [new Response('', { status: 200 }), new Response('{not a receipt}'),
    Response.json({ result: { content: [{ type: 'text', text: 'Issue accepted' }] } }),
    Response.json({ result: { content: [{ type: 'text', text: '{}' }] } })];
  for (const response of responses) {
    const client = makeHubClient({ fetchImpl: async () => response });
    assert.equal(await client.createTask(result.create), UNCONFIRMED_CREATE);
  }
  const accepted = makeHubClient({ fetchImpl: async () => Response.json({
    result: { isError: false, content: [{ type: 'text', text: 'Issue accepted' }] },
  }) });
  const created = await accepted.createTask(result.create);
  assert.notEqual(created, UNCONFIRMED_CREATE);
  assert.strictEqual(recordAlertReceipt(result.nextState, created), result.nextState);
  assert.equal(result.nextState.seen.length, 1);
  const rejected = makeHubClient({ fetchImpl: async () => Response.json({ result: { isError: true } }) });
  await assert.rejects(rejected.createTask(result.create), /tool error/);
});

test('nothing new means no task; failed sources are reported by name only', async () => {
  const c = { search: async (a) => ({ sources: Object.fromEntries(a.sources.map(s => [s, { status: 'timeout' }])), results: [] }) };
  const res = await runAlerts({ client: c, state: { lastRun: '2026-12-13T23:30:00Z', seen: [] } });
  assert.equal(res.create, null);
  assert.ok(res.problems.includes('agent_errors/paperclip: timeout'));
  assert.equal(awstDate(new Date('2026-12-14T16:30:00Z')), '2026-12-15');
});

test('a failed search keeps its old watermark; a working one moves on (Codex review)', async () => {
  const mk = () => { const calls = []; return { calls, search: async (a) => { calls.push(a); const down = a.sources.includes('paperclip'); return { sources: Object.fromEntries(a.sources.map(s => [s, { status: down ? 'timeout' : 'ok' }])), results: [] }; } }; };
  const r1 = await runAlerts({ client: mk(), state: { lastRun: '2026-12-13T23:30:00Z', seen: [] }, now: new Date('2026-12-14T23:30:00Z') });
  assert.equal(r1.nextState.watermarks.agent_errors, '2026-12-13T23:30:00Z');
  assert.equal(r1.nextState.watermarks.renewals, '2026-12-14T23:30:00.000Z');
  const c2 = mk();
  await runAlerts({ client: c2, state: r1.nextState, now: new Date('2026-12-15T23:30:00Z') });
  assert.equal(c2.calls.find(x => x.sources.includes('paperclip')).since, '2026-12-13');
  assert.equal(c2.calls.find(x => x.sources.includes('mail_personal')).since, '2026-12-14');
});

test('same-subject mail on different days counts as new (Codex review)', async () => {
  const rows = [{ q: 'invoice', source: 'mail_personal', title: 'Made-up invoice', date: '2026-12-10T01:00:00Z' }];
  const state = { lastRun: '2026-12-13T23:30:00Z', seen: [] };
  const a = await runAlerts({ client: fakeClient(rows), state, now: new Date('2026-12-14T23:30:00Z') });
  assert.equal(a.total, 1);
  const b = await runAlerts({ client: fakeClient([{ ...rows[0], date: '2026-12-20T01:00:00Z' }]), state: a.nextState, now: new Date('2026-12-21T23:30:00Z') });
  assert.equal(b.total, 1);
  const again = await runAlerts({ client: fakeClient([{ ...rows[0], date: '2026-12-20T01:00:00Z' }]), state: b.nextState, now: new Date('2026-12-22T23:30:00Z') });
  assert.equal(again.total, 0);
});

test('a structured creation ID wins over empty text payloads', async () => {
  const id = 'aaaaaaaa-0000-4000-8000-000000000003';
  for (const text of ['{}', 'null', 'accepted']) {
    const client = makeHubClient({ fetchImpl: async () => Response.json({
      result: { isError: false, structuredContent: { id }, content: [{ type: 'text', text }] },
    }) });
    assert.equal((await client.createTask({})).id, id);
  }
});

import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

function checkpointFixture(t) {
  const folder = mkdtempSync(join(tmpdir(), 'saved-search-'));
  t.after(() => rmSync(folder, { recursive: true, force: true }));
  const file = join(folder, 'state');
  const original = JSON.stringify({ seen: [], lastRun: '2026-12-01' });
  writeFileSync(file, original);
  return { file, original, res: { create: { title: 'fixture text' }, nextState: { seen: ['hash'], lastRun: '2026-12-02' } } };
}

test('ambiguous dispatch stays reserved after a reset or a gateway timeout', async t => {
  for (const failure of ['reset', 'timeout', 'empty']) {
    const { file, original, res } = checkpointFixture(t);
    let calls = 0;
    const client = makeHubClient({ fetchImpl: async () => {
      calls++;
      if (failure === 'reset') throw new Error('connection reset');
      return new Response('', { status: failure === 'timeout' ? 504 : 200 });
    } });
    assert.equal(await checkpointAlerts(file, original, res, client), 'pending');
    assert.equal(await checkpointAlerts(file, original, res, client), 'pending');
    assert.equal(calls, 1);
    assert.equal(readFileSync(file, 'utf8'), original);
    const intent = readFileSync(file + '.pending', 'utf8');
    assert.ok(!intent.includes(res.create.title));
    assert.equal(JSON.parse(intent).requestHash.length, 64);
  }
});

test('two sends with the same checkpoint cannot both dispatch', async t => {
  for (let i = 0; i < 20; i++) {
    const { file, original, res } = checkpointFixture(t);
    let calls = 0;
    const client = { async createTask() {
      calls++;
      assert.ok(existsSync(file + '.pending'));
      await new Promise(resolve => setImmediate(resolve));
      return { id: 'aaaaaaaa-0000-4000-8000-000000000004' };
    } };
    const run = () => checkpointAlerts(file, original, res, client);
    assert.deepEqual((await Promise.all([run(), run()])).sort(), ['confirmed', 'pending']);
    assert.equal(await run(), 'superseded');
    assert.equal(calls, 1);
    assert.equal(JSON.parse(readFileSync(file, 'utf8')).ownAlertKeys.length, 1);
    assert.equal(existsSync(file + '.pending'), false);
  }
});

test('personal renewal mail/calendar hits route to Todoist only, never Paperclip (29 Dec 2026)', async () => {
  const rows = [
    { q: 'invoice', source: 'mail_personal', title: 'Failed Libro.fm membership payment', snippet: 'SECRET BODY', date: '2026-12-28T01:00:00Z' },
  ];
  const res = await runAlerts({ client: fakeClient(rows), state: { lastRun: '2026-12-27T23:30:00Z', seen: [] }, now: new Date('2026-12-28T23:30:00Z') });
  assert.equal(res.create, null);
  assert.equal(res.todoistCreates.length, 1);
  assert.equal(res.todoistCreates[0].due_date, '2026-12-29');
  assert.ok(!res.todoistCreates[0].content.includes('SECRET BODY'));
  assert.ok(res.todoistCreates[0].content.includes('Failed Libro.fm membership payment'));
});

test('Todoist failure stays isolated from Paperclip technical alerts (Codex review)', async t => {
  const { file, original } = checkpointFixture(t);
  const startState = JSON.parse(original);
  const rows = [
    { q: 'invoice', source: 'mail_personal', title: 'Failed renewal notice', date: '2026-12-28T01:00:00Z' },
    { q: 'sk-ant-', source: 'pc_files', title: 'leak.txt', path: 'C:\\demo\\leak.txt' },
  ];
  const res = await runAlerts({ client: fakeClient(rows), state: startState, now: new Date('2026-12-28T23:30:00Z') });
  assert.equal(res.todoistCreates.length, 1);
  assert.ok(res.create);
  let paperclipCalls = 0;
  let todoistCalls = 0;
  const client = {
    async createTodoistTask() { todoistCalls++; throw new Error('todoist down'); },
    async createTask() { paperclipCalls++; return { id: 'aaaaaaaa-0000-4000-8000-000000000009' }; },
  };
  assert.equal(await checkpointAlerts(file, original, res, client), 'confirmed');
  assert.equal(todoistCalls, 1);
  assert.equal(paperclipCalls, 1);
  assert.equal(existsSync(file + '.pending'), false);
  assert.equal(existsSync(file + '.todoist.pending'), true);
  assert.ok(!readFileSync(file + '.todoist.pending', 'utf8').includes('Failed renewal notice'));
  const saved = JSON.parse(readFileSync(file, 'utf8'));
  assert.equal(saved.ownAlertKeys.length, 1);
  assert.equal(saved.seen.length, 1, 'only the confirmed technical key is marked seen');
  assert.equal(saved.watermarks.renewals, '2026-12-01', 'renewals watermark stays unadvanced on Todoist failure');

  // A subsequent run with another technical hit still delivers to Paperclip and does not retry Todoist.
  const nextRes = await runAlerts({
    client: fakeClient([
      { q: 'invoice', source: 'mail_personal', title: 'Failed renewal notice', date: '2026-12-28T01:00:00Z' },
      { q: 'ghp_', source: 'pc_files', title: 'second.txt', path: 'C:\\demo\\second.txt' },
    ]),
    state: saved,
    now: new Date('2026-12-29T23:30:00Z'),
  });
  assert.equal(await checkpointAlerts(file, readFileSync(file, 'utf8'), nextRes, client), 'confirmed');
  assert.equal(todoistCalls, 1, 'ambiguous Todoist write is not retried while .todoist.pending exists');
  assert.equal(paperclipCalls, 2, 'Paperclip technical alert is still delivered');
});

test('non-EEXIST Todoist reservation failure never blocks Paperclip technical alerts (Codex review)', async t => {
  const { file, original } = checkpointFixture(t);
  mkdirSync(file + '.todoist.pending');
  const res = await runAlerts({
    client: fakeClient([
      { q: 'invoice', source: 'mail_personal', title: 'Renewal invoice', date: '2026-12-28T01:00:00Z' },
      { q: 'sk-ant-', source: 'pc_files', title: 'key.txt', path: 'C:\\demo\\key.txt' },
    ]),
    state: JSON.parse(original),
    now: new Date('2026-12-28T23:30:00Z'),
  });
  let todoistCalls = 0;
  let paperclipCalls = 0;
  const client = {
    async createTodoistTask() { todoistCalls++; },
    async createTask() { paperclipCalls++; return { id: 'aaaaaaaa-0000-4000-8000-000000000010' }; },
  };
  assert.equal(await checkpointAlerts(file, original, res, client), 'confirmed');
  assert.equal(todoistCalls, 0);
  assert.equal(paperclipCalls, 1);
  assert.equal(existsSync(file + '.pending'), false);
});

test('todoistPending stays on disk until after durable checkpoint commit (Codex review)', async t => {
  const { file, original } = checkpointFixture(t);
  const res = await runAlerts({
    client: fakeClient([
      { q: 'invoice', source: 'mail_personal', title: 'Renewal invoice', date: '2026-12-28T01:00:00Z' },
      { q: 'sk-ant-', source: 'pc_files', title: 'key.txt', path: 'C:\\demo\\key.txt' },
    ]),
    state: JSON.parse(original),
    now: new Date('2026-12-28T23:30:00Z'),
  });
  let pendingDuringPaperclip = false;
  const client = {
    async createTodoistTask() {},
    async createTask() {
      pendingDuringPaperclip = existsSync(file + '.todoist.pending');
      return { id: 'aaaaaaaa-0000-4000-8000-000000000011' };
    },
  };
  assert.equal(await checkpointAlerts(file, original, res, client), 'confirmed');
  assert.equal(pendingDuringPaperclip, true, '.todoist.pending must stay reserved until statePath commits');
  assert.equal(existsSync(file + '.todoist.pending'), false, '.todoist.pending cleared after durable commit');

  // If Paperclip dispatch fails, .todoist.pending must remain on disk to prevent duplicate Todoist tasks on restart.
  const f2 = checkpointFixture(t);
  const res2 = await runAlerts({
    client: fakeClient([
      { q: 'invoice', source: 'mail_personal', title: 'Renewal invoice 2', date: '2026-12-28T01:00:00Z' },
      { q: 'sk-ant-', source: 'pc_files', title: 'key2.txt', path: 'C:\\demo\\key2.txt' },
    ]),
    state: JSON.parse(f2.original),
    now: new Date('2026-12-28T23:30:00Z'),
  });
  const failClient = {
    async createTodoistTask() {},
    async createTask() { throw new Error('paperclip down'); },
  };
  assert.equal(await checkpointAlerts(f2.file, f2.original, res2, failClient), 'pending');
  assert.equal(existsSync(f2.file + '.todoist.pending'), true);
});

test('renewals sent to Todoist redact secrets and sensitive identifiers (Codex review)', async t => {
  const rows = [
    { q: 'invoice', source: 'mail_personal', title: 'Invoice sk-ant-api03-1234567890abcdefghijklmnop due', date: '2026-12-28T01:00:00Z' },
    { q: 'invoice', source: 'mail_personal', title: 'Failed Libro.fm membership payment', date: '2026-12-28T02:00:00Z' },
    { q: 'renewal', source: 'mail_personal', title: 'John Smith UMRN 12345678 invoice', date: '2026-12-28T01:00:00Z' },
    { q: 'due', source: 'mail_personal', title: 'Invoice for patient John Smith, oncology appointment', date: '2026-12-28T01:00:00Z' },
    { q: 'expiry', source: 'mail_personal', title: `Invoice ${'x'.repeat(139)} John Smith UMRN 12345678`, date: '2026-12-28T01:00:00Z' },
  ];
  const res = await runAlerts({
    client: fakeClient(rows),
    state: { lastRun: '2026-12-27T23:30:00Z', seen: [] },
    now: new Date('2026-12-28T23:30:00Z'),
  });
  assert.equal(res.todoistCreates.length, 5);
  for (const item of res.todoistCreates) {
    assert.ok(!item.content.includes('sk-ant-api03-1234567890abcdefghijklmnop'));
    assert.ok(!item.content.includes('12345678'));
    assert.ok(!item.content.includes('John Smith'));
    assert.ok(!item.content.includes('oncology'));
  }
  assert.equal(
    res.todoistCreates.filter(item => item.content === 'Check personal email renewal alert (2026-12-28)').length,
    4,
  );
  assert.ok(
    res.todoistCreates.some(item => item.content === 'Check personal email: Failed Libro.fm membership payment (2026-12-28)'),
  );

  // A Todoist-only failure must never create the shared Paperclip .pending file.
  const { file, original } = checkpointFixture(t);
  const onlyRenewal = await runAlerts({
    client: fakeClient([{ q: 'invoice', source: 'mail_personal', title: 'Normal renewal', date: '2026-12-28T01:00:00Z' }]),
    state: JSON.parse(original),
    now: new Date('2026-12-28T23:30:00Z'),
  });
  assert.equal(onlyRenewal.create, null);
  assert.equal(await checkpointAlerts(file, original, onlyRenewal, { async createTodoistTask() { throw new Error('down'); } }), 'pending');
  assert.equal(existsSync(file + '.pending'), false, 'Todoist-only failure must not create Paperclip .pending');
  assert.equal(existsSync(file + '.todoist.pending'), true);
});

test('a new commit does not repeat a GitHub leak hit; a changed file or a new term does', async () => {
  const hit = (commit, blob, q = 'ghp_') => ({ q, source: 'github', title: 'BigSimmo/demo: src/a.py', link: `https://github.com/BigSimmo/demo/blob/${commit.repeat(40)}/src/a.py`, ...(blob && { blobSha: blob.repeat(40) }) });
  const run = (rows, state) => runAlerts({ client: fakeClient(rows), state, now: new Date('2026-12-14T23:30:00Z') });
  const a = await run([hit('1', 'a')], { lastRun: '2026-12-13T23:30:00Z', seen: [] });
  assert.equal(a.total, 1);
  assert.equal((await run([hit('2', 'a')], a.nextState)).total, 0);
  assert.equal((await run([hit('2', 'b')], a.nextState)).total, 1);
  assert.equal((await run([hit('2', 'a', 'sk-ant-')], a.nextState)).total, 1);
  // No content hash (an older hub): a new link is still reported.
  const old = await run([hit('1')], { lastRun: '2026-12-13T23:30:00Z', seen: [] });
  assert.equal((await run([hit('2')], old.nextState)).total, 1);
});
