// Memory-delete guard (lane B, 22 Nov 2026; Josh's decision 26) + Phase A4 store_send patient filter on memory writes.
import { checkObjectPatientData, describeFilterReasons, hasCoreNonPatientReason, PATIENT_WRITE_TIER } from './patient-filter.mjs';

// Josh, 13 Dec 2026 (batch A): a memory server is one whose name, split on _ / - / camelCase, has a token exactly equal to a
// supported memory product (memory, supermemory, mem0, zep, letta, basicmemory; basic-memory splits to basic + memory), so
// delete_note on an unrelated server (memorystore-redis, zeplin, nomemoryleak, memoryéleak) no longer hits. A name with a standalone
// memory word (notes-memory-leak, my-memory) still counts: that fails safe, since basic-memory and similar real servers look the same.
// openmemory, memories and the Supermemory connector id are kept as before. Python mirror: _MEMORY_SERVER_TOKENS in hooks-src/supermemory_hook.py.
const MEMORY_SERVER_TOKENS = new Set(['memory', 'memories', 'supermemory', 'openmemory', 'mem0', 'zep', 'letta', 'basicmemory', 'cad11b2d']);
const MEMORY_SERVER = {
  test: s => String(s ?? '').replace(/([a-z0-9])([A-Z])/g, '$1_$2').toLowerCase().split(/[\s_.:/\\-]+/).some(t => MEMORY_SERVER_TOKENS.has(t)),
};
// Josh, 12 Dec 2026: a delete verb on a non-memory object (comment, tag, label, cache...) is not a memory delete unless the name also names a memory object.
const BENIGN_OBJECT = /(^|[-_])(comments?|tags?|labels?|cache[ds]?|tokens?|webhooks?|notifications?|filters?|views?|reactions?)([-_]|$)/i;
// Josh, 12 Dec 2026 (review): whole name parts only (delete_small_cache is a cache delete); sessions are memory scopes (zep), so not benign.
const MEMORY_OBJECT = /(^|[-_])(memor(y|ies)|documents?|spaces?|entities|entity|observations?|relations?|notes?|projects?|graphs?|facts?|all|bulk)([-_]|$)|[a-z](Memor(y|ies)|Documents?|Notes?|Facts?)(?=[A-Z_-]|$)/i;
const DELETE_NAME = /(forget|delete|remove|purge|wipe|clear|erase)[-_]?(memor(y|ies)|documents?|spaces?|all|entities|observations|relations)?$|^(memor(y|ies)|documents?)[-_]?(delete|remove|forget|purge)$/i;
const SLUG_DELETE = /^(SUPERMEMORY|MEM0|ZEP|LETTA)_.*(DELETE|FORGET|REMOVE|PURGE)/i;
// ERASE, WIPE, CLEAR and RESET count only when what they act on is memory or data: clearing a cache or filter, or reading a
// status, passes. The object is what follows the verb, up to BY/FOR/IN/FROM (or what comes before a verb that ends the name).
const WIPE_VERB = /^(?:ERASE|WIPE|CLEAR|RESET)$/;
const WIPE_READ = /^(?:GET|LIST|SEARCH|FIND|READ|QUERY|FETCH|RETRIEVE|CHECK)$/;
const WIPE_DATA = /^(?:MEMOR(?:Y|IES)|DOCUMENTS?|SPACES?|ENTITY|ENTITIES|OBSERVATIONS?|RELATIONS?|NOTES?|PROJECTS?|GRAPHS?|FACTS?|USERS?|AGENTS?|SESSIONS?|THREADS?|MESSAGES?|CONVERSATIONS?|HISTORY|EPISODES?|COLLECTIONS?|CONTAINERS?|BLOCKS?|ARCHIVES?|PASSAGES?|FILES?|RECORDS?|CONTENTS?|CONTEXT|PROFILES?|DATA|DATABASE|DB|STORE|STORAGE|ACCOUNT|WORKSPACES?|ORG|ORGANI[SZ]ATION|EVERYTHING|ALL|BULK)$/;
const WIPE_HARMLESS = /^(?:COMMENTS?|TAGS?|LABELS?|CACHE[DS]?|TOKENS?|WEBHOOKS?|NOTIFICATIONS?|FILTERS?|VIEWS?|REACTIONS?|STATUS|STATE|SETTINGS?|CONFIG|PREFERENCES?|PASSWORD|LIMITS?|COUNTERS?|COUNT|STATS|ERRORS?|CURSOR|FLAGS?)$/;
function slugWipes(slug) {
  const m = /^(?:SUPERMEMORY|MEM0|ZEP|LETTA)_(.+)$/i.exec(slug);
  if (!m) return false;
  let verb = null; // CLEAR_CACHE_AND_MEMORIES clears both
  return m[1].toUpperCase().split(/_(?:AND|OR|THEN)_/).some(part => {
    let words = part.split('_').filter(w => w && !/^V?\d+$/.test(w));
    if (verb && !words.some(w => WIPE_VERB.test(w) || WIPE_READ.test(w) || SLUG_WRITE_VERB_RE.test(w))) words = [verb, ...words];
    verb = words.find(w => WIPE_VERB.test(w)) ?? null;
    const at = words.findIndex(w => WIPE_VERB.test(w));
    if (at < 0 || WIPE_READ.test(words[0])) return false;
    let object = words.slice(at + 1);
    const stop = object.findIndex(w => /^(?:BY|FOR|IN|FROM|WITH|OF)$/.test(w));
    if (stop >= 0) object = object.slice(0, stop);
    if (!object.length) object = words.slice(0, at);
    return !object.length || (!WIPE_HARMLESS.test(object[object.length - 1]) && object.some(w => WIPE_DATA.test(w)));
  });
}
const WRITE_NAME = /(^|[-_])(save|add|store|upsert|update|create|write|append|insert|put|remember|upload|ingest|import)([-_]|$)|^(save|add|store|upsert|update|create|write|remember|upload|ingest|import)[A-Z]/i;
// Any memory-service slug that is not a plain read counts as a write (owner, 19 Dec 2026: patient details to an outside memory service are blocked).
// Match whole underscore-delimited tokens so words like TARGET/THREAD/FINDING/READING never masquerade as reads,
// keep write verbs blocked even when a read noun also appears (e.g. SAVE_READING_LIST), and never exempt PROFILE on write verbs.
const SLUG_PREFIX_RE = /^(?:SUPERMEMORY|MEM0|ZEP|LETTA)_/i;
const SLUG_WRITE_VERB_RE = /(?:^|_)(?:SAVE|ADD|STORE|UPSERT|UPDATE|CREATE|WRITE|APPEND|INSERT|PUT|REMEMBER|UPLOAD|INGEST|IMPORT|SET|EDIT|MODIFY|PATCH|POST|SEND|SYNC|MERGE|REPLACE|COPY|MOVE|TAG|LINK|BATCH|BULK|PROCESS|INDEX|RUN|EXECUTE|DELETE|FORGET|REMOVE|PURGE|ERASE|WIPE|CLEAR|RESET)(?:_|$)/i;
const SLUG_READ_ONLY_RE = /^(?:SUPERMEMORY|MEM0|ZEP|LETTA)_(?:(?:.*_)?(?:GET|LIST|SEARCH|FIND|READ|QUERY|FETCH|RETRIEVE|WHOAMI)(?:_|$)|(?:USER_)?PROFILE$)/i;
const isSlugWrite = s => SLUG_PREFIX_RE.test(s) && (SLUG_WRITE_VERB_RE.test(s) || !SLUG_READ_ONLY_RE.test(s));
const MEMORY_HOST_RE = /api\.supermemory\.ai|api\.mem0\.ai|api\.getzep\.com|api\.letta\.com/i;
const MEMORY_SLUG_IN_CODE_RE = /\b(?:SUPERMEMORY|MEM0|ZEP|LETTA)_[A-Z0-9_]+/gi;

