#!/usr/bin/env node
/**
 * Saved-search alerts (Josh, 14 Dec 2026). Once a day (7:30 AM AWST, scheduled task "SearchEverywhere_SavedAlerts")
 * this runs Josh's three saved searches through the LOCAL search_everywhere door on the Codex hub and, when anything is
 * new since the last run, creates ONE unassigned Paperclip task in Agent Ops titled "Saved-search alerts, <date>".
 *
 * - Read-only searches; the only write is that one Paperclip task. Never Crosswalk.
 * - Titles only: never snippets or bodies. The key-leak search names the pattern and the file or repo path, never a
 *   value. core.mjs has already masked patient details and dropped excluded paths before results reach this script.
 * - Renewals search personal mail and the personal calendar only, never WA Health.
 * - "New" means not seen in an earlier run (a hash of source, title and link or path is kept in the state file).
 *   The first run only records what is there, so the first task is not a backlog dump.
 *
 * Run: node saved-search-alerts.mjs [--dry-run]   (--dry-run prints counts only and writes nothing)
 */
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, renameSync, unlinkSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { paperclipIssueKey, redactSecrets } from './core.mjs';
import { PATIENT_MASK, checkPatientData, redactPatientData } from '../../patient-filter.mjs';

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

const LOCAL = process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local');
export const DEFAULT_STATE = path.join(LOCAL, 'search-everywhere', 'saved-alerts-state.json');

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

function defaultCreateTodoistTask(payload) {
  const out = execFileSync('composio', ['execute', 'TODOIST_CREATE_TASK', '-d', '-'], {
    input: JSON.stringify(payload),
    encoding: 'utf8',
    timeout: 45_000,
    windowsHide: true,
  });
  const parsed = JSON.parse(out);
  if (parsed?.successful === false) throw new Error(`TODOIST_CREATE_TASK: ${parsed.error || 'failed'}`);
  return parsed?.data ?? parsed;
}

const oneLine = s => String(s || '').replace(/\s+/g, ' ').trim().slice(0, 160);
const CLINICAL_OR_PATIENT_RE = /\b(patient|umrn|mrn|appointment|clinic|oncology|psychiat\w*|referral|discharge|medicare|dob|prescription|pathology|radiology)\b/i;

