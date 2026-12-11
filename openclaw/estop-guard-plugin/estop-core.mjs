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

export function parseAwst(value) {
  if (typeof value !== 'string' || !value.trim()) return NaN;
  const s = value.trim();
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
  if (!raw) return evaluateHold(null, { now, mtimeMs: st.mtimeMs });
  let record = null;
  try {
    record = JSON.parse(raw);
  } catch {
    if (/\.json$/i.test(file) || /^[{[]/.test(raw)) return { active: true, reason: `${file} is corrupt (fail-closed)` };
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
export function createRemoteChecker({ url, token, cacheMs = 15_000, staleMs = 600_000, fetchImpl = globalThis.fetch, timeoutMs = 4_000 }) {
  let lastOkAt = -Infinity;
  let lastState = { active: false, reason: 'unknown' };
  let lastCheckAt = -Infinity;
  let inflight = null;

  async function refresh(now) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), timeoutMs);
    try {
      const res = await fetchImpl(url, {
        headers: token ? { authorization: `Bearer ${token}` } : {},
        signal: ctl.signal,
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = await res.json();
      if (typeof body?.active !== 'boolean') throw new Error('invalid_schema');
      lastState = evaluateHold(body, { now, mtimeMs: now });
      if (!body.active) lastState = { active: false, reason: 'remote inactive' };
      lastOkAt = now;
    } finally {
      clearTimeout(timer);
    }
  }

  return async function check(now = Date.now()) {
    if (now - lastCheckAt >= cacheMs) {
      lastCheckAt = now;
      inflight ??= refresh(now).catch(() => {}).finally(() => { inflight = null; });
    }
    // Every caller waits for a refresh in flight, so concurrent calls never act on the
    // pre-refresh cached state while a newer answer (possibly an active stop) is pending.
    if (inflight) await inflight;
    if (now - lastOkAt > staleMs) {
      return { active: true, reason: 'remote ESTOP state unverifiable (stale, fail-closed for writes)' };
    }
    return lastState;
  };
}

// Combined decision for one tool call. Returns null (allow) or a block result.
export async function decide({ toolName, files, remoteCheck, readOnlyTools, now = Date.now(), fs }) {
  const holds = files.map((f) => ({ src: f, ...evaluateFile(f, { now, fs }) }));
  if (remoteCheck) holds.push({ src: 'remote', ...(await remoteCheck(now)) });
  const hit = holds.find((h) => h.active);
  if (!hit) return null;
  if (isReadOnly(toolName, readOnlyTools)) return null;
  return {
    block: true,
    blockReason: `BLOCKED: Global emergency stop (ESTOP) is active (${hit.reason}; source ${hit.src}). `
      + 'All agent tool calls are paused until Josh releases the hold (/go in Telegram, or node scripts/estop.mjs release on the PC).',
  };
}
