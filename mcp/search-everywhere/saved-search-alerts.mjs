#!/usr/bin/env node
/**
 * Saved-search alerts (Josh, 14 Dec 2026; 3-home split, 29 Dec 2026). Once a day (7:30 AM AWST, scheduled task
 * "SearchEverywhere_SavedAlerts") this runs Josh's three saved searches through the LOCAL search_everywhere door on the
 * Codex hub:
 *   - Technical searches (key_leaks, agent_errors) create ONE unassigned Paperclip task in Agent Ops titled
 *     "Saved-search alerts, <date>".
 *   - Personal renewals (mail_personal, calendar_personal) route ONLY to Todoist "Renewals & bills" ->
 *     "Action / Failed Payments" as metadata-only alerts (subject text omitted for privacy; open in its own app).
 *
 * Paperclip and Todoist keep completely separate state files and .pending lock files so a failure or unconfirmed write
 * in one lane never blocks, delays, or overwrites checkpoints in the other. Never Crosswalk.
 *
 * Run: node saved-search-alerts.mjs [--dry-run]   (--dry-run prints counts only and writes nothing)
 */
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, renameSync, unlinkSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { paperclipIssueKey } from './core.mjs';

export const PAPERCLIP_COMPANY_ID = '9ce3e1b6-321c-44a2-9d62-f9a2956dbf01';
export const AGENT_OPS_PROJECT_ID = '1b13d837-f873-485f-8cf1-6908672beaea';
export const TODOIST_RENEWALS_PROJECT_ID = '6j9HPRfRMHRWMJVC';
export const TODOIST_ACTION_SECTION_ID = '6jH29fPf9WHh82Gj'; // Action / Failed Payments
export const HUB = 'http://127.0.0.1:8746';
export const MAX_LINES_PER_ALERT = 40;
export const UNCONFIRMED_CREATE = Symbol('unconfirmed alert creation');

export const SAVED_SEARCHES = Object.freeze([
  {
    key: 'renewals',
    label: 'Renewals and expiry (personal mail and calendar)',
    sources: ['mail_personal', 'calendar_personal'],
    queries: ['renewal', 'expiry', 'invoice', 'due'],
    sinceLastRun: true,
  },
  {
    key: 'key_leaks',
    label: 'Possible key leaks (names and paths only; backup to the daily leak alarm)',
    sources: ['github', 'pc_files'],
    queries: ['BEGIN PRIVATE KEY', 'sk-ant-', 'ghp_', 'github_pat_', 'AKIA', 'xoxb-', 'api_key', 'client_secret'],
    sinceLastRun: false,
    showQuery: true,
  },
  {
    key: 'agent_errors',
    label: 'Agent errors (Paperclip tasks and notes)',
    sources: ['paperclip', 'notes'],
    queries: ['failed', 'timeout', 'blocked'],
    sinceLastRun: true,
  },
]);

export const PAPERCLIP_SEARCHES = Object.freeze(SAVED_SEARCHES.filter(s => s.key !== 'renewals'));
export const TODOIST_SEARCHES = Object.freeze(SAVED_SEARCHES.filter(s => s.key === 'renewals'));

const LOCAL = process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local');
export const DEFAULT_STATE = path.join(LOCAL, 'search-everywhere', 'saved-alerts-state.json');

export const todoistStatePathFor = (statePath) =>
  statePath.endsWith('.json') ? statePath.slice(0, -5) + '.todoist.json' : statePath + '.todoist.json';

// On upgrade from the single-state layout, seed the new Todoist lane from the legacy renewal cursor and seen hashes
// so a fresh renewal arriving right after upgrade is alerted immediately instead of silently baselined.
export function seedTodoistState(legacyState) {
  if (!legacyState || typeof legacyState !== 'object' || !legacyState.lastRun) return {};
  const renewalsMark = legacyState.watermarks?.renewals || legacyState.lastRun;
  return {
    lastRun: renewalsMark,
    watermarks: { renewals: renewalsMark },
    seen: Array.isArray(legacyState.seen) ? legacyState.seen : [],
  };
}

