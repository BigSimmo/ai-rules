// Memory-delete guard (lane B, 22 Nov 2026; Josh's decision 26). Deleting from a memory store is a hard line
// (core.md: "Deleting protected or unrecoverable work: ... memory stores"). Forgetting or deleting a memory
// through an MCP tool asks Josh in Claude Code; a host that cannot ask (Codex, bypass mode) refuses.
// Searching, listing, reading and saving memories pass.
const MEMORY_SERVER = /supermemory|memory|mem0|zep|letta|cad11b2d/i;
const DELETE_NAME = /(forget|delete|remove|purge|wipe|clear|erase)[-_]?(memor(y|ies)|documents?|spaces?|all|entities|observations|relations)?$|^(memor(y|ies)|documents?)[-_]?(delete|remove|forget|purge)$/i;
const SLUG_DELETE = /^(SUPERMEMORY|MEM0|ZEP|LETTA)_.*(DELETE|FORGET|REMOVE|PURGE)/i;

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
  // Lane Q's P8 cases (22 Nov): the memory server name may sit in the tool name (Codex's app proxy:
  // codex_apps__supermemory_forget_memory); BasicMemory deletes notes; one `memory` tool may take action: forget.
  const memoryish = MEMORY_SERVER.test(server) || MEMORY_SERVER.test(base);
  if (memoryish && (DELETE_NAME.test(base) || /(forget|delete|remove|purge)[-_]?notes?$/i.test(base))) reasons.push(`${base} deletes from a memory store`);
  else if (memoryish && /^(forget|delete|remove|purge|wipe|clear|erase)$/i.test(String(input.action ?? ''))) reasons.push(`${base} (action ${input.action}) deletes from a memory store`);
  return reasons;
}

export function memoryDecision(payload, { refused = false } = {}) {
  if (!payload || typeof payload !== 'object') return null;
  const reasons = memoryReasons(payload.tool_name ?? payload.toolName ?? '', payload.tool_input ?? payload.toolInput);
  if (!reasons.length) return null;
  return { reasons, message: 'Memory guard: ' + reasons.join('; ') + ". Deleting from a memory store is Josh's call " +
    '(hard line). Say exactly what would be forgotten and let him approve this call; to correct a memory, save a new ' +
    'note that supersedes it instead.' + (refused ? ' This session cannot show Josh an approval prompt (bypass mode, or a ' +
    'host that cannot ask), so the call is refused; tell Josh what you wanted to delete.' : '') };
}