// The calls this guard checked before the token rules above were added. They stay checked in full, exactly as they were
// (a name with a number, such as SUPERMEMORY_V3_SEARCH in code, is one of them).
const EARLIER_SLUG_WRITE = /^(SUPERMEMORY|MEM0|ZEP|LETTA)_(?!.*(?:GET|LIST|SEARCH|FIND|READ|QUERY|FETCH|RETRIEVE|PROFILE|WHOAMI))/i;
const EARLIER_SLUG_IN_CODE_RE = /\b(?:SUPERMEMORY|MEM0|ZEP|LETTA)_[A-Z_]+/g;
function checkedEarlier(slugs, blob, method) {
  return slugs.some(s => typeof s === 'string' && EARLIER_SLUG_WRITE.test(s))
    || (MEMORY_HOST_RE.test(blob) && String(method ?? 'POST').toUpperCase() !== 'GET')
    || (blob.match(EARLIER_SLUG_IN_CODE_RE) ?? []).some(s => EARLIER_SLUG_WRITE.test(s));
}
// On the calls added since, a number given only as an example ("e.g. A1234567") is not a patient's.
const EXAMPLE_NUMBER_RE = /\b(?:e\.?g\.?|for example|example|placeholder|dummy)[\s:,=]{0,4}(?:u?mrn[\s:,=]{0,4})?[A-Z]?\d{7}\b/gi;
const MEMORY_SLUG_ONLY_RE = /^(?:SUPERMEMORY|MEM0|ZEP|LETTA)_[A-Z0-9_]{1,80}$/i;
/** A copy of the tool input as the patient filter should read it: without the tool's own name, whose words the filter can take
 *  for a person's name, and with `edit` applied to each text. */
