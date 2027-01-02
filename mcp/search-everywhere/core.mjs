/**
 * search_everywhere shared core (spec: mcp/SEARCH-EVERYWHERE.md).
 *
 * Read-only. Asks each source adapter in parallel, each with its own time limit, then normalises, filters and ranks
 * the results into one short list (source, title, snippet, date, link). It never writes, moves, sends or deletes.
 *
 * Doors:
 *   local: PC agents through the Codex hub (127.0.0.1:8746/search). Patient identifiers in titles and snippets are
 *          masked with the store/send-tier patient filter.
 *   cloud: cloud agents. Cloud-excluded sources are skipped before any request; any result the patient filter flags
 *          is dropped (not masked) and counted. The edge hub carries its own copy of these rules in TypeScript and
 *          tests it against exclusions.json.
 *
 * Both doors drop results whose title, link or path matches an excluded path, respect ESTOP (nothing returned), and
 * write one content-free audit line per call: client, time, sources asked, counts. Never the query or results.
 */
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { checkPatientData, redactPatientData, PATIENT_MASK } from '../../light-guard.mjs';
import { checkEstop, defaultEstopPath } from '../../hardstops.mjs';

export const EXCLUSIONS = JSON.parse(readFileSync(new URL('./exclusions.json', import.meta.url), 'utf8'));
export const ALL_SOURCES = Object.freeze(Object.keys(EXCLUSIONS.sources));
const EXCLUDED_PATH_RES = EXCLUSIONS.excluded_path_patterns.map(p => new RegExp(p, 'i'));

// Internal issue IDs survive edits and are globally scoped. The result needs only a stable fingerprint.
export function paperclipIssueKey(id) {
  if (typeof id !== 'string' || !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(id)) return null;
  return createHash('sha256').update(`paperclip-issue:${id.toLowerCase()}`).digest('hex');
}

// Common credential shapes. A match is replaced, never returned.
const SECRET_RES = [
  /-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)/g,
  /\b(?:sk|rk|pk)-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_-]{16,}/g,
  /\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}/g,
  /\b(?:ntn|secret)_[A-Za-z0-9]{20,}/g,
  /\bAIza[0-9A-Za-z_-]{30,}/g,
  /\bxox[baprs]-[A-Za-z0-9-]{10,}/g,
  /\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}/g,
  /\bbearer\s+[A-Za-z0-9._~+/-]{16,}=*/gi,
  /\b\d{8,10}:[A-Za-z0-9_-]{30,}\b/g,
  /\bpostgres(?:ql)?:\/\/[^\s:@/]+:[^\s@/]+@/gi,
];

export function redactSecrets(text) {
  let out = String(text ?? '');
  for (const re of SECRET_RES) out = out.replace(re, '[secret removed]');
  return out;
}

// Links and paths can arrive URL-encoded (%20, %5C, %2F, '+'), so each value is checked both as given and decoded.
// A link or path can't be hidden in place and still work, so it is left out.
function hidesIn(v) {
  return decodedForms(String(v)).some((form) => redactPatientData(form).redacted);
}
function decodedForms(v) {
  const raw = String(v);
  const forms = [raw];
  const plus = raw.replace(/\+/g, ' ');
  let dec = plus;
  for (let i = 0; i < 3; i += 1) {
    let next;
    // A malformed escape anywhere makes decodeURIComponent throw, so then decode each valid %XX on its own.
    try { next = decodeURIComponent(dec); } catch { next = dec.replace(/%([0-9a-f]{2})/gi, (_, h) => String.fromCharCode(parseInt(h, 16))); }
    if (next === dec) break;
    dec = next;
  }
  if (dec !== raw) forms.push(dec);
  return forms;
}

// Each field (and each decoded form of it) is tested on its own, so a pattern anchored with ^ matches a path even
// when a title comes before it (PR 396 review).
export function isExcludedPath(...values) {
  const forms = values.filter(Boolean).flatMap(decodedForms);
  return forms.some(v => EXCLUDED_PATH_RES.some(re => re.test(String(v))));
}

// True when the fields, read together and with links and paths also URL-decoded, carry patient details.
function hasPatientData(...fields) {
  const text = fields.filter(Boolean).flatMap(decodedForms).join('\n');
  return checkPatientData(text, { tier: 'store_send' }).blocked;
}