// Mail and calendar results carry no link, path or id, so their date tells repeat messages and occurrences with the
// same subject apart (Codex review, ai-rules 400).
// GitHub code links carry the commit id, so every commit looked like a new hit. A code hit with a content hash is keyed
// on repo and path (the link less its commit), the matched term and that hash: any edit to the file reports it again.
// Without a hash the link is kept, so a changed file is never hidden.
export const resultKey = (search, r, query = '') => {
  const where = r.blobSha
    ? [String(r.link || '').replace(/\/blob\/[0-9a-f]{40}\//, '/blob/'), query, r.blobSha]
    : [r.link || r.path || r.id || r.date || ''];
  return createHash('sha256').update([search, r.source, r.title || '', ...where].join('\u0000')).digest('hex').slice(0, 32);
};

export function recordAlertReceipt(state, created) {
  const key = paperclipIssueKey(created?.id);
  if (!key) return state;
  const keys = new Set(state.ownAlertKeys || []);
  keys.add(key);
  return { ...state, ownAlertKeys: [...keys].slice(-5000) };
}

// Perth has no daylight saving: AWST is UTC+8 all year.
export const awstDate = (d = new Date()) => new Date(d.getTime() + 8 * 3_600_000).toISOString().slice(0, 10);

async function rpc(url, method, params, { fetchImpl = fetch, timeoutMs = 90_000, missingReceiptOk = false } = {}) {
  const resp = await fetchImpl(url, {
    method: 'POST',
    headers: { 'content-type': 'application/json', accept: 'application/json, text/event-stream' },
    body: JSON.stringify({ jsonrpc: '2.0', id: 1, method, params }),
    signal: AbortSignal.timeout(timeoutMs),
  });
  if (!resp.ok) throw new Error(`${new URL(url).pathname} HTTP ${resp.status}`);
  const text = await resp.text().catch(err => {
    if (!missingReceiptOk) throw err;
    return '';
  });
  const m = text.match(/\{[\s\S]*\}/);
  let body = {};
  try { if (m) body = JSON.parse(m[0]); }
  catch (err) {
    if (!missingReceiptOk) throw err;
    return UNCONFIRMED_CREATE;
  }
  if (body.error) throw new Error(`${method}: ${body.error.message || 'error'}`);
  const content = Array.isArray(body.result?.content) ? body.result.content.find(c => c.type === 'text')?.text : undefined;
  if (body.result?.isError) throw new Error(`${method}: ${String(content || 'tool error').slice(0, 200)}`);
  if (missingReceiptOk && paperclipIssueKey(body.result?.structuredContent?.id)) {
    return body.result.structuredContent;
  }
  if (content) {
    try {
      const parsed = JSON.parse(content);
      if (!missingReceiptOk || body.result.isError === false || paperclipIssueKey(parsed?.id)) return parsed;
    }
    catch (err) { if (!missingReceiptOk) throw err; }
  }
  const result = body.result?.structuredContent ?? body.result;
  if (missingReceiptOk && body.result?.isError !== false && !paperclipIssueKey(result?.id)) {
    return UNCONFIRMED_CREATE;
  }
  return result;
}

export function makeHubClient({ hub = HUB, fetchImpl = fetch, createTodoistTask = defaultCreateTodoistTask } = {}) {
  return {
    search: args => rpc(`${hub}/search?client=saved-search-alerts`, 'tools/call', { name: 'search_everywhere', arguments: args }, { fetchImpl }),
    createTask: args => rpc(`${hub}/paperclip/codex`, 'tools/call', { name: 'paperclipCreateIssue', arguments: args }, { fetchImpl, missingReceiptOk: true }),
    createTodoistTask,
  };
}

const isNonEmptyId = (v) => typeof v === 'string' && v.trim().length > 0;
const hasTodoistTaskId = (r) => Boolean(
  r && typeof r === 'object' && [r.id, r.task?.id, r.data?.id, r.data?.task?.id].some(isNonEmptyId),
);

function defaultCreateTodoistTask(payload) {
  const out = execFileSync('composio', ['execute', 'TODOIST_CREATE_TASK', '-d', '-'], {
    input: JSON.stringify(payload),
    encoding: 'utf8',
    timeout: 45_000,
    windowsHide: true,
  });
  const parsed = JSON.parse(out);
  if (parsed?.successful === false) throw new Error(`TODOIST_CREATE_TASK: ${parsed.error || 'failed'}`);
  const receipt = parsed?.data ?? parsed;
  if (!hasTodoistTaskId(receipt)) throw new Error('TODOIST_CREATE_TASK: missing task id receipt');
  return receipt;
}

const oneLine = s => String(s || '').replace(/\s+/g, ' ').trim().slice(0, 160);

export async function runAlerts({ client, state, now = new Date(), searches = SAVED_SEARCHES }) {
  const seen = new Set(state.seen || []);
  const ownAlertKeys = new Set(Array.isArray(state.ownAlertKeys) ? state.ownAlertKeys : []);
  const first = !state.lastRun;
  // Each search keeps its own watermark, moved on only when every query and source of that search answered, so an
  // outage is searched again next run instead of skipped (Codex review, ai-rules 400). Seen hashes stop repeats.
  const watermarks = { ...(state.watermarks || {}) };
  const sections = [];
  const todoistCreates = [];
  const todoistBuckets = new Set();
  let todoistHitCount = 0;
  const problems = [];
  const date = awstDate(now);
  for (const s of searches) {
    const lines = [];
    const mark = watermarks[s.key] || state.lastRun;
    const since = mark ? mark.slice(0, 10) : undefined;
    let complete = true;
    for (const query of s.queries) {
      let out;
      try {
        out = await client.search({ query, sources: s.sources, limit: 30, ...(s.sinceLastRun && since ? { since } : {}) });
      } catch (err) {
        problems.push(`${s.key}: search failed (${oneLine(err.message).slice(0, 80)})`);
        complete = false;
        continue;
      }
      for (const [src, st] of Object.entries(out.sources || {})) {
        if (st.status !== 'ok' && st.status !== 'excluded') { problems.push(`${s.key}/${src}: ${st.status}`); complete = false; }
      }
      for (const r of out.results || []) {
        if (r.source === 'paperclip' && ownAlertKeys.has(r.paperclipIssueKey)) continue;
        const k = resultKey(s.key, r, query);
        if (seen.has(k)) continue;
        seen.add(k);
        // Personal mail/calendar renewal hits belong in Todoist Renewals & bills, never Paperclip (Josh, 29 Dec 2026).
        // Subject text is omitted by construction so secrets or patient details can never leave the local door.
        if (s.key === 'renewals') {
          todoistHitCount += 1;
          const sourceLabel = r.source === 'calendar_personal' ? 'calendar' : 'email';
          const hitDate = r.date ? r.date.slice(0, 10) : date;
          const bucket = `${sourceLabel}:${hitDate}`;
          if (!todoistBuckets.has(bucket)) {
            todoistBuckets.add(bucket);
            todoistCreates.push({
              project_id: TODOIST_RENEWALS_PROJECT_ID,
              section_id: TODOIST_ACTION_SECTION_ID,
              content: `Check personal ${sourceLabel} renewal alert (${hitDate})`,
              description: `Saved-search alert (${r.source}, matched "${query}", ${hitDate}). Subject omitted for privacy; open in its own app.`,
              due_date: date,
              priority: 3,
            });
          }
          continue;
        }
        const title = oneLine(r.title);
        const where = r.path || r.link || '';
        const tail = s.showQuery ? ` (matched "${query}"${where ? `; ${oneLine(where)}` : ''})` : (r.date ? ` (${r.date.slice(0, 10)})` : '');
        const label = r.source === 'github' || r.contentTrust === 'untrusted' ? 'Untrusted source text: ' : '';
        lines.push(`- [${r.source}] ${label}${title}${tail}`);
      }
    }
    watermarks[s.key] = complete || !mark ? now.toISOString() : mark;
    if (lines.length) sections.push({ label: s.label, lines });
  }
  const paperclipTotal = sections.reduce((n, x) => n + x.lines.length, 0);
  const total = paperclipTotal + todoistHitCount;
  const nextState = { lastRun: now.toISOString(), watermarks, seen: [...seen].slice(-5000), ownAlertKeys: [...ownAlertKeys] };
  if (first || !total) return { create: null, todoistCreates: [], total, first, problems: [...new Set(problems)], nextState };
  if (!paperclipTotal) return { create: null, todoistCreates, total, first, problems: [...new Set(problems)], nextState };
  const body = [
    `New results from Josh's saved searches since ${state.lastRun.slice(0, 16).replace('T', ' ')} UTC. Titles only; open each in its own tool.`,
    '',
    ...sections.flatMap(x => [`**${x.label}**`, ...x.lines.slice(0, MAX_LINES_PER_ALERT), ...(x.lines.length > MAX_LINES_PER_ALERT ? [`- …and ${x.lines.length - MAX_LINES_PER_ALERT} more`] : []), '']),
    ...(problems.length ? ['**Sources that did not answer**', ...[...new Set(problems)].map(p => `- ${p}`)] : []),
  ].join('\n');
  return {
    create: { companyId: PAPERCLIP_COMPANY_ID, projectId: AGENT_OPS_PROJECT_ID, title: `Saved-search alerts, ${date}`, description: body },
    todoistCreates, total, first, problems: [...new Set(problems)], nextState,
  };
}

const readCheckpoint = file => existsSync(file) ? readFileSync(file, 'utf8') : null;

// Paperclip checkpoint: reserves statePath + '.pending' before sending and commits statePath durably before clearing.
export async function checkpointAlerts(statePath, original, res, client) {
  const pending = statePath + '.pending';
  const staged = statePath + '.staged';
  mkdirSync(path.dirname(statePath), { recursive: true });
  const requestHash = res.create ? createHash('sha256').update(JSON.stringify(res.create)).digest('hex') : null;
  try {
    writeFileSync(pending, JSON.stringify({ requestHash, nextState: res.nextState }),
      { flag: 'wx', mode: 0o600, flush: true });
  } catch (err) {
    if (err.code === 'EEXIST') return 'pending';
    throw err;
  }
  if (readCheckpoint(statePath) !== original) {
    try { unlinkSync(pending); } catch {}
    return 'superseded';
  }
  let next = res.nextState;
  let receivedId = false;
  if (res.create) {
    let created;
    try { created = await client.createTask(res.create); }
    catch { return 'pending'; }
    if (created === UNCONFIRMED_CREATE) return 'pending';
    const beforeReceipt = next;
    next = recordAlertReceipt(next, created);
    receivedId = next !== beforeReceipt;
  }
  writeFileSync(staged, JSON.stringify(next), { flag: 'wx', mode: 0o600, flush: true });
  renameSync(staged, statePath);
  try { unlinkSync(pending); } catch {}
  return res.create ? (receivedId ? 'confirmed' : 'accepted_without_id') : 'no_task';
}

// Todoist checkpoint: fully isolated state file and .pending lock so Todoist never blocks or races Paperclip.
export async function checkpointTodoistAlerts(todoistStatePath, original, res, client) {
  const pending = todoistStatePath + '.pending';
  const staged = todoistStatePath + '.staged';
  mkdirSync(path.dirname(todoistStatePath), { recursive: true });
  const todoistList = Array.isArray(res.todoistCreates) ? res.todoistCreates : [];
  const requestHash = todoistList.length ? createHash('sha256').update(JSON.stringify(todoistList)).digest('hex') : null;
  try {
    writeFileSync(pending, JSON.stringify({ requestHash, count: todoistList.length }),
      { flag: 'wx', mode: 0o600, flush: true });
  } catch (err) {
    if (err.code === 'EEXIST') return 'pending';
    return 'pending';
  }
  if (readCheckpoint(todoistStatePath) !== original) {
    try { unlinkSync(pending); } catch {}
    return 'superseded';
  }
  for (const task of todoistList) {
    let receipt;
    try { receipt = await client.createTodoistTask(task); }
    catch { return 'pending'; }
    if (!hasTodoistTaskId(receipt)) return 'pending';
  }
  writeFileSync(staged, JSON.stringify(res.nextState), { flag: 'wx', mode: 0o600, flush: true });
  renameSync(staged, todoistStatePath);
  try { unlinkSync(pending); } catch {}
  return todoistList.length ? 'todoist_confirmed' : 'no_task';
}

export async function runMain({
  dry = process.argv.includes('--dry-run'),
  statePath = process.env.SE_ALERTS_STATE || DEFAULT_STATE,
  todoistStatePath = process.env.SE_ALERTS_TODOIST_STATE || todoistStatePathFor(statePath),
  client = makeHubClient(),
  now = new Date(),
} = {}) {
  // Capture the pre-run legacy state BEFORE either lane writes so:
  // (a) fresh installs stay empty/baseline-only in Todoist instead of inheriting Paperclip's new lastRun;
  // (b) upgrades lacking watermarks.renewals keep the old lastRun cursor instead of skipping fresh renewals.
  let preRunLegacyState = null;
  try {
    const rawLegacy = readCheckpoint(statePath);
    if (rawLegacy !== null) preRunLegacyState = JSON.parse(rawLegacy);
  } catch {
    preRunLegacyState = null;
  }

  let alertStatus = 'no_task';
  let paperclipFirst = false;
  let paperclipResults = 0;
  let paperclipTask = false;
  let paperclipProblems = 0;

  try {
    const original = readCheckpoint(statePath);
    const state = original === null ? {} : JSON.parse(original);
    if (state.pendingAlert || existsSync(statePath + '.pending')) {
      alertStatus = 'creation_unconfirmed';
      process.exitCode = 1;
    } else {
      const res = await runAlerts({ client, state, now, searches: PAPERCLIP_SEARCHES });
      paperclipFirst = res.first;
      paperclipResults = res.total;
      paperclipTask = Boolean(res.create);
      paperclipProblems = res.problems.length;
      if (!dry) {
        const st = await checkpointAlerts(statePath, original, res, client);
        alertStatus = st === 'pending' ? 'creation_unconfirmed' : st;
        if (st === 'pending') process.exitCode = 1;
      }
    }
  } catch {
    alertStatus = 'error';
    process.exitCode = 1;
  }

  let todoistStatus = 'no_task';
  let todoistResults = 0;
  let todoistTasks = 0;
  let todoistProblems = 0;

  try {
    const todoistOriginal = readCheckpoint(todoistStatePath);
    const todoistState = todoistOriginal === null ? seedTodoistState(preRunLegacyState) : JSON.parse(todoistOriginal);
    if (existsSync(todoistStatePath + '.pending')) {
      todoistStatus = 'creation_unconfirmed';
      process.exitCode = 1;
    } else {
      const res = await runAlerts({ client, state: todoistState, now, searches: TODOIST_SEARCHES });
      todoistResults = res.total;
      todoistTasks = res.todoistCreates.length;
      todoistProblems = res.problems.length;
      if (!dry) {
        const st = await checkpointTodoistAlerts(todoistStatePath, todoistOriginal, res, client);
        todoistStatus = st === 'pending' ? 'creation_unconfirmed' : st;
        if (st === 'pending') process.exitCode = 1;
      }
    }
  } catch {
    todoistStatus = 'error';
    process.exitCode = 1;
  }

  return {
    ...(dry && { dry_run: true }),
    first_run: paperclipFirst,
    new_results: paperclipResults + todoistResults,
    task: paperclipTask,
    todoist_tasks: todoistTasks,
    problems: paperclipProblems + todoistProblems,
    alert_status: alertStatus,
    todoist_status: todoistStatus,
  };
}

async function main() {
  const summary = await runMain();
  console.log(JSON.stringify(summary));
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch(err => { console.error(`saved-search-alerts failed: ${oneLine(err.message)}`); process.exit(1); });
}