function forFilter(value, edit = t => t, depth = 0) {
  if (typeof value === 'string') return edit(value);
  if (!value || typeof value !== 'object' || depth > 40) return value;
  if (Array.isArray(value)) return value.map(v => forFilter(v, edit, depth + 1));
  return Object.fromEntries(Object.entries(value)
    .filter(([k, v]) => !(k === 'tool_slug' && typeof v === 'string' && MEMORY_SLUG_ONLY_RE.test(v)))
    .map(([k, v]) => [k, forFilter(v, edit, depth + 1)]));
}

/** Returns a list of reasons; empty means not a memory delete. */
export function memoryReasons(toolName, toolInput) {
  if (typeof toolName !== 'string' || !toolName.startsWith('mcp__')) return [];
  const parts = toolName.split('__');
  const server = parts.length > 2 ? parts[1] : '';
  const base = parts[parts.length - 1];
  const input = toolInput && typeof toolInput === 'object' && !Array.isArray(toolInput) ? toolInput : {};
  const reasons = [];
  if (/composio/i.test(toolName)) {
    const slugs = [input.tool_slug, ...(Array.isArray(input.tools) ? input.tools.map(t => t?.tool_slug) : [])];
    for (const s of slugs) if (typeof s === 'string' && (SLUG_DELETE.test(s) || slugWipes(s))) reasons.push(`${s} deletes from a memory store`);
    return reasons;
  }
  // Lane Q's P8 cases and the PR 103 review (22 Nov): the memory server name may sit in the tool name (Codex's app
  // proxy: codex_apps__supermemory_forget_memory); a delete verb counts as a whole word anywhere in the name
  // (delete_all_memories, documents_delete_bulk, delete_project, delete_note); and an action-style tool counts when
  // its action, operation or mode (trimmed; lists too) starts with a delete verb. 'clear' counts only in the name.
  const memoryish = MEMORY_SERVER.test(server) || MEMORY_SERVER.test(base);
  const VERB = /(^|[-_])(forget|delete|remove|purge|wipe|erase|reset)([-_]|$)|^(forget|delete|remove|purge|reset)[A-Z]/i;
  const benignOnly = BENIGN_OBJECT.test(base) && !MEMORY_OBJECT.test(base);
  if (memoryish && !benignOnly && (DELETE_NAME.test(base) || VERB.test(base))) { reasons.push(`${base} deletes from a memory store`); return reasons; }
  if (memoryish) {
    const values = [];
    const take = v => { if (typeof v === 'string') values.push(v.trim()); else if (Array.isArray(v)) v.forEach(take); };
    for (const k of ['action', 'operation', 'mode', 'actions']) take(input[k]);
    if (Array.isArray(input.actions)) for (const a of input.actions) if (a && typeof a === 'object') for (const k of ['action', 'operation', 'mode']) take(a[k]);
    const hit = values.find(v => /^(forget|delete|remove|purge|wipe|erase|reset)([-_]|$)|^(forget|delete|remove|purge|reset)[A-Z]/i.test(v));
    if (hit) reasons.push(`${base} (action ${hit}) deletes from a memory store`);
  }
  return reasons;
}