// Local door: masks patient details in title and snippet, judged together so a name in the title and an
// identifier in the snippet are both caught. Returns null when the masked pair still carries patient details.
function maskTitleAndSnippet(title, snippet) {
  const opts = { tier: 'store_send', replacement: PATIENT_MASK };
  let t = redactPatientData(title, opts).text;
  let s = redactPatientData(snippet, opts).text;
  const joint = redactPatientData(`${t}\n${s}`, opts);
  if (joint.redacted) {
    const parts = joint.text.split('\n');
    if (parts.length === 2) [t, s] = parts;
    else { t = clip(joint.text, EXCLUSIONS.title_max_chars); s = ''; }
  }
  if (checkPatientData(`${t}\n${s}`, { tier: 'store_send' }).blocked) return null;
  return { title: t, snippet: s };
}

function clip(text, max) {
  const t = String(text ?? '').replace(/\s+/g, ' ').trim();
  return t.length > max ? `${t.slice(0, max - 1)}…` : t;
}

function toIsoDate(v) {
  if (!v) return null;
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? null : d.toISOString();
}

export function normaliseArgs(args = {}) {
  const query = String(args.query ?? '').trim();
  if (!query) throw new Error('query is required');
  if (query.length > EXCLUSIONS.max_query_chars) throw new Error(`query is over ${EXCLUSIONS.max_query_chars} characters`);
  let limit = Number.parseInt(args.limit ?? EXCLUSIONS.default_limit, 10);
  if (!Number.isFinite(limit) || limit < 1) limit = EXCLUSIONS.default_limit;
  limit = Math.min(limit, EXCLUSIONS.max_limit);
  const since = args.since ? toIsoDate(args.since) : null;
  if (args.since && !since) throw new Error('since must be a date such as 2026-12-01');
  // until: a date alone means the end of that day.
  let until = args.until ? toIsoDate(/^\d{4}-\d{2}-\d{2}$/.test(String(args.until).trim()) ? `${String(args.until).trim()}T23:59:59.999Z` : args.until) : null;
  if (args.until && !until) throw new Error('until must be a date such as 2026-12-31');
  if (since && until && until < since) throw new Error('until is before since');
  let sources = args.sources;
  if (typeof sources === 'string') sources = sources.split(',');
  sources = Array.isArray(sources) && sources.length ? sources.map(s => String(s).trim()).filter(Boolean) : null;
  return { query, limit, since, until, sources };
}

function score(item, terms) {
  const title = item.title.toLowerCase();
  const snip = item.snippet.toLowerCase();
  let s = 0;
  for (const t of terms) {
    if (title.includes(t)) s += 3;
    if (snip.includes(t)) s += 1;
  }
  if (item.date) {
    const ageDays = (Date.now() - Date.parse(item.date)) / 86_400_000;
    if (ageDays >= 0) s += Math.max(0, 1 - ageDays / 365);
  }
  return s;
}

// Short cache of raw adapter answers (before any door filtering, which runs again on every call), so a repeated or
// parallel search does not start the same slow PC programs twice. Mail and calendar sources are never cached.
// Latency audit, 14 Dec 2026: no cache, cloud-door p95 about 20 s.
const CACHE = new Map();
const cacheable = name => !/^(mail_|calendar_)/.test(name);
export function clearSearchCache() { CACHE.clear(); }
function cacheGet(key, now) {
  const hit = CACHE.get(key);
  if (!hit) return undefined;
  if (hit.expires <= now) { CACHE.delete(key); return undefined; }
  CACHE.delete(key); CACHE.set(key, hit); // most recently used last
  return hit.value;
}
function cacheSet(key, value, now) {
  CACHE.set(key, { value, expires: now + EXCLUSIONS.cache_ttl_ms });
  while (CACHE.size > EXCLUSIONS.cache_max_entries) CACHE.delete(CACHE.keys().next().value);
}

export const CLINICAL_RAG_PUBLIC_BUCKET = 'BUCKET_1_PUBLIC_LITERATURE_COLAB_OK';

