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
