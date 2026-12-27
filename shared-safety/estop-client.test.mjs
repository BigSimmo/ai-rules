import test from 'node:test';
import assert from 'node:assert/strict';
import { interpretEstopPayload, isAgentStopped, readEstop } from './estop-client.mjs';

const CLEAR = {
  ok: true,
  stopped: false,
  corrupt: false,
  expired: false,
  reason: null,
  agent_stops: { ok: true, corrupt: false, agents: [] },
};

function jsonResponse(status, body) {
  return {
    status,
    ok: status === 200,
    async json() {
      if (typeof body === 'string') return JSON.parse(body);
      return body;
    },
  };
}

test('interpretEstopPayload: clear global stop is not stopped', () => {
  const state = interpretEstopPayload(CLEAR);
  assert.equal(state.stopped, false);
  assert.equal(state.ok, true);
  assert.equal(isAgentStopped(state, 'agent-a'), false);
});

test('interpretEstopPayload: active global stop stops everyone', () => {
  const state = interpretEstopPayload({ ...CLEAR, stopped: true, reason: 'synthetic hold' });
  assert.equal(state.stopped, true);
  assert.equal(isAgentStopped(state, 'agent-a'), true);
  assert.equal(isAgentStopped(state, 'agent-b'), true);
});

test('interpretEstopPayload: missing required field fails closed', () => {
  for (const body of [
    { stopped: false, corrupt: false, agent_stops: CLEAR.agent_stops },
    { ok: true, corrupt: false, agent_stops: CLEAR.agent_stops },
    { ok: true, stopped: false, agent_stops: CLEAR.agent_stops },
    { ok: true, stopped: 'no', corrupt: false, agent_stops: CLEAR.agent_stops },
    null,
    [],
    'nope',
  ]) {
    const state = interpretEstopPayload(body);
    assert.equal(state.stopped, true, JSON.stringify(body));
    assert.equal(isAgentStopped(state, 'agent-a'), true);
  }
});

test('isAgentStopped: listed agent is stopped, others are not', () => {
  const state = interpretEstopPayload({
    ...CLEAR,
    agent_stops: {
      ok: true,
      corrupt: false,
      agents: [{ agent: 'docs-register', reason: 'synthetic', set_by: 'test', created_at: '2026-01-01T00:00:00.000Z' }],
    },
  });
  assert.equal(state.stopped, false);
  assert.equal(isAgentStopped(state, 'docs-register'), true);
  assert.equal(isAgentStopped(state, 'other-agent'), false);
});

test('isAgentStopped: corrupt or !ok agent_stops stops everyone', () => {
  const corrupt = interpretEstopPayload({
    ...CLEAR,
    agent_stops: { ok: false, corrupt: true, agents: [] },
  });
  assert.equal(isAgentStopped(corrupt, 'anyone'), true);
  const notOk = interpretEstopPayload({
    ...CLEAR,
    agent_stops: { ok: false, corrupt: false, agents: [] },
  });
  assert.equal(isAgentStopped(notOk, 'anyone'), true);
  const missing = interpretEstopPayload({ ok: true, stopped: false, corrupt: false });
  assert.equal(missing.stopped, false);
  assert.equal(isAgentStopped(missing, 'anyone'), true);
});

test('isAgentStopped: empty agent id fails closed', () => {
  const state = interpretEstopPayload(CLEAR);
  assert.equal(isAgentStopped(state, ''), true);
  assert.equal(isAgentStopped(state, '   '), true);
  assert.equal(isAgentStopped(null, 'agent-a'), true);
});