export async function runAlerts({ client, state, now = new Date(), searches = SAVED_SEARCHES }) {
  const seen = new Set(state.seen || []);
  const ownAlertKeys = new Set(Array.isArray(state.ownAlertKeys) ? state.ownAlertKeys : []);
  const first = !state.lastRun;
  // Each search keeps its own watermark, moved on only when every query and source of that search answered, so an
  // outage is searched again next run instead of skipped (Codex review, ai-rules 400). Seen hashes stop repeats.
  const watermarks = { ...(state.watermarks || {}) };
  const prevRenewalsWatermark = watermarks.renewals || state.lastRun || null;
  const sections = [];
  const todoistCreates = [];
  const todoistKeys = [];
  const problems = [];
  const newKeys = [];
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
        newKeys.push(k);
        const title = oneLine(r.title);
        // Personal mail/calendar renewal hits belong in Todoist Renewals & bills, never Paperclip (Josh, 29 Dec 2026).
        if (s.key === 'renewals') {
          const rawTitle = String(r.title || '').replace(/\s+/g, ' ').trim();
          const secretCleaned = redactSecrets(rawTitle);
          const patientRedacted = redactPatientData(secretCleaned, { tier: 'store_send', replacement: PATIENT_MASK });
          const sensitive =
            patientRedacted.redacted ||
            checkPatientData(rawTitle, { tier: 'store_send' }).blocked ||
            checkPatientData(patientRedacted.text, { tier: 'store_send' }).blocked ||
            CLINICAL_OR_PATIENT_RE.test(rawTitle);
          const sourceLabel = r.source === 'calendar_personal' ? 'calendar' : 'email';
          const hitDate = r.date ? r.date.slice(0, 10) : date;
          const content = sensitive
            ? `Check personal ${sourceLabel} renewal alert (${hitDate})`
            : `Check personal ${sourceLabel}: ${oneLine(secretCleaned)} (${hitDate})`;
          todoistKeys.push(k);
          todoistCreates.push({
            project_id: TODOIST_RENEWALS_PROJECT_ID,
            section_id: TODOIST_ACTION_SECTION_ID,
            content,
            description: `Saved-search alert (${r.source}, matched "${query}", ${hitDate}). Title only; open in its own app.`,
            due_date: date,
            priority: 3,
          });
          continue;
        }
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
  const total = paperclipTotal + todoistCreates.length;
  const nextState = { lastRun: now.toISOString(), watermarks, seen: [...seen].slice(-5000), ownAlertKeys: [...ownAlertKeys] };
  if (first || !total) return { create: null, todoistCreates: [], todoistKeys: [], prevRenewalsWatermark, total, first, problems: [...new Set(problems)], nextState };
  if (!paperclipTotal) return { create: null, todoistCreates, todoistKeys, prevRenewalsWatermark, total, first, problems: [...new Set(problems)], nextState };
  const body = [
    `New results from Josh's saved searches since ${state.lastRun.slice(0, 16).replace('T', ' ')} UTC. Titles only; open each in its own tool.`,
    '',
    ...sections.flatMap(x => [`**${x.label}**`, ...x.lines.slice(0, MAX_LINES_PER_ALERT), ...(x.lines.length > MAX_LINES_PER_ALERT ? [`- …and ${x.lines.length - MAX_LINES_PER_ALERT} more`] : []), '']),
    ...(problems.length ? ['**Sources that did not answer**', ...[...new Set(problems)].map(p => `- ${p}`)] : []),
  ].join('\n');
  return {
    create: { companyId: PAPERCLIP_COMPANY_ID, projectId: AGENT_OPS_PROJECT_ID, title: `Saved-search alerts, ${date}`, description: body },
    todoistCreates, todoistKeys, prevRenewalsWatermark, total, first, problems: [...new Set(problems)], nextState,
  };
}

const readCheckpoint = file => existsSync(file) ? readFileSync(file, 'utf8') : null;

function withoutTodoistProgress(nextState, res) {
  const drop = new Set(Array.isArray(res.todoistKeys) ? res.todoistKeys : []);
  const seen = Array.isArray(nextState.seen) ? nextState.seen.filter(k => !drop.has(k)) : [];
  const watermarks = { ...(nextState.watermarks || {}) };
  if (res.prevRenewalsWatermark) watermarks.renewals = res.prevRenewalsWatermark;
  else delete watermarks.renewals;
  return { ...nextState, seen, watermarks };
}

