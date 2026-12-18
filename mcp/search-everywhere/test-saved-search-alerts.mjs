// Saved-search alerts: made-up results only.
import assert from 'node:assert/strict';
import test from 'node:test';
import { AGENT_OPS_PROJECT_ID, PAPERCLIP_COMPANY_ID, SAVED_SEARCHES, UNCONFIRMED_CREATE, awstDate, makeHubClient, recordAlertReceipt, runAlerts } from './saved-search-alerts.mjs';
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
