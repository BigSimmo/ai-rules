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
const SLUG_DELETE = /^(SUPERMEMORY|MEM0|ZEP|LETTA)_(?:.*(?:DELETE|FORGET|REMOVE|PURGE)|(?:.*_)?(?:ERASE|WIPE|CLEAR|RESET)(?:_|$))/i;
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
    for (const s of slugs) if (typeof s === 'string' && SLUG_DELETE.test(s)) reasons.push(`${s} deletes from a memory store`);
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
    if (slugs.some(s => typeof s === 'string' && isSlugWrite(s))) return 'write';
    // Proxy calls to a memory host, and workbench code that calls a memory slug, are screened for outbound PHI.
    // Plain proxy GETs (no body, no write verb/slug) are distinguished from writes while still screening params/endpoint.
    const blob = JSON.stringify(input);
    if ((blob.match(MEMORY_SLUG_IN_CODE_RE) ?? []).some(s => isSlugWrite(s))) return 'write';
    const isPlainProxyGet = /PROXY/i.test(base)
      && !/(?:^|_)(?:WORKBENCH|BASH|EXEC|CODE)(?:_|$)/i.test(base)
      && String(input.method ?? '').trim().toUpperCase() === 'GET'
      && input.body == null && input.data == null && input.json == null && input.payload == null
      && !/\b(?:POST|PUT|PATCH|DELETE)\b/i.test(blob);
    if (MEMORY_HOST_RE.test(blob)) return isPlainProxyGet ? 'proxy-get' : 'write';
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
  const phi = checkObjectPatientData(toolInput, { tier: PATIENT_WRITE_TIER });
  if (!phi.blocked) return null;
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
