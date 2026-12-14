// Saved-search alerts: made-up results only.
import assert from 'node:assert/strict';
import test from 'node:test';
import { AGENT_OPS_PROJECT_ID, PAPERCLIP_COMPANY_ID, SAVED_SEARCHES, awstDate, runAlerts } from './saved-search-alerts.mjs';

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

test('nothing new means no task; failed sources are reported by name only', async () => {
  const c = { search: async (a) => ({ sources: Object.fromEntries(a.sources.map(s => [s, { status: 'timeout' }])), results: [] }) };
  const res = await runAlerts({ client: c, state: { lastRun: '2026-12-13T23:30:00Z', seen: [] } });
  assert.equal(res.create, null);
  assert.ok(res.problems.includes('agent_errors/paperclip: timeout'));
  assert.equal(awstDate(new Date('2026-12-14T16:30:00Z')), '2026-12-15');
});