test('isAgentStopped: malformed or padded agent id fails closed as stopped', () => {
  const state = interpretEstopPayload(CLEAR);
  assert.equal(state.stopped, false);
  assert.equal(isAgentStopped(state, 'agent-a'), false);
  for (const bad of [' agent-a', 'agent-a ', ' agent-a ', 'agent a', '../x', '-lead', 'a'.repeat(65), 'a/b']) {
    assert.equal(isAgentStopped(state, bad), true, JSON.stringify(bad));
  }
  const listedMalformed = interpretEstopPayload({
    ...CLEAR,
    agent_stops: {
      ok: true,
      corrupt: false,
      agents: [{ agent: ' agent-a', reason: 'synthetic', set_by: 'test', created_at: '2026-01-01T00:00:00.000Z' }],
    },
  });
  assert.equal(isAgentStopped(listedMalformed, 'other-agent'), true);
});

test('isAgentStopped: missing global fields fail closed even on a raw object', () => {
  assert.equal(isAgentStopped({ ok: true, agent_stops: CLEAR.agent_stops }, 'agent-a'), true);
  assert.equal(isAgentStopped({ ok: true, stopped: false, agent_stops: CLEAR.agent_stops }, 'agent-a'), true);
  assert.equal(isAgentStopped({ ok: true, stopped: false, corrupt: false, agent_stops: CLEAR.agent_stops }, 'agent-a'), false);
});

test('readEstop: 200 clear payload is not stopped', async () => {
  const calls = [];
  const state = await readEstop({
    url: 'https://hub.example/api/estop',
    fetch: async (url, init) => {
      calls.push({ url, method: init.method });
      return jsonResponse(200, CLEAR);
    },
  });
  assert.equal(state.stopped, false);
  assert.deepEqual(calls, [{ url: 'https://hub.example/api/estop', method: 'GET' }]);
});

test('readEstop: network error, non-200, and bad JSON fail closed', async () => {
  const network = await readEstop({
    url: 'https://hub.example/api/estop',
    fetch: async () => {
      throw new Error('offline');
    },
  });
  assert.equal(network.stopped, true);

  const http = await readEstop({
    url: 'https://hub.example/api/estop',
    fetch: async () => jsonResponse(503, CLEAR),
  });
  assert.equal(http.stopped, true);

  const badJson = await readEstop({
    url: 'https://hub.example/api/estop',
    fetch: async () => ({
      status: 200,
      async json() {
        throw new SyntaxError('bad json');
      },
    }),
  });
  assert.equal(badJson.stopped, true);
});

test('readEstop: missing url or fetch fails closed', async () => {
  assert.equal((await readEstop({})).stopped, true);
  assert.equal((await readEstop({ url: 'https://hub.example/api/estop', fetch: null })).stopped, true);
});

import {
  CLEAR_AFTER_STOP_MS,
  ESTOP_PATH,
  ESTOP_PUBLIC_STATE_PATH,
  MAX_SERVER_TIME_SKEW_MS,
  interpretPublicEstopState,
  readFullEstop,
  readPublicEstopState,
} from './estop-client.mjs';

test('endpoint path constants distinguish public state vs authenticated full endpoint', () => {
  assert.equal(ESTOP_PATH, '/api/estop');
  assert.equal(ESTOP_PUBLIC_STATE_PATH, '/api/estop/state');
});

test('readPublicEstopState: accepts 4-field public payload without Authorization header and stays fail-closed for isAgentStopped', async () => {
  const now = Date.parse('2026-12-27T12:00:00Z');
  const calls = [];
  const state = await readPublicEstopState({
    url: 'https://hub.example/api/estop/state',
    now,
    fetch: async (url, init) => {
      calls.push({ url, method: init.method, headers: init.headers, redirect: init.redirect });
      return jsonResponse(200, {
        stopped: false,
        corrupt: false,
        effective_expiry: null,
        server_time: '2026-12-27T12:00:00.000Z',
      });
    },
  });
  assert.equal(state.stopped, false);
  assert.equal(state.corrupt, false);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].headers.authorization, undefined);
  assert.equal(calls[0].redirect, 'error');
  assert.equal(isAgentStopped(state, 'agent-a'), true);
});

