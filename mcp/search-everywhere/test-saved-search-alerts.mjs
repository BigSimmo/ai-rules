// Saved-search alerts: made-up results only.
import assert from 'node:assert/strict';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import {
  AGENT_OPS_PROJECT_ID,
  PAPERCLIP_COMPANY_ID,
  PAPERCLIP_SEARCHES,
  SAVED_SEARCHES,
  TODOIST_SEARCHES,
  UNCONFIRMED_CREATE,
  awstDate,
  checkpointAlerts,
  checkpointTodoistAlerts,
  makeHubClient,
  recordAlertReceipt,
  runAlerts,
  runMain,
  seedTodoistState,
  todoistStatePathFor,
} from './saved-search-alerts.mjs';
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
  assert.ok(!PAPERCLIP_SEARCHES.some(s => s.key === 'renewals'));
  assert.deepEqual(TODOIST_SEARCHES.map(s => s.key), ['renewals']);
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

function checkpointFixture(t) {
  const folder = mkdtempSync(join(tmpdir(), 'saved-search-'));
  t.after(() => rmSync(folder, { recursive: true, force: true }));
  const file = join(folder, 'state.json');
  const original = JSON.stringify({ seen: [], lastRun: '2026-12-01' });
  writeFileSync(file, original);
  return { file, todoistFile: todoistStatePathFor(file), original, res: { create: { title: 'fixture text' }, nextState: { seen: ['hash'], lastRun: '2026-12-02' } } };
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

test('personal renewal hits route to Todoist metadata-only with zero subject text (29 Dec 2026)', async () => {
  const rows = [
    { q: 'invoice', source: 'mail_personal', title: 'Failed Libro.fm membership payment', snippet: 'SECRET BODY', date: '2026-12-28T01:00:00Z' },
    { q: 'due', source: 'mail_personal', title: 'Invoice for patient John Smith, oncology appointment', date: '2026-12-28T02:00:00Z' },
    { q: 'expiry', source: 'mail_personal', title: `Invoice ${'x'.repeat(210)} sk-ant-api03-1234567890abcdefghijklmnop`, date: '2026-12-28T03:00:00Z' },
    { q: 'renewal', source: 'calendar_personal', title: 'John Smith UMRN 12345678', date: '2026-12-29T01:00:00Z' },
  ];
  const res = await runAlerts({
    client: fakeClient(rows),
    state: { lastRun: '2026-12-27T23:30:00Z', seen: [] },
    now: new Date('2026-12-28T23:30:00Z'),
    searches: TODOIST_SEARCHES,
  });
  assert.equal(res.create, null);
  assert.equal(res.total, 4);
  assert.equal(res.todoistCreates.length, 2, 'deduplicated per source + date');
  assert.deepEqual(
    res.todoistCreates.map(item => item.content).sort(),
    [
      'Check personal calendar renewal alert (2026-12-29)',
      'Check personal email renewal alert (2026-12-28)',
    ],
  );
  for (const item of res.todoistCreates) {
    assert.equal(item.due_date, '2026-12-29');
    assert.ok(!/Libro|SECRET|John|oncology|UMRN|12345678|sk-ant-/.test(item.content + ' ' + item.description));
  }
});

test('Todoist and Paperclip checkpoints stay completely isolated and race-free (Codex review)', async t => {
  const { file, todoistFile, original } = checkpointFixture(t);
  writeFileSync(todoistFile, original);

  const paperclipRes = await runAlerts({
    client: fakeClient([{ q: 'sk-ant-', source: 'pc_files', title: 'leak.txt', path: 'C:\\demo\\leak.txt' }]),
    state: JSON.parse(original),
    now: new Date('2026-12-28T23:30:00Z'),
    searches: PAPERCLIP_SEARCHES,
  });
  const todoistRes = await runAlerts({
    client: fakeClient([{ q: 'invoice', source: 'mail_personal', title: 'Renewal', date: '2026-12-28T01:00:00Z' }]),
    state: JSON.parse(original),
    now: new Date('2026-12-28T23:30:00Z'),
    searches: TODOIST_SEARCHES,
  });

  // Concurrent checkpoints write separate files and never overwrite each other.
  let pendingDuringWrite = false;
  const [pStatus, tStatus] = await Promise.all([
    checkpointAlerts(file, original, paperclipRes, {
      async createTask() {
        await new Promise(resolve => setImmediate(resolve));
        return { id: 'aaaaaaaa-0000-4000-8000-000000000009' };
      },
    }),
    checkpointTodoistAlerts(todoistFile, original, todoistRes, {
      async createTodoistTask() {
        pendingDuringWrite = existsSync(todoistFile + '.pending');
        await new Promise(resolve => setImmediate(resolve));
        return { id: 'todoist-1' };
      },
    }),
  ]);
  assert.equal(pStatus, 'confirmed');
  assert.equal(tStatus, 'todoist_confirmed');
  assert.equal(pendingDuringWrite, true, 'todoist .pending stays until durable commit');
  assert.equal(existsSync(file + '.pending'), false);
  assert.equal(existsSync(todoistFile + '.pending'), false);
  assert.equal(JSON.parse(readFileSync(file, 'utf8')).ownAlertKeys.length, 1);
  assert.equal(JSON.parse(readFileSync(todoistFile, 'utf8')).seen.length, 1);

  // Paperclip .pending never blocks Todoist; non-EEXIST Todoist lock error never touches Paperclip.
  const f2 = checkpointFixture(t);
  writeFileSync(f2.file + '.pending', '{}');
  assert.equal(
    await checkpointTodoistAlerts(f2.todoistFile, null, todoistRes, { async createTodoistTask() { return { id: 'todoist-2' }; } }),
    'todoist_confirmed',
  );
  // Malformed / missing / non-string / blank task ID receipts leave Todoist .pending reserved instead of advancing state.
  for (const badReceipt of [{}, { id: true }, { id: '   ' }, { id: '' }, { id: 123 }, null, undefined]) {
    const fBad = checkpointFixture(t);
    assert.equal(
      await checkpointTodoistAlerts(fBad.todoistFile, null, todoistRes, { async createTodoistTask() { return badReceipt; } }),
      'pending',
    );
    assert.equal(existsSync(fBad.todoistFile + '.pending'), true);
    assert.equal(existsSync(fBad.todoistFile), false);
  }
  const f3 = checkpointFixture(t);
  mkdirSync(f3.todoistFile + '.pending');
  assert.equal(
    await checkpointTodoistAlerts(f3.todoistFile, null, todoistRes, { async createTodoistTask() {} }),
    'pending',
  );
  assert.equal(existsSync(f3.file + '.pending'), false);
  assert.equal(
    await checkpointAlerts(f3.file, f3.original, paperclipRes, {
      async createTask() { return { id: 'aaaaaaaa-0000-4000-8000-000000000010' }; },
    }),
    'confirmed',
  );
});

test('seedTodoistState preserves legacy renewal cursor on upgrade and stays empty on fresh install', async () => {
  assert.deepEqual(seedTodoistState(null), {});
  assert.deepEqual(seedTodoistState({}), {});
  const legacy = {
    lastRun: '2026-12-28T23:30:00Z',
    watermarks: { renewals: '2026-12-27T23:30:00Z', agent_errors: '2026-12-28T23:30:00Z' },
    seen: ['already-seen-hash'],
  };
  const seeded = seedTodoistState(legacy);
  assert.equal(seeded.lastRun, '2026-12-27T23:30:00Z');
  assert.deepEqual(seeded.watermarks, { renewals: '2026-12-27T23:30:00Z' });
  assert.deepEqual(seeded.seen, ['already-seen-hash']);
  const res = await runAlerts({
    client: fakeClient([{ q: 'invoice', source: 'mail_personal', title: 'Fresh post-upgrade renewal', date: '2026-12-29T01:00:00Z' }]),
    state: seeded,
    now: new Date('2026-12-29T23:30:00Z'),
    searches: TODOIST_SEARCHES,
  });
  assert.equal(res.first, false);
  assert.equal(res.todoistCreates.length, 1);
  assert.equal(res.todoistCreates[0].content, 'Check personal email renewal alert (2026-12-29)');
});

test('runMain captures pre-run state before Paperclip writes (fresh install + legacy upgrade)', async t => {
  const folder1 = mkdtempSync(join(tmpdir(), 'se-fresh-'));
  const folder2 = mkdtempSync(join(tmpdir(), 'se-upgrade-'));
  t.after(() => {
    rmSync(folder1, { recursive: true, force: true });
    rmSync(folder2, { recursive: true, force: true });
  });

  // Fresh install: Paperclip writes statePath first, yet Todoist must still treat this as a baseline (0 creates).
  let freshTodoistCreates = 0;
  const freshSummary = await runMain({
    dry: false,
    statePath: join(folder1, 'state.json'),
    todoistStatePath: join(folder1, 'state.todoist.json'),
    now: new Date('2026-12-29T23:30:00Z'),
    client: {
      ...fakeClient([{ q: 'invoice', source: 'mail_personal', title: 'Old renewal', date: '2026-12-28T01:00:00Z' }]),
      async createTask() { return { id: 'aaaaaaaa-0000-4000-8000-000000000020' }; },
      async createTodoistTask() { freshTodoistCreates += 1; return { id: 'todoist-fresh' }; },
    },
  });
  assert.equal(freshSummary.todoist_tasks, 0);
  assert.equal(freshTodoistCreates, 0);

  // Legacy upgrade without watermarks.renewals: Paperclip advances state.json, yet Todoist must still see the old lastRun.
  const upgradeState = join(folder2, 'state.json');
  writeFileSync(upgradeState, JSON.stringify({ lastRun: '2026-12-28T23:30:00Z', seen: [] }));
  let upgradeTodoistCreates = 0;
  const upgradeSummary = await runMain({
    dry: false,
    statePath: upgradeState,
    todoistStatePath: join(folder2, 'state.todoist.json'),
    now: new Date('2026-12-29T23:30:00Z'),
    client: {
      ...fakeClient([{ q: 'invoice', source: 'mail_personal', title: 'Fresh renewal', date: '2026-12-29T01:00:00Z' }]),
      async createTask() { return { id: 'aaaaaaaa-0000-4000-8000-000000000021' }; },
      async createTodoistTask() { upgradeTodoistCreates += 1; return { id: 'todoist-upgrade' }; },
    },
  });
  assert.equal(upgradeSummary.todoist_tasks, 1);
  assert.equal(upgradeTodoistCreates, 1);
  assert.equal(upgradeSummary.todoist_status, 'todoist_confirmed');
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