export function isExplicitlyCleanPhiFlags(phiFlags) {
  if (phiFlags === 0 || phiFlags === false) return true;
  if (Array.isArray(phiFlags)) return phiFlags.length === 0;
  if (typeof phiFlags === 'string') {
    const s = phiFlags.trim().toLowerCase();
    return s === '0' || s === 'false' || s === '[]';
  }
  return false;
}

export function hasNonEmptyPhiFlags(phiFlags) {
  if (phiFlags === undefined || phiFlags === null) return false;
  if (typeof phiFlags === 'string' && phiFlags.trim() === '') return false;
  return !isExplicitlyCleanPhiFlags(phiFlags);
}

export function isCloudSafeClinicalRagRecord(record) {
  return Boolean(
    record &&
    typeof record === 'object' &&
    record.privacy_bucket === CLINICAL_RAG_PUBLIC_BUCKET &&
    isExplicitlyCleanPhiFlags(record.phi_flags)
  );
}

function withTimeout(fnOrPromise, ms) {
  const ac = new AbortController();
  let timer;
  const p = typeof fnOrPromise === 'function'
    ? Promise.resolve().then(() => fnOrPromise(ac.signal))
    : Promise.resolve(fnOrPromise);
  return Promise.race([
    p.finally(() => clearTimeout(timer)),
    new Promise((_, reject) => {
      timer = setTimeout(() => {
        const error = Object.assign(new Error('timed out'), { timeout: true });
        reject(error);
        ac.abort(error);
      }, ms);
    }),
  ]);
}

/**
 * adapters: { [source]: async ({ query, limit, since, until, targeted }) => Array<{ title, snippet?, date?, link?, path? }> }; an adapter
 * may carry its own timeoutMs (Drive does). targeted is true when a local-door caller named sources, so a slower,
 * deeper search is acceptable (PC files and OneDrive then search file contents when no file name matches). It is
 * never true on the cloud door: the edge hub always names its whole PC-door list.
 * A source with no adapter is reported 'unavailable'. Returns { results, sources, dropped, estop? }.
 */
