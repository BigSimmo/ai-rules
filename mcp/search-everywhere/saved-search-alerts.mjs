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
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const PAPERCLIP_COMPANY_ID = '9ce3e1b6-321c-44a2-9d62-f9a2956dbf01';
export const AGENT_OPS_PROJECT_ID = '1b13d837-f873-485f-8cf1-6908672beaea';
export const HUB = 'http://127.0.0.1:8746';
export const MAX_LINES_PER_ALERT = 40;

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
export const resultKey = (search, r) =>
  createHash('sha256').update([search, r.source, r.title || '', r.link || r.path || r.id || r.date || ''].join('\u0000')).digest('hex').slice(0, 32);

// Perth has no daylight saving: AWST is UTC+8 all year.
export const awstDate = (d = new Date()) => new Date(d.getTime() + 8 * 3_600_000).toISOString().slice(0, 10);

async function rpc(url, method, params, { fetchImpl = fetch, timeoutMs = 90_000 } = {}) {
  const resp = await fetchImpl(url, {
    method: 'POST',
    headers: { 'content-type': 'application/json', accept: 'application/json, text/event-stream' },
    body: JSON.stringify({ jsonrpc: '2.0', id: 1, method, params }),
    signal: AbortSignal.timeout(timeoutMs),
  });
  const text = await resp.text();
  if (!resp.ok) throw new Error(`${new URL(url).pathname} HTTP ${resp.status}`);
  const m = text.match(/\{[\s\S]*\}/);
  const body = m ? JSON.parse(m[0]) : {};
  if (body.error) throw new Error(`${method}: ${body.error.message || 'error'}`);
  const content = body.result?.content?.find(c => c.type === 'text')?.text;
  if (body.result?.isError) throw new Error(`${method}: ${String(content || 'tool error').slice(0, 200)}`);
  return content ? JSON.parse(content) : body.result;
}

export function makeHubClient({ hub = HUB, fetchImpl = fetch } = {}) {
  return {
    search: args => rpc(`${hub}/search?client=saved-search-alerts`, 'tools/call', { name: 'search_everywhere', arguments: args }, { fetchImpl }),
    createTask: args => rpc(`${hub}/paperclip/codex`, 'tools/call', { name: 'paperclipCreateIssue', arguments: args }, { fetchImpl }),
  };
}

const oneLine = s => String(s || '').replace(/\s+/g, ' ').trim().slice(0, 160);

export async function runAlerts({ client, state, now = new Date(), searches = SAVED_SEARCHES }) {
  const seen = new Set(state.seen || []);
  const first = !state.lastRun;
  // Each search keeps its own watermark, moved on only when every query and source of that search answered, so an
  // outage is searched again next run instead of skipped (Codex review, ai-rules 400). Seen hashes stop repeats.
  const watermarks = { ...(state.watermarks || {}) };
  const sections = [];
  const problems = [];
  const newKeys = [];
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
        const k = resultKey(s.key, r);
        if (seen.has(k)) continue;
        seen.add(k);
        newKeys.push(k);
        const where = r.path || r.link || '';
        const tail = s.showQuery ? ` (matched "${query}"${where ? `; ${oneLine(where)}` : ''})` : (r.date ? ` (${r.date.slice(0, 10)})` : '');
        const label = r.source === 'github' || r.contentTrust === 'untrusted' ? 'Untrusted source text: ' : '';
        lines.push(`- [${r.source}] ${label}${oneLine(r.title)}${tail}`);
      }
    }
    watermarks[s.key] = complete || !mark ? now.toISOString() : mark;
    if (lines.length) sections.push({ label: s.label, lines });
  }
  const total = sections.reduce((n, x) => n + x.lines.length, 0);
  const nextState = { lastRun: now.toISOString(), watermarks, seen: [...seen].slice(-5000) };
  if (first || !total) return { create: null, total, first, problems: [...new Set(problems)], nextState };
  const date = awstDate(now);
  const body = [
    `New results from Josh's saved searches since ${state.lastRun.slice(0, 16).replace('T', ' ')} UTC. Titles only; open each in its own tool.`,
    '',
    ...sections.flatMap(x => [`**${x.label}**`, ...x.lines.slice(0, MAX_LINES_PER_ALERT), ...(x.lines.length > MAX_LINES_PER_ALERT ? [`- …and ${x.lines.length - MAX_LINES_PER_ALERT} more`] : []), '']),
    ...(problems.length ? ['**Sources that did not answer**', ...[...new Set(problems)].map(p => `- ${p}`)] : []),
  ].join('\n');
  return {
    create: { companyId: PAPERCLIP_COMPANY_ID, projectId: AGENT_OPS_PROJECT_ID, title: `Saved-search alerts, ${date}`, description: body },
    total, first, problems: [...new Set(problems)], nextState,
  };
}

async function main() {
  const dry = process.argv.includes('--dry-run');
  const statePath = process.env.SE_ALERTS_STATE || DEFAULT_STATE;
  const state = existsSync(statePath) ? JSON.parse(readFileSync(statePath, 'utf8')) : {};
  const client = makeHubClient();
  const res = await runAlerts({ client, state });
  const summary = { first_run: res.first, new_results: res.total, task: Boolean(res.create), problems: res.problems.length };
  if (dry) { console.log(JSON.stringify({ dry_run: true, ...summary })); return; }
  if (res.create) {
    const created = await client.createTask(res.create);
    summary.task_id = created?.identifier || created?.id || 'created';
  }
  mkdirSync(path.dirname(statePath), { recursive: true });
  writeFileSync(statePath, JSON.stringify(res.nextState));
  console.log(JSON.stringify(summary));
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch(err => { console.error(`saved-search-alerts failed: ${oneLine(err.message)}`); process.exit(1); });
}
