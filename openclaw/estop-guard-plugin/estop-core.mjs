// Pure ESTOP decision logic for the OpenClaw gateway plugin (no OpenClaw imports,
// so it can be unit-tested with plain `node --test`).
//
// Semantics mirror protect-ward-flow.mjs where it matters on a Linux gateway:
// - An ESTOP marker file that exists is active unless it is JSON with
//   active:false or a past expiry.
// - Every hold is capped at 7 days from created_at (or file mtime).
// - A zone-less expiry is read as AWST (+08:00), not as server-local time.
// - A stop-all-agents.json that cannot be parsed fails closed.
// - Read-only tools stay allowed during ESTOP, as they do locally.

import { readFileSync, lstatSync } from 'node:fs';
import { createHash } from 'node:crypto';

export const MAX_HOLD_MS = 7 * 24 * 60 * 60 * 1000;
// Same value as ESTOP_DEFAULT_HOLD_MS (= ESTOP_MAX_HOLD_MS, 7 days) in protect-ward-flow.mjs.
export const ESTOP_DEFAULT_HOLD_MS = MAX_HOLD_MS;
export const DEFAULT_READ_ONLY_TOOLS = Object.freeze([
  'read', 'web_search', 'web_fetch', 'memory_search', 'memory_get',
  'sessions_list', 'sessions_history', 'session_status',
]);

// Date.parse silently normalizes impossible dates (2026-02-31, month 13, hour 25), which could turn a
// malformed expiry into a past one and release a stop. Reject them so the expiry is ignored (fail closed).
function validCalendar(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:[t ](\d{2}):(\d{2})(?::(\d{2}))?)?/i.exec(s);
  if (!m) return false;
  const [y, mo, d, h = 0, mi = 0, sec = 0] = m.slice(1).map((v) => (v === undefined ? 0 : Number(v)));
  if (mo < 1 || mo > 12 || h > 23 || mi > 59 || sec > 59 || d < 1) return false;
  return d <= new Date(Date.UTC(y, mo, 0)).getUTCDate();
}

