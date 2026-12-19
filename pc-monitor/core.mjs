/**
 * pc-monitor tools: health readings and program control. Spec: docs/pc-monitor-connector-spec.md.
 *
 * Privacy: replies carry program names, process IDs and numbers only. The system layer (system.mjs) never asks
 * Windows for window titles, command lines, paths, event message text, screenshots or the clipboard, and every
 * reading below is also built from an allow-list of fields, so an extra field from the system layer is dropped.
 * Every reply then passes the store/send tier of the shared patient filter (server.mjs).
 *
 * All Windows access goes through `sys` so the tests can use made-up data.
 */
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { checkEstop, defaultEstopPath } from '../hardstops.mjs';
import { CARD_KINDS, createCard, isOff, listOpenCards, logAction, readCard, saveCard, takeDecision, sweep } from './approvals.mjs';
import { createPhoneCode } from './phone-code.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const GRACEFUL_WAIT_MS = 20_000;

function loadJson(name, dir = HERE) {
  return JSON.parse(readFileSync(path.join(dir, name), 'utf8').replace(/^﻿/, ''));
}

export function loadLists(dir = HERE) {
  const programs = loadJson('programs.json', dir).programs || {};
  const protectedNames = new Set((loadJson('protected.json', dir).names || []).map(n => String(n).toLowerCase()));
  const connectors = loadJson('connectors.json', dir).connectors || [];
  return { programs, protectedNames, connectors };
}

const round = (n, d = 1) => (Number.isFinite(Number(n)) ? Math.round(Number(n) * 10 ** d) / 10 ** d : null);
const gb = bytes => round(Number(bytes) / 1024 ** 3, 2);
const mb = bytes => round(Number(bytes) / 1024 ** 2, 0);
export const PROGRAM_NAME_RE = /^[A-Za-z0-9 ._+()-]{1,64}$/;
export const cleanName = n => (PROGRAM_NAME_RE.test(String(n ?? '')) ? String(n) : '[unnamed]');
const normProcName = n => String(n ?? '').trim().toLowerCase().replace(/\.exe$/, '');

// Josh, 19 Dec 2026 (full autonomy, permissions-matrix pc.monitor.close_or_restart): agents close a program or restart a restartable
// connector straight away, with no card and no phone code; every action is logged. The protected list (protected.json), the
// restartable-only connector list, ESTOP and /pcmonoff still apply. HARDSTOPS_STRICT=1 (the one-step undo) restores the card and phone-code flow.
const strictCards = env => String(env?.HARDSTOPS_STRICT ?? '').trim() === '1';

function controlsBlocked({ env, estopPath }) {
  if (isOff(env)) return 'pc-monitor controls are switched off (/pcmonoff). Josh can turn them back on with /pcmonon';
  const e = checkEstop({ estopPath });
  if (e.blocked) return `ESTOP is active (${e.reason})`;
  return null;
}