function memoryEgressKind(toolName, toolInput) {
  if (typeof toolName !== 'string' || !toolName.startsWith('mcp__')) return null;
  const parts = toolName.split('__');
  const server = parts.length > 2 ? parts[1] : '';
  const base = parts[parts.length - 1];
  const input = toolInput && typeof toolInput === 'object' && !Array.isArray(toolInput) ? toolInput : {};
  if (/composio/i.test(toolName)) {
    const slugs = [input.tool_slug, ...(Array.isArray(input.tools) ? input.tools.map(t => t?.tool_slug) : [])];
    const blob = JSON.stringify(input);
    if (checkedEarlier(slugs, blob, input.method)) return 'write';
    if (slugs.some(s => typeof s === 'string' && isSlugWrite(s))) return 'added';
    // Proxy calls to a memory host, and workbench code that calls a memory slug, are screened for outbound PHI.
    // Plain proxy GETs (no body, no write verb/slug) are distinguished from writes while still screening params/endpoint.
    if ((blob.match(MEMORY_SLUG_IN_CODE_RE) ?? []).some(s => isSlugWrite(s))) return 'added';
    const isPlainProxyGet = /PROXY/i.test(base)
      && !/(?:^|_)(?:WORKBENCH|BASH|EXEC|CODE)(?:_|$)/i.test(base)
      && String(input.method ?? '').trim().toUpperCase() === 'GET'
      && input.body == null && input.data == null && input.json == null && input.payload == null
      && !/\b(?:POST|PUT|PATCH|DELETE)\b/i.test(blob);
    if (MEMORY_HOST_RE.test(blob)) return isPlainProxyGet ? 'proxy-get' : 'added';
    return null;
  }
  const memoryish = MEMORY_SERVER.test(server) || MEMORY_SERVER.test(base);
  if (!memoryish) return null;
  if (WRITE_NAME.test(base)) return 'write';
  const values = [];
  const take = v => { if (typeof v === 'string') values.push(v.trim()); else if (Array.isArray(v)) v.forEach(take); };
  for (const k of ['action', 'operation', 'mode', 'actions']) take(input[k]);
  if (Array.isArray(input.actions)) for (const a of input.actions) if (a && typeof a === 'object') for (const k of ['action', 'operation', 'mode']) take(a[k]);
  return values.some(v => /^(save|add|store|upsert|update|create|write|append|insert|put|remember|upload|ingest|import)([-_]|$)|^(save|add|store|upsert|update|create|write|remember|upload|ingest|import)[A-Z]/i.test(v)) ? 'write' : null;
}

/** Hard-deny memory writes (and memory-host proxy GETs carrying outbound PHI) with a UMRN/MRN near a likely patient name (the one shared rule, Josh 11 Dec 2026). */
export function memoryWritePhiDecision(payload) {
  if (!payload || typeof payload !== 'object') return null;
  const toolName = String(payload.tool_name ?? payload.toolName ?? '');
  const toolInput = payload.tool_input ?? payload.toolInput;
  const kind = memoryEgressKind(toolName, toolInput);
  if (!kind) return null;
  // Calls checked before the added rules are read whole, tool name included, as they always were: that holds a lone UMRN too.
  const phi = checkObjectPatientData(kind === 'write' ? toolInput : forFilter(toolInput), { tier: PATIENT_WRITE_TIER });
  if (!phi.blocked) return null;
  if (kind !== 'write' && !checkObjectPatientData(forFilter(toolInput, t => t.replace(EXAMPLE_NUMBER_RE, 'example')), { tier: PATIENT_WRITE_TIER }).blocked) return null;
  const verb = kind === 'proxy-get' ? 'sending' : 'saving';
  return {
    hard: true,
    reasons: phi.reasons,
    message: hasCoreNonPatientReason(phi.reasons)
      ? `Memory guard (core content filter): blocked ${verb} ${describeFilterReasons(phi.reasons)} (${phi.reasons.join(', ')}) to a memory store.`
      : `Memory guard (patient filter): blocked ${verb} patient-identifying data (${phi.reasons.join(', ')}) to a memory store.`,
  };
}

export function memoryDecision(payload, { refused = false, skipPatientCheck = false } = {}) {
  if (!payload || typeof payload !== 'object') return null;
  // Patient details to an outside memory service are blocked (owner, 19 Dec 2026); skipPatientCheck is for callers that mask instead.
  const phiDeny = skipPatientCheck ? null : memoryWritePhiDecision(payload);
  if (phiDeny) return phiDeny;
  const reasons = memoryReasons(payload.tool_name ?? payload.toolName ?? '', payload.tool_input ?? payload.toolInput);
  if (!reasons.length) return null;
  return { reasons, message: 'Memory guard: ' + reasons.join('; ') + ". Deleting from a memory store is Josh's call " +
    '(hard line). Say exactly what would be forgotten and let him approve this call; to correct a memory, save a new ' +
    'note that supersedes it instead.' + (refused ? ' This session cannot show Josh an approval prompt (bypass mode, or a ' +
    'host that cannot ask), so the call is refused; tell Josh what you wanted to delete.' : '') };
}
