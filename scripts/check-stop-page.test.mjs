// Made-up answers only: this never touches the real page and never sets or lifts a stop.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync, symlinkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { checkStopPage, readAnswer, stopPage } from './check-stop-page.mjs';

const NOW = Date.parse('2026-12-24T11:00:00Z');
const ok = { stopped: false, corrupt: false, effective_expiry: null, server_time: '2026-12-24T10:59:59.500Z' };
const answer = (change) => readAnswer(JSON.stringify({ ...ok, ...change }), NOW).state;

test('only a fresh, complete "not stopped" is a go', () => {
  assert.equal(answer({}), 'go');
  assert.equal(answer({ stopped: true }), 'stopped');
  assert.equal(answer({ stopped: true, corrupt: true, server_time: null }), 'stopped');
  for (const bad of [{ corrupt: true }, { corrupt: undefined }, { stopped: undefined }, { stopped: 'false' }, { stopped: 0 }, { stopped: null },
    { server_time: undefined }, { server_time: 'now' }, { server_time: '2026-12-24' }, { server_time: '2026-12-24T10:57:00Z' }, { server_time: '2026-12-24T11:03:00Z' }]) {
    assert.equal(answer(bad), 'unreadable', JSON.stringify(bad));
  }
  for (const text of ['', 'null', '[]', '"go"', '<html>', '{"stopped":false']) assert.equal(readAnswer(text, NOW).state, 'unreadable', text);
});

test('the address comes from the one record of it, and no address holds the change', async () => {
  const url = new URL(stopPage());
  assert.equal(url.protocol, 'https:');
  assert.match(url.hostname, /^edge\./);
  assert.equal(url.pathname, '/api/estop/state');
  const never = () => { throw new Error('asked a page with no address'); };
  assert.equal((await checkStopPage({ page: () => stopPage(new URL('file:///no-such-manifest.json')), fetch: never })).state, 'unreadable');
});

test('a page that is down, slow, moved or too long holds the change', async () => {
  const check = (fetch, timeoutMs) => checkStopPage({ fetch, now: () => NOW, timeoutMs }).then((r) => r.state);
  const asked = [];
  assert.equal(await check(async (url, init) => { asked.push([url, init.redirect]); return Response.json(ok); }), 'go');
  assert.deepEqual(asked, [[stopPage(), 'error']]);
  assert.equal(await check(async () => Response.json({ ...ok, stopped: true })), 'stopped');
  for (const status of [403, 404, 500, 503]) assert.equal(await check(async () => Response.json(ok, { status })), 'unreadable', String(status));
  assert.equal(await check(async () => { throw new TypeError('fetch failed'); }), 'unreadable');
  assert.equal(await check(async () => new Response(JSON.stringify({ ...ok, pad: 'x'.repeat(70_000) }))), 'unreadable');
  // AbortSignal.timeout does not keep Node running by itself, and this made-up page opens no connection that would.
  const keepRunning = setTimeout(() => {}, 5_000);
  assert.equal(await check((_url, { signal }) => new Promise((_, no) => { signal.addEventListener('abort', () => no(signal.reason)); }), 20), 'unreadable');
  clearTimeout(keepRunning);
});

test('run through a linked folder it still checks, and never exits 0 without saying GO', () => {
  const dir = mkdtempSync(join(tmpdir(), 'stop-page-'));
  try {
    const link = join(dir, 'linked');
    symlinkSync(fileURLToPath(new URL('.', import.meta.url)), link, 'junction');
    // This preload replaces fetch with a refusal, so the real page is not asked.
    const refuse = 'data:text/javascript,globalThis.fetch=async()=>{throw new TypeError("refused")}';
    const run = spawnSync(process.execPath, ['--import', refuse, join(link, 'check-stop-page.mjs')], { encoding: 'utf8' });
    assert.match(run.stdout, /^HOLD: /);
    assert.equal(run.status, 3);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