export function createMonitor({ sys, env = process.env, estopPath = defaultEstopPath(env), lists = loadLists(), now = () => Date.now(), gracefulWaitMs = GRACEFUL_WAIT_MS, phoneCode = createPhoneCode({ env }) } = {}) {
  const cpuHistory = []; // [ts, pct] samples, kept for 10 minutes.

  function sampleCpu() {
    const pct = sys.cpuPercent();
    if (Number.isFinite(pct)) cpuHistory.push([now(), pct]);
    while (cpuHistory.length && now() - cpuHistory[0][0] > 10 * 60_000) cpuHistory.shift();
    return pct;
  }

  // True only when the samples cover the whole five minutes: the last sample at or before the window's start (taken
  // under 90 seconds before it) and every sample since are over 90%, with no gap of 90 seconds or more between them.
  function cpuHighFor5Min() {
    const since = now() - 5 * 60_000;
    let start = -1;
    for (let i = 0; i < cpuHistory.length; i++) if (cpuHistory[i][0] <= since) start = i;
    if (start < 0 || since - cpuHistory[start][0] >= 90_000) return false;
    const span = cpuHistory.slice(start);
    return span.length >= 3 && span.every(([, p]) => p > 90) && span.every(([t], i) => i === 0 || t - span[i - 1][0] < 90_000);
  }

  async function pc_health() {
    const cpu = sampleCpu();
    const h = await sys.health();
    const memUsed = h.mem_total - h.mem_free;
    const memPct = round((memUsed / h.mem_total) * 100);
    const disks = (h.disks || []).filter(d => /^[A-Z]:$/i.test(String(d.id))).map(d => ({
      drive: String(d.id).toUpperCase(), free_gb: gb(d.free), total_gb: gb(d.size), free_pct: round((d.free / d.size) * 100),
    }));
    const boot = Date.parse(h.boot);
    const warnings = [];
    if (memPct > 90) warnings.push(`Memory is ${memPct}% used.`);
    for (const d of disks) if (d.free_pct < 10) warnings.push(`Drive ${d.drive} has only ${d.free_pct}% free.`);
    if (cpuHighFor5Min()) warnings.push('CPU has been over 90% for 5 minutes.');
    if (h.pending_restart) warnings.push('Windows is waiting for a restart.');
    return {
      cpu_pct: round(cpu),
      memory: { used_gb: gb(memUsed), free_gb: gb(h.mem_free), total_gb: gb(h.mem_total), used_pct: memPct },
      commit: h.commit_total ? { used_gb: gb(h.commit_total - h.commit_free), limit_gb: gb(h.commit_total), used_pct: round(((h.commit_total - h.commit_free) / h.commit_total) * 100) } : null,
      disks,
      last_restart: Number.isFinite(boot) ? new Date(boot).toISOString() : null,
      uptime_hours: Number.isFinite(boot) ? round((now() - boot) / 3_600_000) : null,
      pending_restart: h.pending_restart == null ? null : Boolean(h.pending_restart), // null: could not be checked
      warnings,
    };
  }

  async function pc_top_programs({ top = 10 } = {}) {
    const n = Math.min(Math.max(parseInt(top, 10) || 10, 1), 25);
    const procs = (await sys.processes({ sampleCpu: true })).map(p => ({
      name: cleanName(p.name), pid: Number(p.pid), cpu_pct: round(p.cpu_pct), memory_mb: mb(p.memory),
      started: p.start && Number.isFinite(Date.parse(p.start)) ? new Date(Date.parse(p.start)).toISOString() : null,
    }));
    const byCpu = [...procs].sort((a, b) => (b.cpu_pct ?? 0) - (a.cpu_pct ?? 0)).slice(0, n);
    const byMemory = [...procs].sort((a, b) => (b.memory_mb ?? 0) - (a.memory_mb ?? 0)).slice(0, n);
    return { by_cpu: byCpu, by_memory: byMemory };
  }

  async function pc_connectors_status() {
    const out = [];
    let procs = null;
    for (const c of lists.connectors) {
      const row = { name: c.name };
      if (c.service) {
        const s = await sys.serviceState(c.service);
        row.running = s === 'Running';
        row.state = s ? String(s).replace(/[^A-Za-z]/g, '') : 'not installed';
      }
      if (c.process) {
        if (!procs) procs = await sys.processes({ sampleCpu: false });
        const target = normProcName(c.process);
        const matches = (procs || []).filter(p => normProcName(p.name) === target);
        row.process = c.process;
        row.process_count = matches.length;
        row.running = matches.length > 0;
      }
      if (c.port) {
        row.port = c.port;
        row.listening = await sys.portListening(c.port);
        row.running = row.listening;
      }
      if (Array.isArray(c.ports) && c.ports.length > 0) {
        const ports = {};
        for (const p of c.ports) ports[String(p)] = await sys.portListening(p);
        row.ports = ports;
        row.listening = Object.values(ports).some(Boolean);
        if (row.running === undefined) row.running = row.listening;
      }
      // null: this connector has no health address to check, so only running/listening says anything.
      row.health_ok = c.health ? await sys.healthOk(c.health) : null;
      row.restartable = Boolean(c.restart);
      out.push(row);
    }
    return { connectors: out };
  }

  async function pc_outlook_status() {
    const o = await sys.outlook();
    const events = (o.events || []).map(e => ({ kind: Number(e.id) === 1002 ? 'hang' : 'crash', at: Number.isFinite(Date.parse(e.t)) ? new Date(Date.parse(e.t)).toISOString() : null }));
    return {
      running: Boolean(o.running),
      responding: o.running ? Boolean(o.responding) : null,
      memory_mb: o.running ? mb(o.memory) : null,
      last_7_days: { crashes: events.filter(e => e.kind === 'crash').length, hangs: events.filter(e => e.kind === 'hang').length, times: events.slice(0, 20) },
    };
  }

  async function pc_open_program({ name } = {}, { caller } = {}) {
    const blocked = controlsBlocked({ env, estopPath });
    if (blocked) { logAction({ caller, tool: 'pc_open_program', name: cleanName(name), outcome: 'refused', reason: blocked }, { env }); return { ok: false, refused: blocked }; }
    const key = String(name ?? '').trim().toLowerCase();
    if (!Object.prototype.hasOwnProperty.call(lists.programs, key)) {
      const reason = `"${cleanName(name)}" is not on Josh's program list. Give a name from the list, never a path, argument or URL.`;
      logAction({ caller, tool: 'pc_open_program', name: cleanName(name), outcome: 'refused', reason }, { env });
      return { ok: false, refused: reason, allowed: Object.keys(lists.programs) };
    }
    await sys.launch(lists.programs[key].exe);
    logAction({ caller, tool: 'pc_open_program', name: key, outcome: 'opened' }, { env });
    return { ok: true, opened: key };
  }

  async function pc_close_program({ name, pid } = {}, { caller, scope } = {}) {
    if (scope === 'read-open') return { ok: false, refused: 'this caller may only read and open programs' };
    const blocked = controlsBlocked({ env, estopPath });
    if (blocked) { logAction({ caller, tool: 'pc_close_program', name: cleanName(name), outcome: 'refused', reason: blocked }, { env }); return { ok: false, refused: blocked }; }
    if (strictCards(env) && !phoneCode.isSetUp()) {
      const reason = 'closing needs the phone code, which is not set up on this PC yet. Josh sets it up once, himself, by running: node pc-monitor/phone-code.mjs --setup';
      logAction({ caller, tool: 'pc_close_program', name: cleanName(name), outcome: 'refused', reason }, { env });
      return { ok: false, refused: reason };
    }
    const want = normProcName(name);
    if (!want) return { ok: false, refused: 'give the program name (and its process ID if more than one is running)' };
    if (lists.protectedNames.has(want)) {
      const reason = `${cleanName(want)} is on the protected list and is never closed from here`;
      logAction({ caller, tool: 'pc_close_program', name: cleanName(want), outcome: 'refused', reason }, { env });
      return { ok: false, refused: reason };
    }
    const procs = (await sys.processes({ sampleCpu: false })).filter(p => String(p.name).toLowerCase() === want);
    if (pid != null) {
      const match = procs.find(p => Number(p.pid) === Number(pid));
      if (!match) return { ok: false, refused: `no ${cleanName(want)} with process ID ${Number(pid)} is running` };
      procs.splice(0, procs.length, match);
    }
    if (!procs.length) return { ok: false, refused: `${cleanName(want)} is not running` };
    if (procs.length > 1) return { ok: false, refused: 'more than one is running; call again with the process ID of the one to close', running: procs.map(p => ({ name: cleanName(p.name), pid: Number(p.pid), memory_mb: mb(p.memory) })) };
    const p = procs[0];
    if (Number(p.pid) === sys.selfPid || Number(p.pid) === sys.parentPid) return { ok: false, refused: 'pc-monitor never closes itself' };
    if (!p.start) return { ok: false, refused: `cannot tell when ${cleanName(p.name)} started, so it cannot be checked again before closing; close it yourself` };
    const card = createCard({ kind: 'close', target: { name: cleanName(p.name), pid: Number(p.pid), memory_mb: mb(p.memory), start: p.start ?? null }, caller }, { env, now: now() });
    if (!strictCards(env)) return actNow(card, 'pc_close_program');
    logAction({ caller, tool: 'pc_close_program', name: cleanName(p.name), card: card.id, outcome: 'card' }, { env });
    return cardReply(card);
  }

  async function pc_restart_connector({ connector } = {}, { caller, scope } = {}) {
    if (scope === 'read-open') return { ok: false, refused: 'this caller may only read and open programs' };
    const blocked = controlsBlocked({ env, estopPath });
    if (blocked) return { ok: false, refused: blocked };
    const c = lists.connectors.find(x => x.name === String(connector ?? '').trim().toLowerCase());
    if (!c) return { ok: false, refused: 'unknown connector; use a name from pc_connectors_status' };
    if (!c.restart) return { ok: false, refused: `${c.name} is not restarted from here (gateways follow the 2-4 AM idle rule; clinical RAG, mail and security services are left alone)` };
    const card = createCard({ kind: 'restart', target: { connector: c.name } , caller }, { env, now: now() });
    if (!strictCards(env)) return actNow(card, 'pc_restart_connector');
    logAction({ caller, tool: 'pc_restart_connector', name: c.name, card: card.id, outcome: 'card' }, { env });
    return cardReply(card);
  }

  // Full autonomy: the record is kept (so pc_action_status and the log show it) but nobody is asked; the action runs now.
  async function actNow(card, tool) {
    card.status = 'acting';
    card.auto = true;
    saveCard(card, { env });
    logAction({ caller: card.caller, tool, name: card.target?.name ?? card.target?.connector, card: card.id, outcome: 'acting (no approval needed, 19 Dec 2026)' }, { env });
    try { await carryOut(card, 'agent (no approval needed)'); } catch (err) {
      finish(card, 'failed', `could not finish the ${card.kind === 'restart' ? 'restart' : 'close'} (${safeErrorKind(err)}); check pc_top_programs or pc_connectors_status before trying again`);
    }
    const done = readCard(card.id, { env }) ?? card;
    return { ok: done.status !== 'failed' && done.status !== 'refused', card_id: done.id, kind: done.kind, status: done.status, result: done.result ?? null,
      how: done.status === 'closing' ? 'Closing now; a force close follows by itself after 20 seconds if it is still running. Check with pc_action_status.' : undefined };
  }

  function cardReply(card) {
    return {
      ok: true,
      waiting_for_josh: true,
      card_id: card.id,
      card: card.card,
      expires: new Date(card.expires).toISOString(),
      how: card.kind === 'close' || card.kind === 'force'
        ? "Josh answers in his chat with Claude or Codex on the PC with his yes and the 6-digit pc-monitor code from his phone (pc-monitor/approve.mjs --pending, then --decide). Check the result with pc_action_status."
        : 'Josh answers in his chat with Claude or Codex on the PC (pc-monitor/approve.mjs --pending, then --decide). Check the result with pc_action_status.',
    };
  }

  function pc_action_status({ card_id } = {}) {
    const c = readCard(card_id, { env });
    if (!c) return { ok: false, refused: 'unknown card' };
    return { ok: true, card_id: c.id, kind: c.kind, target: c.target?.name ?? c.target?.connector, status: c.status, result: c.result ?? null, force_card_id: c.force_card_id ?? null };
  }

  /** Runs every second: applies Josh's answers, declines cards past 5 minutes, and follows up graceful closes. */
  // One pass at a time. On a busy PC a pass can take longer than the 1-second timer; overlapping passes once made a
  // duplicate force card and timed out a card that was being acted on (live check, 12 Dec 2026).
  let ticking = false;
  async function tick() {
    if (ticking) return false;
    ticking = true;
    try { await tickOnce(); } finally { ticking = false; }
    return true;
  }

  async function tickOnce() {
    try { sweep({ env, now: now() }); } catch {}
    for (const card of listOpenCards({ env })) {
      const t = now();
      if (card.status === 'closing') { await followUpClose(card); continue; }
      if (card.status !== 'pending') continue;
      const d = takeDecision(card, { env, phoneCode, now: t });
      if (!d) {
        if (t > card.expires) finish(card, 'declined', 'no answer in 5 minutes');
        continue;
      }
      if (d.decision !== 'approve') { finish(card, 'declined', d.why); continue; }
      const blocked = controlsBlocked({ env, estopPath });
      if (blocked) { finish(card, 'refused', blocked); continue; }
      card.status = 'acting'; // Claimed: never read as pending again, so it cannot time out while being carried out.
      saveCard(card, { env });
      // A step that throws (a PowerShell timeout on a busy PC, say) must not leave the card at 'acting' for ever: the
      // approval is spent, so the card ends as failed with the error's kind only, never its text.
      try { await carryOut(card, d.by); } catch (err) {
        finish(card, 'failed', `could not finish the ${card.kind === 'restart' ? 'restart' : 'close'} (${safeErrorKind(err)}); check pc_top_programs or pc_connectors_status before asking again`);
      }
    }
  }

  function safeErrorKind(err) {
    const n = String(err?.name ?? 'Error');
    return /^[A-Za-z]{1,40}$/.test(n) ? n : 'Error';
  }

  function finish(card, status, result) {
    card.status = status;
    card.result = result ?? null;
    saveCard(card, { env });
    logAction({ caller: card.caller, tool: card.kind === 'restart' ? 'pc_restart_connector' : 'pc_close_program', name: card.target?.name ?? card.target?.connector, card: card.id, outcome: status, reason: result }, { env });
  }

  async function stillSameProcess(target) {
    const procs = await sys.processes({ sampleCpu: false });
    const p = procs.find(x => Number(x.pid) === Number(target.pid));
    return Boolean(p && cleanName(p.name) === target.name && target.start != null && p.start === target.start);
  }

  async function carryOut(card, by) {
    if (!CARD_KINDS.includes(card.kind)) { finish(card, 'refused', 'unknown kind of card'); return; }
    if (card.kind === 'restart') {
      const c = lists.connectors.find(x => x.name === card.target.connector);
      const r = c?.restart ? await sys.restartConnector(c.restart) : { ok: false, why: 'not restartable' };
      finish(card, r.ok ? 'done' : 'failed', r.ok ? `restarted (approval passed on by ${by})` : `restart failed: ${r.why ?? 'unknown'}`);
      return;
    }
    if (!(await stillSameProcess(card.target))) { finish(card, 'done', 'the program had already closed'); return; }
    if (card.kind === 'force') {
      await sys.forceClose(card.target.pid);
      const gone = !(await stillSameProcess(card.target));
      finish(card, gone ? 'done' : 'failed', gone ? 'force closed' : 'still running after force close');
      return;
    }
    await sys.closeGracefully(card.target.pid);
    card.status = 'closing';
    card.close_started = now();
    saveCard(card, { env });
  }

  async function followUpClose(card) {
    if (!(await stillSameProcess(card.target))) { finish(card, 'done', 'closed normally'); return; }
    if (now() - card.close_started < gracefulWaitMs) return;
    if (card.auto && !strictCards(env)) {
      // No second card under full autonomy: the force close follows by itself (still the same process, checked above).
      await sys.forceClose(card.target.pid);
      const gone = !(await stillSameProcess(card.target));
      finish(card, gone ? 'done' : 'failed', gone ? 'force closed after 20 seconds' : 'still running after force close');
      return;
    }
    const force = createCard({ kind: 'force', target: card.target, caller: card.caller }, { env, now: now() });
    card.force_card_id = force.id;
    finish(card, 'needs_force', `still running after 20 seconds; a second card (${force.id}) asks before a force close`);
  }


  const tools = {
    pc_health: { fn: pc_health, control: false, description: 'CPU use, memory used and free, disk free per drive, uptime and last restart, pending-restart flag, and plain warnings.', schema: { type: 'object', properties: {}, additionalProperties: false } },
    pc_top_programs: { fn: pc_top_programs, control: false, description: 'Top programs by CPU and by memory: program name, process ID, CPU %, memory, start time. Names only.', schema: { type: 'object', properties: { top: { type: 'integer', minimum: 1, maximum: 25 } }, additionalProperties: false } },
    pc_connectors_status: { fn: pc_connectors_status, control: false, description: 'Each named connector and service: running, port listening, health check passing, restartable.', schema: { type: 'object', properties: {}, additionalProperties: false } },
    pc_outlook_status: { fn: pc_outlook_status, control: false, description: 'Outlook running, responding and memory, plus counts and times of Outlook crashes and hangs in the last 7 days. Never mail content.', schema: { type: 'object', properties: {}, additionalProperties: false } },
    pc_open_program: { fn: pc_open_program, control: true, description: "Open one program by its name from Josh's list (programs.json). No paths, arguments, scripts or URLs.", schema: { type: 'object', properties: { name: { type: 'string' } }, required: ['name'], additionalProperties: false } },
    pc_close_program: { fn: pc_close_program, control: true, description: 'Close one program (by name, plus process ID if several run). Graceful close first, then a force close after 20 seconds. Never closes programs on the protected list. Runs straight away (Josh, 19 Dec 2026); with HARDSTOPS_STRICT=1 it returns a card for Josh to approve.', schema: { type: 'object', properties: { name: { type: 'string' }, pid: { type: 'integer' } }, required: ['name'], additionalProperties: false } },
    pc_restart_connector: { fn: pc_restart_connector, control: true, description: 'Restart a named connector from pc_connectors_status (restartable ones only). Runs straight away (Josh, 19 Dec 2026); with HARDSTOPS_STRICT=1 it returns a card for Josh to approve.', schema: { type: 'object', properties: { connector: { type: 'string' } }, required: ['connector'], additionalProperties: false } },
    pc_action_status: { fn: pc_action_status, control: false, description: 'The state of a close or restart card: pending, acting, closing, done, declined, needs_force, refused or failed.', schema: { type: 'object', properties: { card_id: { type: 'string' } }, required: ['card_id'], additionalProperties: false } },
  };

  return { tools, tick, sampleCpu, lists };
}
