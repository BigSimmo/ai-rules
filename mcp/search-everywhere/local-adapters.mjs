/**
 * Local-door source adapters for search_everywhere. Each adapter is read-only and reuses a tool or server that already
 * runs on the PC; none starts a second copy of a server. Credentials stay inside the hub and the CLIs; nothing here
 * reads or prints one.
 *
 * deps.callTool(route, tool, args, { timeoutMs, signal }) calls an existing Codex hub route (for example '/outlook-local')
 * and resolves to the MCP tool result. deps.runFile(exe, args, { env, timeoutMs, signal }) runs a program with no shell, so a
 * query can never be read as a command.
 */
import { execFile } from 'node:child_process';
import { existsSync, readdirSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { EXCLUSIONS, extractRecords, isCloudSafeClinicalRagRecord } from './core.mjs';
import { makeNameIndex } from './name-index.mjs';

const HOME = os.homedir();
const LOCAL = process.env.LOCALAPPDATA || path.join(HOME, 'AppData', 'Local');
// The Supermemory spaces Josh named for his agents (12 Dec 2026). Searching with no space named finds nothing.
export const SUPERMEMORY_SPACES = Object.freeze(['josh_preferences', 'codex_continuity', 'psychsift_engineering',
  'wardflow_design', 'caring_contacts_engineering', 'communication_engineering', 'hermes']);
export const GITHUB_OWNER = 'BigSimmo';
export const DEFAULT_PATHS = Object.freeze({
  python: ['Python312', 'Python314', 'Python313'].map(v => path.join(LOCAL, 'Programs', 'Python', v, 'python.exe')).find(p => existsSync(p))
    || path.join(LOCAL, 'Programs', 'Python', 'Python314', 'python.exe'),
  driveStore: path.join(HOME, 'Tools', 'drive-store', 'drive_store.py'),
  zoteroPython: path.join(LOCAL, 'hermes', 'hermes-agent', 'venv', 'Scripts', 'python.exe'),
  zoteroSearch: path.join(HOME, 'Tools', 'zotero-search', 'zotero_search.py'),
  ntn: path.join(LOCAL, 'Microsoft', 'WinGet', 'Links', 'ntn.exe'),
  gh: [path.join(process.env.ProgramFiles || 'C:\\Program Files', 'GitHub CLI', 'gh.exe'), path.join(LOCAL, 'Programs', 'GitHub CLI', 'gh.exe')].find(p => existsSync(p))
    || path.join(process.env.ProgramFiles || 'C:\\Program Files', 'GitHub CLI', 'gh.exe'),
  powershell: path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe'),
  oneDrivePersonal: process.env.OneDriveConsumer || process.env.OneDrive || path.join(HOME, 'OneDrive'),
  home: HOME,
});

export function runFileDefault(exe, args, { env, timeoutMs = 8000, signal } = {}) {
  return new Promise((resolve, reject) => {
    signal?.throwIfAborted();
    const child = execFile(exe, args, { env: env ? { ...process.env, ...env } : process.env, timeout: timeoutMs,
      signal, killSignal: 'SIGKILL', windowsHide: true, maxBuffer: 8 * 1024 * 1024, encoding: 'utf8' },
      // A timed-out or killed program may have printed only part of its output, so that counts as a failure. A
      // normal non-zero exit that still printed output is kept: some of these CLIs exit 1 after printing full JSON.
      (err, stdout) => (err && (!stdout || err.killed || err.signal || signal?.aborted) ? reject(new Error(`${path.basename(exe)} failed`)) : resolve(stdout)));
    // Some CLIs wait for input when stdin stays open; close it so they run and exit.
    child.stdin?.end();
  });
}

function parseJson(text) {
  const s = String(text ?? '').trim();
  try { return JSON.parse(s); } catch {}
  const i = s.indexOf('{');
  return i >= 0 ? JSON.parse(s.slice(i)) : null;
}

const day = iso => (iso ? iso.slice(0, 10) : '');

// outlook_stores returns a list of names; MCP may carry it as structuredContent.result, one JSON text part, or one
// text part per name.
export function storeNames(v) {
  if (Array.isArray(v)) return v.map(String);
  if (Array.isArray(v?.structuredContent?.result)) return v.structuredContent.result.map(String);
  const texts = (v?.content || []).filter(c => c?.type === 'text').map(c => c.text);
  if (texts.length === 1) { try { const t = JSON.parse(texts[0]); return Array.isArray(t) ? t.map(String) : [String(t)]; } catch { return [texts[0]]; } }
  return texts.map(String);
}

// Archive index mailbox keys (outlook archive_index.py). Curtin is not indexed.
export const PERSONAL_MAIL_KEYS = Object.freeze(['personal', 'examined_learning', 'stoicable', 'psychexplained']);

// Outlook store addresses are read at run time and never written down; only the domain decides the kind.
export function classifyStore(address) {
  const a = String(address || '').trim();
  if (!a || /public folders/i.test(a)) return 'skip';
  return /@health\.wa\.gov\.au$/i.test(a) ? 'wa_health' : 'personal';
}

function notionTitle(o) {
  if (Array.isArray(o.title)) return o.title.map(t => t.plain_text || '').join('');
  for (const prop of Object.values(o.properties || {})) {
    if (prop && prop.type === 'title' && Array.isArray(prop.title)) return prop.title.map(t => t.plain_text || '').join('');
  }
  return '';
}

/** Walks a folder for file names only (never opens a file). Stops at maxEntries or deadline. */
export function findFileNames(root, query, { maxEntries = 20000, deadlineMs = 6000, limit = 20 } = {}) {
  const terms = query.toLowerCase().split(/\s+/).filter(Boolean);
  const out = [];
  const stack = [root];
  const stop = Date.now() + deadlineMs;
  let seen = 0;
  while (stack.length && out.length < limit && seen < maxEntries && Date.now() < stop) {
    const dir = stack.pop();
    let entries;
    try { entries = readdirSync(dir, { withFileTypes: true }); } catch { continue; }
    for (const e of entries) {
      seen += 1;
      if (e.name.startsWith('.')) continue;
      const full = path.join(dir, e.name);
      if (e.isDirectory()) { stack.push(full); continue; }
      const lower = e.name.toLowerCase();
      if (terms.every(t => lower.includes(t))) out.push({ title: e.name, path: full });
      if (out.length >= limit) break;
    }
  }
  return out;
}

export function findDohOneDrive(home = HOME) {
  try {
    // Only the Health business OneDrive counts; another work or study OneDrive is not this source.
    const hit = readdirSync(home, { withFileTypes: true }).find(e => e.isDirectory() && /^OneDrive - .*health/i.test(e.name));
    return hit ? path.join(home, hit.name) : null;
  } catch { return null; }
}

const WINDOWS_SEARCH_PS1 = fileURLToPath(new URL('./windows-search.ps1', import.meta.url));

export function makeLocalAdapters({ callTool, memorySearch, supermemorySpaces = SUPERMEMORY_SPACES, runFile = runFileDefault, paths = DEFAULT_PATHS, nameIndex = makeNameIndex } = {}) {
  const adapters = {};
  const unavailable = {};

  adapters.notion = async ({ query, limit, signal }) => {
    const out = await runFile(paths.ntn, ['api', 'v1/search', `query=${query}`], { signal });
    const data = parseJson(out) || {};
    return (data.results || []).slice(0, limit).map(o => ({ title: notionTitle(o) || '(untitled Notion page)', snippet: '', date: o.last_edited_time, link: o.url }));
  };

  // Drive: the AI-Agent-Storage, library and top-level scopes in parallel. The Emails scope is left out: it takes
  // about 20 seconds to walk and the mail sources already cover mail.
  adapters.drive = async ({ query, limit, signal }) => {
    const scopes = ['ai', 'library', 'root'];
    const runs = await Promise.allSettled(scopes.map(scope => runFile(paths.python, ['-I', paths.driveStore, 'scan', query, '--scope', scope, '--limit', String(limit), '--json', '--read-preview', '--max-chars', '300'], { timeoutMs: 11_000, signal })));
    if (runs.every(r => r.status === 'rejected')) throw new Error('drive-store scan failed');
    const seen = new Set();
    return runs.flatMap(r => (r.status === 'fulfilled' ? (parseJson(r.value)?.items || []) : []))
      .filter(i => { const k = i.drive_file_id || i.local_path || i.filename; if (seen.has(k)) return false; seen.add(k); return true; })
      .map(i => ({ title: i.filename, snippet: i.preview || i.summary || '', date: i.modified_at, link: i.drive_url, path: i.relative_path || i.local_path }));
  };
  adapters.drive.timeoutMs = 12_000;

  // OneDrive personal and PC files (Josh, 14 Dec 2026): answered from a names-only index refreshed every 10 minutes
  // (name-index.mjs), so a search takes milliseconds. The index holds names and paths, never contents. Windows Search
  // (names and contents, 11 to 20 s on a busy PC) answers instead until the first index is built or when it is over 3
  // hours old, and also when the caller named the source (targeted) and no file name matched, so a deliberate search
  // such as the key-leak saved search still looks inside files.
  const fromIndexOr = async (idx, { query, limit, targeted, signal }, fallback) => {
    const hits = await idx.search({ query, limit });
    signal?.throwIfAborted();
    if (hits && (hits.length || !targeted)) return hits;
    return fallback();
  };
  const winSearch = async (scope, query, limit, signal) => {
    const out = await runFile(paths.powershell, ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', WINDOWS_SEARCH_PS1], {
      env: { SE_Q: query, SE_SCOPE: scope, SE_LIMIT: String(limit) },
      timeoutMs: 19_000, signal,
    });
    const rows = parseJson(out);
    return (Array.isArray(rows) ? rows : rows ? [rows] : []).map(r => ({ title: r.title, snippet: r.snippet, date: r.date, path: r.path }));
  };

  const oneDriveIndex = nameIndex('onedrive_personal', [paths.oneDrivePersonal]);
  adapters.onedrive_personal = async a => fromIndexOr(oneDriveIndex, a, () => winSearch(paths.oneDrivePersonal, a.query, a.limit, a.signal));
  // PowerShell start alone took 11 s on a busy PC (13 Dec 2026), so the fallback keeps a longer limit.
  adapters.onedrive_personal.timeoutMs = 20_000;

  // PC files (Josh, 14 Dec 2026): only these folders, so nothing outside them is ever listed. Secrets and clinical
  // folders are never indexed and are dropped again by excluded_path_patterns in core before anything leaves.
  const pcFolders = (EXCLUSIONS.pc_files_folders || []).map(f => (/^[a-z]:/i.test(f) ? f : path.join(paths.home, f))).filter(f => existsSync(f));
  const pcIndex = nameIndex('pc_files', pcFolders);
  adapters.pc_files = async a => fromIndexOr(pcIndex, a, async () => {
    const runs = await Promise.allSettled(pcFolders.map(scope => winSearch(scope, a.query, a.limit, a.signal)));
    if (runs.length && runs.every(r => r.status === 'rejected')) throw new Error('Windows Search failed');
    return runs.flatMap(r => (r.status === 'fulfilled' ? r.value : []));
  });
  adapters.pc_files.timeoutMs = 20_000;

  const doh = findDohOneDrive(paths.home);
  if (doh) {
    // Not in the Windows Search index on this PC, so names only by a bounded walk. Titles only: never content.
    adapters.onedrive_doh = async ({ query, limit }) => findFileNames(doh, query, { limit }).map(r => ({ title: r.title, path: r.path }));
  } else {
    unavailable.onedrive_doh = 'no Department of Health OneDrive folder on this PC';
  }

  adapters.zotero = async ({ query, limit, signal }) => {
    const out = await runFile(paths.zoteroPython, [paths.zoteroSearch, '--json', '--limit', String(limit), ...query.split(/\s+/)], { signal });
    const data = parseJson(out) || {};
    return (data.results || []).map(r => ({ title: r.title, snippet: r.abstract || '', date: r.dateModified || r.date, link: r.url || (r.doi ? `https://doi.org/${r.doi}` : undefined) }));
  };

  if (callTool) {
    // Paperclip (latency fix, 14 Dec 2026): ask its issues API directly for only `limit` issues, like the cloud door
    // (edge hub PR 27). The plain list tool has no limit and returned every match (~110 KB, ~12 s on 13 Dec 2026).
    // GET only. The company id is read once and kept; if the API route fails, the old list tool answers instead.
    // One time budget for the whole source (adapter limit 20 s): the API route gets at most 10 s, then the list tool
    // gets what is left. A failed company lookup is remembered for 10 minutes so later searches go straight to the
    // list tool instead of paying the lookup again.
    let companyId = null;
    let companyFailedUntil = 0;
    const apiParsed = async (pathname, timeoutMs, signal) => {
      signal?.throwIfAborted();
      const res = await callTool('/paperclip/codex', 'paperclipApiRequest', { method: 'GET', path: pathname }, { timeoutMs, signal });
      signal?.throwIfAborted();
      if (!res || res.isError) throw new Error('paperclip API request failed');
      const text = (res.content || []).filter(c => c?.type === 'text').map(c => c.text).join('');
      return res.structuredContent ?? (() => { try { return JSON.parse(text); } catch { return undefined; } })();
    };
    const apiCall = async (pathname, timeoutMs, signal) => {
      const parsed = await apiParsed(pathname, timeoutMs, signal);
      // An error object (or anything that is not a list) counts as a failure, never as "no results".
      const list = Array.isArray(parsed) ? parsed : Array.isArray(parsed?.result) ? parsed.result : null;
      if (!list) throw new Error('paperclip API gave no list');
      return list;
    };
    const paperclipCompany = async signal => {
      if (companyId) return companyId;
      if (Date.now() < companyFailedUntil) throw new Error('Paperclip company unknown');
      try {
        // The hub's Paperclip key is an agent key: /companies needs board access and answers 403 (14 Dec 2026), but
        // /agents/me names the agent's own company.
        try {
          const me = await apiParsed('/agents/me', 4_000, signal);
          if (me && !me.error && typeof me.companyId === 'string' && me.companyId) { companyId = me.companyId; return companyId; }
        } catch { /* fall through to the board route */ }
        const active = (await apiCall('/companies', 4_000, signal)).filter(c => c && c.status === 'active' && typeof c.id === 'string');
        if (active.length !== 1) throw new Error(`expected one active Paperclip company, found ${active.length}`);
        companyId = active[0].id;
        return companyId;
      } catch (err) {
        signal?.throwIfAborted();
        companyFailedUntil = Date.now() + 10 * 60_000;
        throw err;
      }
    };
    const issueRecord = o => ({ title: [o.identifier, o.title].filter(Boolean).join(' '), snippet: o.description || '',
      date: o.updatedAt || o.createdAt, paperclipIssueId: o.id });
    adapters.paperclip = async ({ query, limit, signal }) => {
      const n = Math.max(1, Math.min(50, limit));
      const started = Date.now();
      try {
        const id = await paperclipCompany(signal);
        const left = Math.max(1_000, 10_000 - (Date.now() - started));
        return (await apiCall(`/companies/${encodeURIComponent(id)}/issues?q=${encodeURIComponent(query)}&limit=${n}`, left, signal)).slice(0, n).map(issueRecord);
      } catch {
        signal?.throwIfAborted();
        const left = 19_500 - (Date.now() - started);
        if (left < 2_000) throw new Error('paperclip API failed with no time left for the list tool');
        const res = await callTool('/paperclip/codex', 'paperclipListIssues', { q: query }, { timeoutMs: left, signal });
        return extractRecords(res).slice(0, n).map(issueRecord);
      }
    };
    // Usually answers in about a second now; the longer limit only matters on the fallback route.
    adapters.paperclip.timeoutMs = 20_000;

    const ragDate = v => (typeof v === 'string' && v.trim() && v.trim().toLowerCase() !== 'unknown' ? v.trim() : undefined);
    const ragLink = sl => {
      if (typeof sl === 'string') return /^https?:\/\//i.test(sl.trim()) ? sl.trim() : undefined;
      if (Array.isArray(sl)) return sl.find(v => typeof v === 'string' && /^https?:\/\//i.test(v.trim()))?.trim();
      if (sl && typeof sl === 'object') {
        for (const v of Object.values(sl)) {
          if (typeof v === 'string' && /^https?:\/\//i.test(v.trim())) return v.trim();
        }
      }
      return undefined;
    };
    adapters.clinical_rag = async ({ query, limit, door, signal }) => {
      const isCloud = door === 'cloud';
      const res = await callTool(
        '/clinical-rag',
        'search_clinical_library',
        { query, limit: Math.min(limit, 25), bucket_filter: isCloud ? 'public_only' : 'all' },
        { timeoutMs: 11_000, signal },
      );
      const rows = extractRecords(res);
      return (isCloud ? rows.filter(isCloudSafeClinicalRagRecord) : rows).map(h => ({
        title: h.title || h.doc_id || '',
        snippet: h.text || '',
        date: ragDate(h.doc_date) || ragDate(h.review_due_date),
        link: ragLink(h.source_links),
        path: h.section_path || h.doc_id,
        privacy_bucket: h.privacy_bucket,
        phi_flags: h.phi_flags,
      }));
    };
    // Kept inside search_deadline_ms (12 s) so a busy RAG server fails cleanly on its own clock.
    adapters.clinical_rag.timeoutMs = 11_000;

    // Mail goes through the Outlook archive index, filtered by mailbox: live Outlook search needs a 30-second session
    // start plus about 9 seconds per store list, too slow for one search. Each kind is asked by its own mailbox keys,
    // so a personal-mail search never fetches WA Health mail.
    const searchArchive = async (keys, { query, limit, since, signal }) => {
      const each = await Promise.allSettled(keys.map(store => callTool('/outlook-local', 'outlook_archive_search', { query, store, limit, since: day(since) }, { timeoutMs: 18_000, signal })));
      if (each.length && each.every(r => r.status === 'rejected')) throw new Error('mail archive search failed');
      return each.flatMap(r => (r.status === 'fulfilled' ? extractRecords(r.value) : []))
        .filter(m => keys.includes(String(m.store_key || '').toLowerCase()))
        .map(m => ({ title: m.subject, snippet: m.snippet || '', date: m.received }));
    };
    adapters.mail_personal = args => searchArchive(PERSONAL_MAIL_KEYS, args);
    adapters.mail_personal.timeoutMs = 20_000;
    adapters.mail_wa_health = args => searchArchive(['wa_health'], args);
    adapters.mail_wa_health.timeoutMs = 20_000;
    unavailable.mail_archive = 'searched on this door through mail_personal and mail_wa_health';

    // Calendars (Josh, 14 Dec 2026): Outlook calendars, read-only, subject, time and place only (never the body,
    // attendees or organiser). Stores are split by domain exactly like mail, so a personal search never reads the WA
    // Health calendar. Window: since..until, or 30 days back to 90 days ahead.
    // The store list rarely changes and Outlook is slow to give it under load, so it is kept for 10 minutes
    // (latency follow-up, 14 Dec 2026). Only names are kept, in memory; a failed read is not kept.
    let storeCache = null;
    const calendarStores = async signal => {
      if (storeCache && storeCache.expires > Date.now()) return storeCache.list;
      const list = storeNames(await callTool('/outlook-local', 'outlook_stores', {}, { timeoutMs: 10_000, signal }));
      signal?.throwIfAborted();
      storeCache = { list, expires: Date.now() + 10 * 60_000 };
      return list;
    };
    const searchCalendar = kind => async ({ query, limit, since, until, signal }) => {
      const list = await calendarStores(signal);
      signal?.throwIfAborted();
      const stores = list.map(String).filter(n => classifyStore(n) === kind);
      const startD = since ? new Date(since) : new Date(Date.now() - 30 * 86_400_000);
      const endD = until ? new Date(`${day(until)}T23:59:59`) : new Date(Date.now() + 90 * 86_400_000);
      const days = Math.max(1, Math.min(400, Math.ceil((endD - startD) / 86_400_000)));
      const words = String(query).toLowerCase().split(/\s+/).filter(Boolean);
      const each = await Promise.allSettled(stores.map(store => callTool('/outlook-local', 'outlook_calendar', { start: startD.toISOString().slice(0, 10), days, store }, { timeoutMs: 18_000, signal })));
      if (each.length && each.every(r => r.status === 'rejected')) throw new Error('calendar read failed');
      return each.flatMap(r => (r.status === 'fulfilled' ? extractRecords(r.value) : []))
        .filter(e => { const hay = `${e.subject || ''} ${e.location || ''}`.toLowerCase(); return words.every(w => hay.includes(w)); })
        .slice(0, limit)
        .map(e => ({ title: e.subject, snippet: [e.all_day ? 'all day' : `${e.start}–${String(e.end || '').slice(11)}`, e.location].filter(Boolean).join(' · '), date: e.start ? new Date(e.start).toISOString() : undefined }));
    };
    adapters.calendar_personal = searchCalendar('personal');
    adapters.calendar_personal.timeoutMs = 20_000;
    adapters.calendar_wa_health = searchCalendar('wa_health');
    adapters.calendar_wa_health.timeoutMs = 20_000;
  } else {
    for (const s of ['paperclip', 'clinical_rag', 'mail_personal', 'mail_wa_health', 'mail_archive', 'calendar_personal', 'calendar_wa_health']) unavailable[s] = 'hub routes not available';
  }

  // Crosswalk: read-only search with the hub's Codex Crosswalk key (Josh, 12 Dec 2026). peek: true, so nothing is
  // marked seen or delivered. Briefs only; open a post with Crosswalk's own tools.
  if (callTool) {
    const cwSearch = async (query, crosswalk, signal) => {
      const args = { action: 'search', query, peek: true, budget_tokens: 4000, agent: 'search-everywhere (PC hub)' };
      if (crosswalk) args.crosswalk = crosswalk;
      const res = await callTool('/search-private/crosswalk', 'read', args, { timeoutMs: 10_000, signal });
      return extractRecords(res).filter(r => r && (r.brief || r.title));
    };
    const cwRecord = r => ({
      title: String(r.brief || r.title || '').split(/[.\n]/)[0],
      snippet: r.brief || '',
      id: r.id ? `crosswalk:${r.id}` : undefined,
      date: Number.isFinite(r.age_days) ? new Date(Date.now() - r.age_days * 86_400_000).toISOString() : undefined,
    });
    adapters.notes = async ({ query, signal }) => (await cwSearch(query, 'notes', signal)).map(cwRecord);
    adapters.notes.timeoutMs = 12_000;
    adapters.crosswalk = async ({ query, signal }) => (await cwSearch(query, undefined, signal)).filter(r => r.crosswalk !== 'notes').map(cwRecord);
    adapters.crosswalk.timeoutMs = 12_000;
  } else {
    unavailable.notes = 'hub routes not available';
    unavailable.crosswalk = 'hub routes not available';
  }

  // Supermemory: needs the key Josh enters with set-supermemory-key.ps1 (stored in Windows Credential Manager; the
  // hub reads it, nobody prints it). deps.memorySearch posts to Supermemory's search API.
  if (memorySearch) {
    // A search with no space named found nothing on 12 Dec 2026, so each memory space is searched by name, side by
    // side, and the hits are merged best first. One space failing doesn't lose the others.
    adapters.supermemory = async ({ query, limit, signal }) => {
      const per = Math.min(limit, 20);
      const settled = await Promise.allSettled(supermemorySpaces.map(space =>
        memorySearch({ q: query, containerTag: space, limit: per, searchMode: 'memories' }, { timeoutMs: 10_000, signal })
          .then(res => (res?.results || []).map(r => ({ r, space })))));
      const hits = settled.filter(s => s.status === 'fulfilled').flatMap(s => s.value);
      if (!hits.length && settled.length && settled.every(s => s.status === 'rejected')) throw settled[0].reason;
      const seen = new Set();
      return hits
        .sort((a, b) => (Number(b.r.similarity ?? b.r.score) || 0) - (Number(a.r.similarity ?? a.r.score) || 0))
        .filter(({ r }) => { const k = r.id || r.memory || r.chunk; if (seen.has(k)) return false; seen.add(k); return true; })
        .slice(0, per)
        .map(({ r, space }) => ({
          // The space leads the title so a hit is never read as belonging to another project (PsychSift, Ward Flow
          // and Caring Contacts stay separate).
          title: `[${space}] ${String(r.memory || r.chunk || '').slice(0, 120)}`,
          space,
          snippet: r.memory || r.chunk || '',
          id: r.id ? `supermemory:${space}:${r.id}` : undefined,
          date: r.updatedAt || r.system?.updatedAt,
        }));
    };
    adapters.supermemory.timeoutMs = 12_000;
  } else {
    unavailable.supermemory = 'no Supermemory search on this door';
  }

  // GitHub: issues, pull requests and code across every BigSimmo repository (private ones too), through the gh CLI's
  // own sign-in. Search only: gh search never writes. The query follows '--' so it can never be read as a flag.
  adapters.github = async ({ query, limit, since, until, signal }) => {
    const per = String(Math.min(limit, 20));
    // Date bounds go to GitHub before its result limit, so in-range issues aren't crowded out (PR 393 review).
    const from = day(since), to = day(until);
    // Excluded repositories are left out by GitHub itself (-repo:), so they can't use up the result limit; the
    // filter below stays as a second check (PR 394 review).
    const ghQuery = [query, ...(EXCLUSIONS.github_excluded_repos || []).map(r => `-repo:${r}`)].join(' ');
    const updated = from && to ? `${from}..${to}` : from ? `>=${from}` : to ? `<=${to}` : '';
    const [issues, code] = await Promise.allSettled([
      runFile(paths.gh, ['search', 'issues', '--owner', GITHUB_OWNER, '--include-prs', ...(updated ? ['--updated', updated] : []), '--limit', per, '--json', 'title,url,updatedAt,repository,isPullRequest,body,number', '--', ghQuery], { timeoutMs: 11_000, signal }),
      runFile(paths.gh, ['search', 'code', '--owner', GITHUB_OWNER, '--limit', per, '--json', 'path,repository,url,textMatches', '--', ghQuery], { timeoutMs: 11_000, signal }),
    ]);
    if (issues.status === 'rejected' && code.status === 'rejected') throw new Error('gh search failed');
    const list = r => { if (r.status !== 'fulfilled') return []; const v = parseJson(r.value); return Array.isArray(v) ? v : []; };
    const repoName = o => o?.repository?.nameWithOwner || o?.repository?.name || '';
    // Josh, 14 Dec 2026: every repository except PsychSift. A result with no repository name is dropped too.
    const blocked = new Set((EXCLUSIONS.github_excluded_repos || []).map(r => r.toLowerCase()));
    const allowed = o => { const n = repoName(o).toLowerCase(); return n !== '' && !blocked.has(n) && !blocked.has(`${GITHUB_OWNER.toLowerCase()}/${n}`); };
    return [
      ...list(issues).filter(allowed).map(i => ({
        title: `${repoName(i)}#${i.number ?? ''} ${i.isPullRequest ? '[PR] ' : ''}${i.title || ''}`.trim(),
        snippet: String(i.body || '').replace(/\s+/g, ' '),
        date: i.updatedAt,
        link: i.url,
      })),
      ...list(code).filter(allowed).map(c => ({
        title: `${repoName(c)}: ${c.path || ''}`,
        snippet: (c.textMatches || []).map(m => m.fragment || '').join(' … ').replace(/\s+/g, ' '),
        link: c.url,
      })),
    ];
  };
  adapters.github.timeoutMs = 14_000;

  for (const [k, p] of [['notion', paths.ntn], ['github', paths.gh], ['drive', paths.driveStore], ['zotero', paths.zoteroSearch]]) {
    if (!existsSync(p)) { delete adapters[k]; unavailable[k] = `${path.basename(p)} not found`; }
  }
  return { adapters, unavailable };
}
