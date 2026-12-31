// Fail-closed readers for the hub's public GET /api/estop/state JSON (readPublicEstopState)
// and authenticated Bearer GET /api/estop JSON (readFullEstop).
// Pure functions: pass `fetch` in tests. Any network error, non-200, bad JSON,
// untrusted server_time, or missing required field is treated as stopped.

export const ESTOP_PATH = '/api/estop';
export const ESTOP_PUBLIC_STATE_PATH = '/api/estop/state';
export const MAX_SERVER_TIME_SKEW_MS = 120_000;
export const CLEAR_AFTER_STOP_MS = 90_000;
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

function stoppedPublicState(reason, lastStopAt = -Infinity, { corrupt = true } = {}) {
  return {
    stopped: true,
    corrupt,
    effective_expiry: null,
    server_time: null,
    reason: String(reason || 'estop_unreadable').slice(0, 200),
    stopAt: lastStopAt,
  };
}

function validUtcIsoMs(value) {
  if (typeof value !== 'string') return NaN;
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,6})?Z$/.exec(value);
  if (!m) return NaN;
  const [y, mo, d, h, mi, sec] = m.slice(1).map(Number);
  if (mo < 1 || mo > 12 || d < 1 || h > 23 || mi > 59 || sec > 59 || d > new Date(Date.UTC(y, mo, 0)).getUTCDate()) {
    return NaN;
  }
  return Date.parse(value);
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

/** Interpret a parsed authenticated GET /api/estop body. Missing required fields fail closed. */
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
 * Interpret a parsed public GET /api/estop/state body: { stopped, corrupt, effective_expiry, server_time }.
 * Matches estop-core.mjs remoteState: rejects missing/non-boolean fields, invalid/skewed server_time,
 * and clears closer than CLEAR_AFTER_STOP_MS to lastStopAt. Never expires a hub stop locally.
 * Note: omits `ok` and `agent_stops`, so passing this result to isAgentStopped() fails closed (true).
 */
export function interpretPublicEstopState(body, { now = Date.now(), lastStopAt = -Infinity } = {}) {
  const obj = asObject(body);
  if (!obj) return stoppedPublicState('estop_bad_json', lastStopAt);
  const serverTime = validUtcIsoMs(obj.server_time);
  const effectiveExpiry = typeof obj.effective_expiry === 'string' ? obj.effective_expiry : null;
  const serverTimeStr = typeof obj.server_time === 'string' ? obj.server_time : null;
  if (obj.stopped === true || obj.corrupt === true) {
    const seenAt = Number.isFinite(serverTime) ? Math.min(serverTime, now + MAX_SERVER_TIME_SKEW_MS) : now;
    return {
      stopped: true,
      corrupt: obj.corrupt === true,
      effective_expiry: effectiveExpiry,
      server_time: serverTimeStr,
      reason: obj.corrupt === true ? 'estop_corrupt' : 'estop_active',
      stopAt: Math.max(seenAt, lastStopAt),
    };
  }
  if (obj.stopped !== false || obj.corrupt !== false) {
    return stoppedPublicState('estop_missing_field', lastStopAt);
  }
  if (!Number.isFinite(serverTime) || Math.abs(now - serverTime) > MAX_SERVER_TIME_SKEW_MS) {
    return {
      ...stoppedPublicState('estop_server_time_untrusted', lastStopAt),
      server_time: serverTimeStr,
    };
  }
  if (serverTime < lastStopAt + CLEAR_AFTER_STOP_MS) {
    return {
      stopped: true,
      corrupt: false,
      effective_expiry: effectiveExpiry,
      server_time: serverTimeStr,
      reason: 'estop_too_close_to_last_stop',
      stopAt: lastStopAt,
    };
  }
  return {
    stopped: false,
    corrupt: false,
    effective_expiry: effectiveExpiry,
    server_time: serverTimeStr,
    reason: '',
    stopAt: lastStopAt,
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

async function fetchEstopJson({ url, headers, fetchImpl, timeoutMs }) {
  const ctl = typeof AbortController === 'function' ? new AbortController() : null;
  const timer = ctl && Number.isFinite(timeoutMs) && timeoutMs > 0
    ? setTimeout(() => ctl.abort(), timeoutMs)
    : null;
  try {
    const res = await fetchImpl(url, {
      method: 'GET',
      headers,
      redirect: 'error',
      ...(ctl ? { signal: ctl.signal } : {}),
    });
    const status = Number(res?.status);
    if (!res || status !== 200) return { error: `estop_http_${Number.isFinite(status) ? status : 'error'}` };
    try {
      return { body: await readBody(res) };
    } catch {
      return { error: 'estop_bad_json' };
    }
  } catch {
    return { error: 'estop_unreachable' };
  } finally {
    if (timer) clearTimeout(timer);
  }
}

/**
 * Unauthenticated GET on the hub's public `/api/estop/state` endpoint.
 * Enforces server_time calendar/skew validation and CLEAR_AFTER_STOP_MS anti-rollback.
 */
export async function readPublicEstopState({
  url,
  fetch: fetchImpl = globalThis.fetch,
  timeoutMs = 4000,
  now = Date.now(),
  lastStopAt = -Infinity,
} = {}) {
  if (typeof url !== 'string' || !url.trim()) return stoppedPublicState('estop_missing_url', lastStopAt);
  if (typeof fetchImpl !== 'function') return stoppedPublicState('estop_missing_fetch', lastStopAt);
  const res = await fetchEstopJson({
    url,
    headers: { accept: 'application/json' },
    fetchImpl,
    timeoutMs,
  });
  if (res.error) return stoppedPublicState(res.error, lastStopAt);
  return interpretPublicEstopState(res.body, { now, lastStopAt });
}

/**
 * Authenticated GET on the hub's full `/api/estop` endpoint (requires Bearer token).
 * Returns `{ stopped, ok, corrupt, expired, reason, agent_stops }`.
 */
export async function readFullEstop({
  url,
  token,
  fetch: fetchImpl = globalThis.fetch,
  timeoutMs = 4000,
} = {}) {
  if (typeof url !== 'string' || !url.trim()) return stoppedState('estop_missing_url');
  const trimmedToken = typeof token === 'string' ? token.trim() : '';
  if (!trimmedToken) return stoppedState('estop_missing_token');
  if (typeof fetchImpl !== 'function') return stoppedState('estop_missing_fetch');
  const res = await fetchEstopJson({
    url,
    headers: { accept: 'application/json', authorization: `Bearer ${trimmedToken}` },
    fetchImpl,
    timeoutMs,
  });
  if (res.error) return stoppedState(res.error);
  return interpretEstopPayload(res.body);
}

/**
 * Legacy helper for authenticated GET /api/estop JSON.
 * Prefer `readPublicEstopState()` for `/api/estop/state` (no token) or `readFullEstop()` for `/api/estop` (Bearer token required).
 */
export async function readEstop({ url, token, fetch: fetchImpl = globalThis.fetch, timeoutMs = 4000 } = {}) {
  if (token !== undefined) return readFullEstop({ url, token, fetch: fetchImpl, timeoutMs });
  if (typeof url !== 'string' || !url.trim()) return stoppedState('estop_missing_url');
  if (typeof fetchImpl !== 'function') return stoppedState('estop_missing_fetch');
  const res = await fetchEstopJson({
    url,
    headers: { accept: 'application/json' },
    fetchImpl,
    timeoutMs,
  });
  if (res.error) return stoppedState(res.error);
  return interpretEstopPayload(res.body);
}

export { STOPPED as FAIL_CLOSED_ESTOP };