export async function runSearch(rawArgs, {
  door = 'local',
  client = 'unknown',
  adapters = {},
  unavailable = {},
  timeoutMs = EXCLUSIONS.per_source_timeout_ms,
  estop = () => checkEstop({ estopPath: defaultEstopPath() }).blocked,
  audit = () => {},
  deadlineMs = EXCLUSIONS.search_deadline_ms,
  cache = true,
} = {}) {
  if (door !== 'local' && door !== 'cloud') throw new Error('door must be local or cloud');
  const started = Date.now();
  const sources = {};
  const dropped = { patient: 0, excluded_path: 0, before_since: 0, after_until: 0 };
  if (estop()) {
    audit({ ts: new Date(started).toISOString(), door, client, estop: true, sources_asked: [], counts: {} });
    return { results: [], sources, dropped, estop: true, note: 'ESTOP is on, so nothing was searched.' };
  }
  const args = normaliseArgs(rawArgs);
  const asked = args.sources ?? ALL_SOURCES;
  const run = [];
  for (const name of asked) {
    if (!ALL_SOURCES.includes(name)) { sources[name] = { status: 'unknown_source' }; continue; }
    if (door === 'cloud' && EXCLUSIONS.cloud_excluded_sources.includes(name)) { sources[name] = { status: 'excluded' }; continue; }
    if (!adapters[name]) { sources[name] = { status: 'unavailable', reason: unavailable[name] || 'not wired on this door' }; continue; }
    run.push(name);
  }

  const settled = await Promise.all(run.map(async name => {
    try {
      // The cloud door answers the edge hub, which waits 20 s for the whole PC reply, so no cloud source may run
      // longer than cloud_source_timeout_ms (Grok, 14 Dec 2026: one 20 s source made every PC source time out).
      const limitMs = adapters[name].timeoutMs || timeoutMs;
      const capped = door === 'cloud' ? Math.min(limitMs, EXCLUSIONS.cloud_source_timeout_ms || limitMs) : limitMs;
      // One deadline for the whole search on both doors: a slow source is marked timed out and the rest answer.
      // targeted changes the answer only for the file sources (content fallback), so only they key on it; other
      // answers stay shared between the doors.
      const deep = EXCLUSIONS.cloud_titles_only_sources?.includes(name) && door === 'local' && Boolean(args.sources);
      const cacheDoor = name === 'clinical_rag' ? (door === 'cloud' ? 'cloud' : 'local') : null;
      const key = JSON.stringify([name, args.query, args.limit, args.since || '', args.until || '', Boolean(deep), ...(cacheDoor ? [cacheDoor] : [])]);
      const useCache = cache && cacheable(name);
      const hit = useCache ? cacheGet(key, Date.now()) : undefined;
      if (hit) return { name, items: hit };
      const items = await withTimeout(
        signal => adapters[name]({ query: args.query, limit: args.limit, since: args.since, until: args.until, targeted: door === 'local' && Boolean(args.sources), door, signal }),
        // A deliberate local file search that falls back to Windows Search (11 to 20 s on a busy PC) keeps its own
        // 20 s limit: under the 12 s search deadline it always timed out, the saved key-leak search included
        // (14 Dec 2026). Every other source keeps the deadline.
        deep ? capped : Math.min(capped, deadlineMs || capped)
      );
      const list = Array.isArray(items) ? items : [];
      if (useCache) cacheSet(key, list, Date.now());
      return { name, items: list };
    } catch (err) {
      return { name, error: err?.timeout ? 'timeout' : 'error', why: redactSecrets(String(err?.message || err)).slice(0, 200) };
    }
  }));

  const terms = args.query.toLowerCase().split(/\s+/).filter(t => t.length > 1);
  const pool = [];
  for (const r of settled) {
    if (r.error) { sources[r.name] = { status: r.error, reason: r.why }; continue; }
    let count = 0;
    // Cloud door: file sources give names and paths only, never a content snippet (Josh, 14 Dec 2026), even when the
    // Windows Search fallback answered.
    const titlesOnly = EXCLUSIONS.titles_only_sources.includes(r.name)
      || (door === 'cloud' && (EXCLUSIONS.cloud_titles_only_sources || []).includes(r.name));
    for (const raw of r.items) {
      if (!raw || typeof raw !== 'object') continue;
      if (r.name === 'clinical_rag' && door === 'cloud' && !isCloudSafeClinicalRagRecord(raw)) {
        if (hasNonEmptyPhiFlags(raw.phi_flags) || (raw.privacy_bucket === CLINICAL_RAG_PUBLIC_BUCKET && !isExplicitlyCleanPhiFlags(raw.phi_flags))) {
          dropped.patient += 1;
        } else {
          dropped.excluded_path += 1;
        }
        continue;
      }
      if (isExcludedPath(raw.title, raw.link, raw.path)) { dropped.excluded_path += 1; continue; }
      const date = toIsoDate(raw.date);
      if (args.since && date && date < args.since) { dropped.before_since += 1; continue; }
      if (args.until && date && date > args.until) { dropped.after_until += 1; continue; }
      let title = clip(redactSecrets(raw.title || '(untitled)'), EXCLUSIONS.title_max_chars);
      let snippet = titlesOnly ? '' : clip(redactSecrets(raw.snippet || ''), EXCLUSIONS.snippet_max_chars);
      let link = raw.link && !isExcludedPath(raw.link) && !hidesIn(raw.link) ? redactSecrets(String(raw.link)).slice(0, 500) : null;
      // A file path is the only locator some sources give (OneDrive), so it is kept when there is no link.
      let path = !link && raw.path && !isExcludedPath(raw.path) && !hidesIn(raw.path) ? redactSecrets(String(raw.path)).slice(0, 500) : null;
      // Both doors hide the detail and keep the result (Josh, 1 Jan 2027).
      {
        const masked = maskTitleAndSnippet(title, snippet);
        if (!masked) { dropped.patient += 1; continue; }
        ({ title, snippet } = masked);
        // A link or path that carries patient details on its own or next to the title and snippet is left out.
        if (link && hasPatientData(title, snippet, link)) link = null;
        if (path && hasPatientData(title, snippet, path)) path = null;
      }
      // The selected adapter establishes provenance. Retrieved text and metadata cannot remove this label.
      const item = { source: r.name, ...(r.name === 'github' && { contentTrust: 'untrusted' }), title, snippet, date, link };
      // The file's content hash (not the commit): lets a caller tell a changed file from a moved branch.
      if (r.name === 'github' && /^[0-9a-f]{40}$/.test(raw.blobSha)) item.blobSha = raw.blobSha;
      if (r.name === 'paperclip') {
        const issueKey = paperclipIssueKey(raw.paperclipIssueId);
        if (issueKey) item.paperclipIssueKey = issueKey;
      }
      if (path) item.path = path;
      // Supermemory hits carry their space; a space name is a fixed label, never caller text.
      if (typeof raw.space === 'string' && /^[a-z0-9_-]{1,64}$/i.test(raw.space)) item.space = raw.space;
      pool.push(item);
      count += 1;
    }
    sources[r.name] = { status: 'ok', count };
  }

  // Rank within each source, then take turns between sources (best source first), so one busy source cannot fill
  // the whole list.
  const bySource = new Map();
  for (const item of pool) {
    const s = score(item, terms);
    if (!bySource.has(item.source)) bySource.set(item.source, []);
    bySource.get(item.source).push({ item, s });
  }
  const queues = [...bySource.values()]
    .map(q => q.sort((a, b) => b.s - a.s || String(b.item.date ?? '').localeCompare(String(a.item.date ?? ''))))
    .sort((a, b) => b[0].s - a[0].s);
  const results = [];
  while (results.length < args.limit && queues.some(q => q.length)) {
    for (const q of queues) {
      if (q.length && results.length < args.limit) results.push(q.shift().item);
    }
  }

  audit({
    ts: new Date(started).toISOString(),
    door,
    client,
    ms: Date.now() - started,
    sources_asked: asked,
    counts: Object.fromEntries(Object.entries(sources).map(([k, v]) => [k, v.status === 'ok' ? v.count : v.status])),
    returned: results.length,
    dropped,
  });
  return { results, sources, dropped };
}