test('interpretPublicEstopState: enforces missing fields, calendar validity, skew, and CLEAR_AFTER_STOP_MS', () => {
  const now = Date.parse('2026-12-27T12:00:00Z');
  const pub = (over = {}, at = now) => ({
    stopped: false,
    corrupt: false,
    effective_expiry: null,
    server_time: new Date(at).toISOString(),
    ...over,
  });

  // Missing or non-boolean fields fail closed.
  for (const bad of [{ stopped: false }, { corrupt: false }, pub({ stopped: 'false' }), pub({ corrupt: null }), null, []]) {
    assert.equal(interpretPublicEstopState(bad, { now }).stopped, true);
  }
  // Invalid calendar date fails closed.
  const rolled = interpretPublicEstopState(
    pub({ server_time: '2026-02-31T12:00:00Z' }),
    { now: Date.parse('2026-03-03T12:00:00Z') },
  );
  assert.equal(rolled.stopped, true);
  assert.equal(rolled.reason, 'estop_server_time_untrusted');

  // Excessive skew fails closed.
  assert.equal(
    interpretPublicEstopState(pub({}, now - MAX_SERVER_TIME_SKEW_MS - 1000), { now }).stopped,
    true,
  );
  assert.equal(
    interpretPublicEstopState(pub({}, now + MAX_SERVER_TIME_SKEW_MS + 1000), { now }).stopped,
    true,
  );

  // Hub stop is never expired locally and sets stopAt; clear too close to lastStopAt stays stopped.
  const stopped = interpretPublicEstopState(pub({ stopped: true, effective_expiry: '2020-01-01T00:00:00Z' }), { now });
  assert.equal(stopped.stopped, true);
  assert.equal(stopped.stopAt, now);
  const tooEarly = interpretPublicEstopState(pub({}, now + CLEAR_AFTER_STOP_MS - 1), {
    now: now + CLEAR_AFTER_STOP_MS - 1,
    lastStopAt: stopped.stopAt,
  });
  assert.equal(tooEarly.stopped, true);
  assert.equal(tooEarly.reason, 'estop_too_close_to_last_stop');
  const cleared = interpretPublicEstopState(pub({}, now + CLEAR_AFTER_STOP_MS), {
    now: now + CLEAR_AFTER_STOP_MS,
    lastStopAt: stopped.stopAt,
  });
  assert.equal(cleared.stopped, false);
});

test('readFullEstop: requires Bearer token and sends Authorization header', async () => {
  const missing = await readFullEstop({
    url: 'https://hub.example/api/estop',
    fetch: async () => { throw new Error('must not fetch'); },
  });
  assert.equal(missing.stopped, true);
  assert.equal(missing.reason, 'estop_missing_token');

  const blank = await readFullEstop({
    url: 'https://hub.example/api/estop',
    token: '   ',
    fetch: async () => { throw new Error('must not fetch'); },
  });
  assert.equal(blank.stopped, true);
  assert.equal(blank.reason, 'estop_missing_token');

  const calls = [];
  const ok = await readFullEstop({
    url: 'https://hub.example/api/estop',
    token: 'fixture-bearer',
    fetch: async (url, init) => {
      calls.push({ url, headers: init.headers, redirect: init.redirect });
      return jsonResponse(200, CLEAR);
    },
  });
  assert.equal(ok.stopped, false);
  assert.equal(calls[0].headers.authorization, 'Bearer fixture-bearer');
  assert.equal(calls[0].redirect, 'error');

  const unauth = await readFullEstop({
    url: 'https://hub.example/api/estop',
    token: 'bad-token',
    fetch: async () => jsonResponse(401, { error: 'unauthorized' }),
  });
  assert.equal(unauth.stopped, true);
  assert.equal(unauth.reason, 'estop_http_401');

  // Legacy readEstop delegates to readFullEstop when token is passed.
  const viaLegacy = await readEstop({
    url: 'https://hub.example/api/estop',
    token: '',
    fetch: async () => { throw new Error('must not fetch'); },
  });
  assert.equal(viaLegacy.stopped, true);
  assert.equal(viaLegacy.reason, 'estop_missing_token');
});

