// Fail-closed reader for the hub's public GET /api/estop JSON.
// Pure functions: pass `fetch` in tests. Any network error, non-200, bad JSON,
// or missing required field is treated as stopped.

export const ESTOP_PATH = '/api/estop';
// Same shape the hub accepts for a per-agent stop id. Anything else fails closed.
export const AGENT_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;

export function isValidAgentId(value) {
  return typeof value === 'string' && AGENT_ID_PATTERN.exec(value) !== null;
}

const STOPPED = Object.freeze({
  stopped: true,
  ok: false,
  corrupt: true,
  expired: false,
  reason: 'estop_unreadable',
  agent_stops: Object.freeze({ ok: false, corrupt: true, agents: Object.freeze([]) }),
});

function asObject(value) {
  return value && typeof value === 'object' && !Array.isArray(value) ? value : null;
}

function stoppedState(reason) {
  return {
    stopped: true,
    ok: false,
    corrupt: true,
    expired: false,
    reason: String(reason || 'estop_unreadable').slice(0, 200),
    agent_stops: { ok: false, corrupt: true, agents: [] },
  };
}

function parseAgentStops(raw) {
  const obj = asObject(raw);
  if (!obj) return { ok: false, corrupt: true, agents: [] };
  const agentsIn = Array.isArray(obj.agents) ? obj.agents : null;
  if (typeof obj.ok !== 'boolean' || typeof obj.corrupt !== 'boolean' || !agentsIn) {
    return { ok: false, corrupt: true, agents: [] };
  }
  const agents = [];
  for (const item of agentsIn) {
    const entry = asObject(item);
    if (!entry || !isValidAgentId(entry.agent)) {
      return { ok: false, corrupt: true, agents: [] };
    }
    agents.push({
      agent: entry.agent,
      reason: typeof entry.reason === 'string' ? entry.reason : '',
      set_by: typeof entry.set_by === 'string' ? entry.set_by : '',
      created_at: typeof entry.created_at === 'string' ? entry.created_at : '',
    });
  }
  return { ok: obj.ok, corrupt: obj.corrupt, agents };
}

/** Interpret a parsed GET /api/estop body. Missing required fields fail closed. */
export function interpretEstopPayload(body) {
  const obj = asObject(body);
  if (!obj) return stoppedState('estop_bad_json');
  if (typeof obj.ok !== 'boolean' || typeof obj.stopped !== 'boolean' || typeof obj.corrupt !== 'boolean') {
    return stoppedState('estop_missing_field');
  }
  const agentStops = parseAgentStops(obj.agent_stops);
  const globalStopped = obj.ok !== true || obj.corrupt === true || obj.stopped === true;
  return {
    stopped: globalStopped,
    ok: obj.ok,
    corrupt: obj.corrupt,
    expired: obj.expired === true,
    reason: typeof obj.reason === 'string' && obj.reason ? obj.reason : (globalStopped ? 'estop_active' : ''),
    agent_stops: agentStops,
  };
}

/**
 * True when `agentId` must not act.
 * Global stop, unreadable state, `agent_stops.corrupt`, or `!agent_stops.ok` stops everyone.
 * A listed agent is stopped; a missing or malformed agent id fails closed.
 * Ids are not trimmed: padding is malformed and therefore stopped.
 */
export function isAgentStopped(state, agentId) {
  const obj = asObject(state);
  if (!obj) return true;
  // Require explicit booleans so a raw or partial object cannot look clear.
  if (typeof obj.ok !== 'boolean' || typeof obj.stopped !== 'boolean' || typeof obj.corrupt !== 'boolean') {
    return true;
  }
  if (obj.stopped !== false || obj.ok !== true || obj.corrupt !== false) return true;
  const stops = parseAgentStops(obj.agent_stops);
  if (stops.corrupt || stops.ok !== true) return true;
  if (!isValidAgentId(agentId)) return true;
  return stops.agents.some((entry) => entry.agent === agentId);
}

async function readBody(res) {
  if (res && typeof res.json === 'function') return res.json();
  if (res && typeof res.text === 'function') return JSON.parse(await res.text());
  throw new Error('estop_bad_response');
}

/**
 * GET the hub ESTOP JSON. `url` is required (callers supply the hub origin).
 * `fetch` defaults to globalThis.fetch and is injectable for tests.
 */
export async function readEstop({ url, fetch: fetchImpl = globalThis.fetch, timeoutMs = 4000 } = {}) {
  if (typeof url !== 'string' || !url.trim()) return stoppedState('estop_missing_url');
  if (typeof fetchImpl !== 'function') return stoppedState('estop_missing_fetch');
  const ctl = typeof AbortController === 'function' ? new AbortController() : null;
  const timer = ctl && Number.isFinite(timeoutMs) && timeoutMs > 0
    ? setTimeout(() => ctl.abort(), timeoutMs)
    : null;
  try {
    const res = await fetchImpl(url, {
      method: 'GET',
      headers: { accept: 'application/json' },
      ...(ctl ? { signal: ctl.signal } : {}),
    });
    const status = Number(res?.status);
    if (!res || status !== 200) return stoppedState(`estop_http_${Number.isFinite(status) ? status : 'error'}`);
    let body;
    try {
      body = await readBody(res);
    } catch {
      return stoppedState('estop_bad_json');
    }
    return interpretEstopPayload(body);
  } catch {
    return stoppedState('estop_unreachable');
  } finally {
    if (timer) clearTimeout(timer);
  }
}

export { STOPPED as FAIL_CLOSED_ESTOP };