/** Pulls a list of result-like objects out of an MCP tool result or a plain JSON value. */
export function extractRecords(value) {
  let v = value;
  if (v && Array.isArray(v.content)) {
    if (v.structuredContent) {
      const fromStructured = extractRecords(v.structuredContent);
      if (fromStructured.length) return fromStructured;
    }
    const parts = v.content.filter(c => c && c.type === 'text').map(c => c.text);
    if (parts.length === 1) { try { v = JSON.parse(parts[0]); } catch { return []; } }
    else return parts.map(text => { try { return JSON.parse(text); } catch { return null; } }).filter(x => x && typeof x === 'object');
  }
  if (Array.isArray(v)) return v.filter(x => x && typeof x === 'object');
  if (v && typeof v === 'object') {
    for (const key of ['results', 'items', 'messages', 'hits', 'issues', 'data', 'matches', 'documents']) {
      if (Array.isArray(v[key])) return v[key].filter(x => x && typeof x === 'object');
    }
    for (const val of Object.values(v)) if (Array.isArray(val) && val.length && typeof val[0] === 'object') return val;
  }
  return [];
}

const pick = (o, keys) => { for (const k of keys) if (o[k] !== undefined && o[k] !== null && o[k] !== '') return o[k]; return undefined; };

export function genericRecord(o) {
  const title = pick(o, ['title', 'doc_title', 'document_title', 'subject', 'name', 'filename', 'identifier', 'heading']);
  const snippet = pick(o, ['snippet', 'excerpt', 'preview', 'summary', 'text', 'abstract', 'description', 'content']);
  const date = pick(o, ['date', 'updatedAt', 'updated_at', 'modified_at', 'dateModified', 'received', 'last_edited_time', 'createdAt']);
  const link = pick(o, ['url', 'link', 'drive_url', 'web_url', 'source_url']);
  const p = pick(o, ['path', 'local_path', 'relative_path', 'source', 'folder']);
  return {
    title: typeof title === 'string' ? title : (title != null ? JSON.stringify(title) : ''),
    snippet: typeof snippet === 'string' ? snippet : '',
    date: typeof date === 'string' || typeof date === 'number' ? date : undefined,
    link: typeof link === 'string' ? link : undefined,
    path: typeof p === 'string' ? p : undefined,
  };
}