// Reserve before sending. An interrupted or ambiguous write must be reconciled
// before the next send. Keep Todoist and Paperclip reservations independent so
// a personal-task failure never blocks technical key-leak or agent-error alerts.
export async function checkpointAlerts(statePath, original, res, client) {
  const pending = statePath + '.pending';
  const todoistPending = statePath + '.todoist.pending';
  const staged = statePath + '.staged';
  mkdirSync(path.dirname(statePath), { recursive: true });
  const todoistList = Array.isArray(res.todoistCreates) ? res.todoistCreates : [];

  let todoistStatus = 'none';
  let reservedTodoist = false;
  if (todoistList.length && typeof client.createTodoistTask === 'function') {
    const todoistHash = createHash('sha256').update(JSON.stringify(todoistList)).digest('hex');
    try {
      writeFileSync(todoistPending, JSON.stringify({ requestHash: todoistHash, count: todoistList.length }),
        { flag: 'wx', mode: 0o600, flush: true });
      reservedTodoist = true;
    } catch {
      // Any Todoist reservation failure (EEXIST or I/O) keeps Todoist skipped without blocking Paperclip alerts.
      todoistStatus = 'pending';
    }
    if (reservedTodoist) {
      if (readCheckpoint(statePath) !== original) {
        try { unlinkSync(todoistPending); } catch {}
        return 'superseded';
      }
      todoistStatus = 'confirmed';
      for (const task of todoistList) {
        try { await client.createTodoistTask(task); }
        catch { todoistStatus = 'pending'; break; }
      }
      // Keep todoistPending on disk until after renameSync(staged, statePath) commits durably.
    }
  }

  let next = todoistStatus === 'pending' ? withoutTodoistProgress(res.nextState, res) : res.nextState;
  // Todoist-only runs never touch the shared Paperclip .pending lock file.
  if (!res.create) {
    if (todoistStatus === 'pending') return 'pending';
    if (readCheckpoint(statePath) !== original) return 'superseded';
    writeFileSync(staged, JSON.stringify(next), { flag: 'wx', mode: 0o600, flush: true });
    renameSync(staged, statePath);
    if (reservedTodoist && todoistStatus === 'confirmed') {
      try { unlinkSync(todoistPending); } catch {}
    }
    return todoistStatus === 'confirmed' ? 'todoist_confirmed' : 'no_task';
  }
  const requestHash = createHash('sha256').update(JSON.stringify(res.create)).digest('hex');
  try {
    writeFileSync(pending, JSON.stringify({ requestHash, nextState: next }),
      { flag: 'wx', mode: 0o600, flush: true });
  } catch (err) {
    if (err.code === 'EEXIST') return 'pending';
    throw err;
  }
  if (readCheckpoint(statePath) !== original) {
    try { unlinkSync(pending); } catch {}
    return 'superseded';
  }
  let created;
  try { created = await client.createTask(res.create); }
  catch { return 'pending'; }
  if (created === UNCONFIRMED_CREATE) return 'pending';
  const beforeReceipt = next;
  next = recordAlertReceipt(next, created);
  const receivedId = next !== beforeReceipt;
  writeFileSync(staged, JSON.stringify(next), { flag: 'wx', mode: 0o600, flush: true });
  renameSync(staged, statePath);
  try { unlinkSync(pending); } catch {}
  if (reservedTodoist && todoistStatus === 'confirmed') {
    try { unlinkSync(todoistPending); } catch {}
  }
  return receivedId ? 'confirmed' : 'accepted_without_id';
}

async function main() {
  const dry = process.argv.includes('--dry-run');
  const statePath = process.env.SE_ALERTS_STATE || DEFAULT_STATE;
  const original = readCheckpoint(statePath);
  const state = original === null ? {} : JSON.parse(original);
  if (state.pendingAlert || existsSync(statePath + '.pending')) {
    console.log(JSON.stringify({ alert_status: 'creation_unconfirmed', ...(dry && { dry_run: true }) }));
    process.exitCode = 1;
    return;
  }
  const todoistPending = existsSync(statePath + '.todoist.pending');
  const client = makeHubClient();
  const res = await runAlerts({ client, state });
  const summary = { first_run: res.first, new_results: res.total, task: Boolean(res.create), problems: res.problems.length };
  if (dry) { console.log(JSON.stringify({ dry_run: true, ...summary, ...(todoistPending && { todoist_status: 'creation_unconfirmed' }) })); return; }
  const status = await checkpointAlerts(statePath, original, res, client);
  const todoistUnconfirmed = existsSync(statePath + '.todoist.pending');
  if (status === 'pending' || todoistUnconfirmed) process.exitCode = 1;
  console.log(JSON.stringify({
    ...summary,
    alert_status: status === 'pending' ? 'creation_unconfirmed' : status,
    ...(todoistUnconfirmed && { todoist_status: 'creation_unconfirmed' }),
  }));
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch(err => { console.error(`saved-search-alerts failed: ${oneLine(err.message)}`); process.exit(1); });
}