export function parseAwst(value) {
  if (typeof value !== 'string' || !value.trim()) return NaN;
  const s = value.trim();
  if (!validCalendar(s)) return NaN;
  const hasZone = /(?:z|[+-]\d{2}:?\d{2})$/i.test(s);
  const isoish = /^\d{4}-\d{2}-\d{2}(?:[t ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?$/i.test(s);
  if (!hasZone && isoish) {
    const withTime = s.length === 10 ? `${s}T00:00:00` : s.replace(' ', 'T');
    return Date.parse(`${withTime}+08:00`);
  }
  // Only ISO-8601 with an explicit zone is trusted. Anything else (e.g. 03/12/2026, which Date.parse
  // reads month-first and so lands in the past) is NaN, so the expiry is ignored and the 7-day cap
  // applies. That fails closed instead of releasing a stop early.
  if (hasZone && /^\d{4}-\d{2}-\d{2}[t ]\d{2}:\d{2}/i.test(s)) return Date.parse(s);
  return NaN;
}

// SHA-256 over the canonical estop.v2 tuple. Copied from computeEstopDigest in protect-ward-flow.mjs;
// keep the field order identical (last_reminded_at is deliberately excluded).
export function computeEstopDigest(obj) {
  const tuple = [
    obj.schema_version, obj.active, obj.mode, obj.stop_id, obj.reason, obj.source, obj.set_by,
    obj.created_at, obj.expires_at ?? null, obj.hard_max_at, obj.reminder_interval_hours,
  ];
  return createHash('sha256').update(JSON.stringify(tuple)).digest('hex');
}

// Mirrors parseEstopContent in protect-ward-flow.mjs. Returns null when the record is fine, else a
// corrupt reason. Any v2 marker field without schema_version 2, a malformed v2 record, or a digest
// mismatch is corrupt, and a corrupt file keeps the stop ACTIVE with no automatic lapse.
export function integrityProblem(record) {
  if (!record || typeof record !== 'object' || Array.isArray(record)) return null;
  const hasV2Field = ['schema_version', 'integrity', 'hard_max_at', 'stop_id', 'reminder_interval_hours', 'mode']
    .some((k) => k in record);
  if (hasV2Field && record.schema_version !== 2) return 'invalid_schema';
  if (record.schema_version !== 2) return null;
  const okTime = (v) => Number.isFinite(parseAwst(v));
  if (typeof record.active !== 'boolean' || !okTime(record.created_at) || !okTime(record.hard_max_at)
    || !(record.expires_at == null || okTime(record.expires_at))) return 'invalid_schema';
  const ig = record.integrity;
  if (!ig || ig.alg !== 'sha256' || typeof ig.value !== 'string' || !/^[0-9a-f]{64}$/.test(ig.value)) return 'invalid_schema';
  if (ig.value !== computeEstopDigest(record)) return 'integrity_mismatch';
  return null;
}

// Returns { active: boolean, reason: string } for one parsed hold record.
export function evaluateHold(record, { now, mtimeMs }) {
  if (record && typeof record === 'object' && record.active === false) {
    return { active: false, reason: 'released (active:false)' };
  }
  const reason = String(record?.reason ?? record?.note ?? 'ESTOP marker present').slice(0, 200);
  const created = parseAwst(record?.created_at);
  const start = Number.isFinite(created) ? created : mtimeMs;
  let end = Number.isFinite(start) ? start + MAX_HOLD_MS : Infinity;
  const expiry = parseAwst(record?.expires_at);
  if (Number.isFinite(expiry)) end = Math.min(end, expiry);
  const hardMax = parseAwst(record?.hard_max_at);
  if (Number.isFinite(hardMax)) end = Math.min(end, hardMax);
  if (now >= end) return { active: false, reason: 'expired' };
  return { active: true, reason };
}

// Reads one marker file. Missing file -> inactive. Plain text -> active.
// Unparseable JSON in a .json file, or text that starts like torn JSON -> active (fail closed).
// lstat is used so a dangling symlink counts as present (unreadable -> active), as protect-ward-flow does.
export function evaluateFile(file, { now, fs = { readFileSync, statSync: lstatSync } } = {}) {
  let st;
  try {
    st = fs.statSync(file);
  } catch (err) {
    if (err && err.code === 'ENOENT') return { active: false, reason: 'absent' };
    return { active: true, reason: `cannot read ${file} (fail-closed)` };
  }
  let raw = '';
  try {
    raw = String(fs.readFileSync(file, 'utf8')).replace(/^﻿/, '').trim();
  } catch {
    return { active: true, reason: `cannot read ${file} (fail-closed)` };
  }
  // An empty plain marker (`touch ESTOP`) is an ordinary hold; an empty .json state file is corrupt
  // (protect-ward-flow treats it the same way) and must not lapse after the 7-day ceiling.
  if (!raw) {
    if (/\.json$/i.test(file)) return { active: true, reason: `${file} is empty (corrupt, fail-closed)` };
    return evaluateHold(null, { now, mtimeMs: st.mtimeMs });
  }
  let record = null;
  try {
    record = JSON.parse(raw);
  } catch {
    if (/\.json$/i.test(file) || /^[{[]/.test(raw)) return { active: true, reason: `${file} is corrupt (fail-closed)` };
    return evaluateHold({ reason: raw }, { now, mtimeMs: st.mtimeMs });
  }
  if (!record || typeof record !== 'object' || Array.isArray(record)) {
    // Valid JSON that is not an object ([], null, 5, "x"): corrupt for state files, plain text for markers.
    if (/\.json$/i.test(file) || /^[{[]/.test(raw)) return { active: true, reason: `${file} is corrupt (fail-closed, invalid_schema)` };
    return evaluateHold({ reason: raw }, { now, mtimeMs: st.mtimeMs });
  }
  const problem = integrityProblem(record);
  if (problem) return { active: true, reason: `${file} is corrupt or tampered (fail-closed, ${problem})` };
  return evaluateHold(record, { now, mtimeMs: st.mtimeMs });
}

export function isReadOnly(toolName, readOnlyTools = DEFAULT_READ_ONLY_TOOLS) {
  const name = String(toolName ?? '').trim().toLowerCase();
  return readOnlyTools.some((t) => String(t).toLowerCase() === name);
}

// Remote state cache. fetchImpl must resolve to { ok, status, json() }.
export const MAX_REMOTE_STALE_MS = 600_000;
export const MAX_REMOTE_SKEW_MS = 120_000; // same window as the server relay
// The hub's own store can give an old answer for about a minute after a change, so a clear must be this much newer than the last stop.
export const CLEAR_AFTER_STOP_MS = 90_000;

// The hub sends its time as ISO text with a zone. Nothing else counts as a time.
function hubTime(value) {
  return typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(value) ? parseAwst(value) : NaN;
}

// Reads one remote answer. Only the hub's public status is accepted: { stopped, corrupt, effective_expiry, server_time }.
// Throws when the answer cannot be trusted, which leaves the last
// known state in place and lets the stale deadline block writes. A hub stop is never expired here: the hub ends its own
// timed stops, so only a fresh stopped:false with corrupt:false clears one.
// lastStopAt is the newest hub time at which this process saw a stop. The result carries the next value.
export function remoteState(body, now, lastStopAt = -Infinity) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) throw new Error('invalid_schema');
  const serverTime = hubTime(body.server_time);
  if (body.stopped === true || body.corrupt === true) {
    const seenAt = Number.isFinite(serverTime) ? Math.min(serverTime, now + MAX_REMOTE_SKEW_MS) : now;
    return { active: true, reason: 'stopped at the hub; only Josh resumes it', stopAt: Math.max(seenAt, lastStopAt) };
  }
  if (body.stopped !== false || body.corrupt !== false) throw new Error('invalid_schema');
  if (!Number.isFinite(serverTime) || Math.abs(now - serverTime) > MAX_REMOTE_SKEW_MS) throw new Error('server_time_untrusted');
  if (serverTime < lastStopAt + CLEAR_AFTER_STOP_MS) throw new Error('too_close_to_last_stop');
  return { active: false, reason: 'remote inactive' };
}

export function createRemoteChecker({ url, token, cacheMs = 15_000, staleMs = MAX_REMOTE_STALE_MS, fetchImpl = globalThis.fetch, timeoutMs = 4_000 }) {
  // The ten-minute fail-closed deadline is a ceiling: config can shorten it, never lengthen it.
  staleMs = Number.isFinite(staleMs) && staleMs > 0 ? Math.min(staleMs, MAX_REMOTE_STALE_MS) : MAX_REMOTE_STALE_MS;
  if (!Number.isFinite(cacheMs) || cacheMs <= 0) cacheMs = 15_000;
  let lastOkAt = -Infinity;
  let lastState = { active: false, reason: 'unknown' };
  let lastCheckAt = -Infinity;
  let lastStopAt = -Infinity;
  let inflight = null;

  async function refresh(now) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), timeoutMs);
    try {
      const res = await fetchImpl(url, {
        headers: { accept: 'application/json', ...(token ? { authorization: `Bearer ${token}` } : {}) },
        redirect: 'error',
        signal: ctl.signal,
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const { stopAt = lastStopAt, ...state } = remoteState(await res.json(), now, lastStopAt);
      lastStopAt = stopAt;
      lastState = state;
      lastOkAt = now;
    } finally {
      clearTimeout(timer);
    }
  }

  return async function check(now = Date.now()) {
    // A wall clock stepped backwards would make now - lastCheckAt / now - lastOkAt negative and freeze both
    // the refresh and the stale deadline. Treat any backwards step as "must refresh, and unverified".
    const clockWentBack = now < lastCheckAt || now < lastOkAt;
    if (clockWentBack || now - lastCheckAt >= cacheMs) {
      lastCheckAt = now;
      inflight ??= refresh(now).catch(() => {}).finally(() => { inflight = null; });
    }
    // Every caller waits for a refresh in flight, so concurrent calls never act on the
    // pre-refresh cached state while a newer answer (possibly an active stop) is pending.
    if (inflight) await inflight;
    if (now < lastOkAt || now - lastOkAt > staleMs) {
      return { active: true, reason: 'remote ESTOP state unverifiable (stale, fail-closed for writes)' };
    }
    return lastState;
  };
}

// JOSA-979: per-agent pause. Mirrors checkAgentPause in hardstops.mjs (kept standalone: this plugin imports nothing from ai-rules).
// One file per agent in pauseDir. Missing file or no agent identity -> not paused; a present file that is unreadable, corrupt or has an
// unreadable expiry -> paused (fail closed for that one agent). Other agents are never affected.
export function normalizeAgentId(raw) {
  return String(raw ?? '').trim().toLowerCase().replace(/[^a-z0-9.]+/g, '-').replace(/^[.-]+|[.-]+$/g, '').slice(0, 64);
}
export function evaluateAgentPause({ agentId, pauseDir, now = Date.now(), fs = { readFileSync, statSync: lstatSync } }) {
  const id = normalizeAgentId(agentId);
  if (!id || !pauseDir) return { active: false, reason: 'no agent identity' };
  const file = `${String(pauseDir).replace(/[\\/]+$/, '')}/${id}.json`;
  try {
    fs.statSync(file);
  } catch (err) {
    if (err && (err.code === 'ENOENT' || err.code === 'ENOTDIR')) return { active: false, reason: 'agent not paused' };
    return { active: true, reason: `agent ${id} pause state unreadable (fail-closed for this agent)` };
  }
  try {
    const rec = JSON.parse(String(fs.readFileSync(file, 'utf8')).replace(/^\uFEFF/, '').trim());
    if (!rec || typeof rec !== 'object' || Array.isArray(rec) || typeof rec.active !== 'boolean') {
      return { active: true, reason: `agent ${id} pause file malformed (fail-closed for this agent)` };
    }
    if (rec.active === false) return { active: false, reason: 'agent pause released' };
    if (rec.expires_at != null) {
      const exp = typeof rec.expires_at === 'string' && /^\d{4}-\d{2}-\d{2}/.test(rec.expires_at) ? Date.parse(rec.expires_at) : NaN;
      if (!Number.isFinite(exp)) return { active: true, reason: `agent ${id} pause expiry unreadable (fail-closed for this agent)` };
      if (now >= exp) return { active: false, reason: 'agent pause expired' };
    }
    return { active: true, reason: `agent ${id} is paused (${String(rec.reason ?? 'paused').slice(0, 120)})` };
  } catch {
    return { active: true, reason: `agent ${id} pause file corrupt (fail-closed for this agent)` };
  }
}

// Combined decision for one tool call. Returns null (allow) or a block result.
export async function decide({ toolName, files, remoteCheck, readOnlyTools, now = Date.now(), fs, agentId, pauseDir }) {
  const holds = files.map((f) => ({ src: f, ...evaluateFile(f, { now, fs }) }));
  if (remoteCheck) holds.push({ src: 'remote', ...(await remoteCheck(now)) });
  const hit = holds.find((h) => h.active);
  if (hit && !isReadOnly(toolName, readOnlyTools)) {
    return {
      block: true,
      blockReason: `BLOCKED: Global emergency stop (ESTOP) is active (${hit.reason}; source ${hit.src}). `
        + 'All agent tool calls are paused until Josh releases the hold (/go in Telegram, or node scripts/estop.mjs release on the PC).',
    };
  }
  // Global ESTOP is evaluated first (matches hardstops.mjs/.py and scripts/estop.mjs); the per-agent pause only applies when no global stop blocks.
  const pause = evaluateAgentPause({ agentId, pauseDir, now, fs });
  if (pause.active && !isReadOnly(toolName, readOnlyTools)) {
    return {
      block: true,
      blockReason: `BLOCKED: ${pause.reason}. Other agents are unaffected; Josh resumes it with node scripts/agent-pause.mjs resume ${normalizeAgentId(agentId)}.`,
    };
  }
  return null;
}

// Startup log line. Reports only that a remote is configured, never the URL (it may carry credentials).
export function startupMessage(files, cfg) {
  return `[josh-estop-guard] ESTOP guard active (before_tool_call, priority 1000). Watching files: ${files.join(', ')}${cfg?.remoteUrl ? '; remote: configured' : '; remote: none'}`;
}
